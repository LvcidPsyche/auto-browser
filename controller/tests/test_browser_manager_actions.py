import asyncio
import errno
import json
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, PropertyMock, patch

from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.action_errors import BrowserActionError
from app.browser.element_scripts import (
    ELEMENT_ENABLED_SCRIPT,
    ELEMENT_FOCUS_PLACE_SCRIPT,
    NAMED_FIELDS_SCRIPT,
)
from app.browser.services import BrowserRemoteAccessService, actions
from app.browser.services.actions import _Budget
from app.browser_manager import BrowserManager, BrowserSession, PlaywrightError
from app.config import Settings
from app.utils import UTC


def _settings(root: Path) -> Settings:
    return Settings(
        ARTIFACT_ROOT=str(root / "artifacts"),
        UPLOAD_ROOT=str(root / "uploads"),
        AUTH_ROOT=str(root / "auth"),
        APPROVAL_ROOT=str(root / "approvals"),
        AUDIT_ROOT=str(root / "audit"),
        WITNESS_ROOT=str(root / "witness"),
        SESSION_STORE_ROOT=str(root / "sessions"),
        REMOTE_ACCESS_INFO_PATH=str(root / "tunnels/reverse-ssh.json"),
        BROWSER_WS_ENDPOINT_FILE=str(root / "missing-ws.txt"),
        WITNESS_ENABLED=False,
        NETWORK_INSPECTOR_ENABLED=False,
        ENABLE_TRACING=False,
        STEALTH_ENABLED=False,
    )


# The bound a key of a type's clear is given in the tests of that bound.
CLEAR_KEY_BOUND_S = 0.2


class FakeMouse:
    def __init__(self) -> None:
        self.move = AsyncMock()
        self.down = AsyncMock()
        self.up = AsyncMock()
        self.wheel = AsyncMock()


class FakeKeyboard:
    def __init__(self) -> None:
        self.press = AsyncMock()
        self.type = AsyncMock()


class FakeFieldHold:
    """A type's hold on the node its text goes to (app.browser.services.actions._TypedField), as the element ids'
    world keeps it under a nonce, taken on a FakeLocator: the field the locator named then, whose attributes it reads
    as they are now, for as long as the node has kept focus (``focused``: a test's to end, for a text whose key moves
    focus on or a page that takes the node away). ``read`` answers a read; ``release`` reads once more and gives the
    hold back, after which a read answers nothing: the release takes its listeners off. ``releases`` counts them."""

    def __init__(self, attributes: dict[str, str]) -> None:
        self.attributes = attributes
        self.focused = True
        self.released = False
        self.releases = 0
        self.read = Mock(side_effect=self._read)

    def _read(self) -> dict | None:
        if self.released or not self.focused:
            return None
        names = ("type", "name", "id", "placeholder", "aria-label", "autocomplete")
        # The field is an input, of the type its attributes give it (text where they give none).
        kind = {"tag": "INPUT", "input_type": self.attributes.get("type") or "text", "editing_host": False}
        return {
            "attributes": {name: self.attributes.get(name) or "" for name in names},
            "kind": {**kind, "read_write": True},
        }

    def release(self) -> dict | None:
        try:
            return self.read()
        finally:
            self.released = True
            self.releases += 1


class FakeFocusedField:
    """A type's hold by selector in the element ids' world (app.browser.element_ids.FocusedField), on a FakePage: taken
    under a nonce on the field focus is in, which is the FakeLocator the page handed out last (FakePage.locator: the
    one a type names, and then focuses). A second take under the nonce reads the hold the first made; a release finds
    the hold once."""

    def __init__(self, page: "FakePage") -> None:
        self.page = page
        self.held: dict[str, FakeFieldHold] = {}
        self.hold_field = AsyncMock(side_effect=self._hold)
        self.release_field = AsyncMock(side_effect=self._release)

    async def _hold(self, nonce: str, **_bounds: object) -> dict | None:
        if nonce not in self.held:
            focused = self.page.focused
            if focused is None:
                return None
            self.held[nonce] = focused.take()
        return self.held[nonce].read()

    async def _release(self, nonce: str, **_bounds: object) -> dict | None:
        hold = self.held.pop(nonce, None)
        return None if hold is None else hold.release()


class FakeLocator:
    def __init__(self, selector: str, *, attributes: dict[str, str] | None = None) -> None:
        self.selector = selector
        self.attributes = attributes or {}
        # Focus is in the field once it is clicked (evaluate, below), so the node a type takes hold of is the field
        # (FakeFocusedField): ``holds`` lists the holds taken on it.
        self.holds: list[FakeFieldHold] = []
        self.element = SimpleNamespace(
            # What is asked of the element itself: whether focus is still in it, by a type's checks through its
            # clear (it is), and an approval's read of the fields its type's text could go to from there, which is
            # this one field.
            evaluate=AsyncMock(side_effect=self._asked),
            dispose=AsyncMock(),
        )
        self.element_handle = AsyncMock(return_value=self.element)
        self.scroll_into_view_if_needed = AsyncMock()
        self.click = AsyncMock()
        self.hover = AsyncMock()
        self.select_option = AsyncMock()
        self.set_input_files = AsyncMock()
        self.fill = AsyncMock()
        self.count = AsyncMock(return_value=1)
        self.is_visible = AsyncMock(return_value=True)
        self.bounding_box = AsyncMock(return_value={"x": 10, "y": 20, "width": 100, "height": 40})
        self.get_attribute = AsyncMock(side_effect=lambda name, **_given: self.attributes.get(name))
        # The element is enabled (a click reads that before it hovers, _checks_of_a_click; the pages where it is not
        # yet are tests/test_click_target_chromium.py's), is what the pointer hits and keeps focus once clicked;
        # tests/test_targeting.py covers the pages where it is not and does not.
        self.evaluate = AsyncMock(return_value=True)
        self.focus = AsyncMock()

    def take(self) -> FakeFieldHold:
        """A hold on this field, as the element ids' world takes it."""
        self.holds.append(FakeFieldHold(self.attributes))
        return self.holds[-1]

    def _asked(self, script: str) -> object:
        if script == ELEMENT_FOCUS_PLACE_SCRIPT:
            return "in"
        assert script == NAMED_FIELDS_SCRIPT, script
        names = ("type", "name", "id", "placeholder", "aria-label", "autocomplete")
        return {"fields": [{name: self.attributes.get(name) or "" for name in names}], "idle": [], "frame": False}

    @property
    def first(self) -> "FakeLocator":
        return self


class FakePage:
    def __init__(self, url: str = "https://example.com") -> None:
        self.url = url
        self.context: FakeContext | None = None
        self.mouse = FakeMouse()
        self.keyboard = FakeKeyboard()
        self.locators: dict[str, FakeLocator] = {}
        # Where focus is (the locator handed out last), and the element ids' world's hold by selector on it.
        self.focused: FakeLocator | None = None
        self.focused_field = FakeFocusedField(self)
        self.on = Mock()
        self.set_default_timeout = Mock()
        self.title = AsyncMock(return_value="Fixture Page")
        self.wait_for_load_state = AsyncMock()
        self.wait_for_timeout = AsyncMock()
        self.bring_to_front = AsyncMock()
        self.goto = AsyncMock(side_effect=self._goto)
        self.reload = AsyncMock()
        self.go_back = AsyncMock()
        self.go_forward = AsyncMock()
        self.close = AsyncMock(side_effect=self._close)

    async def _goto(self, url: str, wait_until: str = "domcontentloaded") -> None:
        self.url = url

    async def _close(self) -> None:
        if self.context is not None and self in self.context.pages:
            self.context.pages.remove(self)

    def locator(self, selector: str) -> FakeLocator:
        locator = self.locators.get(selector)
        if locator is None:
            locator = FakeLocator(selector)
            self.locators[selector] = locator
        # The field a type names, and focuses next.
        self.focused = locator
        return locator


def hold_by_selector_on_fake_pages(manager: BrowserManager) -> None:
    """Have ``manager``'s types by selector take their hold through each FakePage's FakeFocusedField: the element ids'
    world a real page has, which a fake one does not."""
    manager.element_ids.focused_field = lambda page: page.focused_field  # type: ignore[method-assign]


class FakeContext:
    def __init__(self, page: FakePage) -> None:
        self.pages = [page]
        page.context = self
        self.on = Mock()
        self.storage_state = AsyncMock()
        self.tracing = Mock(stop=AsyncMock())

    async def _new_page(self) -> FakePage:
        page = FakePage("about:blank")
        page.context = self
        self.pages.append(page)
        return page

    def new_page(self) -> AsyncMock:
        return AsyncMock(side_effect=self._new_page)()


class BrowserManagerActionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manager = BrowserManager(_settings(self.root))
        self.manager.audit.append = AsyncMock()
        self.manager._append_jsonl = AsyncMock()  # type: ignore[method-assign]
        self.manager._persist_session = AsyncMock()  # type: ignore[method-assign]
        self.manager._record_witness_receipt = AsyncMock()  # type: ignore[method-assign]
        self.manager.artifacts.trace_payload = Mock(return_value={"trace_path": "trace.zip", "trace_available": True})
        hold_by_selector_on_fake_pages(self.manager)
        self.session = self._add_session()

        async def run_operation(session: BrowserSession, action_name: str, target: dict, operation) -> dict:
            await operation()
            session.last_action = action_name
            return {"action": action_name, "target": target}

        self.manager._run_action = run_operation  # type: ignore[method-assign]

    async def asyncTearDown(self) -> None:
        self.tmp.cleanup()

    def _add_session(self) -> BrowserSession:
        page = FakePage()
        context = FakeContext(page)
        artifact_dir = self.root / "artifacts" / "session-1"
        auth_dir = self.root / "auth" / "session-1"
        upload_dir = self.root / "uploads" / "session-1"
        for directory in (artifact_dir, auth_dir, upload_dir):
            directory.mkdir(parents=True, exist_ok=True)
        session = BrowserSession(
            id="session-1",
            name="fixture",
            created_at=datetime.now(UTC),
            context=context,  # type: ignore[arg-type]
            page=page,  # type: ignore[arg-type]
            artifact_dir=artifact_dir,
            auth_dir=auth_dir,
            upload_dir=upload_dir,
            takeover_url="http://localhost:6080/vnc.html",
            trace_path=artifact_dir / "trace.zip",
        )
        self.manager.sessions[session.id] = session
        return session

    async def test_action_wrappers_execute_real_operations(self) -> None:
        password = FakeLocator("#password", attributes={"type": "password"})
        self.session.page.locators["#password"] = password

        with patch("app.browser_manager.asyncio.sleep", new=AsyncMock()):
            click_result = await self.manager.click("session-1", selector="#submit")
            coordinate_click = await self.manager.click("session-1", x=4, y=8)
            hover_result = await self.manager.hover("session-1", selector="#menu")
            coordinate_hover = await self.manager.hover("session-1", x=12, y=16)
            option_result = await self.manager.select_option("session-1", selector="#choice", value="one")
            text_result = await self.manager.type("session-1", selector="#name", text="hello")
            secret_result = await self.manager.type("session-1", selector="#password", text="secret")
            press_result = await self.manager.press("session-1", "Enter")
            scroll_result = await self.manager.scroll("session-1", 0, 250)
            wait_result = await self.manager.wait("session-1", -25)
            reload_result = await self.manager.reload("session-1")
            back_result = await self.manager.go_back("session-1")
            forward_result = await self.manager.go_forward("session-1")

        self.assertEqual(click_result["target"]["selector"], "#submit")
        self.assertEqual(coordinate_click["target"]["mode"], "coordinates")
        self.assertEqual(hover_result["target"]["selector"], "#menu")
        self.assertEqual(coordinate_hover["target"]["x"], 12)
        self.session.page.locators["#choice"].select_option.assert_awaited_once_with(value="one")
        self.assertEqual(option_result["target"]["value"], "one")
        self.assertEqual(text_result["target"]["text_preview"], "hello")
        self.assertTrue(secret_result["target"]["text_redacted"])
        self.assertEqual(press_result["target"]["key"], "Enter")
        self.assertEqual(scroll_result["target"]["delta_y"], 250)
        self.assertEqual(wait_result["action"], "wait")
        self.session.page.reload.assert_awaited_once_with(wait_until="domcontentloaded")
        self.session.page.go_back.assert_awaited_once_with(wait_until="domcontentloaded")
        self.session.page.go_forward.assert_awaited_once_with(wait_until="domcontentloaded")
        self.assertEqual(reload_result["action"], "reload")
        self.assertEqual(back_result["action"], "go_back")
        self.assertEqual(forward_result["action"], "go_forward")

    async def test_every_wait_of_a_selector_click_is_given_what_is_left_of_one_budget(self) -> None:
        # The scroll into view, the read of the box and the question what the pointer finds each waited by
        # Playwright's default, a whole ACTION_TIMEOUT_MS apiece beside the checks' own: a target that left
        # between two of them held its session for several. One budget is made where the click begins.
        locator = FakeLocator("#submit")
        self.session.page.locators["#submit"] = locator
        # The scroll takes a tenth of a second here, which every wait after it must have less for.
        locator.scroll_into_view_if_needed = AsyncMock(side_effect=lambda **_given: time.sleep(0.1))
        with patch("app.browser_manager.asyncio.sleep", new=AsyncMock()):
            await self.manager.click("session-1", selector="#submit")

        whole = self.manager.settings.action_timeout_ms
        asked = {
            script: [call for call in locator.evaluate.await_args_list if call.args[0] == script]
            for script in (ELEMENT_ENABLED_SCRIPT, actions._RECEIVES_POINTER_SCRIPT)
        }
        given = {
            "scroll": locator.scroll_into_view_if_needed.await_args.kwargs.get("timeout"),
            "box": locator.bounding_box.await_args_list[0].kwargs.get("timeout"),
            "enabled": asked[ELEMENT_ENABLED_SCRIPT][0].kwargs.get("timeout"),
            "trial hover": locator.hover.await_args_list[0].kwargs.get("timeout"),
        }
        for step, timeout in given.items():
            self.assertIsInstance(timeout, int, step)
        self.assertTrue(whole - 50 < given["scroll"] <= whole, given)
        self.assertTrue(0 < given["trial hover"] <= given["enabled"] <= given["box"] <= whole - 50, given)
        # The question has a bound of its own within that (POINTER_CHECK_TIMEOUT_MS).
        self.assertEqual(asked[actions._RECEIVES_POINTER_SCRIPT][0].kwargs.get("timeout"), 1000)

    async def test_a_scroll_into_view_that_met_a_replaced_element_is_made_again(self) -> None:
        # Playwright's scroll finds one element and ends at once when the page replaces it meanwhile ("Element is
        # not attached to the DOM"), where its click looks the element up again. A disabled button that a form
        # draws again many times a second ended the click there, one step before the checks that wait for it.
        gone = PlaywrightError("Locator.scroll_into_view_if_needed: Element is not attached to the DOM")
        locator = FakeLocator("#submit")
        self.session.page.locators["#submit"] = locator
        locator.scroll_into_view_if_needed = AsyncMock(side_effect=[gone, gone, None])
        with patch("app.browser_manager.asyncio.sleep", new=AsyncMock()):
            await self.manager.click("session-1", selector="#submit")
        self.assertEqual(locator.scroll_into_view_if_needed.await_count, 3)
        self.session.page.mouse.down.assert_awaited_once()

        # While the click's budget lasts, and no longer.
        locator.scroll_into_view_if_needed = AsyncMock(side_effect=gone)
        with (
            patch("app.browser_manager.asyncio.sleep", new=AsyncMock()),
            patch.object(_Budget, "spent", new_callable=PropertyMock, return_value=True),
            self.assertRaises(PlaywrightError),
        ):
            await self.manager.click("session-1", selector="#submit")
        self.assertEqual(locator.scroll_into_view_if_needed.await_count, 1)

        # Any other failure is the click's at once: the page closed, or a wait that ran out.
        for failure in (
            PlaywrightError("Locator.scroll_into_view_if_needed: Target page, context or browser has been closed"),
            PlaywrightTimeoutError("Timeout 15000ms exceeded.\n  - Element is not attached to the DOM"),
        ):
            with self.subTest(failure=type(failure).__name__):
                locator.scroll_into_view_if_needed = AsyncMock(side_effect=failure)
                with (
                    patch("app.browser_manager.asyncio.sleep", new=AsyncMock()),
                    self.assertRaises(PlaywrightError),
                ):
                    await self.manager.click("session-1", selector="#submit")
                self.assertEqual(locator.scroll_into_view_if_needed.await_count, 1)

    async def test_a_long_text_typed_into_a_password_field_leaves_no_trace_of_its_preview(self) -> None:
        # The preview of a field found secret only when typing starts goes, and so does the mark that it was cut.
        self.session.page.locators["#password"] = FakeLocator("#password", attributes={"type": "password"})

        with patch("app.browser_manager.asyncio.sleep", new=AsyncMock()):
            result = await self.manager.type("session-1", selector="#password", text="s" * 100)

        self.assertTrue(result["target"]["text_redacted"])
        self.assertNotIn("text_preview", result["target"])
        self.assertNotIn("text_truncated", result["target"])

    async def test_an_upload_of_a_missing_file_fails_before_asking_for_approval(self) -> None:
        # execute_action asked the operator to approve the upload first, so the
        # approval was for an upload that could only fail once granted.
        from app.approvals import ApprovalRequiredError
        from app.models import BrowserActionDecision

        await self.manager.approvals.startup()
        decision = BrowserActionDecision(
            action="upload", element_id="op-file", file_path="nope.pdf", reason="attach", risk_category="upload"
        )

        with self.assertRaisesRegex(FileNotFoundError, "'nope.pdf'"):
            await self.manager.execute_decision("session-1", decision)

        self.assertEqual(await self.manager.approvals.list(), [])

        # A file that exists still goes to approval as before.
        (self.root / "uploads" / "receipt.txt").write_text("bytes", encoding="utf-8")
        with self.assertRaises(ApprovalRequiredError):
            await self.manager.execute_decision("session-1", decision.model_copy(update={"file_path": "receipt.txt"}))

    async def test_tabs_diagnostics_takeover_and_trace_use_session_state(self) -> None:
        self.session.console_messages = [{"type": "log", "text": "ready", "location": {}}]
        self.session.page_errors = ["boom"]
        self.session.request_failures = [{"url": "https://example.com/fail", "method": "GET"}]
        self.session.downloads = [{"filename": "report.csv", "status": "ok"}]

        console = await self.manager.get_console_messages("session-1")
        errors = await self.manager.get_page_errors("session-1")
        failures = await self.manager.get_request_failures("session-1")
        downloads = await self.manager.list_downloads("session-1")
        trace = await self.manager.stop_trace("session-1")
        initial_tabs = await self.manager.list_tabs("session-1")
        opened = await self.manager.open_tab("session-1", "https://example.com/second", activate=False)
        activated = await self.manager.activate_tab("session-1", 1)
        closed = await self.manager.close_tab("session-1", 0)
        takeover = await self.manager.request_human_takeover("session-1", "operator check")

        self.assertEqual(console["items"][0]["text"], "ready")
        self.assertEqual(errors["items"], ["boom"])
        self.assertEqual(failures["items"][0]["url"], "https://example.com/fail")
        self.assertEqual(downloads[0]["filename"], "report.csv")
        self.assertTrue(trace["trace_available"])
        self.assertEqual(initial_tabs[0]["index"], 0)
        self.assertEqual(opened["index"], 1)
        self.assertFalse(opened["activated"])
        self.assertEqual(activated["index"], 1)
        self.assertEqual(closed["closed_index"], 0)
        self.assertEqual(len(closed["tabs"]), 1)
        self.assertEqual(takeover["reason"], "operator check")
        self.manager._persist_session.assert_awaited()

    async def test_a_tab_change_or_takeover_that_took_effect_returns_when_its_record_cannot_be_saved(self) -> None:
        # As for an action (R5C-13): the tab opened, switched or closed (or the takeover was recorded), then saving the
        # session's record failed (a full disk), and that error reached the caller as the call's, so an agent that
        # retried opened or closed a second tab.
        self.manager._persist_session = AsyncMock(  # type: ignore[method-assign]
            side_effect=OSError(errno.ENOSPC, "No space left on device")
        )
        calls = (
            ("open_tab", lambda: self.manager.open_tab("session-1", "https://example.com/second", activate=False)),
            ("activate_tab", lambda: self.manager.activate_tab("session-1", 1)),
            ("close_tab", lambda: self.manager.close_tab("session-1", 0)),
            ("request_human_takeover", lambda: self.manager.request_human_takeover("session-1", "operator check")),
        )
        results = {}
        for action, call in calls:
            with self.subTest(action=action):
                with self.assertLogs("app.browser.services.sessions", level="WARNING") as logs:
                    results[action] = await call()
                self.assertTrue(
                    any(action in line and "session-1" in line and "No space left" in line for line in logs.output),
                    logs.output,
                )

        self.assertEqual(results["open_tab"]["index"], 1)
        self.assertEqual(results["activate_tab"]["index"], 1)
        self.assertEqual(results["close_tab"]["closed_index"], 0)
        self.assertEqual(len(self.session.context.pages), 1)
        self.assertEqual(results["request_human_takeover"]["reason"], "operator check")
        self.assertEqual(self.manager._persist_session.await_count, 4)

    async def test_run_action_records_success_and_normalized_failures(self) -> None:
        before = {
            "url": "https://example.com",
            "title": "Before",
            "active_element": {"tag": "body"},
            "text_excerpt": "before",
            "dom_outline": {"counts": {"button": 1}},
            "accessibility_outline": {"focused": None},
            "screenshot_path": "before.png",
            "screenshot_url": "/before.png",
        }
        after = {
            **before,
            "title": "After",
            "text_excerpt": "after",
            "interactables": [{"selector_hint": "#submit"}],
            "screenshot_path": "after.png",
            "screenshot_url": "/after.png",
        }
        failed = {**before, "screenshot_path": "failed.png", "screenshot_url": "/failed.png"}
        allowed = SimpleNamespace(should_block=False, block_reason=None, require_approval=False)
        blocked = SimpleNamespace(should_block=True, block_reason="policy says no", require_approval=True)

        self.manager.witness_policy.evaluate_action = Mock(return_value=allowed)
        self.manager._light_snapshot = AsyncMock(side_effect=[before, before, failed, before, failed])
        self.manager._observation_payload = AsyncMock(return_value=after)  # type: ignore[method-assign]
        self.manager._ensure_witness_remote_ready = AsyncMock()  # type: ignore[method-assign]
        self.manager._check_bot_challenge = AsyncMock(return_value=None)  # type: ignore[method-assign]

        async def successful_operation() -> None:
            self.session.page.url = "https://example.com/after"

        success = await BrowserManager._run_action(
            self.manager,
            self.session,
            "click",
            {"selector": "#submit"},
            successful_operation,
        )
        self.assertEqual(success["action"], "click")
        self.assertTrue(success["verification"]["verified"])
        self.assertEqual(self.session.last_action, "click")

        self.manager.witness_policy.evaluate_action = Mock(return_value=blocked)
        with self.assertRaises(BrowserActionError) as blocked_error:
            await BrowserManager._run_action(
                self.manager,
                self.session,
                "click",
                {"selector": "#submit", "approval_id": "approval-1"},
                successful_operation,
            )
        self.assertEqual(blocked_error.exception.code, "browser_action_blocked")

        self.manager.witness_policy.evaluate_action = Mock(return_value=allowed)

        async def playwright_failure() -> None:
            raise PlaywrightError("detached")

        with self.assertRaises(BrowserActionError) as failed_error:
            await BrowserManager._run_action(
                self.manager,
                self.session,
                "click",
                {"selector": "#submit"},
                playwright_failure,
            )
        self.assertEqual(failed_error.exception.code, "browser_action_failed")
        self.assertGreaterEqual(self.manager.audit.append.await_count, 3)

    async def test_action_that_ran_is_not_reported_failed_when_the_page_navigates_mid_observation(self) -> None:
        before = {"url": "https://example.com", "title": "Before"}
        allowed = SimpleNamespace(should_block=False, block_reason=None, require_approval=False)
        self.manager.witness_policy.evaluate_action = Mock(return_value=allowed)
        self.manager._light_snapshot = AsyncMock(return_value=before)
        self.manager._settle = AsyncMock()  # type: ignore[method-assign]
        self.manager._ensure_witness_remote_ready = AsyncMock()  # type: ignore[method-assign]
        self.manager._check_bot_challenge = AsyncMock(return_value=None)  # type: ignore[method-assign]
        destroyed = PlaywrightError("Execution context was destroyed, most likely because of a navigation")
        clicks = []

        async def click() -> None:
            clicks.append(1)
            self.session.page.url = "https://example.com/next"

        for observations, expect_error in (
            ([destroyed, {**before, "url": "https://example.com/next", "title": "Next"}], False),
            ([destroyed, destroyed], True),
        ):
            with self.subTest(expect_error=expect_error):
                self.manager._observation_payload = AsyncMock(side_effect=observations)  # type: ignore[method-assign]

                result = await BrowserManager._run_action(
                    self.manager, self.session, "click", {"selector": "#go"}, click
                )

                self.assertEqual(result["action"], "click")
                self.assertEqual(result["after"]["url"], "https://example.com/next")
                self.assertEqual("observation_error" in result["after"], expect_error)
        self.assertEqual(len(clicks), 2)

    async def test_failed_action_is_normalized_even_when_the_page_cannot_be_snapshotted(self) -> None:
        before = {"url": "https://example.com", "title": "Before"}
        allowed = SimpleNamespace(should_block=False, block_reason=None, require_approval=False)
        self.manager.witness_policy.evaluate_action = Mock(return_value=allowed)
        self.manager._light_snapshot = AsyncMock(side_effect=[before, PlaywrightError("Target crashed")])
        self.manager._ensure_witness_remote_ready = AsyncMock()  # type: ignore[method-assign]

        async def crash() -> None:
            raise PlaywrightError("Target crashed")

        with self.assertRaises(BrowserActionError) as ctx:
            await BrowserManager._run_action(self.manager, self.session, "click", {"selector": "#go"}, crash)

        self.assertEqual(ctx.exception.code, "browser_action_failed")
        self.assertIn("snapshot_error", ctx.exception.details["snapshot"])
        self.manager.audit.append.assert_awaited()

    @staticmethod
    def _withheld() -> BrowserActionError:
        return BrowserActionError(
            "Screenshot withheld: PII_SCRUB_SCREENSHOT_STRICT is on (ocr_unavailable).",
            code="screenshot_withheld",
            status_code=503,
            retryable=False,
        )

    async def test_a_withheld_post_action_screenshot_still_reports_and_records_the_action(self) -> None:
        # Strict mode withholds the after-screenshot of an action that already ran.
        # Failing the call then skipped the action's log, audit event and receipt,
        # and a caller would retry an action that had run.
        before = {"url": "https://example.com", "title": "Before"}
        allowed = SimpleNamespace(should_block=False, block_reason=None, require_approval=False)
        self.manager.witness_policy.evaluate_action = Mock(return_value=allowed)
        self.manager._light_snapshot = AsyncMock(return_value=before)
        self.manager._settle = AsyncMock()  # type: ignore[method-assign]
        self.manager._ensure_witness_remote_ready = AsyncMock()  # type: ignore[method-assign]
        self.manager._check_bot_challenge = AsyncMock(return_value=None)  # type: ignore[method-assign]
        destroyed = PlaywrightError("Execution context was destroyed, most likely because of a navigation")
        clicks = []

        async def click() -> None:
            clicks.append(1)

        # Withheld on the first observation, and on the retry after a late navigation.
        for observations in ([self._withheld()], [destroyed, self._withheld()]):
            with self.subTest(observations=len(observations)):
                self.manager.audit.append.reset_mock()
                self.manager._record_witness_receipt.reset_mock()
                self.manager._observation_payload = AsyncMock(side_effect=observations)  # type: ignore[method-assign]

                result = await BrowserManager._run_action(
                    self.manager, self.session, "click", {"selector": "#pay"}, click
                )

                self.assertEqual(result["action"], "click")
                self.assertIn("withheld", result["after"]["observation_error"])
                self.assertNotIn("screenshot_path", result["after"])
                statuses = [
                    call.kwargs["status"]
                    for call in self.manager.audit.append.await_args_list
                    if call.kwargs.get("event_type") == "browser_action"
                ]
                self.assertEqual(statuses, ["ok"])
                self.manager._record_witness_receipt.assert_awaited_once()
        self.assertEqual(len(clicks), 2)

    async def test_an_os_permission_error_in_the_post_action_observation_is_not_given_to_the_agent(self) -> None:
        """CR-5: its text names a server path, and it went into the action's result, the audit log and the
        witness receipt as the observation's error. A policy refusal (no errno) keeps its text."""
        before = {"url": "https://example.com", "title": "Before"}
        allowed = SimpleNamespace(should_block=False, block_reason=None, require_approval=False)
        self.manager.witness_policy.evaluate_action = Mock(return_value=allowed)
        self.manager._light_snapshot = AsyncMock(return_value=before)
        self.manager._settle = AsyncMock()  # type: ignore[method-assign]
        self.manager._ensure_witness_remote_ready = AsyncMock()  # type: ignore[method-assign]
        self.manager._check_bot_challenge = AsyncMock(return_value=None)  # type: ignore[method-assign]
        destroyed = PlaywrightError("Execution context was destroyed, most likely because of a navigation")
        denied = PermissionError(13, "Permission denied", "/data/artifacts/SERVER-PATH/after-click.png")

        async def click() -> None:
            pass

        # On the first observation, and on the retry after a late navigation.
        for observations in ([denied], [destroyed, denied]):
            with self.subTest(observations=len(observations)):
                self.manager.audit.append.reset_mock()
                self.manager._observation_payload = AsyncMock(side_effect=observations)  # type: ignore[method-assign]

                result = await BrowserManager._run_action(
                    self.manager, self.session, "click", {"selector": "#go"}, click
                )

                self.assertEqual(result["action"], "click")
                self.assertTrue(result["after"]["observation_error"])
                self.assertNotIn("SERVER-PATH", json.dumps(result, default=str))
                self.assertNotIn("SERVER-PATH", str(self.manager.audit.append.await_args_list))

    async def test_a_withheld_failure_snapshot_keeps_the_actions_own_error(self) -> None:
        before = {"url": "https://example.com", "title": "Before"}
        allowed = SimpleNamespace(should_block=False, block_reason=None, require_approval=False)
        self.manager.witness_policy.evaluate_action = Mock(return_value=allowed)
        self.manager._light_snapshot = AsyncMock(side_effect=[before, self._withheld()])
        self.manager._ensure_witness_remote_ready = AsyncMock()  # type: ignore[method-assign]

        async def crash() -> None:
            raise PlaywrightError("Target crashed")

        with self.assertRaises(BrowserActionError) as ctx:
            await BrowserManager._run_action(self.manager, self.session, "click", {"selector": "#go"}, crash)

        self.assertEqual(ctx.exception.code, "browser_action_failed")
        self.assertIn("withheld", ctx.exception.details["snapshot"]["snapshot_error"])
        self.manager.audit.append.assert_awaited()

    def _action_statuses(self) -> list[str]:
        return [
            call.kwargs["status"]
            for call in self.manager.audit.append.await_args_list
            if call.kwargs.get("event_type") == "browser_action"
        ]

    async def test_a_failure_snapshot_refused_after_its_read_keeps_the_actions_own_error_and_record(self) -> None:
        """The page moves off ALLOWED_HOSTS while the failure snapshot reads it, so the read refuses."""
        allowed = SimpleNamespace(should_block=False, block_reason=None, require_approval=False)
        self.manager.witness_policy.evaluate_action = Mock(return_value=allowed)
        self.session.page.url = "https://example.com/cart?id=7"
        reads = iter([{"url": "https://example.com/cart?id=7", "title": "x"}])

        async def light_snapshot(session: BrowserSession, *, label: str) -> dict:
            for before in reads:
                return before
            # Went to a refused host and came back while it was read: refused now, on an allowed URL.
            self.manager.page_provenance.committed(session.page, "https://evil.example/", url_refused=True)
            raise PermissionError("The page navigated on its own to a host ALLOWED_HOSTS does not allow")

        self.manager._light_snapshot = light_snapshot  # type: ignore[method-assign]
        self.manager._ensure_witness_remote_ready = AsyncMock()  # type: ignore[method-assign]

        async def crash() -> None:
            raise PlaywrightError("Target crashed")

        with self.assertRaises(BrowserActionError) as ctx:
            await BrowserManager._run_action(self.manager, self.session, "click", {"selector": "#go"}, crash)

        self.assertEqual(ctx.exception.code, "browser_action_failed")
        snapshot = ctx.exception.details["snapshot"]
        # A page refused now is shown by its origin: its path and query are its own.
        self.assertEqual(snapshot["url"], "https://example.com")
        self.assertIn("its content is withheld", snapshot["snapshot_error"])
        self.assertEqual(self._action_statuses(), ["failed"])
        self.manager._record_witness_receipt.assert_awaited_once()

    async def test_a_before_snapshot_refused_after_its_read_is_recorded_as_withheld(self) -> None:
        allowed = SimpleNamespace(should_block=False, block_reason=None, require_approval=False)
        self.manager.witness_policy.evaluate_action = Mock(return_value=allowed)
        moved = PermissionError("The page navigated on its own to a host ALLOWED_HOSTS does not allow")
        self.session.page.url = "https://example.com/cart"
        self.manager._light_snapshot = AsyncMock(side_effect=[moved])
        self.manager._ensure_witness_remote_ready = AsyncMock()  # type: ignore[method-assign]
        self.manager._observation_payload = AsyncMock(return_value={"url": "https://example.com/cart"})  # type: ignore[method-assign]
        ran: list[int] = []

        async def click() -> None:
            ran.append(1)

        result = await BrowserManager._run_action(self.manager, self.session, "click", {"selector": "#go"}, click)

        self.assertEqual(ran, [1])
        # Refused by the read (another tab took over, say), but allowed now: shown whole, as the page shows it.
        self.assertEqual(result["before"]["url"], "https://example.com/cart")
        self.assertIn("its content is withheld", result["before"]["snapshot_error"])
        self.assertEqual(self._action_statuses(), ["ok"])
        self.assertNotIn("url_changed", result["verification"]["signals"])

    async def test_a_policy_blocked_action_after_a_withheld_before_snapshot_does_not_go_back(self) -> None:
        blocked = SimpleNamespace(should_block=True, block_reason="policy says no", require_approval=False)
        self.manager.witness_policy.evaluate_action = Mock(return_value=blocked)
        self.session.page.url = "https://example.com/cart"
        moved = PermissionError("The page navigated on its own to a host ALLOWED_HOSTS does not allow")
        self.manager._light_snapshot = AsyncMock(side_effect=[moved, {"url": "https://example.com/cart"}])
        self.manager._ensure_witness_remote_ready = AsyncMock()  # type: ignore[method-assign]
        ran: list[int] = []

        async def click() -> None:
            ran.append(1)

        with self.assertRaises(BrowserActionError) as ctx:
            await BrowserManager._run_action(self.manager, self.session, "click", {"selector": "#go"}, click)

        self.assertEqual((ctx.exception.code, ran), ("browser_action_blocked", []))
        # The action never ran, so there is nothing to roll back.
        self.session.page.go_back.assert_not_awaited()
        self.assertEqual(self.session.page.url, "https://example.com/cart")

    async def test_remote_access_metadata_and_isolated_takeover_resolution(self) -> None:
        info_path = Path(self.manager.settings.remote_access_info_path)
        info_path.parent.mkdir(parents=True, exist_ok=True)

        inactive = self.manager.get_remote_access_info()
        self.assertFalse(inactive["active"])
        self.assertEqual(inactive["source"], "static")

        info_path.write_text("{not json", encoding="utf-8")
        unreadable = self.manager.get_remote_access_info()
        self.assertEqual(unreadable["status"], "error")
        self.assertEqual(unreadable["error"], "remote_access_metadata_unreadable")

        info_path.write_text(
            json.dumps(
                {
                    "status": "active",
                    "updated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                    "stale_after_seconds": 3600,
                    "public_takeover_url": "https://takeover.example.com",
                    "public_api_url": "https://api.example.com",
                }
            ),
            encoding="utf-8",
        )
        active = self.manager.get_remote_access_info()
        self.assertTrue(active["active"])
        self.assertEqual(active["takeover_url"], "https://takeover.example.com")
        self.assertEqual(self.manager._current_takeover_url(), "https://takeover.example.com")
        self.assertIsNotNone(BrowserRemoteAccessService.parse_timestamp("2026-01-01T00:00:00Z"))
        self.assertIsNone(BrowserRemoteAccessService.parse_timestamp("not-a-date"))
        self.assertTrue(BrowserRemoteAccessService.takeover_url_is_local_only("http://127.0.0.1:6080"))
        self.assertFalse(BrowserRemoteAccessService.takeover_url_is_local_only("https://takeover.example.com"))

        self.session.isolation_mode = "docker_ephemeral"
        self.session.takeover_url = "http://127.0.0.1:6080/vnc.html"
        self.manager.tunnel_broker.describe = Mock(return_value=None)
        local_only = self.manager.get_remote_access_info("session-1")
        self.assertEqual(local_only["status"], "api_only")
        self.assertTrue(local_only["requires_direct_host_access"])

        self.manager.tunnel_broker.describe = Mock(
            return_value={"active": True, "public_takeover_url": "https://session-tunnel.example.com"}
        )
        tunneled = self.manager.get_remote_access_info("session-1")
        self.assertEqual(tunneled["source"], "isolated_session_tunnel")
        self.assertEqual(tunneled["takeover_url"], "https://session-tunnel.example.com")
        self.assertEqual(self.manager._current_takeover_url(self.session), "https://session-tunnel.example.com")

    async def test_a_type_by_selector_whose_element_is_not_found_presses_no_key(self) -> None:
        # FX9R-3: the clear pressed select-all before it asked whether the element the selector found had focus, also
        # where it found none: the keys went to whatever had focus, and only then was the type refused.
        field = FakeLocator("#name")
        field.element_handle = AsyncMock(side_effect=PlaywrightTimeoutError("Timeout 1000ms exceeded."))
        self.session.page.locators["#name"] = field

        with (
            patch("app.browser_manager.asyncio.sleep", new=AsyncMock()),
            self.assertRaises(BrowserActionError) as refused,
        ):
            await self.manager.type("session-1", selector="#name", text="hello")

        self.assertEqual(refused.exception.code, "focus_lost")
        self.session.page.keyboard.press.assert_not_awaited()
        self.session.page.keyboard.type.assert_not_awaited()

    async def test_a_clear_key_the_page_does_not_acknowledge_ends_the_type_within_its_bound(self) -> None:
        # The clear's select-all and Delete were pressed with no bound: a page that stopped answering held the type,
        # and its session lock. Each is bounded as a keystroke is, and past it the type ends with nothing typed.
        for key in ("Control+a", "Delete"):
            with self.subTest(key=key):
                self.session.page.locators["#name"] = FakeLocator("#name")
                self.session.page.keyboard = FakeKeyboard()

                stalled_at: list[float] = []

                async def press(pressed: str, stalls: str = key) -> None:
                    if pressed == stalls:
                        stalled_at.append(time.monotonic())
                        await asyncio.Event().wait()

                self.session.page.keyboard.press = AsyncMock(side_effect=press)
                with (
                    patch("app.browser_manager.asyncio.sleep", new=AsyncMock()),
                    patch.object(actions, "HUMAN_TYPING_STEP_FLOOR_SECONDS", CLEAR_KEY_BOUND_S),
                    self.assertRaises(BrowserActionError) as ended,
                ):
                    await asyncio.wait_for(self.manager.type("session-1", selector="#name", text="hello"), 5)
                took = time.monotonic() - stalled_at[0]

                self.assertEqual((ended.exception.code, ended.exception.retryable), ("typing_timeout", False))
                self.assertIn(key, ended.exception.message)
                # From the key that stalled to the type's end, within three bounds: a key bounded five times as long
                # does not pass (B1-fix1 item 7). Timed from the type's start, the image's Python 3.11 spent most of
                # a second on the fakes' calls before the clear, and the bound was not what was measured.
                self.assertLess(took, 3 * CLEAR_KEY_BOUND_S)
                self.session.page.keyboard.type.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
