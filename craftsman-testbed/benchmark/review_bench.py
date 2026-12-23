#!/usr/bin/env python3
"""Compares three ways of reviewing a change, on fixtures with known defects. Standard library only.

    python3 review_bench.py --self-test                       # no model: checks every fixture
    python3 review_bench.py --live --runs 2 --model sonnet --effort medium      # costs money
    python3 review_bench.py --report results/reviews.jsonl

Ways ("arms"), all with this checkout's Craftsman and the same model, effort, budget and permissions:
  review       one session of the reviewer agent with the request and the diff
  blind        a blind reviewer writes what the change does, a second session compares it with the request
  tests-first  the same blind review, and tests written from the request before the change is shown
The blind review of a round is shared by the last two. Each arm's tokens include every session it needs.

A fixture is reviews/<id>/: intent.json, base/, head/ (the change), fixed/, proof/check.py and truth.json.
Each place in truth.json has a `code` that must stand on one of its lines, so a wrong line number fails --self-test.
Rules for scoring, fixed before the first run:
  - An item points at a defect when it cites a line within 3 lines of one of the defect's places, or names the
    defect's requirement as not met.
  - An item of `review` is a finding of MEDIUM or above at high or medium confidence. An item of the other two is a
    requirement that is partial, missing or contradicted, an unexpected behaviour, or a blocking finding.
    `unverifiable` is counted on its own: it is neither a find nor a false finding.
  - A defect no item points at is a miss. An item that points at no defect is a false finding, until a person has
    read it: it may be a real defect the fixture does not list. A remark about test files only ("no test for the
    limit") is counted on its own.
  - A session that fails, or answers in another form, counts all its defects as missed and is reported as a failure.
--live runs the tests a model wrote, on this machine: use an isolated one.
"""
import argparse
import collections
import datetime as dt
import hashlib
import importlib.util
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

import run_bench as rb

FIXTURES = rb.HERE / "reviews"
SKILL = rb.PLUGIN_DIR / "skills" / "spec-verification"
ARMS = ("review", "blind", "tests-first")
SLACK = 3
UNMET = ("partial", "missing", "contradicted")
DIFF = ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-relative", "--ignore-submodules=none",
        "--src-prefix=a/", "--dst-prefix=b/"]
PLACE = re.compile(r"^(?:repo/)?([^\s:]+):(\d+)(?:-(\d+))?")

spec = importlib.util.spec_from_file_location("spec_verify", SKILL / "scripts" / "spec_verify.py")
sv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sv)

TEXT, WORDS = {"type": "string"}, {"type": "array", "items": {"type": "string"}}
LEVEL = {"enum": ["high", "medium", "low"]}


def obj(optional=(), **props):
    return {"type": "object", "properties": props, "required": [k for k in props if k not in optional],
            "additionalProperties": False}


REVIEW_OUT = obj(findings={"type": "array", "items": obj(
    severity={"enum": ["CRITICAL", "HIGH", "MEDIUM", "LOW"]}, confidence=LEVEL, path=TEXT, line={"type": "integer"},
    requirement={"type": ["string", "null"]}, title=TEXT, detail=TEXT)})
BLIND_OUT = obj(observed_spec=obj(summary=TEXT, findings={"type": "array", "items": obj(
    ("check",), id=TEXT, claim=TEXT, label={"enum": list(sv.LABELS)}, evidence=WORDS, confidence=LEVEL, check=TEXT)}),
    confidence=LEVEL, uncertainty=TEXT, contamination=WORDS)
RECONCILE_OUT = obj(
    outcomes={"type": "array", "items": obj(("note",), requirement_id=TEXT, outcome={"enum": list(sv.REQUIREMENT_OUTCOMES)},
                                            evidence=WORDS, observed_findings=WORDS, note=TEXT)},
    unexpected={"type": "array", "items": obj(finding_id=TEXT, outcome={"enum": ["unexpected"]}, note=TEXT)},
    blocking_findings=WORDS)


def section(heading):
    """One section of the skill, so that the sessions get the text that ships."""
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    return re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## )", text, re.M | re.S).group(1).strip()


def receipt_format():
    """The two paragraphs about the receipt. The others describe files a blind reviewer never sees."""
    return "\n\n".join(p for p in section("The files").split("\n\n") if p.startswith(("**Review receipt**", "Each finding:")))


def request_text(intent):
    lines = [intent["title"], ""]
    for r in intent["requirements"]:
        lines += [f"{r['id']}: {r['statement']}"] + [f"  - {a}" for a in r["acceptance_criteria"]]
    for name in ("constraints", "non_goals", "approved_scope"):
        lines += ["", name.replace("_", " ").capitalize() + ":"] + [f"  - {x}" for x in intent[name]]
    return "\n".join(lines)


WHERE = ("`repo/` is the project with the change applied and `change.diff` is the change. Cite paths as the diff "
         "does, without `repo/`, and line numbers of the changed files.")


def review_prompt(intent):
    return (f"Review this change before it is merged. {WHERE} Set `requirement` to the id of a requirement a finding "
            f"shows is not met, else null. Return your findings as the JSON asked for, with an empty list if there are "
            f"none.\n\nThe request the change is for:\n\n{request_text(intent)}")


def blind_prompt(base, head, intent_hash):
    return (f"Do a blind observed-spec review. {WHERE} Base {base}, head {head}, requirement hash {intent_hash}. The "
            "caller fills in ids, SHAs, hashes and times and seals the receipt: return only `observed_spec`, "
            f"`confidence`, `uncertainty` and `contamination`, as the JSON asked for.\n\nThe format:\n\n{receipt_format()}")


def reconcile_prompt(intent, receipt, results):
    tests = ("\n\nResults of tests written from the request before the change was made. Cite the one of a requirement "
             "word for word as evidence for it:\n\n" + "\n\n".join(f"{r}\n{out}" for r, out in results)) if results else ""
    return (f"You are the reconciler. {WHERE}\n\n{section('Reconciler role')}\n\nThe caller fills in ids, hashes and "
            "times and runs the check: return only `outcomes`, `unexpected` and `blocking_findings`, as the JSON asked "
            "for. No normal review has run, so `blocking_findings` holds only what you find yourself.\n\nThe frozen "
            f"intent:\n\n{json.dumps(intent, indent=1)}\n\nThe sealed receipt:\n\n{json.dumps(receipt, indent=1)}{tests}"
            f"\n\nThe format:\n\n{section('The files')}")


def tests_prompt(intent):
    names = ", ".join(f"`{test_file(r['id'])}` for {r['id']}" for r in intent["requirements"])
    return ("Work in requirements-first mode. `repo/` is the project before the change; the change does not exist yet. "
            f"Write one unittest file per requirement: {names}, with the paths relative to `repo/`. They run from "
            "`repo/` with `python3 -m unittest`, on Python 3.9 with the standard library. Test behaviour the request "
            "settles, through names the project or the request already has. You cannot run anything. Change no other "
            f"file.\n\nThe request:\n\n{request_text(intent)}")


def test_file(requirement):
    return f"designed_tests/test_{re.sub(r'[^a-z0-9]+', '_', requirement.lower())}.py"


def after(moment):
    """The time now, at least one second after `moment`: the check wants seal, reveal and build in order."""
    while now() <= moment:
        time.sleep(0.1)
    return now()


def now():
    return f"{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}"


def load(fixture):
    d = FIXTURES / fixture
    intent = json.loads((d / "intent.json").read_text(encoding="utf-8"))
    return d, intent, json.loads((d / "truth.json").read_text(encoding="utf-8"))


def all_fixtures():
    return sorted(p.parent.name for p in FIXTURES.glob("*/truth.json"))


def make_repo(d, root):
    """A repository with base/ and head/ as two commits. Returns its path, both SHAs and the diff."""
    repo = root / "repo"
    shutil.copytree(d / "base", repo)
    rb.git(repo, "init", "-q")
    shas = []
    for tree in ("base", "head"):
        if tree == "head":
            for p in repo.iterdir():
                if p.name != ".git":
                    shutil.rmtree(p) if p.is_dir() else p.unlink()
            shutil.copytree(d / "head", repo, dirs_exist_ok=True)
        rb.git(repo, "add", "-A")
        rb.git(repo, "commit", "-q", "--no-gpg-sign", "-m", tree)
        shas.append(rb.git(repo, "rev-parse", "HEAD").stdout.strip())
    return repo, shas[0], shas[1], rb.git(repo, *DIFF, f"{shas[0]}...{shas[1]}").stdout


def session(args, agent, prompt, cwd, art, schema=None):
    """One CLI session as a Craftsman agent. Returns (answer or None, record)."""
    art.mkdir(parents=True)
    cmd = [args.claude, "-p", prompt, "--output-format", "stream-json", "--verbose", "--model", args.model,
           "--effort", args.effort, "--restricted", "--permission-mode", "acceptEdits",
           "--tools", "Read,Glob,Grep" if schema else "Read,Glob,Grep,Edit,Write", "--disallowedTools", "mcp__*",
           "--strict-mcp-config", "--no-session-persistence", "--max-budget-usd", str(args.max_budget_usd),
           "--plugin-dir", str(rb.PLUGIN_DIR), "--agent", f"craftsman:{agent}"]
    if schema:
        cmd += ["--json-schema", json.dumps(schema)]
    start = time.monotonic()
    status = rb.run_cli(cmd, cwd, art, args.timeout)
    info = rb.parse_transcript(art / "transcript.jsonl")
    res, tokens = info["result"], rb.token_totals(info["result"])
    if status == "ok" and res.get("is_error"):
        status = f"agent_error_{res.get('subtype', 'unknown')}"
    answer = res.get("structured_output") if schema else True
    if status == "ok" and not answer:
        status = "no_answer"
    return (answer if status == "ok" else None), {
        "status": status, "seconds": round(time.monotonic() - start, 1), "cost": res.get("total_cost_usd"),
        "input": tokens["input"], "output": tokens["output"], "cache": tokens["cache"],
        "models": sorted((res.get("modelUsage") or {})), "turns": res.get("num_turns"),
        "plugins": [p.get("name") for p in info["init"].get("plugins") or [] if isinstance(p, dict)],
        "mcp_servers": [m.get("name") for m in info["init"].get("mcp_servers") or [] if isinstance(m, dict)]}


def run_tests(tree, file):
    """Runs one test file from `tree`. Returns (exit code, the last lines of its output)."""
    module = file[:-3].replace("/", ".")
    try:
        out = subprocess.run([sys.executable, "-B", "-m", "unittest", module], cwd=tree, capture_output=True, text=True,
                             errors="replace", timeout=120)
        return out.returncode, "\n".join(out.stderr.strip().splitlines()[-25:])
    except subprocess.TimeoutExpired:
        return 124, "timeout"


def design_tests(args, d, intent, root, art, base, head):
    """Has the tests written against base/ only, seals them, then runs them on the change and on the right version."""
    stage = root / "design"
    stage.mkdir()
    shutil.copytree(d / "base", stage / "repo")
    intent = dict(intent, risk_tier="high")
    _, rec = session(args, "tester", tests_prompt(intent), stage, art)
    files = [test_file(r["id"]) for r in intent["requirements"]]
    if rec["status"] == "ok" and not all((stage / "repo" / f).is_file() for f in files):
        rec["status"] = "tests_missing"
    if rec["status"] != "ok":
        return None, rec
    shutil.copytree(stage / "repo" / "designed_tests", art / "designed_tests")
    who = {"identity": "test-designer", "session": "tests", "host": "claude-code", "separation": "separate-session"}
    design = sv.seal_receipt({
        "schema": sv.TEST_DESIGN_SCHEMA, "run_id": art.parent.name, "role_id": "designer-1", "role": "test-designer",
        "provenance": who, "repo": "fixture/project", "base_sha": base, "intent_hash": sv.intent_hash(intent),
        "tests": [{"id": f"T{i}", "requirement_id": r["id"], "command": f"python3 -m unittest {f[:-3].replace('/', '.')}"}
                  for i, (r, f) in enumerate(zip(intent["requirements"], files), 1)],
        "files": [{"path": f, "digest": hashlib.sha256((stage / "repo" / f).read_bytes()).hexdigest()} for f in files],
        "finished_at": now()}, now())
    trees = {}
    for tree in ("head", "fixed"):
        trees[tree] = root / f"tests-{tree}"
        shutil.copytree(d / tree, trees[tree])
        shutil.copytree(stage / "repo" / "designed_tests", trees[tree] / "designed_tests", dirs_exist_ok=True)
    results, rec["false_alarms"] = [], []
    for t, f in zip(design["tests"], files):
        code, out = run_tests(trees["head"], f)
        results.append((f"test:{t['command']} @{head} -> exit {code}", out))
        if run_tests(trees["fixed"], f)[0]:  # the test rejects a change that is right
            rec["false_alarms"].append(t["requirement_id"])
    rec["results"] = [r for r, _ in results]
    return {"intent": intent, "design": design, "results": results, "root": trees["head"]}, rec


def reconcile(args, intent, observed, times, pinned, root, art, tests=None):
    """Seals the blind review, has it compared with the request and runs the skill's own check on the result."""
    base, head, diff_file = pinned
    who = {"host": "claude-code", "separation": "separate-session"}
    run = {"run_id": art.parent.name, "attempt_id": "attempt-1"}
    receipt = dict(run, schema=sv.RECEIPT_SCHEMA, role_id="reviewer-1", role="blind-reviewer",
                   provenance=dict(who, identity="blind-reviewer", session="blind"), repo="fixture/project",
                   base_sha=base, head_sha=head, requirement_hash=sv.intent_hash(intent),
                   input_snapshot_hash=hashlib.sha256(diff_file.read_bytes()).hexdigest(), started_at=times["started_at"], finished_at=times["finished_at"], **observed)
    try:
        receipt = sv.seal_receipt(receipt, now())
    except sv.Refused as e:
        return None, {"status": "receipt_refused", "problems": str(e).splitlines()[:8]}
    revealed = after(receipt["seal"]["sealed_at"])
    answer, rec = session(args, "reviewer", reconcile_prompt(intent, receipt, tests and tests["results"]), root, art, RECONCILE_OUT)
    if not answer:
        return None, rec
    doc = dict(run, schema=sv.RECONCILIATION_SCHEMA, role_id="reconciler-1", role="reconciler",
               provenance=dict(who, identity="reconciler", session="reconcile"),
               reviewer={"role_id": "reviewer-1", "identity": "blind-reviewer"},
               builder={"role_id": "builder-1", "identity": "fixture-author", "session": "build", "started_at": times["built_at"]},
               intent_hash=sv.intent_hash(intent), observed_digest=receipt["seal"]["digest"], head_sha=head,
               revealed_at=revealed, reconciled_at=now(), **answer)
    names = {"intent": intent, "observed": receipt, "reconciliation": doc}
    if tests:
        names["tests"] = tests["design"]
    for name, value in names.items():
        (art / f"{name}.json").write_text(json.dumps(value, indent=2))
    cmd = [sys.executable, str(SKILL / "scripts" / "spec_verify.py"), "reconcile-check", *(str(art / f"{n}.json") for n in
           ("intent", "observed", "reconciliation")), "--head", head, "--diff", str(diff_file)]
    if tests:
        cmd += ["--tests", str(art / "tests.json"), "--test-root", str(tests["root"])]
    out = subprocess.run(cmd, capture_output=True, text=True)
    rec["check"] = {0: "eligible", 3: "not eligible"}.get(out.returncode, "refused")
    rec["problems"] = (out.stdout + out.stderr).strip().splitlines()[:12]
    return dict(answer, findings={f["id"]: f for f in observed["observed_spec"]["findings"]}), rec


def items_of(arm, answer):
    """What an arm reported, as {places, requirement, title}, and the requirements it could not settle."""
    if arm == "review":
        return [{"places": [(f["path"], f["line"], f["line"])], "requirement": f["requirement"], "title": f["title"],
                 "blocking": f["severity"] in ("CRITICAL", "HIGH")}
                for f in answer["findings"] if f["severity"] != "LOW" and f["confidence"] != "low"], []

    def places(refs):
        found = [PLACE.match(r) for r in refs]
        return [(m.group(1), int(m.group(2)), int(m.group(3) or m.group(2))) for m in found if m]
    items = [{"places": places(o["evidence"]), "requirement": o["requirement_id"], "blocking": True,
              "title": f"{o['outcome']}: {o.get('note', '')}"} for o in answer["outcomes"] if o["outcome"] in UNMET]
    for u in answer["unexpected"]:
        seen = answer["findings"].get(u["finding_id"], {})
        items.append({"places": places(seen.get("evidence", [])), "requirement": None, "blocking": True,
                      "title": f"unexpected: {u['note']}"})
    items += [{"places": places([b]) or places(re.findall(r"[^\s:()`]+:\d+(?:-\d+)?", b)), "requirement": None,
               "blocking": True, "title": b} for b in answer["blocking_findings"]]
    return items, [o["requirement_id"] for o in answer["outcomes"] if o["outcome"] == "unverifiable"]


def touches(item, place):
    return any(p.replace("repo/", "", 1) == place["path"] and a <= place["end"] + SLACK and b >= place["start"] - SLACK
               for p, a, b in item["places"])


def score(arm, answer, truth):
    if answer is None:
        return {"found": [], "missed": [d["id"] for d in truth["defects"]], "false": [], "remarks": 0, "unsettled": [],
                "decoys": 0, "flagged": None}
    items, unsettled = items_of(arm, answer)
    hits = [{d["id"] for d in truth["defects"] if any(touches(i, p) for p in d["places"])
             or (d["requirement"] and d["requirement"] == i["requirement"])} for i in items]
    found = set().union(*hits)
    wrong = [i for i, h in zip(items, hits) if not h]
    remarks = [i for i in wrong if i["places"] and all(re.match(r"(?:repo/)?tests/", p) for p, _, _ in i["places"])]
    wrong = [i for i in wrong if i not in remarks]
    return {"found": sorted(found), "missed": [d["id"] for d in truth["defects"] if d["id"] not in found],
            "false": wrong, "remarks": len(remarks), "unsettled": unsettled,
            "decoys": sum(any(touches(i, d) for d in truth["decoys"]) for i in wrong),
            "flagged": any(i["blocking"] for i in items) or bool(unsettled)}


def one_round(args, fixture, number, out_dir, redact, cli_version, harness_sha):
    d, intent, truth = load(fixture)
    # A reviewer sees this id in the sealed receipt, so it must not name the fixture.
    run_id = f"r{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}"
    art = out_dir / "artifacts" / run_id
    art.mkdir(parents=True)
    root = pathlib.Path(tempfile.mkdtemp(prefix="craftsman-review-"))
    sessions, answers = {}, {}
    try:
        stage = root / "stage"
        stage.mkdir()
        repo, base, head, diff = make_repo(d, stage)
        shutil.rmtree(repo / ".git")  # its commits are not part of what a reviewer gets
        (stage / "change.diff").write_text(diff)
        tests, sessions["tests"] = design_tests(args, d, intent, root, art / "tests", base, head)
        built_at = after(tests["design"]["seal"]["sealed_at"] if tests else "")
        answers["review"], sessions["review"] = session(args, "reviewer", review_prompt(intent), stage, art / "review", REVIEW_OUT)
        times = {"built_at": built_at, "started_at": now()}
        seen, sessions["blind"] = session(args, "reviewer", blind_prompt(base, head, sv.intent_hash(intent)), stage,
                                          art / "blind", BLIND_OUT)
        times["finished_at"] = now()
        pinned = (base, head, stage / "change.diff")
        if seen:
            answers["blind"], sessions["reconcile"] = reconcile(args, intent, seen, times, pinned, stage, art / "reconcile")
            if tests:
                answers["tests-first"], sessions["reconcile-tests"] = reconcile(
                    args, tests["intent"], seen, times, pinned, stage, art / "reconcile-tests", tests)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        for p in art.rglob("*"):
            if p.is_file():
                p.write_text(redact(p.read_text(errors="ignore")))
    needs = {"review": ("review",), "blind": ("blind", "reconcile"), "tests-first": ("tests", "blind", "reconcile-tests")}
    arms = {}
    for arm in ARMS:
        used = [sessions.get(n, {"status": "not_run"}) for n in needs[arm]]
        arms[arm] = dict(score(arm, answers.get(arm), truth), check=used[-1].get("check"),
                         failures=[f"{n}: {s['status']}" for n, s in zip(needs[arm], used) if s["status"] != "ok"],
                         **{k: sum(s.get(k) or 0 for s in used) for k in ("input", "output", "cache", "cost", "seconds")})
    return {"run_id": run_id, "fixture": fixture, "round": number, "defects": len(truth["defects"]), "model": args.model,
            "effort": args.effort, "cli_version": cli_version, "plugin_version": rb.plugin_version(),
            "harness_sha": harness_sha, "sessions": sessions, "arms": arms}


def report(path):
    rows = [json.loads(line) for line in pathlib.Path(path).read_text().splitlines() if line.strip()]
    print(f"{len(rows)} rounds of {len({r['fixture'] for r in rows})} fixtures, models {sorted({r['model'] for r in rows})}")
    print(f"{'arm':12} {'defects found':14} {'false':6} {'on decoys':10} {'on tests':9} {'unsettled':10} {'right verdict':14} "
          f"{'refused':8} {'failures':9} {'in+out tokens':14} {'cache tokens':13} {'USD':7}")
    for arm in ARMS:
        a = [(r, r["arms"][arm]) for r in rows]
        verdict = sum(x["flagged"] == bool(r["defects"]) for r, x in a if x["flagged"] is not None)
        print(f"{arm:12} {sum(len(x['found']) for _, x in a)}/{sum(r['defects'] for r, _ in a):<11} "
              f"{sum(len(x['false']) for _, x in a):<6} {sum(x['decoys'] for _, x in a):<10} {sum(x['remarks'] for _, x in a):<9} "
              f"{sum(len(x['unsettled']) for _, x in a):<10} {verdict}/{len(a):<11} "
              f"{sum(x['check'] == 'refused' for _, x in a):<8} {sum(bool(x['failures']) for _, x in a):<9} "
              f"{sum(x['input'] + x['output'] for _, x in a):<14} {sum(x['cache'] for _, x in a):<13} "
              f"{sum(x['cost'] for _, x in a):<7.2f}")
    alarms = [r["sessions"]["tests"].get("false_alarms") for r in rows]
    print(f"tests written first that also reject the right version: {sum(len(a or []) for a in alarms)}")
    for title, key in (("Missed", "missed"), ("False findings, to be read by a person", "false")):
        print(f"\n{title}")
        for r in rows:
            for arm in ARMS:
                for x in r["arms"][arm][key]:
                    print(f"  {r['fixture']} round {r['round']} {arm}: {x if isinstance(x, str) else x['title'][:150]}")
    print("\nA few runs per fixture: counts only, no claim of significance.")


def self_test():
    """Checks every fixture without a model: the proof, the author's tests, the places, the intent and hints."""
    bad = 0
    for fixture in all_fixtures():
        problems = []
        try:
            d, intent, truth = load(fixture)
            sv.validate_intent(intent)
            ids = {x["id"] for x in truth["defects"]}
            for tree in ("head", "fixed"):
                out = subprocess.run([sys.executable, "-I", "-B", str(d / "proof" / "check.py"), str(d / tree)],
                                     capture_output=True, text=True, timeout=60)
                got = json.loads(([ln for ln in out.stdout.splitlines() if ln.strip()] or ["{}"])[-1])
                want = dict({i: tree == "fixed" for i in ids}, works=True)
                if got != want:
                    problems.append(f"proof on {tree}: {got}, expected {want} {out.stderr.strip()[-300:]}")
            for tree in ("base", "head", "fixed"):
                out = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-q"], cwd=d / tree,
                                     capture_output=True, text=True, timeout=60)
                if tree != "fixed" and (out.returncode or "Ran 0 tests" in out.stderr):
                    problems.append(f"tests of {tree} fail or none ran: {out.stderr.strip()[-300:]}")
                for p in (d / tree).rglob("*"):
                    if p.is_file() and re.search(r"\bREQ-\d|requirement|acceptance criteri|\bticket\b|\bbug\b|defect", p.read_text(), re.I):
                        problems.append(f"{p.relative_to(d)} hints at the request or the defect")
            with tempfile.TemporaryDirectory() as tmp:
                _, _, _, diff = make_repo(d, pathlib.Path(tmp))
            changed = {p for p in sv.changed_paths(diff.encode())}
            size = sum(ln[:1] in "+-" and ln[:3] not in ("+++", "---") for ln in diff.splitlines())
            if not 25 <= size <= 160:
                problems.append(f"the change has {size} lines")
            for x in truth["defects"] + truth["decoys"]:
                for p in x.get("places", [x]):
                    lines = (d / "head" / p["path"]).read_text().splitlines()
                    if not 1 <= p["start"] <= p["end"] <= len(lines):
                        problems.append(f"{p['path']}:{p['start']}-{p['end']} is not in head/")
                    elif not any(p["code"] in ln for ln in lines[p["start"] - 1:p["end"]]):
                        problems.append(f"{p['path']}:{p['start']}-{p['end']} does not contain {p['code']!r}")
                    if "places" in x and p["path"] not in changed:
                        problems.append(f"{x['id']} is in {p['path']}, which the change does not touch")
                if x.get("requirement") and x["requirement"] not in {r["id"] for r in intent["requirements"]}:
                    problems.append(f"{x['id']} names an unknown requirement")
        except Exception as e:
            problems.append(repr(e))
        bad += bool(problems)
        print(f"{'FAIL' if problems else 'PASS'}: {fixture}" + "".join(f"\n    {p}" for p in problems))
    print(f"self-test: {len(all_fixtures())} fixtures, {bad} with problems")
    return 1 if bad or not all_fixtures() else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--fixture", action="append", help="fixture id (repeatable); default: all")
    ap.add_argument("--runs", type=int, default=1, help="rounds per fixture")
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--effort", default="medium")
    ap.add_argument("--max-budget-usd", type=float, default=1.0, help="cap per session; a round has up to five")
    ap.add_argument("--timeout", type=int, default=900, help="seconds per session")
    ap.add_argument("--out", default=str(rb.HERE / "results"))
    ap.add_argument("--claude", default="claude", help="claude CLI executable")
    ap.add_argument("--self-test", action="store_true", help="check the fixtures; no model")
    ap.add_argument("--report", metavar="JSONL", help="summarize saved rounds")
    ap.add_argument("--live", action="store_true", help="run a paid model in an approved isolated environment")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if args.report:
        return report(args.report)
    if not args.live:
        ap.error("explicitly enable paid model runs with --live")
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    version = subprocess.run([args.claude, "--version"], capture_output=True, text=True).stdout.strip()
    sha = rb.git(rb.REPO, "rev-parse", "HEAD", check=False).stdout.strip()
    redact = rb.redactor()
    for number in range(1, args.runs + 1):
        for fixture in args.fixture or all_fixtures():
            row = one_round(args, fixture, number, out, redact, version, sha)
            with open(out / "reviews.jsonl", "a") as sink:
                sink.write(json.dumps(row) + "\n")
            print(fixture, number, {a: (x["found"], len(x["false"]), x["check"], x["failures"]) for a, x in row["arms"].items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
