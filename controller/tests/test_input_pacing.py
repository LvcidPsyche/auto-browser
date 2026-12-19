"""Tests for HUMAN_LIKE_INPUT pacing switch and direct input mode."""

from __future__ import annotations

import asyncio
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from app.browser.element_target import ElementTarget
from app.browser.services import actions as actions_module
from app.browser.services import element_actions as element_actions_module
from app.browser.services.actions import BrowserActionService
from app.browser.services.element_actions import ElementActions
from app.config import Settings
from app.tool_gateway import drag as drag_module
from app.tool_inputs import DragDropInput


class _NoRandom:
    """Raises immediately if any random method is touched in direct input mode."""

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"random.{name} must not be called when HUMAN_LIKE_INPUT=false")


def _direct_settings(**overrides: object) -> SimpleNamespace:
    base = {
        "default_viewport_width": 1280,
        "default_viewport_height": 720,
        "human_like_input": False,
        "human_typing_min_delay_ms": 40,
        "human_typing_max_delay_ms": 130,
        "action_timeout_ms": 5000,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class InputPacingSettingsTests(unittest.TestCase):
    def test_human_like_input_defaults_true_and_parses_false(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HUMAN_LIKE_INPUT", None)
            self.assertTrue(Settings(_env_file=None).human_like_input)
        with patch.dict(os.environ, {"HUMAN_LIKE_INPUT": "false"}, clear=False):
            self.assertFalse(Settings(_env_file=None).human_like_input)


class DirectInputModeTests(unittest.IsolatedAsyncioTestCase):
    def _make_service(
        self,
        *,
        mouse_position: tuple[float, float] | None = (10.0, 20.0),
        human_like_input: bool = False,
    ) -> tuple[BrowserActionService, SimpleNamespace, list[tuple[str, float, float]]]:
        events: list[tuple[str, float, float]] = []
        pos = [mouse_position[0], mouse_position[1]] if mouse_position is not None else [0.0, 0.0]

        async def move(x: float, y: float, **kwargs: object) -> None:
            pos[:] = [x, y]
            events.append(("move", x, y))

        async def down() -> None:
            events.append(("down", pos[0], pos[1]))

        async def up() -> None:
            events.append(("up", pos[0], pos[1]))

        keyboard = SimpleNamespace(
            type=AsyncMock(),
            press=AsyncMock(),
            insert_text=AsyncMock(),
        )
        mouse = SimpleNamespace(
            move=AsyncMock(side_effect=move), down=AsyncMock(side_effect=down), up=AsyncMock(side_effect=up)
        )
        page = SimpleNamespace(mouse=mouse, keyboard=keyboard)
        element_ids = SimpleNamespace(evaluate=AsyncMock(return_value=True))
        settings = _direct_settings(human_like_input=human_like_input)
        manager = SimpleNamespace(settings=settings, element_ids=element_ids)
        service = BrowserActionService(manager)
        manager.actions = service
        session = SimpleNamespace(id="s1", page=page, mouse_position=mouse_position)
        return service, session, events

    async def test_direct_move_is_collinear_fixed_count_and_exact_target(self) -> None:
        service, session, events = self._make_service(mouse_position=(10.0, 20.0))
        sleeps: list[float] = []

        async def record_sleep(sec: float) -> None:
            sleeps.append(sec)

        with (
            patch.object(actions_module, "random", _NoRandom()),
            patch.object(actions_module.asyncio, "sleep", side_effect=record_sleep),
        ):
            await service.move_mouse_human_like(session, 210.0, 120.0)

        moves = [(x, y) for kind, x, y in events if kind == "move"]
        self.assertEqual(len(moves), 10)
        self.assertEqual(moves[-1], (210.0, 120.0))
        self.assertEqual(session.mouse_position, (210.0, 120.0))
        self.assertEqual(sleeps, [])

        sx, sy = 10.0, 20.0
        dx, dy = 200.0, 100.0
        for mx, my in moves:
            cross = (mx - sx) * dy - (my - sy) * dx
            self.assertAlmostEqual(cross, 0.0, places=6)

        # From mouse_position=None: starts at exact viewport center without random offset.
        service2, session2, events2 = self._make_service(mouse_position=None)
        with (
            patch.object(actions_module, "random", _NoRandom()),
            patch.object(actions_module.asyncio, "sleep", side_effect=record_sleep),
        ):
            await service2.move_mouse_human_like(session2, 100.0, 100.0)
        moves2 = [(x, y) for kind, x, y in events2 if kind == "move"]
        self.assertEqual(moves2[0], (640.0, 360.0))
        self.assertEqual(len(moves2), 11)  # 1 initial center move + 10 fixed steps
        self.assertEqual(moves2[-1], (100.0, 100.0))

    async def test_direct_coordinate_click_presses_exact_point_without_same_element_or_sleeps(self) -> None:
        service, session, events = self._make_service(mouse_position=(0.0, 0.0))
        sleeps: list[float] = []

        async def record_sleep(sec: float) -> None:
            sleeps.append(sec)

        with (
            patch.object(actions_module, "random", _NoRandom()),
            patch.object(actions_module.asyncio, "sleep", side_effect=record_sleep),
        ):
            await service.click_human_like(session, 200.0, 100.0)

        service.manager.element_ids.evaluate.assert_not_awaited()
        presses = [(kind, x, y) for kind, x, y in events if kind in ("down", "up")]
        self.assertEqual(presses, [("down", 200.0, 100.0), ("up", 200.0, 100.0)])
        self.assertEqual(session.mouse_position, (200.0, 100.0))
        self.assertEqual(sleeps, [])

    async def test_direct_selector_element_hover_focus_and_drag_never_touch_random(self) -> None:
        service, session, events = self._make_service(mouse_position=(0.0, 0.0))
        sleeps: list[float] = []

        async def record_sleep(sec: float) -> None:
            sleeps.append(sec)

        locator = SimpleNamespace(
            bounding_box=AsyncMock(return_value={"x": 90.0, "y": 40.0, "width": 20.0, "height": 20.0}),
            evaluate=AsyncMock(return_value=True),
            focus=AsyncMock(),
        )
        service._checks_of_a_click = AsyncMock()  # type: ignore[method-assign]
        service._receives_pointer_at = AsyncMock(return_value=True)  # type: ignore[method-assign]
        service._is_enabled_now = AsyncMock(return_value=True)  # type: ignore[method-assign]

        rect = {"x": 300.0, "y": 200.0, "width": 40.0, "height": 20.0}
        element = Mock(spec=ElementTarget)
        element.element_id = "el-1"
        element.wait_until_actionable = AsyncMock(return_value=rect)
        element.cover_at = AsyncMock(return_value=None)
        element.has_focus = AsyncMock(return_value=True)
        element.focus = AsyncMock()
        element_actions = ElementActions(service)

        with (
            patch.object(actions_module, "random", _NoRandom()),
            patch.object(element_actions_module, "random", _NoRandom()),
            patch.object(drag_module, "random", _NoRandom(), create=True),
            patch.object(actions_module.asyncio, "sleep", side_effect=record_sleep),
            patch.object(element_actions_module.asyncio, "sleep", side_effect=record_sleep),
        ):
            # Selector click lands at exact coords (100, 50)
            await service.click_locator_human_like(session, locator, (100.0, 50.0))
            self.assertEqual(session.mouse_position, (100.0, 50.0))

            # element_id click lands at exact centre (320, 210)
            clicked_point = await element_actions.click(session, element)
            self.assertEqual(clicked_point, (320.0, 210.0))
            self.assertEqual(session.mouse_position, (320.0, 210.0))

            # element_id hover lands at exact centre (320, 210)
            hovered_point = await element_actions.hover(session, element)
            self.assertEqual(hovered_point, (320.0, 210.0))

            # Drag source (ElementTarget) calls manager.actions.pause_before_press() with no sleep/random
            with (
                patch.object(drag_module, "_bring_element_ends_into_view", new=AsyncMock()),
                patch.object(drag_module, "_point", new=AsyncMock(side_effect=[(320.0, 210.0), (500.0, 400.0)])),
            ):
                payload = DragDropInput(
                    session_id="s1", source_selector="[data-ab-id='el-1']", target_x=500, target_y=400
                )
                await drag_module._drag(
                    service.manager,
                    session,
                    payload,
                    element,
                    (500.0, 400.0),
                    SimpleNamespace(may_be_down=False),
                )

            self.assertEqual(sleeps, [])

            # Focus paths use fixed 50 ms settle and never call random
            await service.focus_locator(session, locator)
            await element_actions.focus(session, element)
            self.assertEqual(sleeps, [0.05, 0.05])

    async def test_direct_typing_no_sleep_checks_keeps_on_per_key_and_stops_on_totp_host_change(self) -> None:
        service, session, _ = self._make_service()
        sleeps: list[float] = []

        async def record_sleep(sec: float) -> None:
            sleeps.append(sec)

        checks = 0

        def keep_all() -> bool:
            nonlocal checks
            checks += 1
            return True

        with (
            patch.object(actions_module, "random", _NoRandom()),
            patch.object(actions_module.asyncio, "sleep", side_effect=record_sleep),
        ):
            ok = await service.type_text_human_like(session.page, "ab\nc", keeps_on=keep_all)

        self.assertTrue(ok)
        self.assertEqual(checks, 4)
        self.assertEqual([c.args[0] for c in session.page.keyboard.type.await_args_list], ["a", "b", "\n", "c"])
        self.assertFalse(any(s > 0 for s in sleeps), sleeps)

        # TOTP host change after the third digit stops typing immediately.
        session.page.keyboard.type.reset_mock()
        answers = iter([True, True, True, False, True, True])
        with (
            patch.object(actions_module, "random", _NoRandom()),
            patch.object(actions_module.asyncio, "sleep", side_effect=record_sleep),
        ):
            ok_totp = await service.type_text_human_like(session.page, "492039", keeps_on=lambda: next(answers))

        self.assertFalse(ok_totp)
        self.assertEqual([c.args[0] for c in session.page.keyboard.type.await_args_list], ["4", "9", "2"])
        session.page.keyboard.insert_text.assert_not_awaited()

    async def test_direct_typing_deadline_inserts_rest_and_preserves_enter(self) -> None:
        service, session, _ = self._make_service()
        typed: list[str] = []
        inserted: list[str] = []
        pressed: list[str] = []

        async def slow_type(ch: str) -> None:
            await asyncio.sleep(0.01)
            typed.append(ch)

        async def insert_text(chunk: str) -> None:
            inserted.append(chunk)

        async def press(key: str) -> None:
            pressed.append(key)

        session.page.keyboard = SimpleNamespace(type=slow_type, insert_text=insert_text, press=press)
        text = "x" * 200 + "\n"

        started = time.monotonic()
        with (
            patch.object(actions_module, "random", _NoRandom()),
            patch.object(actions_module, "HUMAN_TYPING_BUDGET_SECONDS", 0.15),
        ):
            ok = await service.type_text_human_like(session.page, text)
        elapsed = time.monotonic() - started

        self.assertTrue(ok)
        self.assertLess(elapsed, 2.0)
        self.assertTrue(inserted)
        self.assertEqual(pressed, ["Enter"])
        self.assertEqual("".join(typed) + "".join(inserted) + "\n", text)


if __name__ == "__main__":
    unittest.main()
