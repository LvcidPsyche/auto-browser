"""The JavaScript an action runs on the element it names.

By element_id a function here is sent through ``element_world.element_declaration``
(or, for ``UPLOAD_UNMARK_SCRIPT``, as a world function of its own), so it runs in
the page's isolated world, which the page's scripts cannot reach: nothing it calls
can be replaced by them. A type's hold by selector, FOCUSED_FIELD_HOLD_SCRIPT and
FOCUSED_FIELD_RELEASE_SCRIPT, runs there too, as a world function of its own. By
selector, ELEMENT_HAS_FOCUS_SCRIPT, ELEMENT_FOCUS_PLACE_SCRIPT, ELEMENT_ENABLED_SCRIPT
and NAMED_FIELDS_SCRIPT run in the page's own world, on a locator or a handle of the
element it found, and
FIELD_ATTRIBUTES_SCRIPT runs only there (the TOTP autofill's read of a candidate
field); so do four scripts of other modules that start with DOM_JS,
click_target.DESCRIBE_TARGET_SCRIPT (for a selector's target) and
actions._RECEIVES_POINTER_SCRIPT, _PRESS_PLACE_SCRIPT and _POINTER_WATCH_SCRIPT.
click_target's other scripts with DOM_JS in them
(CLICK_TARGET_SCRIPT, SAME_ELEMENT_SCRIPT), and observe's list and page summary
(browser_scripts, which start with it through their naming code), run only in the
isolated world. In the
page's world the page answers for what they read off a node or a document, but for
what DOM_JS reads through the prototypes (its comment).
"""

from __future__ import annotations

import json

from ..pii_secret_fields import FIELD_ATTRIBUTES
from .element_world import ELEMENT_REGISTRY_SCRIPT

MARKER_ATTRIBUTE = "data-auto-browser-target"

# (el, name) => the attribute of that name in no namespace, the one the browser acts on, by Element.prototype's
# getAttributeNS taken as the script sets itself up: getAttribute answers the first attribute of that name, which a
# page can put in a namespace of its own before the field's own (a `type` of submit before a password field's). The
# one read of an attribute for the page scripts that decide what is shown of a field's text, what observe names an
# element by and reports of it, and what a click's description reads: DOM_JS's `dom.fieldAttr`, and browser_scripts'
# find_elements. tests/test_page_script_field_reads.py scans every script's source for a read made another way, and
# lists the few it allows with why (the enabled check's, which reads as Playwright's does, among them).
FIELD_ATTRIBUTE_JS = "((read) => (el, name) => read.call(el, null, name))(Element.prototype.getAttributeNS)"

# DOM reads through the prototypes' own getters and methods, taken as the script
# sets itself up. A form's named controls shadow the form's own properties, in
# this world too: in <form><input name="parentNode"></form>, form.parentNode is
# that input, so a walk up the tree that read it could be steered onto the
# element it was looking for, or sent round the form and its control for good.
# Defines `dom`. Also run in the page's own world (a selector target's focus
# check, enabled check and approval read, the TOTP autofill's read of a candidate field, a selector's click
# target, the pointer question, and a placed click's place and watch: the module docstring names them), where more
# stands in for a property: a
# document's named elements (with <img name="activeElement"> on the page,
# document.activeElement is that img there, and not here), and what a page
# defines on a node of its own (a shadow root's `host`, a label's `control`).
# The getters answer for neither. A page that replaced a prototype's getter
# before the script ran is not answered for: the getter taken then is the page's.
DOM_JS = """const dom = (() => {
  const getter = (proto, name) => {
    const descriptor = Object.getOwnPropertyDescriptor(proto, name);
    if (descriptor && typeof descriptor.get === 'function') return descriptor.get;
    return function () { return this[name]; };
  };
  const method = (proto, name) => {
    const fn = proto[name];
    if (typeof fn === 'function') return (el, ...args) => fn.apply(el, args);
    return (el, ...args) => el[name](...args);
  };
  const parentNode = getter(Node.prototype, 'parentNode');
  const childNodes = getter(Node.prototype, 'childNodes');
  const shadowRoot = getter(Element.prototype, 'shadowRoot');
  const tagName = getter(Element.prototype, 'tagName');
  const id = getter(Element.prototype, 'id');
  const localName = getter(Element.prototype, 'localName');
  const isConnected = getter(Node.prototype, 'isConnected');
  const ownerDocument = getter(Node.prototype, 'ownerDocument');
  const defaultView = getter(Document.prototype, 'defaultView');
  const nodeType = getter(Node.prototype, 'nodeType');
  const innerText = getter(HTMLElement.prototype, 'innerText');
  const textContent = getter(Node.prototype, 'textContent');
  const checkVisibility = Element.prototype.checkVisibility;
  const scrollIfNeeded = Element.prototype.scrollIntoViewIfNeeded;
  const scrollInto = method(Element.prototype, 'scrollIntoView');
  const documentActive = getter(Document.prototype, 'activeElement');
  const shadowActive = getter(ShadowRoot.prototype, 'activeElement');
  const host = getter(ShadowRoot.prototype, 'host');
  const elementSlot = getter(Element.prototype, 'assignedSlot');
  const textSlot = getter(Text.prototype, 'assignedSlot');
  const control = getter(HTMLLabelElement.prototype, 'control');
  const editable = getter(HTMLElement.prototype, 'isContentEditable');
  const inputType = getter(HTMLInputElement.prototype, 'type');
  const frameDocuments = {
    __proto__: null,
    IFRAME: getter(HTMLIFrameElement.prototype, 'contentDocument'),
    FRAME: getter(HTMLFrameElement.prototype, 'contentDocument'),
  };
  const elementAll = method(Element.prototype, 'querySelectorAll');
  const fragmentAll = method(DocumentFragment.prototype, 'querySelectorAll');
  const documentAt = method(Document.prototype, 'elementFromPoint');
  const shadowAt = method(ShadowRoot.prototype, 'elementFromPoint');
  // What holds a document of its own, or is a plugin, whose inside this document cannot see: keys sent to one go
  // there. A portal is listed though the Chromium measured (156) has no such element: one so named is then the page's.
  const FRAME_TAGS = ['IFRAME', 'FRAME', 'OBJECT', 'EMBED', 'FENCEDFRAME', 'PORTAL'];
  // The kinds of element that have label elements (`labels`), as the browser has them
  // (tests/test_element_kind_lists_chromium.py holds the list to the driver's Chromium). A form has none, and its
  // named controls answer for the property there.
  const LABELABLE_TAGS = ['BUTTON', 'INPUT', 'METER', 'OUTPUT', 'PROGRESS', 'SELECT', 'TEXTAREA'];
  const dom = {
    // The most steps a walk along the tree takes: a page can make one go round for good (see above).
    STEPS: 256,
    frame: (el) => FRAME_TAGS.includes(dom.tag(el)),
    // The element above: the parent element, or the host of the shadow root the element is in.
    up(el) {
      const parent = parentNode.call(el);
      if (!parent) return null;
      const type = nodeType.call(parent);
      if (type === 11) return dom.host(parent);
      return type === 1 ? parent : null;
    },
    // The node above in the tree as it is shown: the slot an element or a text is assigned to, else its parent; a
    // shadow root's host; null above a document, or above a fragment that is no shadow root.
    flatUp(node) {
      if (nodeType.call(node) === 11) return dom.host(node);
      return dom.slot(node) || parentNode.call(node);
    },
    // The slot an element or a text is assigned to: null for one in none, and for any other node.
    slot(node) {
      const type = nodeType.call(node);
      if (type === 1) return elementSlot.call(node);
      if (type === 3) return textSlot.call(node);
      return null;
    },
    // A shadow root's host: null for any other node, for which the prototype's getter throws (see active()).
    host(root) {
      try {
        return host.call(root);
      } catch (error) {
        return null;
      }
    },
    type: (node) => nodeType.call(node),
    // The node's parent in its own tree (the shadow root, for what is at the top of one): null for a root.
    parent: (node) => parentNode.call(node),
    children: (node) => childNodes.call(node),
    // The window of the node's document.
    view: (node) => defaultView.call(ownerDocument.call(node)),
    // The element's text as it is shown (innerText): undefined for what is no HTML element.
    text(el) {
      try {
        return innerText.call(el);
      } catch (error) {
        return undefined;
      }
    },
    // The node's text content, shown or not.
    textContent: (node) => textContent.call(node),
    // The label elements of an element of a kind that has them, else none.
    labels: (el) => (LABELABLE_TAGS.includes(dom.tag(el)) && el.labels ? Array.from(el.labels) : []),
    // The control a label stands for: null for one that stands for none, and for what is no label.
    control(label) {
      try {
        return control.call(label);
      } catch (error) {
        return null;
      }
    },
    // Whether the element is editable (contenteditable, its own or what it is in): false for what is no HTML element.
    editable(el) {
      try {
        return editable.call(el) === true;
      } catch (error) {
        return false;
      }
    },
    // Whether the element is an editing host: editable, where its parent in its own tree is no editable element (an
    // editor at the top of a shadow root is one, though the host it is in is editable).
    editingHost(el) {
      if (!dom.editable(el)) return false;
      const parent = parentNode.call(el);
      return !parent || nodeType.call(parent) !== 1 || !dom.editable(parent);
    },
    // An input's type as the browser resolves it (one it does not know, `hidden ` with a space too, is text): null for
    // what is no input.
    inputType(el) {
      try {
        return inputType.call(el);
      } catch (error) {
        return null;
      }
    },
    // The document of a frame (an iframe or a frame) this world can read: a same-origin one's. Null for any other.
    frameDocument(el) {
      const read = frameDocuments[dom.tag(el)];
      return read ? read.call(el) : null;
    },
    // The elements under an element or a shadow root that match `css`.
    all: (root, css) => (nodeType.call(root) === 11 ? fragmentAll : elementAll)(root, css),
    // The first element under an element that matches `css`, or null.
    first: method(Element.prototype, 'querySelector'),
    listen: method(EventTarget.prototype, 'addEventListener'),
    unlisten: method(EventTarget.prototype, 'removeEventListener'),
    // Whether `node` is `el` or inside it, through shadow roots.
    within(node, el) {
      for (let at = node; at; at = dom.up(at)) if (at === el) return true;
      return false;
    },
    root: method(Node.prototype, 'getRootNode'),
    // The focused element of a root, a document or a shadow root: null in the root of a tree that is in neither (a
    // fragment, or an element the page took out of its tree). Whether a root is a shadow root is not read off the root:
    // a page can give its own open shadow root a `host` (as it can an activeElement), which read as a property made the
    // walk stop at the component. The prototype's getter is asked instead, and it throws for a fragment that is no
    // shadow root, which has no focused element.
    active(root) {
      const type = nodeType.call(root);
      if (type === 9) return documentActive.call(root);
      if (type !== 11) return null;
      try {
        return shadowActive.call(root);
      } catch (error) {
        return null;
      }
    },
    // The innermost focused element of the node's root, through open shadow roots: what keys sent now go to, in
    // this document. Null where nothing in it has focus.
    focused(node) {
      let active = dom.active(dom.root(node));
      for (let root = active && dom.shadowRoot(active); root && dom.active(root); root = dom.shadowRoot(active)) {
        active = dom.active(root);
      }
      return active || null;
    },
    shadowRoot: (el) => shadowRoot.call(el),
    tag: (el) => tagName.call(el).toUpperCase(),
    // As the browser gives it: upper case for an HTML element, as written for another.
    tagName: (el) => tagName.call(el),
    id: (el) => id.call(el),
    // As the markup has it: lower case for an HTML element, as written for another ('linearGradient').
    localName: (el) => localName.call(el),
    // Attached, and to this document: one a same-origin frame adopted has the frame's box.
    here: (node) => isConnected.call(node) && ownerDocument.call(node) === document,
    // Whether the browser shows the element (checkVisibility): true where it has no such method.
    visible: (el) => typeof checkVisibility !== 'function' || checkVisibility.call(el),
    // Into view, centred where it is out of view (scrollIntoViewIfNeeded); where the browser has no such method, as
    // scrollIntoView centres it.
    centre(el) {
      if (typeof scrollIfNeeded === 'function') scrollIfNeeded.call(el, true);
      else dom.align(el, 'center');
    },
    // Into view, aligned each way with the view's 'start', 'center', 'end' or 'nearest' edge (scrollIntoView).
    align: (el, alignment) => scrollInto(el, { block: alignment, inline: alignment }),
    // (el, name): an attribute as the browser acts on it (FIELD_ATTRIBUTE_JS), null where it has none: every
    // attribute a script reads, but the enabled check's and the upload marker's, each of which has a read of its own.
    fieldAttr: /*__FIELD_ATTRIBUTE__*/,
    matches: method(Element.prototype, 'matches'),
    closest: method(Element.prototype, 'closest'),
    rect: method(Element.prototype, 'getBoundingClientRect'),
    rects: method(Element.prototype, 'getClientRects'),
    // The element at (x, y) of a document or a shadow root, by the prototype's method: read off the document, an
    // element the page named elementFromPoint stood in for it.
    at: (root, x, y) => (nodeType.call(root) === 9 ? documentAt : shadowAt)(root, x, y),
    // The innermost element at (x, y) of this document, through open shadow roots: what the pointer hits there.
    hit(x, y) {
      let hit = dom.at(document, x, y);
      for (;;) {
        const root = hit && dom.shadowRoot(hit);
        const inner = root && dom.at(root, x, y);
        if (!inner || inner === hit) return hit;
        hit = inner;
      }
    },
  };
  return dom;
})();""".replace("/*__FIELD_ATTRIBUTE__*/", FIELD_ATTRIBUTE_JS)

# What covers the element at (x, y): null when the pointer hits the element or
# something inside it, through open shadow roots, else what it hits instead. A
# label for the element is a cover (a hidden "Pay now" holding a label for
# "Cancel" over Cancel would take the click), and so is an embedded frame, even
# inside the element: what is in a frame is never what observe described.
# Every page-chosen part of the description is bounded. A frame behind a closed
# shadow root is not seen: the hit stays on the root's host.
_COVER_AT_JS = r"""(el, x, y) => {
  const hit = dom.hit(x, y);
  if (!hit) return { tag: null };
  const frame = dom.frame(hit);
  const inside = dom.within(hit, el);
  if (!frame && inside) return null;
  const word = (text) => (text || '').trim().split(/\s+/)[0].slice(0, 40).replace(/[^\w:.-]/g, '_');
  const label = dom.closest(hit, 'label');
  const labelsIt = !!label && label.control === el;
  const target = labelsIt ? label.htmlFor : '';
  return {
    tag: word(dom.tag(hit).toLowerCase()),
    id: word(dom.fieldAttr(hit, 'id')),
    cls: word(dom.fieldAttr(hit, 'class')),
    frame,
    inside,
    label: labelsIt,
    inLabel: labelsIt && label !== hit,
    labelSelector: target && target.length <= 100 ? 'label[for="' + CSS.escape(target) + '"]' : null,
  };
}"""

# Playwright's 'follow-label' retargeting (1.62, injectedScript.ts retarget): an
# element that is not a control itself goes to the button-like element it is in,
# and then, when that is not a control either, to the control of the label it is
# in. Its enabled check, its file transfer and its selection act on that control.
# Needs `dom`.
_FOLLOW_LABEL_JS = """(el) => {
    let target = el;
    if (!dom.matches(target, 'input, textarea, select') && !dom.editable(target)) {
      target = dom.closest(target, 'button, [role=button], [role=checkbox], [role=radio]') || target;
    }
    const control = 'a, input, textarea, button, select, [role=link], [role=button], [role=checkbox], [role=radio]';
    if (!dom.matches(target, control) && !dom.editable(target)) {
      const label = dom.closest(target, 'label');
      if (label && label.control) target = label.control;
    }
    return target;
  }"""

# Playwright's enabled check (1.62: elementState 'enabled'), on the element it
# retargets to ('follow-label'): getAriaDisabled, that is natively disabled (a
# BUTTON, INPUT, SELECT, TEXTAREA, OPTION or OPTGROUP with the attribute, in a
# disabled optgroup, or in a disabled fieldset outside its first legend), or
# aria-disabled="true" on it or the nearest ancestor that says either way, for
# an element whose ARIA role takes aria-disabled. Ported from its injected
# script (roleUtils.ts, injectedScript.ts). Of the implicit roles, only those
# that take aria-disabled are listed: every other tag's role answers the same
# as none here, so the role it would have does not change the answer. It reads
# attributes as Playwright's check does, by getAttribute and hasAttribute, which
# answer the first attribute of a name in any namespace, so that it waits on what
# Playwright's waits on: measured on a link whose only `href`, a button whose only
# `disabled` and a div whose only `role` are in a namespace of their own, which
# Playwright's is_enabled reads as Playwright's reads decide
# (tests/test_secret_names_chromium.py). Taken as the script
# sets itself up, and read by this check alone.
_IS_DISABLED_JS = (
    """(() => {
  const playwrightAttr = ((read) => (el, name) => read.call(el, name))(Element.prototype.getAttribute);
  const playwrightHas = ((read) => (el, name) => read.call(el, name))(Element.prototype.hasAttribute);
  const ARIA_DISABLED_ROLES = ['application', 'button', 'composite', 'gridcell', 'group', 'input', 'link', 'menuitem',
    'scrollbar', 'separator', 'tab', 'checkbox', 'columnheader', 'combobox', 'grid', 'listbox', 'menu', 'menubar',
    'menuitemcheckbox', 'menuitemradio', 'option', 'radio', 'radiogroup', 'row', 'rowheader', 'searchbox', 'select',
    'slider', 'spinbutton', 'switch', 'tablist', 'textbox', 'toolbar', 'tree', 'treegrid', 'treeitem'];
  const VALID_ROLES = ['alert', 'alertdialog', 'application', 'article', 'banner', 'blockquote', 'button', 'caption',
    'cell', 'checkbox', 'code', 'columnheader', 'combobox', 'complementary', 'contentinfo', 'definition', 'deletion',
    'dialog', 'directory', 'document', 'emphasis', 'feed', 'figure', 'form', 'generic', 'grid', 'gridcell', 'group',
    'heading', 'img', 'insertion', 'link', 'list', 'listbox', 'listitem', 'log', 'main', 'mark', 'marquee', 'math',
    'meter', 'menu', 'menubar', 'menuitem', 'menuitemcheckbox', 'menuitemradio', 'navigation', 'none', 'note',
    'option', 'paragraph', 'presentation', 'progressbar', 'radio', 'radiogroup', 'region', 'row', 'rowgroup',
    'rowheader', 'scrollbar', 'search', 'searchbox', 'separator', 'slider', 'spinbutton', 'status', 'strong',
    'subscript', 'superscript', 'switch', 'tab', 'table', 'tablist', 'tabpanel', 'term', 'textbox', 'time', 'timer',
    'toolbar', 'tooltip', 'tree', 'treegrid', 'treeitem'];
  const NAMING_PROHIBITED = ['caption', 'code', 'deletion', 'emphasis', 'generic', 'insertion', 'paragraph',
    'presentation', 'strong', 'subscript', 'superscript'];
  const GLOBAL_ARIA = [['aria-atomic'], ['aria-busy'], ['aria-controls'], ['aria-current'], ['aria-describedby'],
    ['aria-details'], ['aria-dropeffect'], ['aria-flowto'], ['aria-grabbed'], ['aria-hidden'], ['aria-keyshortcuts'],
    ['aria-label', NAMING_PROHIBITED], ['aria-labelledby', NAMING_PROHIBITED], ['aria-live'], ['aria-owns'],
    ['aria-relevant'], ['aria-roledescription', ['generic']]];
  const PRESENTATION_PARENTS = { DD: ['DL', 'DIV'], DIV: ['DL'], DT: ['DL', 'DIV'], LI: ['OL', 'UL'],
    TBODY: ['TABLE'], TD: ['TR'], TFOOT: ['TABLE'], TH: ['TR'], THEAD: ['TABLE'], TR: ['THEAD', 'TBODY', 'TFOOT', 'TABLE'] };
  const INPUT_ROLES = { button: 'button', checkbox: 'checkbox', image: 'button', number: 'spinbutton', radio: 'radio',
    range: 'slider', reset: 'button', submit: 'button' };
  const closestAcrossShadows = (el, css) => {
    for (let at = el; at; at = dom.host(dom.root(at))) {
      const found = dom.closest(at, css);
      if (found) return found;
    }
    return null;
  };
  const inDisabledFieldset = (el) => {
    const fieldset = dom.closest(el, 'FIELDSET[DISABLED]');
    if (!fieldset) return false;
    const legend = fieldset.querySelector(':scope > LEGEND');
    return !legend || !legend.contains(el);
  };
  const nativelyDisabled = (el) =>
    ['BUTTON', 'INPUT', 'SELECT', 'TEXTAREA', 'OPTION', 'OPTGROUP'].includes(dom.tag(el)) &&
    (playwrightHas(el, 'disabled') || (dom.tag(el) === 'OPTION' && !!dom.closest(el, 'OPTGROUP[DISABLED]')) ||
      inDisabledFieldset(el));
  const nativelyFocusable = (el) => {
    const tag = dom.tag(el);
    if (['BUTTON', 'DETAILS', 'SELECT', 'TEXTAREA'].includes(tag)) return true;
    if (tag === 'A' || tag === 'AREA') return playwrightHas(el, 'href');
    if (tag === 'INPUT') return !el.hidden;
    return false;
  };
  const hasTabIndex = (el) => !Number.isNaN(Number(String(playwrightAttr(el, 'tabindex'))));
  const focusable = (el) => !nativelyDisabled(el) && (nativelyFocusable(el) || hasTabIndex(el));
  const hasGlobalAria = (el, role) =>
    GLOBAL_ARIA.some(([name, prohibited]) => !(prohibited && prohibited.includes(role || '')) && playwrightHas(el, name));
  const conflictResolved = (el, role) => hasGlobalAria(el, role) || focusable(el);
  const explicitRole = (el) =>
    (playwrightAttr(el, 'role') || '').split(' ').map((role) => role.trim()).find((role) => VALID_ROLES.includes(role))
      || null;
  const headerCell = (el) => !!el && dom.tag(el) === 'TH';
  const dataCell = (el) => !!el && dom.tag(el) === 'TD' && !!((el.textContent || '').trim() || el.children.length > 0);
  const link = (el) => (playwrightHas(el, 'href') ? 'link' : null);
  const IMPLICIT_ROLES = {
    A: link,
    AREA: link,
    BUTTON: () => 'button',
    DATALIST: () => 'listbox',
    DETAILS: () => 'group',
    FIELDSET: () => 'group',
    HR: () => 'separator',
    INPUT: (el) => {
      const type = el.type.toLowerCase();
      // Playwright answers combobox for one with a datalist: both take aria-disabled.
      if (['email', 'search', 'tel', 'text', 'url', ''].includes(type)) return type === 'search' ? 'searchbox' : 'textbox';
      if (type === 'hidden') return null;
      if (type === 'file') return 'button';
      return INPUT_ROLES[type] || 'textbox';
    },
    OPTGROUP: () => 'group',
    OPTION: () => 'option',
    SELECT: (el) => (playwrightHas(el, 'multiple') || el.size > 1 ? 'listbox' : 'combobox'),
    TD: (el) => {
      const table = closestAcrossShadows(el, 'table');
      const role = table ? explicitRole(table) : '';
      return role === 'grid' || role === 'treegrid' ? 'gridcell' : 'cell';
    },
    TEXTAREA: () => 'textbox',
    TH: (el) => {
      const scope = playwrightAttr(el, 'scope');
      if (scope === 'col' || scope === 'colgroup') return 'columnheader';
      if (scope === 'row' || scope === 'rowgroup') return 'rowheader';
      const next = el.nextElementSibling;
      const previous = el.previousElementSibling;
      const parent = el.parentElement;
      const row = parent && dom.tag(parent) === 'TR' ? parent : null;
      if (!next && !previous) {
        const table = row && closestAcrossShadows(row, 'table');
        return table && table.rows.length <= 1 ? null : 'columnheader';
      }
      if (headerCell(next) && headerCell(previous)) return 'columnheader';
      if (dataCell(next) || dataCell(previous)) return 'rowheader';
      return 'columnheader';
    },
    TR: () => 'row',
  };
  const implicitRole = (el) => {
    const implied = IMPLICIT_ROLES[dom.tag(el)];
    const role = implied ? implied(el) : null;
    if (!role) return null;
    for (let at = el; ;) {
      const parent = dom.up(at);
      const parents = PRESENTATION_PARENTS[dom.tag(at)];
      if (!parents || !parent || !parents.includes(dom.tag(parent))) break;
      const parentRole = explicitRole(parent);
      if ((parentRole === 'none' || parentRole === 'presentation') && !conflictResolved(parent, parentRole)) {
        return parentRole;
      }
      at = parent;
    }
    return role;
  };
  const ariaRole = (el) => {
    const explicit = explicitRole(el);
    if (!explicit) return implicitRole(el);
    if (explicit === 'none' || explicit === 'presentation') {
      const implicit = implicitRole(el);
      if (conflictResolved(el, implicit)) return implicit;
    }
    return explicit;
  };
  const ariaDisabledInChain = (el) => {
    for (let at = el; at; at = dom.up(at)) {
      const value = (playwrightAttr(at, 'aria-disabled') || '').toLowerCase();
      if (value === 'true') return true;
      if (value === 'false') return false;
    }
    return false;
  };
  const followLabel = """
    + _FOLLOW_LABEL_JS
    + """;
  // An option is checked as itself: from an option in a select a label wraps, following the label reaches the select.
  return (el, follow = true) => {
    const target = follow ? followLabel(el) : el;
    return nativelyDisabled(target) || (ARIA_DISABLED_ROLES.includes(ariaRole(target) || '') && ariaDisabledInChain(target));
  };
})()"""
)

# The element's box while it is visible the way Playwright means it, else null. Needs `dom`.
_VISIBLE_BOX_JS = """(el) => {
  if (!dom.here(el) || !dom.visible(el)) return null;
  if (getComputedStyle(el).visibility !== 'visible') return null;
  const rect = dom.rect(el);
  if (!(rect.width > 0 && rect.height > 0)) return null;
  return { x: rect.x, y: rect.y, width: rect.width, height: rect.height };
}"""

# The part of the element the pointer goes to: the first of its client rects
# that has area inside the viewport, clipped to it, else null. Its centre is
# Playwright's clickable point (the middle of the first viewport-clipped content
# quad); the centre of the whole box can be off screen, or between the lines of
# a link that wraps. Needs `dom`.
_POINTER_RECT_JS = """(el) => {
  for (const rect of dom.rects(el)) {
    const left = Math.max(rect.left, 0);
    const top = Math.max(rect.top, 0);
    const right = Math.min(rect.right, innerWidth);
    const bottom = Math.min(rect.bottom, innerHeight);
    if (right > left && bottom > top && (right - left) * (bottom - top) > 0.99) {
      return { x: left, y: top, width: right - left, height: bottom - top };
    }
  }
  return null;
}"""

# The longest wait between two checks when no animation frame comes.
_FRAME_TIMER_MS = 50
# How long a wait goes without a single animation frame before two checks a
# timer apart may count as settled (see _SETTLING_JS).
_NO_FRAME_MS = 1000

# Whether an element's box has settled: the same box on two checks made in
# consecutive animation frames, as Playwright requires. next() waits for the next
# frame, or _FRAME_TIMER_MS where none comes. Only a check woken by a frame reads
# the box at that frame's animation time: CSS animations advance only when a
# frame is drawn, so on a renderer too slow to draw one in 50 ms a check woken by
# the timer reads the box of the frame before however the element moves, and a
# check made outside a frame (the first one, or a timer's) was seen to read the
# same box as the frame drawn 1.4 ms later on a moving element. A timer's check
# still checks the element (gone, visible, the deadline) and drops the box when
# it moved, but never finds it settled. Only when no frame at all has come for
# _NO_FRAME_MS of the wait (a page that is not being rendered, such as a hidden
# tab with animation frames paused) do two checks a timer apart count.
# forget() drops the recorded boxes.
_SETTLING_JS = f"""() => {{
  const started = performance.now();
  const same = (a, b) => a !== null && ['x', 'y', 'width', 'height'].every((key) => a[key] === b[key]);
  let frames = 0;
  let framed = false;
  let last = null;
  let quiet = null;
  return {{
    next: () => new Promise((resolve) => {{
      let woken = false;
      const wake = (byFrame) => {{
        if (woken) return;
        woken = true;
        framed = byFrame;
        resolve();
      }};
      requestAnimationFrame(() => {{
        frames += 1;
        wake(true);
      }});
      setTimeout(() => wake(false), {_FRAME_TIMER_MS});
    }}),
    settled(box) {{
      if (framed) {{
        quiet = null;
        if (same(last, box)) return true;
        last = box;
        return false;
      }}
      if (!same(last, box)) last = null;
      if (frames > 0) return false;
      if (same(quiet, box) && performance.now() - started >= {_NO_FRAME_MS}) return true;
      quiet = box;
      return false;
    }},
    forget() {{
      last = null;
      quiet = null;
    }},
  }};
}}"""

# Waits up to options.timeoutMs for the element to be attached, visible, stable
# (the same box in two consecutive animation frames: see _SETTLING_JS), enabled
# when options.enabled, inside the viewport, and, when options.pointer,
# uncovered at the centre of its pointer rect; scrolls it into view as needed.
# A cover makes it scroll again
# with the next alignment, as Playwright's retries do (a fixed header over the
# element), and wait for the box to settle; a cover that never moves (a label for
# the element, a frame inside it) is refused after one round of alignments.
# Answers { rect } (the pointer rect) or { refused: <code>, cover, early, scrolled }
# with the last reason it waited on.
ELEMENT_ACTIONABLE_SCRIPT = f"""async (el, options) => {{
  {DOM_JS}
  const coverAt = {_COVER_AT_JS};
  const isDisabled = {_IS_DISABLED_JS};
  const visibleBox = {_VISIBLE_BOX_JS};
  const pointerRect = {_POINTER_RECT_JS};
  const settling = ({_SETTLING_JS})();
  const alignments = ['end', 'center', 'start', 'nearest'];
  const deadline = performance.now() + options.timeoutMs;
  let rescrolls = 0;
  let cover = null;
  const check = () => {{
    if (!dom.here(el)) return 'element_gone';
    if (!visibleBox(el)) return 'element_not_visible';
    if (options.enabled && isDisabled(el)) return 'element_disabled';
    dom.centre(el);
    const box = visibleBox(el);
    if (!box) return 'element_not_visible';
    if (!settling.settled(box)) return 'element_not_stable';
    const rect = pointerRect(el);
    if (!rect) return 'element_not_in_view';
    if (options.pointer) {{
      cover = coverAt(el, rect.x + rect.width / 2, rect.y + rect.height / 2);
      if (cover) {{
        const permanent = cover.label || (cover.frame && cover.inside);
        if (permanent && rescrolls >= alignments.length) return 'element_covered_for_good';
        const alignment = alignments[rescrolls % alignments.length];
        rescrolls += 1;
        dom.align(el, alignment);
        settling.forget();
        return 'element_covered';
      }}
    }}
    return rect;
  }};
  let previous = null;
  for (;;) {{
    const result = check();
    if (typeof result !== 'string') return {{ rect: result }};
    if (result === 'element_covered_for_good') {{
      return {{ refused: 'element_covered', cover, early: true, scrolled: true }};
    }}
    if (result === 'element_not_visible') settling.forget();
    // Settling after the scroll a cover caused is still waiting on the cover.
    const reason = result === 'element_not_stable' && previous === 'element_covered' ? previous : result;
    previous = result;
    if (result === 'element_gone' || performance.now() >= deadline) {{
      return {{ refused: reason, cover: reason === 'element_covered' ? cover : null, scrolled: rescrolls > 0 }};
    }}
    await settling.next();
  }}
}}"""

# The element's pointer rect now, without scrolling: null when no part of it is in the viewport.
ELEMENT_POINTER_RECT_SCRIPT = f"""(el) => {{
  {DOM_JS}
  return ({_POINTER_RECT_JS})(el);
}}"""

# What covers the element at (x, y), or null (see _COVER_AT_JS).
ELEMENT_COVER_SCRIPT = f"""(el, [x, y]) => {{
  {DOM_JS}
  return ({_COVER_AT_JS})(el, x, y);
}}"""

# Whether the element is enabled, as an element_id target's wait reads it (_IS_DISABLED_JS). For a selector target, in
# the page's own world: Playwright's own enabled check reads the element's hasAttribute, getAttribute and closest as
# properties, which a form's named controls answer for.
ELEMENT_ENABLED_SCRIPT = f"""(el) => {{
  {DOM_JS}
  return !({_IS_DISABLED_JS})(el);
}}"""

ELEMENT_FOCUS_SCRIPT = "(el) => { el.focus(); }"

# Whether keyboard focus is in the element or inside it, shadow roots included.
# Focus behind an open shadow root shows as its host, so the check follows it
# down to the innermost focused element first. With refuseFrames (an element_id
# target), focus in a frame inside the element is not focus in it: keys sent
# then go to the frame's document. Also run in the main world for a selector
# target, without it: on its locator (_has_focus), and ELEMENT_FOCUS_PLACE_SCRIPT
# on the handle of the element a type found. _FOCUS_PLACE_JS is that walk (needs
# `dom`).
_FOCUS_PLACE_JS = """(el) => {
    const active = dom.focused(el);
    if (!active || !dom.within(active, el)) return 'out';
    return active !== el && dom.frame(active) ? 'framed' : 'in';
  }"""
ELEMENT_HAS_FOCUS_SCRIPT = f"""(el, refuseFrames) => {{
  {DOM_JS}
  const place = ({_FOCUS_PLACE_JS})(el);
  return place === 'in' || (place === 'framed' && !refuseFrames);
}}"""
# Where keyboard focus is, read as ELEMENT_HAS_FOCUS_SCRIPT reads it, in one answer: 'in' the element, 'framed' (in a
# frame inside it, the frame not the element itself) or 'out'. For a type's checks through its clear by selector,
# whose first check decides whether a frame counts (_TypedField.require_focus): asked as two questions, frames
# refused and then not, focus that moved between them set that from two moments.
ELEMENT_FOCUS_PLACE_SCRIPT = f"""(el) => {{
  {DOM_JS}
  return ({_FOCUS_PLACE_JS})(el);
}}"""

# A field's own attributes, as field_reads_secret reads them. Needs `dom`. Each is read as the browser acts on it, in
# no namespace (dom.fieldAttr, FIELD_ATTRIBUTE_JS). The names are the hold's too, which hears a change of any of them
# (_HELD_FIELD_JS), and but for id the approval's, which reads an editor's block that carries one of them, or a role
# (NAMED_FIELDS_SCRIPT). An object literal, whose properties are its own whatever a page has defined on
# Object.prototype.
_FIELD_ATTRIBUTE_NAMES = FIELD_ATTRIBUTES
_NAMING_ATTRIBUTES = [*(name for name in _FIELD_ATTRIBUTE_NAMES if name != "id"), "role"]
_FIELD_ATTRIBUTES_JS = (
    "(node) => {\n    const read = (name) => dom.fieldAttr(node, name) || '';\n    return {\n"
    + "".join(f"      '{name}': read('{name}'),\n" for name in _FIELD_ATTRIBUTE_NAMES)
    + "    };\n  }"
)
# The same attributes of a field on its own, for the TOTP autofill's look at a field it might type a code into
# (actions._find_one_time_code_field). It runs in the page's own world, on a locator, by Element.prototype's
# getAttributeNS (FIELD_ATTRIBUTE_JS): a copy of its own read them through the field's, which a page can define on the
# field.
FIELD_ATTRIBUTES_SCRIPT = f"""(el) => {{
  {DOM_JS}
  return ({_FIELD_ATTRIBUTES_JS})(el);
}}"""

# A field's read, as a type's preview rule reads it (actions.preview_withheld_by): its own attributes and its kind, at
# one moment. The kind is its tag (null for an element outside the HTML namespace, an SVG one), its input type as the
# browser resolves it (null for what is no input), whether it is an editing host, and whether it matches :read-write
# (a read-only or disabled field does not). The kind is apart from the attributes, which alone the name rule reads: a
# tag such as OTP-INPUT names no secret. Defines `fieldRead`. Needs `dom`.
_FIELD_READ_JS = f"""const fieldRead = (() => {{
  const namespace = Object.getOwnPropertyDescriptor(Element.prototype, 'namespaceURI').get;
  const attributes = {_FIELD_ATTRIBUTES_JS};
  return (node) => ({{
    attributes: attributes(node),
    kind: {{
      tag: namespace.call(node) === 'http://www.w3.org/1999/xhtml' ? dom.tag(node) : null,
      input_type: dom.inputType(node),
      editing_host: dom.editingHost(node),
      read_write: dom.matches(node, ':read-write'),
    }},
  }});
}})();"""
# What a hold's observer hears beside the field's own attributes: contenteditable, which makes a node an editing host
# and unmakes one. A list of its own, so the approval's read and the one-time-code autofill read what they read.
_HELD_KIND_ATTRIBUTE_NAMES = ["contenteditable"]

# A type's hold on the node its text goes to. Defines `held`.
# take(el): by element_id, the node keys go to while focus is in the element: the innermost focused element from the
# element's root, through open shadow roots, where it is the element or inside it. Not a frame: keys sent then go to
# its document's own focused node, which the element ids name nothing in. By selector (no element), the node keys go
# to (keyed). A blur or a focus on the node from then on says
# focus left it, though it came back (a field whose key sent focus to a password field, whose own key sent it back).
# So does a focusin in the node's own open shadow root: focus that goes from the node into its shadow tree and back
# fires neither a blur nor a focus on it (both ends of the move are the node, seen from outside the tree), and a
# move into a root further down passes through that root too. A root the node has only since the take was heard by
# nothing, so it says the same. Each listener goes on and comes off on its own: one that threw as it went on ended the
# take with those before it left on the node, and as it came off left those after it. A hold one of whose listeners
# did not go on cannot hear every move, and says focus left; a release whose removal of one threw takes the others
# off and then throws.
# keyed(): the node keys sent now go to, as the browser's focus is: the innermost focused element of the document,
# through open shadow roots and on into the document of each frame focus is in, where this world can read it (a
# same-origin frame's, whose node the listeners and the observer reach as they do one of this document: Chromium 156,
# measured). Null where it cannot (a cross-origin frame, a plugin).
# read(hold): the node's read (fieldRead: its own attributes, as field_reads_secret reads them, and its kind), while
# it is still the node keys go to, focus never left it and the page changed none of those
# attributes, nor its contenteditable; else null. One the page took out of its document is no root's focused element.
# A change of one is heard by an observer taken with the hold (bound as the script sets itself up, as DOM_JS is), and
# each read takes its pending records first: a field made a password field by the text's first key and plain again by
# its last read plain at every read, and its preview was kept; an editor whose page switched editing off for some of
# the keys and on again read as an editing host at every read. A change heard says not read from then on, though the
# attribute came back; an observer that cannot be put on or asked says the same, and the release takes it off with
# the listeners.
_HELD_FIELD_JS = f"""{DOM_JS}
{_FIELD_READ_JS}
const Observer = MutationObserver;
const observe = Observer.prototype.observe;
const takeRecords = Observer.prototype.takeRecords;
const disconnect = Observer.prototype.disconnect;
const held = {{
  take(el) {{
    const hold = {{ node: null, root: null, target: el, left: false, listener: null, observer: null, renamed: false }};
    const active = el ? dom.focused(el) : held.keyed();
    if (!active || (el && (!dom.within(active, el) || dom.frame(active)))) {{
      return hold;
    }}
    hold.node = active;
    hold.root = dom.shadowRoot(active);
    hold.listener = () => {{ hold.left = true; }};
    for (const [node, type] of held.listened(hold)) {{
      try {{
        dom.listen(node, type, hold.listener, true);
      }} catch (error) {{
        hold.left = true;
      }}
    }}
    try {{
      hold.observer = new Observer(() => {{ hold.renamed = true; }});
      const heard = {json.dumps([*_FIELD_ATTRIBUTE_NAMES, *_HELD_KIND_ATTRIBUTE_NAMES])};
      observe.call(hold.observer, active, {{ attributes: true, attributeFilter: heard }});
    }} catch (error) {{
      hold.renamed = true;
    }}
    return hold;
  }},
  keyed() {{
    let active = dom.focused(document);
    while (active && dom.frame(active)) {{
      const inner = dom.frameDocument(active);
      active = inner && dom.focused(inner);
    }}
    return active || null;
  }},
  // The nodes the hold's listeners go on, each with its event: the node's blur and focus, its shadow root's focusin.
  listened(hold) {{
    const on = [[hold.node, 'blur'], [hold.node, 'focus']];
    if (hold.root) on.push([hold.root, 'focusin']);
    return on;
  }},
  read(hold) {{
    const node = hold.node;
    if (!node || hold.left || held.wasRenamed(hold)) return null;
    if (dom.shadowRoot(node) !== hold.root || held.keyed() !== node) return null;
    return fieldRead(node);
  }},
  // Whether the page changed one of the attributes read since the take: heard, or still in the observer's queue.
  wasRenamed(hold) {{
    if (hold.renamed) return true;
    try {{
      hold.renamed = takeRecords.call(hold.observer).length > 0;
    }} catch (error) {{
      hold.renamed = true;
    }}
    return hold.renamed;
  }},
  release(hold) {{
    if (!hold.node) return;
    const failures = [];
    for (const [node, type] of held.listened(hold)) {{
      try {{
        dom.unlisten(node, type, hold.listener, true);
      }} catch (error) {{
        failures.push(error);
      }}
    }}
    if (hold.observer) {{
      try {{
        disconnect.call(hold.observer);
      }} catch (error) {{
        failures.push(error);
      }}
    }}
    if (failures.length) throw failures[0];
  }},
}};"""

# The hold is the world's, kept under a nonce (the registry's fieldHolds, made here: a registry an earlier version
# made has none). Taking it answers its first read. Both are reads, which the world sends again
# when an answer is lost: a second take under the nonce reads the hold the first took, and a second release finds
# none and answers null, as for a node that lost focus. The hold keeps the element, so the release finds it by its
# id though the page has taken it out of the document. The hold leaves the registry, and its listeners the node, in
# a finally: taken out first, a read that then threw left listeners nothing could find again.
ELEMENT_FIELD_HOLD_SCRIPT = f"""(el, nonce, registry) => {{
  {_HELD_FIELD_JS}
  if (!registry.fieldHolds) registry.fieldHolds = new Map();
  if (!registry.fieldHolds.has(nonce)) registry.fieldHolds.set(nonce, held.take(el));
  return held.read(registry.fieldHolds.get(nonce));
}}"""
ELEMENT_FIELD_RELEASE_SCRIPT = f"""(el, nonce, registry) => {{
  {_HELD_FIELD_JS}
  const hold = registry.fieldHolds && registry.fieldHolds.get(nonce);
  if (!hold) return null;
  try {{
    return held.read(hold);
  }} finally {{
    registry.fieldHolds.delete(nonce);
    held.release(hold);
  }}
}}"""
# By selector the same hold, taken in the world with no element, on the node keys go to: world functions of their own
# (element_ids.FocusedField), which name no element.
FOCUSED_FIELD_HOLD_SCRIPT = f"(nonce) => ({ELEMENT_FIELD_HOLD_SCRIPT})(null, nonce, {ELEMENT_REGISTRY_SCRIPT})"
FOCUSED_FIELD_RELEASE_SCRIPT = f"(nonce) => ({ELEMENT_FIELD_RELEASE_SCRIPT})(null, nonce, {ELEMENT_REGISTRY_SCRIPT})"

# What the closed-root read (element_world.PageWorld.closed_shadow_root) runs in the element ids' world, its answer
# kept by reference: the node a type's hold under the nonce holds, or null where there is no such hold or it holds none.
CLOSED_ROOT_NODE_SCRIPT = f"""(nonce) => {{
  const registry = {ELEMENT_REGISTRY_SCRIPT};
  const hold = registry.fieldHolds && registry.fieldHolds.get(nonce);
  return (hold && hold.node) || null;
}}"""

# What an approval reads of the element its type names, before the type runs: every field the text could go to from
# there. No node has focus for the text yet, so there is none to hold; the type's focus can put the text in the
# element itself where it takes text (an input, a textarea, a select, an editable element), in the control of the
# label it is, or in a field inside either, through open shadow roots. All of it in one call: the attributes of
# each such field, and whether a frame is among what is named (the element, or one inside it), whose document is
# not read. An input no typed text goes into (a hidden one, a checkbox, a button) is no field: a form's hidden
# token would say secret of the whole form. Its type is the one the browser has for it, where one it does not know
# (type="hidden ", with a space) is text; and an element is editable where the browser says it is
# (isContentEditable), by its own contenteditable or by what it is in, which contenteditable="inherit" alone is not.
# A field that cannot take text now (disabled, read-only, or not shown) is answered apart, as `idle`: it does not make
# what is named read plain, where the keys go to something else (a component that takes them itself), and its name
# still says secret, since a page can enable or show it as the type focuses. A closed shadow root shows no node past
# it. Run in the main world too, on a selector's element (see DOM_JS).
NAMED_FIELDS_SCRIPT = f"""(el) => {{
  {DOM_JS}
  const noText = ['hidden', 'checkbox', 'radio', 'button', 'submit', 'reset', 'image', 'file', 'range', 'color'];
  // A form control takes text by what it is alone: every input in an editor is editable, a hidden one or a checkbox
  // too. What is no form control takes text where it is editable, and in an editor only its editing host and what in
  // it carries a field's name, by an attribute other than id, are read: counted each, the blocks of an editor with
  // ids of their own (20,000 paragraphs) took 3.3 s, past the read's bound. A block named by its id alone is not
  // read, unless it is what the type names (`itself`). An editing host is editable and its parent in its own tree is
  // no editable element: an editor at the top of a shadow root is one, though the host it is in is editable (it
  // takes focus and the text itself), where asked across the root it was not, and was not read.
  const naming = {json.dumps(_NAMING_ATTRIBUTES)};
  const takesText = (node, itself) =>
    dom.matches(node, 'input, textarea, select')
      ? dom.tag(node) !== 'INPUT' || !noText.includes(dom.inputType(node))
      : dom.editable(node) && (itself || dom.editingHost(node) || naming.some((name) => dom.fieldAttr(node, name) !== null));
  const fields = new Set();
  let frame = false;
  const look = (node, itself = false) => {{
    if (dom.frame(node)) frame = true;
    else if (takesText(node, itself)) fields.add(node);
  }};
  const lookInside = (root) => {{
    for (const node of dom.all(root, '*')) {{
      look(node);
      const shadow = dom.shadowRoot(node);
      if (shadow) lookInside(shadow);
    }}
  }};
  const named = [el];
  const control = dom.control(el);
  if (control) named.push(control);
  for (const node of named) {{
    look(node, true);
    const shadow = dom.shadowRoot(node);
    if (shadow) lookInside(shadow);
    lookInside(node);
  }}
  // Shown (visibility counts: a visibility:hidden field takes no keys) and in no inert subtree, which takes none either.
  // Inert reaches across shadow roots and slots, where closest() does not (an inert host's shadow content is inert),
  // so the walk is the tree as it is shown, bounded as the other walks: one that runs out of steps with nodes left
  // cannot tell, and says inert, so that no field counts live by it. What is modal decides as Chromium has it. While
  // a modal dialog is open, only the top one escapes an inert subtree it is in, and which is on top the page's world
  // cannot tell: so the walk goes on past every open modal dialog of the light DOM the field is in (by identity), and
  // an inert subtree between the field and the outermost of them counts; and a field outside any open modal dialog
  // takes no focus. A field in a top dialog nested under inert in a lower one, or outside a lower sibling, so counts as
  // unable to take text though the browser gives it focus (fails closed). With no modal dialog open, the fullscreen
  // element (`:modal`) is not inert by what is above it, and the walk stops there; what is outside it takes no focus.
  // While a dialog is open a fullscreen element escapes no inert subtree, and what is outside it can still take focus.
  // While a modal dialog in the light DOM is open, one in a shadow root does not stop the walk (an inert subtree above
  // it counts, though it be the top one: fails closed). With none open in the light DOM it stops the walk as the
  // fullscreen element does (`:modal`). Of a fullscreen element in a shadow root, the document names the host it is
  // in, which stands in for it. A select has no read-only state: it takes keys unless it is disabled.
  const checkVisibility = Element.prototype.checkVisibility;
  const dialogs = Array.from(Document.prototype.querySelectorAll.call(document, 'dialog:modal'));
  const fullscreen = Object.getOwnPropertyDescriptor(Document.prototype, 'fullscreenElement');
  const fullscreenHost = fullscreen && fullscreen.get ? fullscreen.get.call(document) : null;
  let modals = dialogs;
  if (!dialogs.length && fullscreenHost) modals = [fullscreenHost];
  const inert = (node) => {{
    let passed = 0;
    for (let at = node, steps = 0; at; at = dom.flatUp(at), steps += 1) {{
      if (steps === dom.STEPS) return true;
      if (dom.type(at) !== 1) continue;
      if (dom.fieldAttr(at, 'inert') !== null) return true;
      if (!dialogs.length) {{
        if (dom.matches(at, ':modal')) break;
      }} else if (dialogs.includes(at)) {{
        passed += 1;
        if (passed === dialogs.length) break;
      }}
    }}
    return modals.some((modal) => !dom.within(node, modal));
  }};
  const live = (node) =>
    checkVisibility.call(node, {{ visibilityProperty: true }}) &&
    !inert(node) &&
    (dom.tag(node) === 'SELECT' ? !dom.matches(node, ':disabled') : dom.matches(node, ':read-write'));
  // Fields alike in every attribute are answered once: what is read of them is the same, and each paragraph of an
  // editor that carries a naming attribute counts. Their key is the values, each after its length, joined by string
  // concatenation (not JSON.stringify, nor a Map), so a page whose JSON.stringify answers the same for every value
  // does not make two fields one; it is kept on an object with no prototype.
  const answer = (nodes) => {{
    const read = {{ __proto__: null }};
    const answered = [];
    for (const node of nodes) {{
      const attributes = ({_FIELD_ATTRIBUTES_JS})(node);
      let key = '';
      for (const name of {json.dumps(_FIELD_ATTRIBUTE_NAMES)}) key += attributes[name].length + ':' + attributes[name];
      if (key in read) continue;
      read[key] = true;
      answered.push(attributes);
    }}
    return answered;
  }};
  const liveFields = [];
  const idleFields = [];
  for (const node of fields) (live(node) ? liveFields : idleFields).push(node);
  return {{ fields: answer(liveFields), idle: answer(idleFields), frame }};
}}"""

# Playwright's selectOptions, on the element: scrolls an enabled, visible
# <select> into view, waits for its box to settle and for options matching every
# one wanted (one for a single select), selects them and dispatches input then
# change. Answers { values } or { refused }.
ELEMENT_SELECT_SCRIPT = f"""async (el, {{ wanted, timeoutMs }}) => {{
  {DOM_JS}
  const isDisabled = {_IS_DISABLED_JS};
  const visibleBox = {_VISIBLE_BOX_JS};
  const settling = ({_SETTLING_JS})();
  const select = ({_FOLLOW_LABEL_JS})(el);
  if (select.localName !== 'select') return {{ refused: 'element_not_a_select' }};
  const normalize = (text) => text.replace(/[\\u200b\\u00ad]/g, '').trim().replace(/\\s+/g, ' ');
  const attempt = () => {{
    if (!dom.here(el) || !dom.here(select)) return 'element_gone';
    if (!visibleBox(el)) return 'element_not_visible';
    // The select found first is the one checked and changed, whatever the label names by now.
    if (isDisabled(select)) return 'element_disabled';
    if (el.scrollIntoViewIfNeeded) el.scrollIntoViewIfNeeded(true);
    else el.scrollIntoView({{ block: 'center', inline: 'center' }});
    const box = visibleBox(el);
    if (!box) return 'element_not_visible';
    if (!settling.settled(box)) return 'element_not_stable';
    const options = [...select.options];
    const chosen = [];
    let remaining = wanted.slice();
    for (let index = 0; index < options.length; index += 1) {{
      const option = options[index];
      const label = normalize(option.label);
      const matchesLabel = (text) => text === option.label || normalize(text) === label;
      const matches = (want) =>
        (want.valueOrLabel === undefined || want.valueOrLabel === option.value || matchesLabel(want.valueOrLabel)) &&
        (want.label === undefined || matchesLabel(want.label)) &&
        (want.index === undefined || want.index === index);
      if (!remaining.some(matches)) continue;
      if (isDisabled(option, false)) return 'option_disabled';
      chosen.push(option);
      if (!select.multiple) {{ remaining = []; break; }}
      remaining = remaining.filter((want) => !matches(want));
    }}
    if (remaining.length) return 'option_not_found';
    select.value = undefined;
    for (const option of chosen) option.selected = true;
    select.dispatchEvent(new Event('input', {{ bubbles: true, composed: true }}));
    select.dispatchEvent(new Event('change', {{ bubbles: true }}));
    return chosen.map((option) => option.value);
  }};
  const deadline = performance.now() + timeoutMs;
  for (;;) {{
    const result = attempt();
    if (typeof result !== 'string') return {{ values: result }};
    if (result === 'element_not_visible') settling.forget();
    if (result === 'element_gone' || performance.now() >= deadline) return {{ refused: result }};
    await settling.next();
  }}
}}"""

# Marks a file input for one upload and records the files it holds when its
# input and change events reach it (pages often empty the field as they read it,
# on either). The input is the element, or the one a label for it stands for (a
# custom upload button), found once, here: the record keeps it, so the checks,
# the confirmation and the unmark all use that input. The listener is kept in
# the record so the unmark can remove it.
UPLOAD_MARK_SCRIPT = f"""(el, nonce, registry) => {{
  {DOM_JS}
  const input = ({_FOLLOW_LABEL_JS})(el);
  if (input.localName !== 'input' || input.type !== 'file') return false;
  const record = {{ seen: [], listener: null, input }};
  record.listener = () => {{
    record.seen.push(Array.from(input.files || [], (file) => ({{ name: file.name, size: file.size }})));
  }};
  registry.uploads.set(nonce, record);
  input.addEventListener('input', record.listener, {{ capture: true, once: true }});
  input.addEventListener('change', record.listener, {{ capture: true, once: true }});
  input.setAttribute('{MARKER_ATTRIBUTE}', nonce);
  return true;
}}"""

# Whether the marked input carries the marker and is the one element of the
# document that does: moved into a closed shadow root or an iframe, it is not
# found here.
UPLOAD_MARKED_ALONE_SCRIPT = f"""(el, nonce, registry) => {{
  const record = registry.uploads.get(nonce);
  if (!record) return false;
  const marked = document.querySelectorAll('[{MARKER_ATTRIBUTE}="' + nonce + '"]');
  const input = record.input;
  return marked.length === 1 && marked[0] === input && input.getAttribute('{MARKER_ATTRIBUTE}') === nonce;
}}"""

# Null when the element holds exactly one file of the uploaded file's name and
# size, now or when its input or change event reached it; else why not.
# Best-effort: a page can give the input a file of its own with that name and
# size, and a capture listener on the window or document runs first.
UPLOAD_LANDED_SCRIPT = """(el, [nonce, name, size], registry) => {
  const record = registry.uploads.get(nonce);
  const seen = record ? record.seen : [];
  const input = record ? record.input : el;
  const now = Array.from(input.files || [], (file) => ({ name: file.name, size: file.size }));
  const holds = (files) => !!files && files.length === 1 && files[0].name === name && files[0].size === size;
  if (holds(now) || seen.some(holds)) return null;
  if (!now.length && !seen.length) {
    return 'the input holds no file and saw no input or change event: the file may have gone elsewhere';
  }
  return 'the input does not hold a file of this name and size: the page emptied or replaced it';
}"""

# Removes the marker from every element of the document that carries it, open
# shadow roots included, and from the element itself wherever it is now, and
# removes the mark's listeners. Closed shadow roots and frames are not walked. Runs whether or not the element is still
# there, so it is a world function of its own, not an element script. The marker is read and removed as
# UPLOAD_MARK_SCRIPT's setAttribute wrote it, the first attribute of its name, by the prototype's methods taken as the
# script sets itself up.
UPLOAD_UNMARK_SCRIPT = f"""(elementId, nonce) => {{
  {DOM_JS}
  const registry = {ELEMENT_REGISTRY_SCRIPT};
  const unmark = ((read, remove) => (node) => {{
    if (read.call(node, '{MARKER_ATTRIBUTE}') === nonce) remove.call(node, '{MARKER_ATTRIBUTE}');
  }})(Element.prototype.getAttribute, Element.prototype.removeAttribute);
  const roots = [document];
  for (let index = 0; index < roots.length; index += 1) {{
    for (const node of roots[index].querySelectorAll('*')) {{
      const shadow = dom.shadowRoot(node);
      if (shadow) roots.push(shadow);
      unmark(node);
    }}
  }}
  const record = registry.uploads.get(nonce);
  const el = record ? record.input : registry.element(elementId);
  if (el) unmark(el);
  if (el && record) {{
    for (const type of ['input', 'change']) el.removeEventListener(type, record.listener, {{ capture: true }});
  }}
  registry.uploads.delete(nonce);
}}"""
