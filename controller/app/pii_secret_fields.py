"""
pii_secret_fields.py — values that are secrets because of the name they sit under, not how they look.

`user[password]=hunter2xyz` matches no value pattern: the name is what says the value is a secret. This
module holds the one linear rule that reads a name (`names_a_secret`), and every surface that judges a
name asks it: form/JSON/URL-query scrubbing, form field attributes (`field_reads_secret`: type previews,
approval prompts, `find_elements`, raw CDP passthrough), record keys (`record_withholds`: run traces and
restricted witness receipts), network inspector headers, and tool-call URL previews. Stdlib only.
"""

from __future__ import annotations

import functools
import re
import urllib.parse
from collections.abc import Iterable, Mapping
from typing import Any

from .pii_views import Found, decode_json_escapes

# Secret words that count wherever they stand in a name, lowercased: alone, inside a longer word, run together
# with others or cut apart by a change of case (`password2`, `accesstoken`, `clientSecretKey`, `emailverification`,
# `smsotpcode`, `yourmfacode`, `seCret`). `totp` and `hotp` hold `otp`, and plurals hold their stem.
_RUN_TOGETHER_WORDS = (
    "password",
    "passwd",
    "passphrase",
    "passcode",
    "secret",
    "token",
    "verification",
    "otp",
    "mfa",
)

# Two words that name a secret together, wherever they stand, run together or separated only by non-alphanumerics:
# `one-time-code`, `one-timecode`, `2FA`, `2factor`, `cc-number`, `card[number]`, `security_code`, `api_keyid`.
_SECRET_PAIRS = (
    ("one", "time"),
    ("2", "fa"),
    ("cc", "number"),
    ("card", "number"),
    ("security", "code"),
    ("recovery", "code"),
    ("backup", "code"),
    ("security", "answer"),
    ("social", "security"),
    ("api", "key"),
    ("private", "key"),
)
_PAIR_PATTERNS = tuple(f"{first}[^a-z0-9]*+{second}" for first, second in _SECRET_PAIRS)
_PAIRS = tuple((first, second, re.compile(pattern)) for (first, second), pattern in zip(_SECRET_PAIRS, _PAIR_PATTERNS))

# Secret words that count only as a whole word (or plural with trailing `s`): `db_pass`, `wifiPass`, `card[cvv]`,
# `PIN code`, `pins`. Inside a longer word they are ordinary words (`spin`, `pinned`, `passage`, `compass`).
_WHOLE_WORDS = frozenset({"pass", "pwd", "pin", "cvv", "cvc", "csc", "ssn"})

# A segment ending in `key` or `keys` after another word (`webhook_key`, `apiKey`, `signing_keys`, `webhook_key.id`)
# names a secret; alone (`key`, `monkey`, `keyboard`, `x.key`) or after `_SHOWN_KEYS` (`public_key`,
# `publishable_key`, `site_key`) it does not.
_KEYS = frozenset({"key", "keys"})
_SHOWN_KEYS = frozenset({"public", "publishable", "site"})

# Exact plain-name allowlist (ASCII letters only, optional single `_`, `-`, or space between words).
_PLAIN_NAMES = (
    "tokens",
    "max tokens",
    "min tokens",
    "prompt tokens",
    "completion tokens",
    "total tokens",
    "input tokens",
    "output tokens",
    "tokens used",
    "num tokens",
    "remaining tokens",
    "reasoning tokens",
    "max output tokens",
    "max completion tokens",
    "token count",
    "token limit",
    "token budget",
    "tokenizer",
    "tokenizer name",
    "secretary",
    "potpourri",
    "footprint",
    "next page token",
    "prev page token",
    "previous page token",
)
_PLAIN_NAME = re.compile("|".join(name.replace(" ", "[_\\- ]?") for name in _PLAIN_NAMES), re.ASCII | re.IGNORECASE)

_SEGMENTS = re.compile(r"[.\[\]]")
_LOWER_WORDS = re.compile(r"[a-z]+|[0-9]+")
_CAMEL_WORDS = re.compile(r"[A-Z]+(?=[A-Z][a-z]|[^A-Za-z]|$)|[A-Z][a-z]+|[a-z]+|[0-9]+")

# A name longer than this fails closed as secret without scanning or caching (caps memory and per-name work).
_MAX_NAME_LENGTH = 256

# The form-field attributes inspected by `field_reads_secret` across page scripts, approvals, and CDP reads.
FIELD_ATTRIBUTES = ("type", "name", "id", "placeholder", "aria-label", "autocomplete")

# A record key naming a credential header's value also names a secret (`Set-Cookie`, `Proxy-Authorization`).
_CREDENTIAL_HEADER_WORDS = ("cookie", "authorization")


def _is_listed(name: str) -> bool:
    """Whether `name` is one of `_PLAIN_NAMES` as written (ASCII letters only)."""
    return _PLAIN_NAME.fullmatch(name) is not None


def _word_matches_whole_secret(word: str) -> bool:
    if word in _WHOLE_WORDS:
        return True
    return len(word) > 1 and word.endswith("s") and word[:-1] in _WHOLE_WORDS


def _segment_has_secret(words: list[str], *, check_whole: bool, check_key: bool) -> bool:
    if not words:
        return False
    if check_whole and any(_word_matches_whole_secret(word) for word in words):
        return True
    return check_key and len(words) > 1 and words[-1] in _KEYS and words[-2] not in _SHOWN_KEYS


def _normalize_unicode_ascii_folds(text: str) -> str:
    """Fold Unicode characters whose lowercase is ASCII (`\\u212a` Kelvin K, `\\u0130` dotted capital I) to ASCII
    capitals before hint checks, lowercasing, and camelCase splitting; `_PLAIN_NAME` still checks raw ASCII."""
    if "\u212a" in text or "\u0130" in text:
        return text.replace("\u212a", "K").replace("\u0130", "I")
    return text


def _holds_a_secret_word(name: str) -> bool:
    """Linear-time check for secret words, pairs, whole words, and segment-ending keys (with camelCase and
    Unicode case-folding support for Kelvin `\\u212a` and dotted `\\u0130`)."""
    folded = _normalize_unicode_ascii_folds(name)
    lowered = folded.lower()
    if any(word in lowered for word in _RUN_TOGETHER_WORDS):
        return True
    if any(first in lowered and second in lowered and pair.search(lowered) for first, second, pair in _PAIRS):
        return True
    check_whole = any(word in lowered for word in _WHOLE_WORDS)
    check_key = "key" in lowered
    if not check_whole and not check_key:
        return False
    for segment in _SEGMENTS.split(lowered):
        if segment and _segment_has_secret(_LOWER_WORDS.findall(segment), check_whole=check_whole, check_key=check_key):
            return True
    if folded != lowered:
        for segment in _SEGMENTS.split(folded):
            if not segment:
                continue
            words = [match.group().lower() for match in _CAMEL_WORDS.finditer(segment)]
            if _segment_has_secret(words, check_whole=check_whole, check_key=check_key):
                return True
    return False


def _names_a_secret(key: str) -> bool:
    return _holds_a_secret_word(key) and not _is_listed(key)


_cached_names_a_secret = functools.lru_cache(maxsize=2048)(_names_a_secret)


def names_a_secret(key: str) -> bool:
    """Whether a decoded parameter, header, record key, or field attribute name indicates a secret value."""
    if len(key) > _MAX_NAME_LENGTH:
        return True
    return _cached_names_a_secret(key)


SECRET_NAME_HINT = re.compile("|".join([*_RUN_TOGETHER_WORDS, *sorted(_WHOLE_WORDS), *_PAIR_PATTERNS, *sorted(_KEYS)]))


def holds_a_secret_name_hint(text: str) -> bool:
    """Whether `text` holds any substring that `names_a_secret` could classify as a secret."""
    return SECRET_NAME_HINT.search(_normalize_unicode_ascii_folds(text).lower()) is not None


def may_name_a_secret(name: str) -> bool:
    """Fast pre-filter: True if `name` exceeds `_MAX_NAME_LENGTH` (fails closed) or holds a secret hint."""
    return len(name) > _MAX_NAME_LENGTH or holds_a_secret_name_hint(name)


def values_read_secret(values: Iterable[Any]) -> bool:
    """Whether any non-empty attribute value in `values` names a secret."""
    seen: set[str] = set()
    for raw in values:
        if not raw:
            continue
        text = str(raw)
        if not text or text in seen:
            continue
        seen.add(text)
        if len(text) > _MAX_NAME_LENGTH or (holds_a_secret_name_hint(text) and names_a_secret(text)):
            return True
    return False


def field_reads_secret(attributes: Mapping[str, Any]) -> bool:
    """Whether a form field's `FIELD_ATTRIBUTES` (`type`, `name`, `id`, `placeholder`, `aria-label`, `autocomplete`)
    indicate a secret field. Each attribute is checked independently so adjacent attributes never fuse into a word."""
    return values_read_secret(attributes.get(name) for name in FIELD_ATTRIBUTES)


def record_withholds(key: str, value: Any) -> bool:
    """Whether a run-trace or restricted witness receipt withholds `value` under `key`.

    Withholds keys that name a secret (`names_a_secret`), contain `cookie` or `authorization`, or appear in
    `_PLAIN_NAMES` (token counts) when `value` is not a plain int or float (`{"tokens": 512}` stays;
    `{"tokens": {"github": "..."}}` and `{"tokens": True}` are withheld).
    """
    if len(key) > _MAX_NAME_LENGTH:
        return True
    lowered = key.lower()
    if any(word in lowered for word in _CREDENTIAL_HEADER_WORDS) or names_a_secret(key):
        return True
    return type(value) not in (int, float) and _is_listed(key)


def _secret_found(start: int, end: int) -> Found:
    # No preview: what follows the name is the secret itself.
    return start, end, {"pattern": "password_field", "offset": start, "length": end - start, "preview": "…"}


def form_secret_values(text: str, replacement: str) -> list[Found]:
    """The value of every parameter in `key=value&...` whose name says it is a secret, as spans of `text`."""
    spent = {replacement, urllib.parse.quote_plus(replacement)}
    found: list[Found] = []
    position = 0
    for part in text.split("&"):
        key, equals, value = part.partition("=")
        if equals and value and value not in spent:
            name = urllib.parse.unquote_plus(key, errors="replace") if "%" in key or "+" in key else key
            if may_name_a_secret(name) and names_a_secret(name):
                start = position + len(key) + 1
                found.append(_secret_found(start, start + len(value)))
        position += len(part) + 1
    return found


_JSON_TOKEN = re.compile(r'"[^"\\]*+(?:\\[\s\S]?[^"\\]*+)*+("|\Z)|[^"]+')
_COLON = re.compile(r"\s*:\s*")


def _json_string_names_a_secret(string: re.Match[str]) -> bool:
    name = string.group()[1:-1]
    if "\\" in name:
        name = decode_json_escapes(name).text
    return may_name_a_secret(name) and names_a_secret(name)


def json_secret_values(text: str, replacement: str) -> list[Found]:
    """The content of each string in JSON `text` that is the value of a member whose name says it is a secret."""
    found: list[Found] = []
    last = armed = None
    for token in _JSON_TOKEN.finditer(text):
        if token.group()[0] != '"':
            armed = last if last is not None and _COLON.fullmatch(token.group()) else None
            last = None
            continue
        if armed is not None and _json_string_names_a_secret(armed):
            start, end = token.start() + 1, token.end() - len(token.group(1))
            if end > start and text[start:end] != replacement:
                found.append(_secret_found(start, end))
        last, armed = token, None
    return found
