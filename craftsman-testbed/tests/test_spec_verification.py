#!/usr/bin/env python3
"""Offline fixture tests for the opt-in spec-verification skill and scripts/spec_verify.py.

    python3 craftsman-testbed/tests/test_spec_verification.py

Stdlib only, no model, no network. Fixtures live in craftsman-testbed/spec-verification/; every
variant is written to a temp directory. The script is the deterministic part of the workflow; the
text checks pin the rules the skill, agents and commands hand to the model, and that the default
review and pipeline stay unchanged.
"""
import copy
import datetime
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "craftsman-plugin"
SCRIPT = PLUGIN / "scripts" / "spec_verify.py"
SKILL = PLUGIN / "skills" / "spec-verification" / "SKILL.md"
FIXTURES = ROOT / "craftsman-testbed" / "spec-verification"
HEAD = "9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a07"
SEALED_AT = "2026-01-10T10:21:00Z"

sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPT.parent))
import spec_verify  # noqa: E402


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def flat(path):
    return " ".join(path.read_text(encoding="utf-8").split())


def apply(doc, ops):
    for op in ops or []:
        *parents, last = op["path"]
        target = doc
        for key in parents:
            target = target[key]
        if op["op"] == "set":
            target[last] = op["value"]
        elif op["op"] == "delete":
            del target[last]
        elif op["op"] == "append":
            target[last].append(op["value"])
        else:
            raise ValueError(op)
    return doc


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        path = self.dir / name
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return str(path)

    def cli(self, *args):
        out = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True)
        return out.returncode, out.stdout + out.stderr

    def reconcile(self, intent, observed, rec, head=HEAD):
        args = ["reconcile-check", self.write("intent.json", intent), self.write("observed.json", observed),
                self.write("rec.json", rec)]
        if head is not None:
            args += ["--head", head]
        return self.cli(*args)


class HappyPath(Case):
    def test_fixture_seal_is_reproducible(self):
        sealed = spec_verify.seal_receipt(fixture("observed.json"), sealed_at=SEALED_AT)
        self.assertEqual(sealed, fixture("observed.sealed.json"))

    def test_fixture_hashes_line_up(self):
        h = spec_verify.intent_hash(fixture("intent.json"))
        self.assertEqual(fixture("observed.json")["requirement_hash"], h)
        self.assertEqual(fixture("reconciliation.json")["intent_hash"], h)
        self.assertEqual(fixture("reconciliation.json")["observed_digest"],
                         fixture("observed.sealed.json")["seal"]["digest"])

    def test_eligible(self):
        code, out = self.cli("reconcile-check", str(FIXTURES / "intent.json"), str(FIXTURES / "observed.sealed.json"),
                             str(FIXTURES / "reconciliation.json"), "--head", HEAD)
        self.assertEqual(code, 0, out)
        self.assertIn("OUTCOME REQ-1 matched", out)
        self.assertIn("OUTCOME REQ-2 matched", out)
        self.assertIn("ELIGIBILITY eligible", out)
        self.assertIn("INDEPENDENCE simulated: one session, prompt-level separation only; not independent", out)
        self.assertIn("CONTAMINATION 1 recorded", out)
        self.assertIn("never marks Done, merges, deploys or activates", out)

    def test_separate_sessions_are_labelled_as_claimed(self):
        rec = fixture("reconciliation.json")
        rec["provenance"].update(session="session-2", separation="separate-session")
        code, out = self.reconcile(fixture("intent.json"), fixture("observed.sealed.json"), rec)
        self.assertEqual(code, 0, out)
        self.assertIn("claimed separate-session (self-reported, not verified)", out)

    def test_eligibility_is_not_a_confidence_average(self):
        observed = fixture("observed.json")
        for f in observed["observed_spec"]["findings"]:
            f["confidence"] = "high"
        observed["confidence"] = "high"
        rec = fixture("reconciliation.json")
        rec["outcomes"][1]["outcome"] = "partial"
        sealed = spec_verify.seal_receipt(observed, sealed_at=SEALED_AT)
        rec["observed_digest"] = sealed["seal"]["digest"]
        code, out = self.reconcile(fixture("intent.json"), sealed, rec)
        self.assertEqual(code, 3, out)
        self.assertIn("REASON REQ-2 is partial", out)


class SameParty(unittest.TestCase):
    def test_different_names_stay_different(self):
        for other in ("reviewer-agent-b", "reviewer-agent-a2", "reviewer agent a", "revieweragent-a", "reviewer-agent-\u0430"):
            self.assertFalse(spec_verify.same_party("reviewer-agent-a", other), other)
        self.assertFalse(spec_verify.same_party("code reviewer", "codereviewer"))

    def test_names_that_read_the_same_are_one_party(self):
        for other in ("REVIEWER\u2011AGENT-A", "reviewer\u2053agent-a", "reviewer\u2e5dagent-a", "reviewer-agent-a\ufff0"):
            self.assertTrue(spec_verify.same_party("reviewer-agent-a", other), ascii(other))
        self.assertTrue(spec_verify.same_party("code reviewer", "code\t reviewer\n"))


class NegativeFixtures(Case):
    def test_every_negative_case(self):
        cases = fixture("negative-cases.json")["cases"]
        self.assertGreaterEqual(len(cases), 25)
        for case in cases:
            with self.subTest(case=case["name"]):
                intent = apply(fixture("intent.json"), case.get("intent"))
                observed = apply(fixture("observed.json"), case.get("observed"))
                rec = apply(fixture("reconciliation.json"), case.get("reconciliation"))
                resync = case.get("resync", True)
                if resync:
                    observed["requirement_hash"] = spec_verify.intent_hash(intent)
                    rec["intent_hash"] = spec_verify.intent_hash(intent)
                if not case.get("unsealed"):
                    observed = spec_verify.seal_receipt(observed, sealed_at=SEALED_AT)
                    if resync:
                        rec["observed_digest"] = observed["seal"]["digest"]
                    apply(observed, case.get("sealed"))
                code, out = self.reconcile(intent, observed, rec, head=case.get("head", HEAD))
                self.assertEqual(code, case["exit"], out)
                self.assertIn(case["expect"], out)
                self.assertNotIn("ELIGIBILITY eligible", out)


class ScriptCommands(Case):
    def test_hash_intent_is_stable_and_ignores_the_stored_hash(self):
        intent = fixture("intent.json")
        code, out = self.cli("hash-intent", self.write("i.json", intent))
        self.assertEqual(code, 0, out)
        frozen = dict(intent, intent_hash=out.strip())
        code2, out2 = self.cli("hash-intent", self.write("i2.json", frozen))
        self.assertEqual((code2, out2.strip()), (0, out.strip()))
        reordered = json.loads(json.dumps(intent), object_pairs_hook=lambda kv: dict(reversed(kv)))
        self.assertEqual(spec_verify.intent_hash(reordered), out.strip())

    def test_a_changed_ticket_gives_a_new_hash(self):
        intent = fixture("intent.json")
        changed = copy.deepcopy(intent)
        changed["requirements"][1]["acceptance_criteria"].append("Tabs are quoted too")
        self.assertNotEqual(spec_verify.intent_hash(intent), spec_verify.intent_hash(changed))

    def test_validate_intent_refuses(self):
        bad = {
            "unknown field": lambda i: i.update(owner="me"),
            "missing field": lambda i: i.pop("non_goals"),
            "duplicate id": lambda i: i["requirements"].append(copy.deepcopy(i["requirements"][0])),
            "no acceptance criteria": lambda i: i["requirements"][0].update(acceptance_criteria=[]),
            "bad tier": lambda i: i.update(risk_tier="critical"),
            "absolute scope": lambda i: i.update(approved_scope=["/etc/"]),
            "no requirements": lambda i: i.update(requirements=[]),
        }
        for name, mutate in bad.items():
            with self.subTest(name):
                intent = fixture("intent.json")
                mutate(intent)
                code, out = self.cli("validate-intent", self.write("i.json", intent))
                self.assertEqual(code, 2, out)
                self.assertIn("REFUSED", out)

    def test_validate_receipt_refuses(self):
        bad = {
            "short sha": lambda r: r.update(head_sha="9a8b7c6"),
            "upper-case sha": lambda r: r.update(head_sha=HEAD.upper()),
            "same base and head": lambda r: r.update(base_sha=r["head_sha"]),
            "finished before started": lambda r: r.update(finished_at="2026-01-10T09:00:00Z"),
            "local time": lambda r: r.update(started_at="2026-01-10 10:00"),
            "evidence without a line": lambda r: r["observed_spec"]["findings"][0].update(evidence=["src/a.py"]),
            "absolute evidence path": lambda r: r["observed_spec"]["findings"][0].update(evidence=["/src/a.py:3"]),
            "runtime without a result": lambda r: r["observed_spec"]["findings"][0].update(evidence=["runtime:make test"]),
            "observed without evidence": lambda r: r["observed_spec"]["findings"][0].update(evidence=[]),
            "unknown without a check": lambda r: r["observed_spec"]["findings"][3].pop("check"),
            "label outside the vocabulary": lambda r: r["observed_spec"]["findings"][0].update(label="guessed"),
            "wrong role": lambda r: r.update(role="reviewer"),
            "bad requirement hash": lambda r: r.update(requirement_hash="REQ-1,REQ-2"),
            "unknown provenance field": lambda r: r["provenance"].update(model="x"),
            "bad separation": lambda r: r["provenance"].update(separation="independent"),
            "duplicate finding id": lambda r: r["observed_spec"]["findings"].append(
                copy.deepcopy(r["observed_spec"]["findings"][0])),
        }
        for name, mutate in bad.items():
            with self.subTest(name):
                receipt = fixture("observed.json")
                mutate(receipt)
                code, out = self.cli("validate-receipt", self.write("r.json", receipt))
                self.assertEqual(code, 2, out)
                self.assertIn("REFUSED", out)

    def test_seal_writes_once_and_never_reseals(self):
        src = self.write("observed.json", fixture("observed.json"))
        target = self.dir / "sealed.json"
        code, out = self.cli("seal", src, "--out", str(target))
        self.assertEqual(code, 0, out)
        sealed = json.loads(target.read_text(encoding="utf-8"))
        when = datetime.datetime.strptime(sealed["seal"]["sealed_at"], "%Y-%m-%dT%H:%M:%SZ")
        self.assertLess(abs((datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - when).total_seconds()), 300)
        self.assertEqual(self.cli("validate-receipt", str(target))[0], 0)
        code, out = self.cli("seal", src, "--out", str(target))
        self.assertEqual(code, 2, out)
        self.assertIn("never overwrites", out)
        code, out = self.cli("seal", str(target))
        self.assertEqual(code, 2, out)
        self.assertIn("already sealed", out)

    def test_seal_to_stdout(self):
        code, out = self.cli("seal", self.write("observed.json", fixture("observed.json")))
        self.assertEqual(code, 0, out)
        self.assertIn('"seal"', out)

    def test_malformed_input_is_refused_not_crashed(self):
        with tempfile.TemporaryDirectory() as d:
            deep = Path(d) / "deep.json"
            deep.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
            dup = Path(d) / "dup.json"
            dup.write_text('{"schema": "a", "schema": "b"}', encoding="utf-8")
            for path in (deep, dup):
                code, out = self.cli("validate-intent", str(path))
                self.assertEqual(code, 2, out)
                self.assertIn("REFUSED", out)

    def test_unreadable_input_is_refused(self):
        bad = self.dir / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        for cmd in ("validate-intent", "validate-receipt", "hash-intent"):
            self.assertEqual(self.cli(cmd, str(bad))[0], 2)
        self.assertEqual(self.cli("validate-intent", str(self.dir / "missing.json"))[0], 2)

    def test_stdlib_only_and_no_side_effects(self):
        source = SCRIPT.read_text(encoding="utf-8")
        imports = set(re.findall(r"^(?:import|from) (\w+)", source, re.M))
        self.assertLessEqual(imports, {"argparse", "datetime", "hashlib", "json", "re", "sys", "pathlib",
                                       "unicodedata"})
        for word in ("subprocess", "urllib", "socket", "os.system", "http"):
            self.assertNotIn(word, source)


class DocsKeepDefaults(unittest.TestCase):
    def test_skill_frontmatter_and_staged_workflow(self):
        text = SKILL.read_text(encoding="utf-8")
        meta = re.match(r"---\nname: (.*)\ndescription: (.*)\n---\n", text)
        self.assertIsNotNone(meta)
        self.assertEqual(meta.group(1), "spec-verification")
        body = " ".join(text.split())
        for phrase in ("opt-in", "hypothesis", "never replaces", "Freeze intent", "Seal", "Reveal", "Reconcile",
                       "sealed requirements-first test design", "No silent downgrade",
                       "At most two repairs per gate", "identical head or report is not progress",
                       "re-authoriz", "never marks Done, merges, deploys, spends or activates",
                       "observed", "inferred", "unknown"):
            self.assertIn(phrase, body)

    def test_skill_states_the_one_session_limit_and_threat_model(self):
        body = " ".join(SKILL.read_text(encoding="utf-8").split())
        self.assertIn("a simulation, not independence", body)
        self.assertIn("record contamination rather than claim blindness", body)
        for threat in ("Contaminated context", "Malicious repository instructions", "Stale head",
                       "Forged reviewer identity", "Copied builder narrative", "ticket or PR metadata",
                       "Hidden test leakage", "Weak or misleading existing tests", "Unauthorized side effects"):
            self.assertIn(threat, body)

    def test_reviewer_and_tester_modes_are_opt_in(self):
        reviewer = flat(PLUGIN / "agents" / "reviewer.md")
        self.assertIn("## Blind mode (opt-in)", reviewer)
        self.assertIn("never fetch PR or ticket metadata", reviewer)
        self.assertIn("Without that request, review as above", reviewer)
        # the default reviewer contract is untouched
        for rule in ("BLOCKING: N", "## Severity definitions", "Report every finding you see"):
            self.assertIn(rule, reviewer)
        tester = flat(PLUGIN / "agents" / "tester.md")
        self.assertIn("## Requirements-first mode (opt-in)", tester)
        self.assertIn("without reading the candidate code", tester)
        self.assertIn("## Characterization mode", tester)

    def test_commands_default_to_legacy_behaviour(self):
        review = flat(PLUGIN / "commands" / "review.md")
        self.assertIn("--blind", review)
        self.assertIn("Without `--blind`", review)
        self.assertIn("Do not edit files", review)
        orchestrate = flat(PLUGIN / "commands" / "orchestrate.md")
        self.assertIn("--risk", orchestrate)
        self.assertIn("Without the flag, the pipeline is unchanged", orchestrate)
        self.assertIn("Repair at most twice per gate", orchestrate)
        orchestrator = flat(PLUGIN / "agents" / "orchestrator.md")
        self.assertIn("spec-verification", orchestrator)
        self.assertIn("only when the caller opted in", orchestrator)
        autopilot = flat(PLUGIN / "commands" / "autopilot.md")
        self.assertIn("spec-verification", autopilot)
        rules = flat(PLUGIN / "skills" / "autopilot-rules" / "SKILL.md")
        self.assertIn("A brief without a risk tier runs the normal pipeline", rules)

    def test_public_text_is_generic(self):
        paths = [SCRIPT, SKILL, *FIXTURES.glob("*.json"), Path(__file__)]
        for path in paths:
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertIsNone(re.search(r"\bUS-\d+\b", text))
                self.assertIsNone(re.search(r"(?:/Users/|/home/)[a-z]", text))


if __name__ == "__main__":
    unittest.main()
