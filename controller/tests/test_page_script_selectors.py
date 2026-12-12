"""Application code finds page elements by roles, labels, standard attributes and the controller's own markers, not by
data-* attributes, class matches or part-matches, and every page script the app defines is one its code names. An early
warning, not a proof: it reads source text for the forms listed below, and does not judge what a script does on a page.

The controller drives pages of any site. Each string of every module under app/ (the dashboard page aside), client/
and integrations/langchain/ is read here, docstrings aside and an f-string's interpolations read as `{PY}`
(tests/_module_strings.py), and three rules refuse a line of such a string:

- data-*: a word that starts `data-`, in any case, other than the controller's own markers (OWN_MARKERS); a `.dataset`
  read; a CSS attribute selector whose name starts with an interpolation (`[{PY}=...]`, `[${name}=...]`); and, in
  Python code, Playwright's test-id calls (TEST_ID_CALLS), which match a data-* attribute.
- class: a match by class name, through a class attribute selector (`[class=...]`, `[class*=...]`), an XPath `@class`
  or the class-list calls (classList.contains, getElementsByClassName).
- part-match: a part-match on an attribute's value, in CSS (`*=`, `^=`, `$=`, `~=`, `|=`) or in XPath (contains,
  starts-with, ends-with or matches on an attribute, as in `contains(@href, ...)`).

ALLOWED lists the lines under app/ that are allowed all the same, each with why and how many times its module's
strings hold it; an allowance no line uses any more fails. client/ and integrations/langchain/ have no allowances.
A refused line need not be a selector (a log message that says "data-..." is refused too): reword it, or allow it
with why.

Every *_SCRIPT and *_JS constant that a module under app/ assigns at its top level is also named by application code,
as a value, an attribute or in an import anywhere under app/, so that a script no code names is not kept.
UNUSED_BY_THE_APP lists the exceptions, each with why it stays and the test modules that mention it.

The controller image holds neither client/ nor integrations/, so their part skips there; CI's host-tests jobs run the
suite from a full checkout, which holds both. At the top of a folder that holds a pyproject.toml, build/ and dist/
are a build's output and are not read.
"""

from __future__ import annotations

import ast
import os
import re
from collections import Counter
from pathlib import Path

import pytest

from tests._module_strings import PY, module_strings

CONTROLLER = Path(__file__).resolve().parents[1]
REPO = CONTROLLER.parent
# The folders read, by their path in the repository. In the controller image tests/ sits in /app beside app/, so
# REPO is / there and client/ and integrations/ are absent.
FOLDERS = {
    "controller/app": CONTROLLER / "app",
    "client": REPO / "client",
    "integrations/langchain": REPO / "integrations" / "langchain",
}
OUTSIDE_THE_IMAGE = ("client", "integrations/langchain")
# A build's output, at the top of a folder read that holds a pyproject.toml: copies of its modules.
BUILD_OUTPUT = frozenset({"build", "dist"})
# The dashboard's own page, which the controller serves to the operator's browser: no script of it runs on a page the
# controller drives.
DASHBOARD_PAGE = "controller/app/routes/extensions/dashboard_html.py"

# The data-* names the controller itself puts on a page or serves.
OWN_MARKERS = frozenset({"data-operator-id", "data-auto-browser-target", "data-ab-deep-health"})
# Playwright's calls that find an element by its test-id attribute, a data-* attribute no string needs to spell.
TEST_ID_CALLS = frozenset({"get_by_test_id", "set_test_id_attribute"})

# A name filled in by code: a Python interpolation (read as PY) or a JavaScript one.
_CODE = rf"(?:{re.escape(PY)}|\$\{{[^{{}}]*\}})"
_NAME_PART = rf"(?:[\w-]|{_CODE})"
_NAMESPACE = r"(?:(?:\*|[\w-]+)?\|)?"
_OPERATOR = r"[~|^$*]?="
RULES = {
    "data-*": re.compile(
        rf"(?<![\w-])(?P<name>(?i:data)-{_NAME_PART}*)"
        rf"|\.dataset\b"
        rf"|\[\s*{_NAMESPACE}{_CODE}{_NAME_PART}*\s*{_OPERATOR}"
    ),
    "class": re.compile(
        rf"\[\s*{_NAMESPACE}(?i:class)\s*{_OPERATOR}|@class\b"
        rf"|\bclassList\s*\??\.\s*contains\b|\bgetElementsByClassName\b"
    ),
    "part-match": re.compile(
        rf"\[\s*{_NAMESPACE}{_NAME_PART}+\s*[~|^$*]=|\b(?:contains|starts-with|ends-with|matches)\(\s*@"
    ),
}

# Each line of a string under controller/app allowed all the same, by module and the line of the string that holds
# it, with why, and how many times the module's strings hold it. client/ and integrations/langchain/ have no
# allowances.
ALLOWED = [
    # The controller's own marker (MARKER_ATTRIBUTE, data-auto-browser-target) on the file input an upload chose, found
    # again by it: code fills the name in, so the scan cannot see it is one of OWN_MARKERS.
    ("controller/app/browser/element_scripts.py", "upload marker", "const marked = document.querySelectorAll('[{PY}=\"' + nonce + '\"]');", 1),
    ("controller/app/browser/element_target.py", "upload marker", '[{PY}="{PY}"]', 1),
    # The TOTP autofill's candidates for a one-time-code field: the standard attributes any sign-in form's code field
    # carries, matched in part because forms name it otp_code, mfaCode and the like. Each candidate must still pass
    # is_one_time_code_field.
    ("controller/app/browser/services/actions.py", "one-time code", 'input[name*="otp" i]', 1),
    ("controller/app/browser/services/actions.py", "one-time code", 'input[id*="otp" i]', 1),
    ("controller/app/browser/services/actions.py", "one-time code", 'input[name*="code" i]', 1),
    ("controller/app/browser/services/actions.py", "one-time code", 'input[id*="code" i]', 1),
    ("controller/app/browser/services/actions.py", "one-time code", 'input[aria-label*="code" i]', 1),
    ("controller/app/browser/services/actions.py", "one-time code", 'input[placeholder*="code" i]', 1),
]  # fmt: skip
REFUSED_ADVICE = (
    "Find the element by a role, a label, a standard attribute or one of OWN_MARKERS, reword a line that is no "
    "selector, or add the line to ALLOWED with why:"
)
UNUSED_ALLOWANCES = "ALLOWED entries no line uses any more (remove each, or lower its count):"

SCRIPT_CONSTANT = re.compile(r"[A-Z_][A-Z0-9_]*_(?:SCRIPT|JS)")
# Each script constant no application code names, with why it stays and the test modules that mention it.
UNUSED_BY_THE_APP = {
    "ACTIVE_ELEMENT_SCRIPT": (
        "the element-naming helper's read of the focused element on its own, which tests run under Node and in "
        "Chromium",
        ("test_element_naming.py", "test_observation_string_caps.py", "test_surrogate_cuts.py"),
    ),
}
NOT_EXCEPTED = (
    "script constants no application code names (use each, remove it, or add it to UNUSED_BY_THE_APP with why and "
    "the test modules that mention it):"
)
EXCEPTED_BUT_NAMED = "in UNUSED_BY_THE_APP, but named by application code or not defined (remove each):"
EXCEPTED_BUT_UNMENTIONED = "in UNUSED_BY_THE_APP, but a test module it lists no longer mentions it:"


def refusals(text: str) -> dict[int, set[str]]:
    """The start of each line of a string that a rule refuses, with the rules that refuse it."""
    found: dict[int, set[str]] = {}
    for rule, pattern in RULES.items():
        for match in pattern.finditer(text):
            if rule == "data-*" and (match.group("name") or "").lower() in OWN_MARKERS:
                continue
            found.setdefault(text.rfind("\n", 0, match.start()) + 1, set()).add(rule)
    return found


def _modules(folder: str) -> dict[str, Path]:
    """Each Python module under one of FOLDERS, by its path in the repository."""
    root = FOLDERS[folder]
    assert root.is_dir(), root
    packaged = (root / "pyproject.toml").is_file()
    found = {}
    for parent, subfolders, files in os.walk(root):
        subfolders[:] = [
            name
            for name in subfolders
            if name != "__pycache__"
            and not name.startswith(".")
            and not name.endswith(".egg-info")
            and not (packaged and Path(parent) == root and name in BUILD_OUTPUT)
        ]
        for name in files:
            if name.endswith(".py"):
                path = Path(parent) / name
                found[f"{folder}/{path.relative_to(root).as_posix()}"] = path
    return found


def _flagged_lines(folder: str) -> list[tuple[str, int, str, tuple[str, ...]]]:
    """(module, line number, line, rules) for each line under the folder that a rule refuses: a line of a string, or
    the source line where a test-id call starts. The number is counted from where the string starts; an escape, a
    joined literal or an interpolation that spans lines can move it."""
    flagged = []
    for module, path in sorted(_modules(folder).items()):
        if module == DASHBOARD_PAGE:
            continue
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node, text in module_strings(tree):
            for start, rules in sorted(refusals(text).items()):
                line = text[start:].split("\n", 1)[0].strip()
                number = min(node.lineno + text.count("\n", 0, start), node.end_lineno or node.lineno)
                flagged.append((module, number, line, tuple(sorted(rules))))
        source_lines = source.split("\n")
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in TEST_ID_CALLS:
                flagged.append((module, node.lineno, source_lines[node.lineno - 1].strip(), ("data-*",)))
    return flagged


def _check_selectors(folders: tuple[str, ...], allowances: list[tuple[str, str, str, int]]) -> None:
    flagged = [entry for folder in folders for entry in _flagged_lines(folder)]
    found = Counter((module, line) for module, _number, line, _rules in flagged)
    allowed: Counter[tuple[str, str]] = Counter()
    for module, _why, line, times in allowances:
        allowed[(module, line)] += times
    beyond = found - allowed
    # Each allowance is a line some string still holds, as many times: one left behind would allow the next line.
    stale = allowed - found
    parts = []
    if beyond:
        by_rule = Counter(rule for *_entry, rules in flagged for rule in rules)
        parts.append(
            f"refused: {sum(beyond.values())} of the {len(flagged)} flagged lines (flagged by rule: data-* "
            f"{by_rule['data-*']}, class {by_rule['class']}, part-match {by_rule['part-match']}). {REFUSED_ADVICE}"
        )
        parts += [
            f"{module}:{number} [{','.join(rules)}] {line}"
            + (f" (held {found[module, line]} times, allowed {allowed[module, line]})" if allowed[module, line] else "")
            for module, number, line, rules in sorted(flagged)
            if (module, line) in beyond
        ]
    if stale:
        parts.append(UNUSED_ALLOWANCES)
        parts += [f"{module}: {line} (x{times})" for (module, line), times in sorted(stale.items())]
    if parts:
        pytest.fail("\n".join(parts))


def _outside_folders_missing(folders: dict[str, Path]) -> bool:
    """True only when none of OUTSIDE_THE_IMAGE is there, as inside the controller image."""
    return not any(folders[folder].is_dir() for folder in OUTSIDE_THE_IMAGE)


def test_no_app_module_finds_page_elements_by_data_attribute_class_or_part_match() -> None:
    _check_selectors(("controller/app",), ALLOWED)


@pytest.mark.skipif(
    _outside_folders_missing(FOLDERS), reason="client/ and integrations/ are not shipped inside the controller image"
)
def test_no_client_or_integration_module_finds_page_elements_by_data_attribute_class_or_part_match() -> None:
    _check_selectors(OUTSIDE_THE_IMAGE, [])


def test_the_outside_folders_are_skipped_only_when_none_is_there(tmp_path: Path) -> None:
    there, absent = tmp_path / "there", tmp_path / "absent"
    there.mkdir()

    assert _outside_folders_missing({"client": absent, "integrations/langchain": absent}) is True
    assert _outside_folders_missing({"client": there, "integrations/langchain": absent}) is False
    assert _outside_folders_missing({"client": there, "integrations/langchain": there}) is False


# A module line the data-* rule refuses, and one shaped like an allowed line (part-match).
REFUSED_LINE = "FIND = \"el.closest('[data-item-id]')\"\n"
ALLOWED_LINE = "KEEP = 'input[name*=\"otp\" i]'\n"


def _planted_failure(root: Path, monkeypatch, files: dict[str, str], allowances: tuple = ()) -> str:
    """Write files (path: text) under root, check root as the folder "planted" with these allowances, and return the
    failure message: empty when the check passes."""
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    monkeypatch.setitem(FOLDERS, "planted", root)
    try:
        _check_selectors(("planted",), list(allowances))
    except pytest.fail.Exception as failure:
        return str(failure)
    return ""


def test_a_refused_line_fails_with_the_refused_part_alone(tmp_path: Path, monkeypatch) -> None:
    allowances = [("planted/page.py", "kept", 'input[name*="otp" i]', 1)]

    assert _planted_failure(tmp_path, monkeypatch, {"page.py": REFUSED_LINE + ALLOWED_LINE}, allowances) == "\n".join(
        [
            f"refused: 1 of the 2 flagged lines (flagged by rule: data-* 1, class 0, part-match 1). {REFUSED_ADVICE}",
            "planted/page.py:1 [data-*] el.closest('[data-item-id]')",
        ]
    )


def test_an_unused_allowance_fails_with_that_part_alone(tmp_path: Path, monkeypatch) -> None:
    # The last entry names a module in no folder read (a typo in the folder): no line uses it either.
    allowances = [
        ("planted/page.py", "kept", 'input[name*="otp" i]', 1),
        ("planted/page.py", "gone", '[lang|="en"]', 1),
        ("plantd/page.py", "a typo in the folder", 'input[name*="otp" i]', 1),
    ]

    assert _planted_failure(tmp_path, monkeypatch, {"page.py": ALLOWED_LINE}, allowances) == "\n".join(
        [UNUSED_ALLOWANCES, 'plantd/page.py: input[name*="otp" i] (x1)', 'planted/page.py: [lang|="en"] (x1)']
    )


def test_a_refused_line_and_an_unused_allowance_fail_together(tmp_path: Path, monkeypatch) -> None:
    allowances = [
        ("planted/page.py", "kept", 'input[name*="otp" i]', 1),
        ("planted/page.py", "gone", '[lang|="en"]', 1),
    ]

    assert _planted_failure(tmp_path, monkeypatch, {"page.py": REFUSED_LINE + ALLOWED_LINE}, allowances) == "\n".join(
        [
            f"refused: 1 of the 2 flagged lines (flagged by rule: data-* 1, class 0, part-match 1). {REFUSED_ADVICE}",
            "planted/page.py:1 [data-*] el.closest('[data-item-id]')",
            UNUSED_ALLOWANCES,
            'planted/page.py: [lang|="en"] (x1)',
        ]
    )


def test_the_entries_for_one_line_add_up(tmp_path: Path, monkeypatch) -> None:
    allowances = [
        ("planted/page.py", "two of them", 'input[name*="otp" i]', 2),
        ("planted/page.py", "the third", 'input[name*="otp" i]', 1),
    ]

    assert _planted_failure(tmp_path, monkeypatch, {"page.py": ALLOWED_LINE * 3}, allowances) == ""


def test_a_line_held_more_often_than_allowed_is_listed_wherever_it_is_held(tmp_path: Path, monkeypatch) -> None:
    allowances = [("planted/page.py", "two of them", 'input[name*="otp" i]', 2)]
    row = 'planted/page.py:{} [part-match] input[name*="otp" i] (held 3 times, allowed 2)'

    assert _planted_failure(tmp_path, monkeypatch, {"page.py": ALLOWED_LINE * 3}, allowances) == "\n".join(
        [
            f"refused: 1 of the 3 flagged lines (flagged by rule: data-* 0, class 0, part-match 3). {REFUSED_ADVICE}",
            *(row.format(number) for number in (1, 2, 3)),
        ]
    )


def test_a_line_of_a_triple_quoted_string_is_reported_on_its_own_line(tmp_path: Path, monkeypatch) -> None:
    module = 'SCRIPT = """\nfirst\nel.closest(\'[data-item-id]\')\n"""\n'

    assert _planted_failure(tmp_path, monkeypatch, {"page.py": module}) == "\n".join(
        [
            f"refused: 1 of the 1 flagged lines (flagged by rule: data-* 1, class 0, part-match 0). {REFUSED_ADVICE}",
            "planted/page.py:3 [data-*] el.closest('[data-item-id]')",
        ]
    )


def test_a_line_after_an_escaped_newline_is_reported_on_the_literals_own_line(tmp_path: Path, monkeypatch) -> None:
    module = "FIND = \"first\\nel.closest('[data-item-id]')\"\n"

    assert _planted_failure(tmp_path, monkeypatch, {"page.py": module}) == "\n".join(
        [
            f"refused: 1 of the 1 flagged lines (flagged by rule: data-* 1, class 0, part-match 0). {REFUSED_ADVICE}",
            "planted/page.py:1 [data-*] el.closest('[data-item-id]')",
        ]
    )


def test_no_docstring_is_read(tmp_path: Path, monkeypatch) -> None:
    module = (
        '"""A module docstring: [data-item-id]."""\n'
        "\n\n"
        "class Probe:\n"
        '    """A class docstring: [data-item-id]."""\n'
        "\n"
        "    def method(self):\n"
        '        """A function docstring: [data-item-id]."""\n'
        "\n"
        "    async def run(self):\n"
        '        """An async function docstring: [data-item-id]."""\n'
    )

    assert _planted_failure(tmp_path, monkeypatch, {"page.py": module}) == ""


def test_caches_hidden_folders_and_a_packages_build_output_are_not_read(tmp_path: Path, monkeypatch) -> None:
    left_out = ("pkg/__pycache__", "pkg/.hidden", "pkg/pkg.egg-info", "build", "dist")
    files = {"pyproject.toml": "", **{f"{folder}/copy.py": REFUSED_LINE for folder in left_out}}

    assert _planted_failure(tmp_path, monkeypatch, files) == ""


def test_build_and_dist_are_read_below_the_top_and_beside_no_pyproject(tmp_path: Path, monkeypatch) -> None:
    header = f"refused: 1 of the 1 flagged lines (flagged by rule: data-* 1, class 0, part-match 0). {REFUSED_ADVICE}"
    packaged = {"pyproject.toml": "", "pkg/build/inner.py": REFUSED_LINE}

    assert _planted_failure(tmp_path / "packaged", monkeypatch, packaged) == "\n".join(
        [header, "planted/pkg/build/inner.py:1 [data-*] el.closest('[data-item-id]')"]
    )
    assert _planted_failure(tmp_path / "plain", monkeypatch, {"build/inner.py": REFUSED_LINE}) == "\n".join(
        [header, "planted/build/inner.py:1 [data-*] el.closest('[data-item-id]')"]
    )


def test_playwrights_test_id_calls_are_refused(tmp_path: Path, monkeypatch) -> None:
    module = (
        'locator = page.get_by_test_id("listing")\n'
        'playwright.selectors.set_test_id_attribute("data-item")\n'
        'NOTE = "get_by_test_id finds an element by its test id"\n'
        'button = page.get_by_role("button")\n'
    )

    assert _planted_failure(tmp_path, monkeypatch, {"page.py": module}) == "\n".join(
        [
            f"refused: 3 of the 3 flagged lines (flagged by rule: data-* 3, class 0, part-match 0). {REFUSED_ADVICE}",
            'planted/page.py:1 [data-*] locator = page.get_by_test_id("listing")',
            "planted/page.py:2 [data-*] data-item",
            'planted/page.py:2 [data-*] playwright.selectors.set_test_id_attribute("data-item")',
        ]
    )


def test_a_folder_read_that_is_not_there_fails(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setitem(FOLDERS, "absent", tmp_path / "absent")

    with pytest.raises(AssertionError, match="absent"):
        _check_selectors(("absent",), [])


def unused_script_constants(sources: dict[str, str]) -> dict[str, tuple[str, int]]:
    """Each *_SCRIPT and *_JS constant a module assigns at its top level that no code names as a value, an attribute
    or in an import, with where it is defined."""
    defined: dict[str, tuple[str, int]] = {}
    named: set[str] = set()
    for module, source in sources.items():
        tree = ast.parse(source)
        for node in tree.body:
            targets = []
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign):
                targets = [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and SCRIPT_CONSTANT.fullmatch(target.id):
                    defined[target.id] = (module, node.lineno)
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                named.add(node.id)
            elif isinstance(node, ast.Attribute):
                named.add(node.attr)
            # An import counts as naming it: ruff's F401 already refuses an import nothing uses.
            elif isinstance(node, ast.ImportFrom):
                named.update(alias.name for alias in node.names)
    return {name: where for name, where in defined.items() if name not in named}


def script_constant_problems(
    unused: dict[str, tuple[str, int]],
    exceptions: dict[str, tuple[str, tuple[str, ...]]],
    test_sources: dict[str, str],
) -> str:
    """What is wrong between the unused script constants and a table shaped like UNUSED_BY_THE_APP, as the failure
    message: empty when nothing is."""
    not_listed = [
        f"{name} ({module}:{number})" for name, (module, number) in sorted(unused.items()) if name not in exceptions
    ]
    listed_but_named = [name for name in sorted(exceptions) if name not in unused]
    # The test modules an exception lists still mention it.
    unmentioned = [
        f"{name}: tests/{module}"
        for name, (_why, test_modules) in sorted(exceptions.items())
        for module in test_modules
        if not re.search(rf"\b{name}\b", test_sources[module])
    ]
    parts = []
    if not_listed:
        parts += [NOT_EXCEPTED, *not_listed]
    if listed_but_named:
        parts += [EXCEPTED_BUT_NAMED, *listed_but_named]
    if unmentioned:
        parts += [EXCEPTED_BUT_UNMENTIONED, *unmentioned]
    return "\n".join(parts)


def test_every_script_constant_of_the_app_is_named_by_application_code() -> None:
    sources = {module: path.read_text(encoding="utf-8") for module, path in _modules("controller/app").items()}
    tests = CONTROLLER / "tests"
    test_sources = {
        module: (tests / module).read_text(encoding="utf-8")
        for _why, test_modules in UNUSED_BY_THE_APP.values()
        for module in test_modules
    }

    problems = script_constant_problems(unused_script_constants(sources), UNUSED_BY_THE_APP, test_sources)
    if problems:
        pytest.fail(problems)


def test_script_constant_problems_names_each_kind_of_problem() -> None:
    unused = {
        "LEFT_SCRIPT": ("controller/app/a.py", 3),
        "KEPT_SCRIPT": ("controller/app/a.py", 4),
        "STALE_JS": ("controller/app/b.py", 9),
    }
    exceptions = {
        "KEPT_SCRIPT": ("run by a test", ("test_a.py",)),
        "NAMED_SCRIPT": ("named by the app now", ("test_a.py",)),
        "STALE_JS": ("its test was rewritten", ("test_b.py",)),
    }
    test_sources = {"test_a.py": "run(KEPT_SCRIPT, NAMED_SCRIPT)", "test_b.py": "nothing of it here"}
    good = {"KEPT_SCRIPT": exceptions["KEPT_SCRIPT"]}

    assert script_constant_problems(unused, exceptions, test_sources) == "\n".join(
        [
            NOT_EXCEPTED,
            "LEFT_SCRIPT (controller/app/a.py:3)",
            EXCEPTED_BUT_NAMED,
            "NAMED_SCRIPT",
            EXCEPTED_BUT_UNMENTIONED,
            "STALE_JS: tests/test_b.py",
        ]
    )
    assert script_constant_problems({"KEPT_SCRIPT": ("controller/app/a.py", 4)}, good, test_sources) == ""


def _rules(sample: str) -> set[str]:
    return set().union(*refusals(sample).values())


def test_the_data_attribute_rule_refuses_each_form_and_lets_the_controllers_own_through() -> None:
    refused = {
        "document.querySelector('[data-item-id=\"42\"]')": {"data-*"},
        "el.matches('[DATA-ITEM-ID]')": {"data-*"},
        "el.matches('[data-item-id i]')": {"data-*"},
        "el.closest('[*|data-item-id]')": {"data-*"},
        "el.matches('[data-{PY}]')": {"data-*"},
        "document.evaluate(\"//li[@data-item-id='42']\", document, null, 9, null)": {"data-*"},
        "document.evaluate('//li[attribute::data-item-id]', document, null, 9, null)": {"data-*"},
        "if (el.hasAttribute('data-item-id')) return el;": {"data-*"},
        "const start = '[data-' + name + ']';": {"data-*"},
        "const handle = el.dataset.itemId;": {"data-*"},
        "const all = el.dataset;": {"data-*"},
        "const marked = document.querySelector('[{PY}=\"' + nonce + '\"]');": {"data-*"},
        "page.locator(`[${name}=listing]`)": {"data-*"},
        "const id = el.dataset.operatorId;": {"data-*"},
        "el.matches('[{PY}-id=listing]')": {"data-*"},
    }
    let_through = [
        "cookies[{PY}] must be an object",
        "const one = items[${index}];",
        "page.locator('[data-operator-id=\"e1\"]')",
        "el.matches('[DATA-AUTO-BROWSER-TARGET]')",
        "document.evaluate('//main[@data-ab-deep-health]', document, null, 9, null)",
        "chromium --user-data-dir=/tmp/profile",
        'a[href="https://shop.example/"]',
        "the dataset is empty",
    ]

    assert {sample: _rules(sample) for sample in refused} == refused
    assert [sample for sample in let_through if _rules(sample)] == []


def test_the_class_rule_refuses_a_match_by_class_name() -> None:
    refused = {
        "el.matches('[class=\"price-tag\"]')": {"class"},
        "el.matches('[Class=price-tag]')": {"class"},
        "el.matches('[*|class=price-tag]')": {"class"},
        "el.matches('[ class=price-tag]')": {"class"},
        "document.evaluate(\"//span[@class='price-tag']\", document, null, 9, null)": {"class"},
        "if (el.classList.contains('price-tag')) return el;": {"class"},
        "el.classList?.contains('price-tag')": {"class"},
        "const found = document.getElementsByClassName('price-tag');": {"class"},
        "el.closest('button[class*=\"listing-control\"]')": {"class", "part-match"},
    }
    let_through = [
        "el.classList.add('price-tag');",
        "el.matches('[class]')",
        "class: el.className || null,",
        "el.closest('[role=\"button\"]')",
        "@classmethod",
    ]

    assert {sample: _rules(sample) for sample in refused} == refused
    assert [sample for sample in let_through if _rules(sample)] == []


def test_the_part_match_rule_refuses_each_operator() -> None:
    refused = {
        '[aria-label*="listing" i]': {"part-match"},
        'a[href^="https://shop.example"]': {"part-match"},
        'img[src$=".thumb.png"]': {"part-match"},
        '[title~="listing"]': {"part-match"},
        '[lang|="en"]': {"part-match"},
        '[*|href*="listing"]': {"part-match"},
        '[aria-${part}^="listing"]': {"part-match"},
        '[{PY}*="listing"]': {"data-*", "part-match"},
        "//a[contains(@href, 'listing')]": {"part-match"},
        "//a[contains( @href, 'listing')]": {"part-match"},
        "//a[starts-with(@title, 'Listing')]": {"part-match"},
        "//a[ends-with(@href, 'listing')]": {"part-match"},
        "//a[matches(@href, 'listing')]": {"part-match"},
    }
    let_through = [
        'a[href="https://shop.example/"]',
        'input[type="text"]',
        "counts[key] |= 1;",
        "total *= 2;",
        "if (names.contains(name)) return;",
    ]

    assert {sample: _rules(sample) for sample in refused} == refused
    assert [sample for sample in let_through if _rules(sample)] == []


def test_unused_script_constants_finds_a_script_no_code_names() -> None:
    probe = (
        'PROBE_SCRIPT = "1"\n'
        'NAMED_JS = "2"\n'
        'READ_SCRIPT: str = "3"\n'
        'PROBE_TEXT = "4"\n'
        'LEFT_SCRIPT: str = "5"\n'
        'LEFT_JS = "6"\n'
        'IMPORTED_SCRIPT = "7"\n'
        'PROBE_SCRIPT_NOTE = "8"\n'
        "def build():\n"
        '    INNER_SCRIPT = "9"\n'
    )
    user = (
        "from probe import IMPORTED_SCRIPT, NAMED_JS\n"
        "import probe\n"
        "\n"
        "run(NAMED_JS, probe.READ_SCRIPT, 'PROBE_SCRIPT')\n"
    )

    # A string that spells a name does not name it, an import does, and only top-level *_SCRIPT and *_JS names count.
    assert unused_script_constants({"probe.py": probe, "user.py": user}) == {
        "PROBE_SCRIPT": ("probe.py", 1),
        "LEFT_SCRIPT": ("probe.py", 5),
        "LEFT_JS": ("probe.py", 6),
    }
