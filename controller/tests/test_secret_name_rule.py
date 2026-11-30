"""One rule for which names count as secret (app.pii_secret_fields.names_a_secret), and every caller that asks it.

A field's attributes, a form or JSON member's name, a URL query's, a header's and a record's key were each read by a
rule of its own, and they disagreed: a field named `pin` or `cvv` showed what was typed into it where a body hid it,
a body showed `otp` and `mfa` where a field hid them, and the run trace showed `apiKey` and `passwd`. The field rule
read its attributes joined into one string, so a field named `phone` with the id `time` read as a one-time code, and
it read `max_tokens` as a token. Each caller now asks the one rule; the headers and the URL previews also keep the
words of their own. A name that holds a secret word reads as secret unless it is one of a short list of whole names
(`max_tokens`, `tokenizer_name`, `next_page_token`), and a name over 256 characters reads as secret without being read.
"""

from __future__ import annotations

import itertools
import json
import time
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import pii_scrub, pii_secret_fields
from app.browser.services import actions
from app.browser.services.actions import BrowserActionService
from app.cdp.passthrough import _blank_typed_passwords
from app.harness.trace import _redact_sensitive
from app.models import BrowserActionDecision
from app.network_inspector import _mask_sensitive_headers
from app.pii_scrub import PiiScrubber, scrub_network_body
from app.pii_secret_fields import holds_a_secret_name_hint, names_a_secret
from app.tool_gateway.previews import redacted_url
from app.tool_inputs import FindElementsInput
from app.witness import WitnessPolicyEngine
from tests.test_find_elements_caps import _element, _gateway_for

FORM = "application/x-www-form-urlencoded"
JSON = "application/json"
VALUE = "hunter2xyz"
# A record keeps a number under a listed name (and anything else under a plain one), so the caller table hands the
# record callers one; what a record does with any other value under a listed name has a test of its own.
COUNT = 4096
# A value no free-text pattern takes, so only a name can hide it: the password pattern takes four or more characters
# with no space after `pass=` or `pwd:`.
SPACED_VALUE = "is it ok"
# A field whose attributes say nothing; a test names it by one of them.
PLAIN_FIELD = {"type": "text", "name": "", "id": "", "placeholder": "", "aria-label": "", "autocomplete": ""}
NAMING_ATTRIBUTES = ("name", "id", "placeholder", "aria-label", "autocomplete")

# The names that read plain though they hold a secret word, each as its words: a count of tokens, a tokenizer, the
# ordinary words that hold `secret` or `otp`, and a paging cursor.
LISTED = [
    ("tokens",), ("max", "tokens"), ("min", "tokens"), ("prompt", "tokens"), ("completion", "tokens"),
    ("total", "tokens"), ("input", "tokens"), ("output", "tokens"), ("tokens", "used"), ("num", "tokens"),
    ("remaining", "tokens"), ("reasoning", "tokens"), ("max", "output", "tokens"), ("max", "completion", "tokens"),
    ("token", "count"), ("token", "limit"), ("token", "budget"), ("tokenizer",), ("tokenizer", "name"),
    ("secretary",), ("potpourri",), ("footprint",), ("next", "page", "token"), ("prev", "page", "token"),
    ("previous", "page", "token"),
]  # fmt: skip


def _snake(words: tuple[str, ...]) -> str:
    return "_".join(words)


def _camel(words: tuple[str, ...]) -> str:
    return words[0] + "".join(word.capitalize() for word in words[1:])


SECRET_NAMES = [
    # The names the outside review listed, which the field rule read as no secret.
    "pin", "PIN", "cvv", "cvc", "csc", "ssn", "passwd", "pwd", "passphrase", "api_key", "apikey", "apiKey",
    "private_key",
    # Card and identity names, autocomplete's tokens among them.
    "cc-csc", "cc-number", "billing cc-csc", "card_number", "cardNumber", "security_code", "securityCode", "card[cvv]",
    "pin_code", "PIN code", "Enter your PIN", "social_security_number",
    # Passwords and one-time codes.
    "password", "new_password", "mypassword", "current-password", "section-a current-password", "one-time-code",
    "otp", "totp", "passcode", "verification_code", "Verification code", "email_verification", "2fa_code", "mfa",
    "recovery_code", "backup_code", "security_answer",
    # Keys and tokens, run together among them.
    "token", "access_token", "accessToken", "accesstoken", "authtoken", "csrftoken", "secret", "client_secret",
    "clientsecret", "secret_key", "x-api-key",
    # A secret word run together with another, or cut apart by a change of case.
    "otpcode", "smsotp", "mfacode", "verificationcode", "secretkey", "tokenvalue", "accesstokenvalue", "seCret",
    "tOken", "oTp", "pIn", "cVv",
    # Inside a longer word, wherever it stands: a secret word, and two words that name a secret together.
    "smsotpcode", "yourmfacode", "hotpcode", "mypasswd", "mypassphrase", "mypasscode", "2facode", "2factorcode",
    "one-timecode", "one-timepin", "privatekey", "api_keyid", "apikeyid", "x-ccnumber", "x-cardnumber",
    "x-securitycode", "x-recoverycode", "x-backupcode", "x-securityanswer", "x-onetimecode", "x-privatekey",
    "socialsecuritynumber",
    # Two words of a pair with any run of punctuation or spaces between them, a segment's end among them.
    "one - time code", "security__code", "cc -- number", "one.time", "card[number]",
    # A word that holds a listed name's letters, or a listed name with more around it.
    "secretarn", "tokenizedpan", "tokenissuer", "tokenizer_token", "secretarysecret", "footprintotp",
    "next_page_token_secret", "page_token", "page_access_token", "secretokenizer", "footprintoken", "otpotpourri",
    "otprevious_page_token", "verificationextpagetoken", "mynext_page_token", "apinextpagetoken",
    "tokenext_page_token", "secretary_email", "secretarykey", "tokenizer_path",
    # A token beside a count word is no count (`input_token` is the token Facebook's /debug_token inspects), nor is a
    # count of tokens written with `.`, `[`, `]` or a letter outside ASCII.
    "input_token", "cachedToken", "cached_token", "token_input", "max_token", "output_token", "cached_tokens",
    "token[max_tokens]", "input[token]", "input.token", "tokens[]", "max.tokens", "tokens_秘密", "é_tokens",
    # A listed name with a separator inside a word, two between its words, or one before or after it.
    "token_s", "Token-S", "TOKEN_S", "max__tokens", "_max_tokens", "max_tokens ", "next_page__token",
    # With a trailing `s`, the same word.
    "secrets", "client_secrets", "access_tokens", "api_tokens", "refresh_tokens", "refreshTokens", "api_keys",
    "otps", "totps", "mfas", "2fas", "passwords", "pins", "pwds", "ssns", "cvvs", "webhook_keys",
    # A word that counts beside a count of tokens, in the name or another of its segments.
    "max_access_tokens", "token_secret_count", "auth.tokens", "x[max_tokens]",
    # A key that ends a name, or a segment of one, after a word that is not one handed to every visitor, and a shown
    # word inside a longer one is none.
    "webhook_key", "site_webhook_key", "db_pass", "webhook_key.id", "signing_keys[0]", "nonpublic_key", "website_key",
]  # fmt: skip

# A word that counts only as a word of its own, or a key that ends a name, run together but for a change of case, and
# such a word with a trailing `s`: held through the callers of CALLERS, an approval's read, find_elements and the URL
# previews.
CASE_SPLIT_NAMES = ["wifiPass", "PINCode", "signingKey", "xPins", "xPinsCode", "xPINS", "pinsCount"]

NOT_SECRET_NAMES = [
    # Words that hold the letters of `pass`, `pin` or `key` and are none.
    "spin", "pinned", "pinterest", "keyboard", "monkey", "shopping", "passage", "passenger",
    # The listed names, as written in snake case and in camel case.
    *(_snake(words) for words in LISTED), *(_camel(words) for words in LISTED if len(words) > 1),
    # Keys handed to every visitor: the word before the key is the one read.
    "public_key", "publishableKey", "site_key", "public_keys", "my_public_key",
    # A key alone in its segment, after a `.`.
    "webhook.key", "Webhook.Key", "x.Key",
    # Ordinary names.
    "email", "username", "q", "search", "zip", "promo_code", "cc-exp",
]  # fmt: skip

TABLE = {
    **dict.fromkeys(SECRET_NAMES, True),
    **dict.fromkeys(CASE_SPLIT_NAMES, True),
    **dict.fromkeys(NOT_SECRET_NAMES, False),
}


@pytest.mark.parametrize("name", SECRET_NAMES + CASE_SPLIT_NAMES)
def test_names_a_secret_table_reads_each_secret_name_as_secret(name: str) -> None:
    assert names_a_secret(name)


# The Kelvin sign lowercases to `k`, so a key can be written with it. Split where its case changes, such a name has
# a word before its key that is no shown key's (`e` in `SitE_Key`), as it has with a `K`.
KELVIN_KEY_NAMES = ["SitE_\u212aey", "PublIC_\u212aEY", "publiC_\u212aeys"]


@pytest.mark.parametrize("name", KELVIN_KEY_NAMES)
def test_a_key_written_with_the_kelvin_sign_is_read_as_a_key(name: str) -> None:
    assert names_a_secret(name)
    assert names_a_secret(name.replace("\u212a", "K"))


@pytest.mark.parametrize("name", NOT_SECRET_NAMES)
def test_names_a_secret_table_reads_each_other_name_as_plain(name: str) -> None:
    assert not names_a_secret(name)


# ── The list of names that read plain ──────────────────────────────────────


# A listed name is its words, in order, in any ASCII case, with nothing between two of them or one of these.
GAPS = ("", "_", "-", " ")
CASES = {
    "lower": lambda words: list(words),
    "upper": lambda words: [word.upper() for word in words],
    "capitalized": lambda words: [word.capitalize() for word in words],
    "camel": lambda words: [words[0], *(word.capitalize() for word in words[1:])],
    "sentence": lambda words: [words[0].capitalize(), *words[1:]],
    "alternating": lambda words: ["".join(c.upper() if i % 2 else c for i, c in enumerate(word)) for word in words],
}


def _spellings(words: tuple[str, ...]) -> dict[str, str]:
    """Spellings the list allows of `words`: each case of CASES, with each gap of GAPS between each two of them."""
    spellings = {}
    for case, spell in CASES.items():
        first, *rest = spell(words)
        for gaps in itertools.product(GAPS, repeat=len(rest)):
            spellings[f"{case}, gaps {gaps}"] = first + "".join(gap + word for gap, word in zip(gaps, rest))
    return spellings


def _out_of_place(words: tuple[str, ...]) -> dict[str, str]:
    """`words` written with a separator inside one of them, two between two of them, or one before or after."""
    snake = _snake(words)
    misses = {}
    for index, word in enumerate(words):
        for cut, separator in itertools.product(range(1, len(word)), "_- "):
            split = f"{word[:cut]}{separator}{word[cut:]}"
            misses[f"{split!r}"] = _snake((*words[:index], split, *words[index + 1 :]))
    if len(words) > 1:
        for separators in ("__", "--", "  ", "_-", "- "):
            misses[f"{separators!r} between"] = separators.join(words)
    for separator in "_- ":
        misses[f"{separator!r} before"] = separator + snake
        misses[f"{separator!r} after"] = snake + separator
    return misses


def _with_more(words: tuple[str, ...]) -> dict[str, str]:
    snake = _snake(words)
    return {
        "a dot": ".".join(words) if len(words) > 1 else f"{snake}.",
        "brackets": f"{snake}[]",
        "a tab": f"{snake}\t",
        "a slash": f"{snake}/",
        "a letter outside ASCII after it": f"{snake}é",
        "a word outside ASCII before it": f"秘密_{snake}",
        "a prefix": f"my{snake}",
        "a word before it": f"x_{snake}",
        "a suffix": f"{snake}s",
        "a word after it": f"{snake}_id",
        "spacers past 256 characters": snake + "_" * 300,
        # The Kelvin sign lowercases to `k`: a name that writes its `k` with it is not written in ASCII.
        **({"the Kelvin sign for its k": snake.replace("k", "\u212a")} if "k" in snake else {}),
    }


@pytest.mark.parametrize("words", LISTED, ids="_".join)
def test_a_listed_name_reads_plain_in_every_spelling(words: tuple[str, ...]) -> None:
    spellings = _spellings(words)

    assert {how: names_a_secret(name) for how, name in spellings.items()} == dict.fromkeys(spellings, False)


@pytest.mark.parametrize("words", LISTED, ids="_".join)
def test_a_listed_name_with_anything_more_reads_secret(words: tuple[str, ...]) -> None:
    altered = _with_more(words)

    assert {how: names_a_secret(name) for how, name in altered.items()} == dict.fromkeys(altered, True)


@pytest.mark.parametrize("words", LISTED, ids="_".join)
def test_a_listed_name_with_a_separator_out_of_place_is_no_name_on_the_list(words: tuple[str, ...]) -> None:
    # Such a name is read as the rule reads any name off the list: secret where it holds one of the rule's words
    # (`token_s`, `max__tokens`, `_max_tokens`).
    misses = _out_of_place(words)

    assert [name for name in misses.values() if pii_secret_fields._is_listed(name)] == []
    reads = {how: names_a_secret(name) for how, name in misses.items()}
    assert reads == {how: pii_secret_fields._holds_a_secret_word(name) for how, name in misses.items()}


def test_the_list_is_the_one_the_rule_holds_and_each_name_on_it_holds_a_secret_word() -> None:
    # A name on the list that held no secret word would read plain without it, and the list would decide nothing.
    assert [" ".join(words) for words in LISTED] == list(pii_secret_fields._PLAIN_NAMES)
    assert [name for name in pii_secret_fields._PLAIN_NAMES if not pii_secret_fields._holds_a_secret_word(name)] == []


# ── Every caller asks the rule ─────────────────────────────────────────────


def _field_read(attribute: str):
    # The read a type makes of the node its text goes to, and that decides whether its preview is kept.
    return lambda name: not actions._reads_not_secret({**PLAIN_FIELD, attribute: name})


def _cdp_node(name: str) -> bool:
    node = {"attributes": ["type", "text", "name", name, "value", VALUE]}
    _blank_typed_passwords(node)
    return VALUE not in node["attributes"]


def _form_body(name: str, value: str = VALUE) -> bool:
    return value not in scrub_network_body(f"{urllib.parse.quote(name, safe='')}={value}", FORM)[0]


def _json_body(name: str, value: str = VALUE) -> bool:
    return value not in scrub_network_body(json.dumps({name: value}), JSON)[0]


def _url_query(name: str) -> bool:
    return VALUE not in pii_scrub.scrub_url_query(f"https://x.test/p?{urllib.parse.quote(name, safe='')}={VALUE}")[0]


def _trace_key(name: str) -> bool:
    return _redact_sensitive({name: COUNT}, strings=None)[name] != COUNT


def _receipt_key(name: str) -> bool:
    return WitnessPolicyEngine.redact_target({name: COUNT}, evidence_mode="restricted")[name] != COUNT


CALLERS = {
    **{f"field {attribute}": _field_read(attribute) for attribute in NAMING_ATTRIBUTES},
    "cdp dom read": _cdp_node,
    "form body": _form_body,
    "json body": _json_body,
    "url query": _url_query,
    "trace key": _trace_key,
    "restricted receipt key": _receipt_key,
}


@pytest.mark.parametrize("caller", list(CALLERS))
def test_every_caller_agrees_with_the_rule(caller: str) -> None:
    hides = CALLERS[caller]

    assert {name: hides(name) for name in TABLE} == TABLE


async def _approval_field_read(name: str) -> str:
    service = BrowserActionService.__new__(BrowserActionService)
    service._named_fields = AsyncMock(
        return_value={"fields": [{**PLAIN_FIELD, "name": name}], "idle": [], "frame": False}
    )
    decision = BrowserActionDecision(action="type", reason="r", selector="#f", text=VALUE, risk_category="post")
    return await service._approval_field_read(SimpleNamespace(page=None), decision)


async def test_an_approvals_field_read_agrees_with_the_rule() -> None:
    reads = {name: await _approval_field_read(name) for name in TABLE}

    assert reads == {name: "secret" if secret else "plain" for name, secret in TABLE.items()}


async def test_find_elements_withholds_a_value_by_the_rule(tmp_path: Path) -> None:
    names = list(TABLE)
    gateway = _gateway_for(tmp_path, [_element(value=VALUE, field={**PLAIN_FIELD, "name": name}) for name in names])

    result = await gateway._find_elements(FindElementsInput(session_id="s1", selector="input"))

    withheld = {name: found["value"] is None for name, found in zip(names, result["elements"], strict=True)}
    assert withheld == TABLE


@pytest.mark.parametrize("name", SECRET_NAMES)
def test_headers_hide_every_name_the_rule_reads_as_secret(name: str) -> None:
    # Playwright hands the network inspector a request's header names lowercased.
    header = name.lower()
    masked, _ = _mask_sensitive_headers({header: VALUE})

    assert masked[header] == "[MASKED]"


@pytest.mark.parametrize("name", SECRET_NAMES + CASE_SPLIT_NAMES)
def test_url_previews_hide_every_name_the_rule_reads_as_secret(name: str) -> None:
    # A query keeps its names as written.
    assert VALUE not in redacted_url(f"https://h.example/?{urllib.parse.quote(name, safe='')}={VALUE}")


# The words the headers and the URL previews hide by lists of their own, which the rule does not hold: kept.
@pytest.mark.parametrize("name", ["key", "session", "sessionid", "auth", "authorization", "signature", "credential"])
def test_headers_and_url_previews_keep_hiding_the_words_of_their_own_lists(name: str) -> None:
    masked, _ = _mask_sensitive_headers({name: VALUE})

    assert masked[name] == "[MASKED]"
    assert redacted_url(f"https://h.example/?{name}={VALUE}") == f"https://h.example/?{name}=<redacted>"


def test_a_url_preview_keeps_hiding_the_whole_name_samlresponse_and_a_code() -> None:
    for name in ("SAMLResponse", "code", "sid", "ticket", "jwt", "sig"):
        assert redacted_url(f"https://h.example/?{name}={VALUE}") == f"https://h.example/?{name}=<redacted>", name


# ── The hint that lets a body be read for secret names ─────────────────────


def _hint_spellings(name: str) -> list[str]:
    return [name, name.upper(), name.lower(), f"user[{name}]", f"a_{name}_b", f"{name}2", f"x.{name}"]


@pytest.mark.parametrize("name", SECRET_NAMES + CASE_SPLIT_NAMES)
def test_the_hint_admits_every_word(name: str) -> None:
    # A body's name of up to 256 characters without a hint is not asked of the rule, so every such spelling the rule
    # reads as secret must hold one; a hint that fell behind the rule's words would let those values through.
    for spelling in _hint_spellings(name):
        if names_a_secret(spelling):
            assert holds_a_secret_name_hint(spelling), spelling
            assert _form_body(spelling, SPACED_VALUE) and _json_body(spelling, SPACED_VALUE), spelling


@pytest.mark.parametrize("name", ["one-time", "one_time", "oneTime", "2fa", "2_FA", "cc number", "CardNumber"])
def test_the_hint_admits_a_pair_whatever_stands_between_its_words(name: str) -> None:
    assert names_a_secret(name)
    assert holds_a_secret_name_hint(name)
    assert _form_body(name, SPACED_VALUE) and _json_body(name, SPACED_VALUE)


def test_the_hint_is_built_from_every_list_the_rule_reads() -> None:
    # One name for each entry of each list a name reads as secret by, asked of the hint and read where the hint gates
    # it, a body's scrub, under a value no free-text pattern takes: a list the hint was not built from leaves a body
    # holding only its words unread.
    names = [
        *(f"x{word}x" for word in pii_secret_fields._RUN_TOGETHER_WORDS),
        *(f"x_{word}" for word in sorted(pii_secret_fields._WHOLE_WORDS)),
        *(f"{first}_{second}" for first, second in pii_secret_fields._SECRET_PAIRS),
        *(f"webhook_{key}" for key in sorted(pii_secret_fields._KEYS)),
    ]

    unread = [
        name
        for name in names
        if not (
            names_a_secret(name)
            and holds_a_secret_name_hint(name)
            and _form_body(name, SPACED_VALUE)
            and _json_body(name, SPACED_VALUE)
        )
    ]

    assert unread == []


# ── Record keys as written ─────────────────────────────────────────────────


def test_restricted_receipt_and_trace_withhold_camel_case_secret_keys() -> None:
    # The record rule lowercased a key and looked for fragments in it (`api_key`, `api-key`), which `apiKey` lowercased
    # does not hold, and had no `passwd` at all.
    record = {"apiKey": "k-1", "passwd": "p-1", "cardNumber": "4111", "note": "kept"}

    traced = _redact_sensitive(record, strings=None)
    receipt = WitnessPolicyEngine.redact_target(record, evidence_mode="restricted")

    for kept in (traced, receipt):
        assert kept == {"apiKey": "[REDACTED]", "passwd": "[REDACTED]", "cardNumber": "[REDACTED]", "note": "kept"}


# The record rule found `secret`, `token` and `api_key` anywhere in a key, so it withheld these whole.
PLURAL_KEYS = {
    "secrets": {"db": "hunter2zz"},
    "client_secrets": ["cs-opaque-77"],
    "access_tokens": ["opaque9x8q"],
    "api_keys": {"stripe": "k-123abcq"},
    "api_keyid": "AKID-opaque-1",
    "refreshTokens": ["rt-opaque-5"],
}


@pytest.mark.parametrize("key", list(PLURAL_KEYS))
def test_the_run_trace_and_a_restricted_receipt_withhold_a_value_under_a_plural_key(key: str) -> None:
    record = {key: PLURAL_KEYS[key], "note": "kept"}

    traced = _redact_sensitive(record)
    receipt = WitnessPolicyEngine.redact_target(record, evidence_mode="restricted", scrubber=PiiScrubber())

    for kept in (traced, receipt):
        assert kept == {key: "[REDACTED]", "note": "kept"}


# Listed names as a record's keys: a count of tokens, a name of a tokenizer, ordinary words and a cursor.
LISTED_RECORD_KEYS = ["tokens", "max_tokens", "maxOutputTokens", "TOTAL_TOKENS", "tokenizer_name", "footprint",
                      "secretary", "next_page_token"]  # fmt: skip


def _records(record: dict) -> list[dict]:
    traced = _redact_sensitive(record)
    receipt = WitnessPolicyEngine.redact_target(record, evidence_mode="restricted", scrubber=PiiScrubber())
    return [traced, receipt]


@pytest.mark.parametrize("value", [0, COUNT, 1.5], ids=repr)
def test_a_record_keeps_a_number_under_a_listed_name(value: float) -> None:
    record = {**dict.fromkeys(LISTED_RECORD_KEYS, value), "note": "kept"}

    assert _records(record) == [record, record]


@pytest.mark.parametrize(
    "value", [{"github": "ghp-opaque-1"}, ["opaque-2"], "opaque-3", str(COUNT), True, None], ids=repr
)
def test_a_record_withholds_anything_but_a_number_under_a_listed_name(value: object) -> None:
    # A listed name is a count of tokens or an ordinary word as the rule reads a name; what a record holds under it is
    # kept only when it is the count it names.
    record = {**dict.fromkeys(LISTED_RECORD_KEYS, value), "note": "kept"}
    withheld = {**dict.fromkeys(LISTED_RECORD_KEYS, "[REDACTED]"), "note": "kept"}

    assert _records(record) == [withheld, withheld]


# ── A field's attributes, each read on its own ─────────────────────────────


def test_autocomplete_tokens_and_attributes_are_read_one_by_one() -> None:
    # Autocomplete was secret only as one of three whole values, so `billing cc-csc` was not; and the attributes were
    # joined into one string, so a name `phone` beside an id `time` read as "one time".
    assert not actions._reads_not_secret({**PLAIN_FIELD, "autocomplete": "billing cc-csc"})
    assert not actions._reads_not_secret({**PLAIN_FIELD, "autocomplete": "section-a one-time-code"})
    assert actions._reads_not_secret({**PLAIN_FIELD, "name": "phone", "id": "time"})
    assert actions._reads_not_secret({**PLAIN_FIELD, "placeholder": "Your one", "aria-label": "time slot"})


def test_a_key_other_than_the_fields_attributes_is_not_read() -> None:
    # Only the attributes the rule names are read: another key in the same answer (a kind, a flag) is no name.
    assert actions._reads_not_secret({**PLAIN_FIELD, "kind": "password", "role": "token"})


@pytest.mark.parametrize(
    "name", ["email_verification", "verification_code", "Verification code", "emailVerification", "verificationcode"]
)
def test_verification_names_still_read_secret(name: str) -> None:
    assert not actions._reads_not_secret({**PLAIN_FIELD, "name": name})
    assert _form_body(name) and _json_body(name)
    assert _trace_key(name) and _receipt_key(name)


# ── The raw CDP read ───────────────────────────────────────────────────────


def test_a_raw_dom_read_asks_the_rule_only_of_a_node_it_could_blank(monkeypatch: pytest.MonkeyPatch) -> None:
    # What the read blanks is a node's value attribute and the text of its user-agent shadow root; a node with neither
    # has nothing to blank, and a page's tree is mostly such nodes.
    asked: set[str] = set()

    def rule(name: str) -> bool:
        asked.add(name)
        return False

    monkeypatch.setattr(pii_secret_fields, "names_a_secret", rule)
    user_agent_root = {"shadowRootType": "user-agent", "children": [{"nodeValue": "typed"}]}
    nodes = [
        {"attributes": ["id", "nothing", "name", "nothing-either"]},
        {"attributes": ["id", "a-value", "VALUE", "x"]},
        {"attributes": ["id", "typed-into"], "shadowRoots": [user_agent_root]},
        {"attributes": ["id", "an-open-root"], "shadowRoots": [{"shadowRootType": "open", "children": []}]},
    ]

    _blank_typed_passwords({"root": {"children": nodes}})

    assert asked == {"a-value", "typed-into"}


@pytest.mark.parametrize(
    "attributes",
    [["name", "cvv", "NAME", "city"], ["name", "city", "NAME", "cvv"], ["name", "city", "name", "cvv"]],
    ids=["first", "second", "second, the same name"],
)
def test_a_raw_dom_read_reads_each_attribute_a_node_holds_twice(attributes: list[str]) -> None:
    # An XML document can hold one name twice, in two cases, and CDP lists an attribute of a namespace of its own by
    # its name alone: each is read, whichever of them names the secret.
    node = {"attributes": [*attributes, "value", VALUE]}

    _blank_typed_passwords(node)

    assert VALUE not in node["attributes"]


# ── Cost: a long name is not read ──────────────────────────────────────────

ONE_MB = 1 << 20
# A page chooses its fields' attributes, and they reach the rule whole: words that hold a secret word run together,
# ordinary words that hold its letters, segments, and a pair's first word before a long run of punctuation.
LONG_NAMES = {
    "tokenis": "tokenis" * (ONE_MB // 7),
    "secretar": "secretar" * (ONE_MB // 8),
    "ordinary words": "tokenizersecretarypotpourrifootprint" * (ONE_MB // 36),
    "a.": "a." * (ONE_MB // 2),
    "one, dashes, x": "one" + "-" * ONE_MB + "x",
    "security, underscores": "security" + "_" * ONE_MB,
}
# A name over 256 characters is answered without being read, in under a millisecond here; the rule that read each
# took 0.2 to 3 s, `a.` the slowest: a runner hundreds of times slower stays inside the budget, and that read is over it.
LONG_NAME_BUDGET_SECONDS = 0.5


@pytest.mark.parametrize("shape", list(LONG_NAMES))
def test_a_megabyte_name_reads_as_secret_without_being_read(shape: str) -> None:
    name = LONG_NAMES[shape]

    started = time.perf_counter()
    read = names_a_secret(name)
    elapsed = time.perf_counter() - started

    assert elapsed < LONG_NAME_BUDGET_SECONDS, f"{shape!r}, {len(name)} chars, took {elapsed:.2f}s"
    assert read is True


@pytest.mark.parametrize("length", [257, 300, 5000])
def test_a_name_past_the_bound_reads_as_secret_through_every_caller(length: int) -> None:
    # A body and a query asked the rule only of a name that held one of its words, so there such a name kept its value.
    name = "x" * length

    assert {caller: hides(name) for caller, hides in CALLERS.items()} == dict.fromkeys(CALLERS, True)


def test_a_name_within_the_bound_that_holds_no_word_of_the_rules_reads_plain_through_every_caller() -> None:
    name = "x" * 256

    assert {caller: hides(name) for caller, hides in CALLERS.items()} == dict.fromkeys(CALLERS, False)


# A body of every pair's first word, each before a long run of punctuation that does not end in its second word.
_RUN = ONE_MB // len(pii_secret_fields._SECRET_PAIRS)
HINT_BODY = "".join(f"{first}{'-' * _RUN}x" for first, _second in pii_secret_fields._SECRET_PAIRS)
# The suite's bound for a linear read of a megabyte; the hint took 0.02 s here.
HINT_BUDGET_SECONDS = 5


def test_the_hint_reads_a_megabyte_of_long_runs_of_punctuation_in_linear_time() -> None:
    started = time.perf_counter()
    held = holds_a_secret_name_hint(HINT_BODY)
    elapsed = time.perf_counter() - started

    assert elapsed < HINT_BUDGET_SECONDS, f"{len(HINT_BODY)} chars took {elapsed:.2f}s"
    assert held is False
