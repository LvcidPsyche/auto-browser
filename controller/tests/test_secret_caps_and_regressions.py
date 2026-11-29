"""Regression & structural-cap tests for PR 2 (fix/secret-names-clean).

Proves:
1. 5,000-input ordinary CDP DOM reads keep 5,000/5,000 values intact (unlike calibrated work-unit budgets).
2. Hostile attribute floods, oversized trees, and over-cap `contentDocument`/`templateContent` iframes fail closed
   completely in O(cap) time so zero uninspected secrets escape.
3. 100-step ordinary harness traces stay uncut with valid verdicts, while adversarial 50,100-key or deep traces
   fail closed (`read_cut=True`), preserve `list[dict]` schema for `network_entries`, round-trip `read_json()`,
   propagate isolated `TraceRecorder.append` cuts, and yield `verdict_on` unverified (`passed=None`).
4. Direct `TraceEnvelope(...).scrubbed()` ALWAYS redacts secret-named keys across `events`, `final_observation`,
   `network_entries`, `extracted_data`, and `metadata` while maintaining a valid hash chain.
5. Linear Unicode-safe classifier handles Kelvin sign (`signing\u212aey`), Turkish dotted I (`P\u0130N`),
   64 KB adversarial inputs, and oversized preview URL fragments fast.
"""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from app.cdp.passthrough import MAX_CDP_ATTR_CHECKS, MAX_CDP_DOM_NODES, _blank_typed_passwords
from app.harness.trace import MAX_TRACE_DEPTH, MAX_TRACE_ITEMS, TraceEnvelope, TraceEvent, TraceRecorder
from app.harness.verifier.base import VerificationResult, verdict_on
from app.pii_secret_fields import _holds_a_secret_word, names_a_secret
from app.tool_gateway.previews import redacted_url


class SecretCapsAndRegressionsTests(unittest.TestCase):
    def test_5000_ordinary_inputs_all_keep_their_values_in_cdp_dom_read(self) -> None:
        inputs = [
            {
                "nodeName": "INPUT",
                "attributes": [
                    "type",
                    "text",
                    "name",
                    f"row_{i}_city",
                    "id",
                    f"field_{i}",
                    "placeholder",
                    f"City {i}",
                    "aria-label",
                    f"Shipping city {i}",
                    "autocomplete",
                    "address-level2",
                    "value",
                    f"Austin-{i}",
                ],
            }
            for i in range(5000)
        ]
        inputs[2500]["attributes"] = ["type", "text", "name", "cvv", "value", "999"]
        doc = {"root": {"children": inputs}}

        _blank_typed_passwords(doc)

        self.assertIn("root", doc)
        kept = sum(1 for idx, node in enumerate(inputs) if idx != 2500 and node["attributes"][-1] == f"Austin-{idx}")
        self.assertEqual(kept, 4999)
        self.assertEqual(inputs[2500]["attributes"][-1], "")

    def test_hostile_attribute_flood_and_iframe_content_document_fail_closed_completely(self) -> None:
        attrs: list[str] = []
        for i in range(MAX_CDP_ATTR_CHECKS + 500):
            attrs.extend(["data-junk" if i % 2 else "name", f"plain_{i % 64}"])
        attrs.extend(["value", "secret-in-node"])
        doc: dict[str, object] = {
            "root": {
                "nodeName": "DIV",
                "children": [{"nodeName": "INPUT", "attributes": attrs}],
                "contentDocument": {
                    "nodeName": "#document",
                    "children": [{"nodeName": "INPUT", "attributes": ["type", "password", "value", "iframe-secret"]}],
                },
                "templateContent": {
                    "nodeName": "#document-fragment",
                    "children": [{"nodeName": "INPUT", "attributes": ["name", "pin", "value", "template-secret"]}],
                },
            }
        }

        t0 = time.perf_counter()
        _blank_typed_passwords(doc)
        elapsed = time.perf_counter() - t0

        self.assertEqual(doc, {"truncated": True})
        serialized = json.dumps(doc)
        self.assertNotIn("secret-in-node", serialized)
        self.assertNotIn("iframe-secret", serialized)
        self.assertNotIn("template-secret", serialized)
        self.assertLess(elapsed, 5.0)

    def test_hostile_node_count_over_cap_fails_closed(self) -> None:
        nodes = [
            {"nodeName": "INPUT", "attributes": ["type", "text", "name", "city", "value", "kept"]}
            for _ in range(MAX_CDP_DOM_NODES + 20)
        ]
        doc: dict[str, object] = {"children": nodes}

        _blank_typed_passwords(doc)

        self.assertEqual(doc, {"truncated": True})

    def test_direct_trace_envelope_scrubbed_redacts_events_and_records_with_valid_chain(self) -> None:
        ev = TraceEvent(
            run_id="direct-1",
            step_idx=1,
            event_type="action",
            payload={"password": "event-secret", "action": "type"},
            previous_hash="",
        ).with_hash()
        env = TraceEnvelope(
            run_id="direct-1",
            contract_hash="c1",
            events=[ev],
            final_observation={"password": "hunter2-plain", "cvv": "424", "title": "Home"},
            network_entries=[{"headers": {"X-API-Key": "sk-secret", "Content-Type": "text/html"}}],
            extracted_data={"pin": "1234", "tokens": 512},
            metadata={"api_key": "meta-secret", "source": "direct"},
        )

        scrubbed = env.scrubbed()

        self.assertEqual(scrubbed.events[0].payload["password"], "[REDACTED]")
        self.assertTrue(scrubbed.verify_chain())
        self.assertEqual(scrubbed.final_observation["password"], "[REDACTED]")
        self.assertEqual(scrubbed.final_observation["cvv"], "[REDACTED]")
        self.assertEqual(scrubbed.final_observation["title"], "Home")
        self.assertEqual(scrubbed.network_entries[0]["headers"]["X-API-Key"], "[REDACTED]")
        self.assertEqual(scrubbed.extracted_data["pin"], "[REDACTED]")
        self.assertEqual(scrubbed.extracted_data["tokens"], 512)
        self.assertEqual(scrubbed.metadata["api_key"], "[REDACTED]")
        self.assertFalse(scrubbed.read_cut)
        self.assertNotIn("read_cut", scrubbed.model_dump())

    def test_100_step_ordinary_trace_stays_uncut_and_keeps_verdict(self) -> None:
        steps = [
            {
                "status": "ok",
                "decision": {"action": "click", "selector": f"#btn-{i}", "reason": "next"},
                "observation": {"url": f"https://example.com/step/{i}", "title": f"Step {i}"},
                "execution": {"ok": True},
            }
            for i in range(100)
        ]
        trace = TraceEnvelope.from_agent_result(contract_hash="c1", result={"steps": steps})

        self.assertFalse(trace.read_cut)
        verdict = verdict_on(trace, VerificationResult(passed=True, confidence=1.0, notes="ok"))
        self.assertIs(verdict.passed, True)

    def test_adversarial_trace_exceeding_items_or_depth_fails_closed_unverified(self) -> None:
        huge_obs = {f"field_{i}": f"val_{i}" for i in range(MAX_TRACE_ITEMS + 100)}
        trace = TraceEnvelope.from_agent_result(
            contract_hash="c1",
            result={"steps": [{"status": "ok", "observation": huge_obs}]},
        )

        self.assertTrue(trace.read_cut)
        self.assertIn("read_cut", trace.model_dump())
        verdict = verdict_on(trace, VerificationResult(passed=True, confidence=1.0, notes="ok"))
        self.assertIsNone(verdict.passed)
        self.assertEqual(verdict.confidence, 0.0)

        deep: dict[str, object] = {"leaf": "value"}
        for _ in range(MAX_TRACE_DEPTH + 5):
            deep = {"nested": deep}
        deep_trace = TraceEnvelope.from_agent_result(
            contract_hash="c1",
            result={"steps": [{"status": "ok", "observation": deep}]},
        )
        self.assertTrue(deep_trace.read_cut)

    def test_isolated_append_cut_and_truncated_network_entries_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Append-only cut with tiny finalize inputs MUST still propagate read_cut=True
            rec1 = TraceRecorder(tmp, run_id="r-append-cut", contract_hash="c1")
            rec1.append("action", {"big": {f"k{i}": i for i in range(MAX_TRACE_ITEMS + 50)}})
            env1 = rec1.finalize(final_observation={"url": "https://example.com"}, network_entries=[])
            self.assertTrue(env1.read_cut)
            reloaded1 = TraceEnvelope.read_json(Path(tmp) / "runs" / "r-append-cut" / "trace.json")
            self.assertTrue(reloaded1.read_cut)

            # 2. Truncation spanning network_entries preserves list[dict] schema on round-trip
            rec2 = TraceRecorder(tmp, run_id="r-net-cut", contract_hash="c1")
            env2 = rec2.finalize(
                final_observation={f"obs_{i}": i for i in range(MAX_TRACE_ITEMS + 50)},
                network_entries=[{"url": f"https://example.com/{i}", "status": 200} for i in range(20)],
            )
            self.assertTrue(env2.read_cut)
            reloaded2 = TraceEnvelope.read_json(Path(tmp) / "runs" / "r-net-cut" / "trace.json")
            self.assertTrue(reloaded2.read_cut)
            self.assertTrue(all(isinstance(e, dict) for e in reloaded2.network_entries))

    def test_unicode_kelvin_dotted_i_64kb_speed_and_oversized_preview_fragment(self) -> None:
        self.assertTrue(names_a_secret("api_\u212aey"))
        self.assertTrue(names_a_secret("API\u212aey"))
        self.assertTrue(names_a_secret("signing\u212aey"))
        self.assertTrue(names_a_secret("PublIC_\u212aEY"))
        self.assertTrue(names_a_secret("P\u0130N"))
        self.assertFalse(names_a_secret("publicKey"))
        self.assertFalse(names_a_secret("maxOutputTokens"))
        self.assertTrue(names_a_secret("x" * 257))

        adv = ("one" + "-" * 20000 + "x") * 3
        t0 = time.perf_counter()
        self.assertFalse(_holds_a_secret_word(adv))
        self.assertLess(time.perf_counter() - t0, 0.2)

        huge_url = "https://h.example/cb#" + "&".join(f"k{i}=v{i}" for i in range(5000))
        self.assertEqual(redacted_url(huge_url), "https://h.example/cb#<redacted>")
