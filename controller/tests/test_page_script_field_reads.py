"""Every page script reads the attributes that decide what is shown of a field's text, what observe names an element
by and reports of it, and what a click's description reads through one read (element_scripts.FIELD_ATTRIBUTE_JS).

A page can put an attribute in a namespace of its own before the one of that name the browser acts on, the one in no
namespace, and getAttribute answers the first attribute of the name: a namespaced `type` of submit before a password
field's own made observe name the field by its value, the password typed into it, and read it as a button by its role
and a submit button in the forms outline. Each string of every module under app/ (docstrings aside; an f-string's
interpolations read as `{PY}`) is read here, script by script, for a read of an attribute in any other way:

- any mention of getAttribute, hasAttribute or getAttributeNode (and their NS forms), of getAttributeNames and of
  getNamedItem, called or not, by any name (`Element.prototype.getAttribute.call(el, 'type')`, `el['getAttribute']`,
  `method(Element.prototype, 'getAttribute')`, `'getAttribute'` itself), and of `.attributes`, dotted or bracketed;
- a CSS attribute selector or an XPath step on one of READ_NAMES, in any namespace or in none (`[*|href]`,
  `[role=button]`, `a[href]`, `@aria-label`, `@*`, `local-name()`);
- `dom.attr` and `dom.has`, which DOM_JS no longer has, reached any way (`dom.attr(`, `dom?.attr`, `dom\\n  .has`,
  `dom['attr']`), and `dom` taken as a value (`const d = dom`, `const { attr } = dom`, a call given `dom`);
- a property read of `type` or `name`, dotted or bracketed, a bracketed read of another of READ_NAMES (`el['role']`),
  a destructuring of one of them (`const { type } = el`), and any mention of Reflect.get or Reflect.apply.

ALLOWED lists what is read so besides, each with why and how many times its module's scripts hold it: none of it
decides what is shown of a field's text or what observe names an element by. A copy of an allowed line in another
script, or a second one in the same, is a read it does not allow. What the scan cannot see is a read it is not
written for: one made through a name the script builds from parts, or by matching the element's markup.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

from app.pii_secret_fields import FIELD_ATTRIBUTES

APP = Path(__file__).resolve().parents[1] / "app"
# The attributes a page read judges a field by, the rule's and the role, those observe names an element by
# (aria-labelledby, title, alt, href) and reads its state by (aria-checked, aria-pressed, aria-selected,
# aria-disabled), and a form's in the forms outline (action, method).
READ_NAMES = frozenset(
    {
        *FIELD_ATTRIBUTES,
        "role",
        "aria-labelledby",
        "title",
        "alt",
        "href",
        "aria-checked",
        "aria-pressed",
        "aria-selected",
        "aria-disabled",
        "action",
        "method",
    }
)
PY = "{PY}"
# The dashboard's own page, which the controller serves to the operator's browser: no script of it runs on a page the
# controller drives.
NOT_PAGE_SCRIPTS = {"routes/extensions/dashboard_html.py"}

_NAMES = "|".join(re.escape(name) for name in sorted(READ_NAMES, key=len, reverse=True))
_IDENTIFIER_NAMES = "|".join(name for name in sorted(READ_NAMES) if name.isidentifier())
_ANY_USE = re.compile(
    "|".join(
        [
            # The element's own reads of an attribute, its names and its list of them: any mention, called or not.
            r"\b(?:get|has)Attribute(?:Node)?(?:NS)?\b",
            r"\bgetAttributeNames\b",
            r"\bgetNamedItem(?:NS)?\b",
            r"\battrNS\b",
            r"\.attributes\b",
            r"""\[\s*(['"`])attributes\1\s*\]""",
            # A selector's attribute match on a name a field is read by in any namespace or a named one (`*|`, `ns|`),
            # and an XPath step on an attribute or the name of one.
            rf"\[\s*(?:\*|[A-Za-z_][\w-]*)\|(?!=)\s*(?:{_NAMES})(?![\w-])",
            r"\b(?:local-name|namespace-uri)\s*\(",
            rf"@(?:\*|[A-Za-z_][\w-]*:|(?:{_NAMES})(?![\w-]))",
            # A property read of type or name, and a bracketed read or a destructuring of a name a field is read by.
            r"\.(?:type|name)\b(?!\s*\()",
            rf"""\[\s*(['"`])(?:{_NAMES})\2\s*\]""",
            rf"\{{[^{{}}]*\b(?:{_IDENTIFIER_NAMES})\b[^{{}}]*\}}\s*=(?![=>])",
            r"\bReflect\s*\.\s*(?:get|apply)\b",
            # dom.attr and dom.has, by any way of reaching them, and dom taken as a value: given to a name or a call.
            r"\bdom\s*\??\.\s*(?:attr|has)\b",
            r"\bdom\s*(?:\?\.\s*)?\[",
            r"(?:[=(,]|\.\.\.)\s*dom\s*(?![\w$.?\[\s])",
        ]
    )
)

# Each read allowed besides the shared one, by module and the line of the script that holds it, with why, and how
# many times the module's scripts hold it.
ALLOWED = [
    # The shared read itself, the one getAttributeNS.
    ("browser/element_scripts.py", "FIELD_ATTRIBUTE", "((read) => (el, name) => read.call(el, null, name))(Element.prototype.getAttributeNS)", 1),
    # The enabled check's own reads, as Playwright's check reads (getAttribute and hasAttribute), so that it waits on
    # what Playwright's waits on: whether an element is disabled, its implicit role and whether it can take focus,
    # which show no text (tests/test_secret_names_chromium.py measures each against Playwright's is_enabled).
    ("browser/element_scripts.py", "enabled", "const playwrightAttr = ((read) => (el, name) => read.call(el, name))(Element.prototype.getAttribute);", 1),
    ("browser/element_scripts.py", "enabled", "const playwrightHas = ((read) => (el, name) => read.call(el, name))(Element.prototype.hasAttribute);", 1),
    ("browser/element_scripts.py", "enabled", "const type = el.type.toLowerCase();", 1),
    # The controller's own marker on the element an upload found, by the name it chose (MARKER_ATTRIBUTE), read and
    # removed as setAttribute wrote it.
    ("browser/element_scripts.py", "marker", "return marked.length === 1 && marked[0] === input && input.getAttribute('{PY}') === nonce;", 1),
    ("browser/element_scripts.py", "marker", "})(Element.prototype.getAttribute, Element.prototype.removeAttribute);", 1),
    # The stealth init script: the names of the plugins it lists and of the permission it is asked, no element's.
    ("browser_scripts.py", "stealth", "const arr = { length: plugins.length, refresh: () => {}, item: (i) => plugins[i], namedItem: (n) => plugins.find(p => p.name === n) || null };", 1),
    ("browser_scripts.py", "stealth", "if (params.name === 'notifications') {", 1),
    # The raw CDP element read's inline handlers: the names of a node's attributes that start with `on`.
    ("cdp/passthrough.py", "listeners", "const attrs = el.attributes;", 1),
    ("cdp/passthrough.py", "listeners", "if (attrs[i].name.startsWith('on')) events.push(attrs[i].name.slice(2));", 1),
    # The social actions' buttons, found by their own selectors: a button's label, no field's.
    ("browser_scripts.py", "social", "label: (el.getAttribute('aria-label') || el.innerText || '').trim().slice(0, 80),", 3),
    ("browser_scripts.py", "social", "label: (el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 80),", 2),
    ("browser_scripts.py", "social", "const text = (el.innerText || el.getAttribute('aria-label') || '').toLowerCase();", 2),
    # find_elements' class of an element, shown as it is, which decides nothing.
    ("browser_scripts.py", "class", "class: (typeof el.className === 'string' ? el.className : el.getAttribute('class')) || null,", 1),
    # A bot challenge's frames, found by the address they load.
    ("browser/services/bot_challenge.py", "challenge", "src: el.src || el.getAttribute('src') || '',", 1),
    # Whether a press on a button or an input submits a form: the browser's own type state, which shows no text.
    ("browser/click_target.py", "submits", "const type = tag === 'button' || tag === 'input' ? String(target.type || '').toLowerCase() : '';", 1),
    # An upload: whether the element is a file input at all, and the names of the files it chose (File.name).
    ("browser/element_scripts.py", "upload", "if (input.localName !== 'input' || input.type !== 'file') return false;", 1),
    ("browser/element_scripts.py", "upload", "record.seen.push(Array.from(input.files || [], (file) => ({ name: file.name, size: file.size })));", 1),
    ("browser/element_scripts.py", "upload", "const now = Array.from(input.files || [], (file) => ({ name: file.name, size: file.size }));", 1),
    ("browser/element_scripts.py", "upload", "const holds = (files) => !!files && files.length === 1 && files[0].name === name && files[0].size === size;", 1),
    # The skill inducer's test of a contract, Python it writes out, which no page runs.
    ("harness/induce.py", "python", 'assert contract["id"] == {PY}', 1),
]  # fmt: skip
ALLOWED_READS = Counter({(module, line): times for module, _why, line, times in ALLOWED})


def _docstrings(tree: ast.AST) -> set[int]:
    kinds = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    return {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, kinds) and node.body and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str)
    }  # fmt: skip


def _strings(tree: ast.AST) -> list[str]:
    """Every string of a module, docstrings aside, an f-string whole with each interpolation as PY."""
    skip = _docstrings(tree)
    texts = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            texts.append("".join(part.value if isinstance(part, ast.Constant) else PY for part in node.values))
            skip.update(id(part) for part in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            texts.append(node.value)
    return texts


def _line_start(text: str, position: int) -> int:
    return text.rfind("\n", 0, position) + 1


def _line(text: str, start: int) -> str:
    end = text.find("\n", start)
    return text[start : len(text) if end == -1 else end].strip()


def _other_reads(text: str) -> list[str]:
    """Each line of a script that reads an attribute other than by the shared read, once for each line that does."""
    found = {_line_start(text, match.start()) for match in _ANY_USE.finditer(text)}
    return [_line(text, start) for start in sorted(found)]


def _reads_by_module() -> Counter[tuple[str, str]]:
    reads: Counter[tuple[str, str]] = Counter()
    for path in sorted(APP.rglob("*.py")):
        module = path.relative_to(APP).as_posix()
        if module in NOT_PAGE_SCRIPTS:
            continue
        for text in _strings(ast.parse(path.read_text(encoding="utf-8"))):
            reads.update((module, line) for line in _other_reads(text))
    return reads


def test_every_page_script_reads_a_fields_attributes_by_the_shared_read() -> None:
    reads = _reads_by_module()

    assert sorted((reads - ALLOWED_READS).elements()) == []
    # Each allowance is a read some script still makes, as many times: one left behind would allow the next read.
    assert sorted((ALLOWED_READS - reads).elements()) == []


def test_the_scan_finds_each_way_of_reading_an_attribute_it_is_written_for() -> None:
    other_reads = [
        "const type = el.getAttribute('type');",
        "const cls = el.getAttribute('class');",
        'const named = el.hasAttribute("NAME");',
        "const node = el.getAttributeNode('role');",
        "const own = el.getAttributeNS(null, 'type');",
        "const node = el.getAttributeNodeNS(null, 'type');",
        "const type = Element.prototype.getAttribute.call(el, 'type');",
        "const type = Reflect.apply(Element.prototype.getAttribute, el, ['type']);",
        "fieldAttr: method(Element.prototype, 'getAttribute'),",
        "const type = el['getAttribute']('type');",
        "const g = 'getAttribute'; const type = el[g]('type');",
        "const type = NamedNodeMap.prototype.getNamedItem.call(attrs, 'type');",
        "const all = el.attributes;",
        "const map = el['attributes'];",
        "const read = attrNS(el, null, 'type');",
        "const link = el.getAttributeNames().includes('href');",
        "const link = el.matches('[*|href]');",
        "const link = el.matches('a[urn|href]');",
        "const button = dom.closest(el, '[*|role=button]');",
        "const field = document.querySelector('[ *|name = \"pin\" ]');",
        "const labelled = el.querySelector('[*|aria-label~=\"Close\"]');",
        "const label = document.evaluate('@aria-label', el, null, 2, null).stringValue;",
        "const label = document.evaluate(\"@*[local-name()='aria-label']\", el, null, 2, null).stringValue;",
        "const label = document.evaluate(\"@*[namespace-uri()='']\", el, null, 2, null).stringValue;",
        "const link = document.evaluate('@xlink:href', el, null, 2, null).stringValue;",
        "const label = Reflect.get(el, 'ariaLabel');",
        "const label = dom.attr(el, 'aria-label');",
        "const link = dom.attr(a, 'class');",
        "const shown = dom.has(el, 'placeholder');",
        "const type = dom?.attr(el, 'type');",
        "const type = dom .attr(el, 'type');",
        "const type = dom\n  .attr(el, 'type');",
        "const type = dom.attr.call(null, el, 'type');",
        "const type = dom['attr'](el, 'type');",
        "const type = dom?.['attr'](el, 'type');",
        "const d = dom; const type = d.fieldAttr(el, 'type');",
        "const { attr } = dom; const type = attr(el, 'type');",
        "const type = readAll(dom, el);",
        "const disabled = dom.fieldAttr(el, 'disabled') || el['aria-disabled'];",
        "const { action, method } = form;",
        "if (el.type === 'password') return null;",
        "const field = el.name;",
        "const type = el['type'];",
        'const role = el["role"];',
        "const { type } = el;",
        "const { id, name: field } = el;",
    ]
    not_such_reads = [
        "const type = dom.fieldAttr(el, 'type');",
        "const kind = dom.type(node);",
        "const shape = { type: 'circle' };",
        "const one = (x) => x.size;",
        "if (a === b) return { name };",
        "const box = dom.closest(el, '[data-x]');",
        "const mail = 'a@example.com';",
        # A selector's attribute match with no namespace matches the attribute in no namespace, the one the shared
        # read reads (tests/test_secret_names_chromium.py measures it); `[|name]` names no namespace too.
        "const link = dom.matches(el, 'a[href]');",
        "const button = dom.closest(el, '[role=button]');",
        "const titled = dom.all(el, '[title], [alt], [|aria-label]');",
        "const fn = proto[name]; const kind = ROLES[type];",
    ]

    # A read across lines is found at the line it starts on.
    assert [line for line in other_reads if _other_reads(line) != [line.splitlines()[0]]] == []
    assert [line for line in not_such_reads if _other_reads(line)] == []


def test_the_scan_counts_each_line_that_reads() -> None:
    script = "const type = el.type.toLowerCase();\nconst a = 1;\nconst type = el.type.toLowerCase();"

    assert _other_reads(script) == ["const type = el.type.toLowerCase();"] * 2
