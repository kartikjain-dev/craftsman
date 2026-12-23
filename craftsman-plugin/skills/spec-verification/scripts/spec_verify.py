#!/usr/bin/env python3
"""Spec verification checks for the opt-in `spec-verification` skill (standard library only).

    spec_verify.py hash-intent <intent.json>
    spec_verify.py validate-intent <intent.json>
    spec_verify.py validate-receipt <observed.json>
    spec_verify.py validate-tests <tests.json>
    spec_verify.py hash-input <change.diff>
    spec_verify.py seal <observed.json | tests.json> [--out <sealed.json>]
    spec_verify.py sealed-text <sealed.json>
    spec_verify.py reconcile-check <intent.json> <sealed-observed.json> <reconciliation.json>
        --head SHA --diff <change.diff> [--tests <sealed-tests.json> --test-root DIR]

A frozen intent manifest (what was asked), a sealed observed-spec receipt (what a blind reviewer
saw the code do) and a reconciliation (how the two compare) are checked against each other. Every
check fails closed (high risk adds a fourth file, the sealed test design): anything missing, unknown, stale, unsealed, tampered or leaked is refused.

Exit codes: 0 valid (and, for reconcile-check, eligible); 2 refused (invalid input or a failed
check); 3 reconcile-check passed its checks but the change is not eligible.

This script runs nothing, reads no network and writes only the file named by `seal --out`.
Every digest is 64 lowercase hex characters. A seal is the SHA-256 of the text `sealed-text` prints,
so anything that hashes that text gets the same digest.
Timestamps, identities and test results are self-reported by the agents that write the files: the checks catch
mistakes, stale evidence and careless copying, not a determined forger with write access.
"""
import argparse
import datetime
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

INTENT_SCHEMA = "craftsman.spec-intent.v1"
RECEIPT_SCHEMA = "craftsman.review-receipt.v1"
RECONCILIATION_SCHEMA = "craftsman.reconciliation.v1"
TEST_DESIGN_SCHEMA = "craftsman.test-design.v1"

RISK_TIERS = ("low", "medium", "high")
LABELS = ("observed", "inferred", "unknown")
CONFIDENCE = ("high", "medium", "low")
SEPARATION = ("simulated", "separate-session", "separate-host")
OUTCOMES = ("matched", "partial", "missing", "contradicted", "unexpected", "unverifiable")
REQUIREMENT_OUTCOMES = ("matched", "partial", "missing", "contradicted", "unverifiable")
NOT_ELIGIBLE_OUTCOMES = ("partial", "missing", "contradicted", "unverifiable")

ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,63}\Z")
SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
HASH_RE = re.compile(r"^[0-9a-f]{64}\Z")
TIME_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
# A result has its own entry: one written in the summary of another entry is never counted, so these forms of it are
# refused. Other prose about a run ("make test failed") is accepted and counts for nothing.
_ARROW = r"(?:->|=>|\u2192|\u21d2)"
# An arrow to an exit code.
_EXIT_IN_SUMMARY = _ARROW + r"\s*(?i:exit)(?:\s+(?i:code|status))?\s*[=:]?\s*[0-9]"
# "test:x" or "runtime:x", unless script, task, target or job follows it.
_REF_IN_SUMMARY = r"\b(?:runtime|test):(?!:)(?![\w.:-]*\w[`'\"]? (?:script|task|target|job)s?\b)\S"
# "test:" or "runtime:", however spaced or capitalised.
_REF_WORD = r"(?i:\b(?:runtime|test)\s*:)(?!:)"
# That before a commit or an arrow to failed or passed. "pass-through" and "fail-fast" are other words.
_RESULT_IN_SUMMARY = (_REF_WORD + r".*(?:@[0-9a-f]{40}|" + _ARROW
                      + r"\s*(?i:failure|fail(?:s|ed|ing)?|pass(?:es|ed|ing)?)(?!\w|-(?i:through|fast|safe|over)(?!\w)))")
_NO_RESULT = r"(?!.*" + _EXIT_IN_SUMMARY + r")(?!.*" + _REF_IN_SUMMARY + r")(?!.*" + _RESULT_IN_SUMMARY + r")"
_ANY_RESULT = re.compile("|".join((_EXIT_IN_SUMMARY, _REF_IN_SUMMARY, _RESULT_IN_SUMMARY)))
# A command may name a script such as "test:unit", so only results are refused in it.
_RESULT_IN_COMMAND = re.compile("|".join((_EXIT_IN_SUMMARY, _RESULT_IN_SUMMARY)))
# A test result with its commit, which a runtime: entry may not carry: after the commit, and any punctuation that
# closes what came before it, comes an arrow, a failure or an exit code. A commit named any other way is accepted.
_TEST_AT_COMMIT = re.compile(r"(?i:\btest\s*:)(?!:).*@[0-9a-f]{40}[0-9a-f]{0,24}[`'\"*_)\]}>.,:;\s]*(?:" + _ARROW
                             + r"|(?i:fail(?:s|ed|ing|ure)?)(?![\w-])"
                             r"|(?i:exit)(?:\s+(?i:code|status))?\s*[=:]?\s*[0-9])")
# A repository-relative path: no leading /, drive letter, backslash, "." or ".." segment, and not
# a runtime:/test: reference read as a path.
FILE_REF_RE = re.compile(r"^(?!/)(?![A-Za-z]:)(?!(?:runtime|test):)(?!(?:[^:]*/)?\.\.?(?:/|:))"
                         r"[^\s:\\]+:[1-9][0-9]*(?:-[1-9][0-9]*)?"
                         r"(?:: " + _NO_RESULT + r"\S.*)?\Z")
PATH_RE = re.compile(r"^(?!/)(?![A-Za-z]:)(?!(?:.*/)?\.\.?(?:/|\Z))[^\s\\]+\Z")
RUN_REF_RE = re.compile(r"^runtime:\S.*? -> \S.*\Z")
# A test result names the commit it ran on and its exit code. evidence_ref refuses a passing one whose command or
# summary holds another result, so a second one can't stand in for the first.
TEST_REF_RE = re.compile(r"^test:(\S(?:(?!-> exit ).)*) @([0-9a-f]{40}|[0-9a-f]{64}) -> exit ([0-9]{1,3})(?:: (\S.*))?\Z")
HUNK_RE = re.compile(rb"^@@ -[0-9]+(?:,([0-9]+))? \+[0-9]+(?:,([0-9]+))? @@")
DIFF_META = (b"index ", b"old mode ", b"new mode ", b"deleted file mode ", b"new file mode ", b"similarity index ",
             b"dissimilarity index ", b"copy from ", b"Binary files ")

# Each object: (required keys, optional keys). Anything else is refused.
INTENT_KEYS = ({"schema", "intent_id", "title", "requirements", "constraints", "non_goals",
                "approved_scope", "risk_tier"}, {"intent_hash"})
REQUIREMENT_KEYS = ({"id", "statement", "acceptance_criteria"}, set())
RECEIPT_KEYS = ({"schema", "run_id", "attempt_id", "role_id", "role", "provenance", "repo",
                 "base_sha", "head_sha", "requirement_hash", "input_snapshot_hash", "observed_spec",
                 "confidence", "uncertainty", "contamination", "started_at", "finished_at"}, {"seal"})
PROVENANCE_KEYS = ({"identity", "session", "host", "separation"}, set())
OBSERVED_KEYS = ({"summary", "findings"}, set())
FINDING_KEYS = ({"id", "claim", "label", "evidence", "confidence"}, {"check"})
SEAL_KEYS = ({"digest", "sealed_at"}, set())
RECONCILIATION_KEYS = ({"schema", "run_id", "attempt_id", "role_id", "role", "provenance", "reviewer", "builder",
                        "intent_hash", "observed_digest", "head_sha", "revealed_at", "reconciled_at",
                        "outcomes", "unexpected", "blocking_findings"}, set())
REVIEWER_REF_KEYS = ({"role_id", "identity"}, set())
BUILDER_KEYS = ({"role_id", "identity", "session", "started_at"}, set())
TEST_DESIGN_KEYS = ({"schema", "run_id", "role_id", "role", "provenance", "repo", "base_sha", "intent_hash", "tests",
                     "files", "finished_at"}, {"seal"})
TEST_KEYS = ({"id", "requirement_id", "command"}, set())
TEST_FILE_KEYS = ({"path", "digest"}, set())
OUTCOME_KEYS = ({"requirement_id", "outcome", "evidence", "observed_findings"}, {"note"})
UNEXPECTED_KEYS = ({"finding_id", "outcome", "note"}, set())

EVIDENCE_MAX_CHARS = 2000
LEAK_MIN_WORDS = 4  # shorter intent strings are too generic to call a match a leak


class Refused(Exception):
    """A check failed; the message says which and why."""


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def digest(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def _no_duplicate_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError(f"duplicate key {key!r}")
        seen[key] = value
    return seen


# Characters that show as nothing but are not in Unicode category Cf or Cc: joiners, fillers, variation selectors.
INVISIBLE_RE = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u2800\u3164\ufe00-\ufe0f\uffa0\ufff0-\ufff8"
                          "\U000e0000-\U000e0fff]")
DASHES = "\u02d7\u2043\u2053\u2212\u2796\u2e5d"  # dash look-alikes outside category Pd


def as_read(name):
    """A name as a person reads it: invisible characters dropped, compatibility forms and case folded, every dash "-"."""
    def visible(value):
        return "".join(c for c in value if (c.isspace() or unicodedata.category(c) not in ("Cf", "Cc"))
                       and not INVISIBLE_RE.match(c))
    # Invisible characters go first, because one before an accent keeps NFKC from composing the letter.
    value = unicodedata.normalize("NFKC", visible(unicodedata.normalize("NFKC", visible(name))).casefold())
    return " ".join("".join("-" if c in DASHES or unicodedata.category(c) == "Pd" else c for c in value).split())


def same_party(a, b):
    """Identities and sessions that differ only by case or surrounding space, or that read the same, are one party."""
    return a.strip().casefold() == b.strip().casefold() or as_read(a) == as_read(b)


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f, object_pairs_hook=_no_duplicate_keys)
    except (OSError, ValueError, RecursionError) as exc:
        raise Refused(f"{path}: cannot read JSON ({exc})")
    if not isinstance(data, dict):
        raise Refused(f"{path}: top level must be an object")
    return data


def keys(obj, spec, where):
    if not isinstance(obj, dict):
        raise Refused(f"{where}: must be an object")
    required, optional = spec
    missing = sorted(required - obj.keys())
    unknown = sorted(obj.keys() - required - optional)
    if missing:
        raise Refused(f"{where}: missing field(s) {', '.join(missing)}")
    if unknown:
        raise Refused(f"{where}: unknown field(s) {', '.join(unknown)}")


def text(value, where):
    if not isinstance(value, str) or not value.strip():
        raise Refused(f"{where}: must be a non-empty string")
    return value


def ident(value, where):
    if not isinstance(value, str) or not ID_RE.match(value):
        raise Refused(f"{where}: not a valid id ({value!r})")
    return value


def str_list(value, where, allow_empty=True):
    if not isinstance(value, list) or (not allow_empty and not value):
        raise Refused(f"{where}: must be a {'' if allow_empty else 'non-empty '}list")
    for i, item in enumerate(value):
        text(item, f"{where}[{i}]")
    return value


def choice(value, allowed, where):
    if value not in allowed:
        raise Refused(f"{where}: {value!r} is not one of {', '.join(allowed)}")
    return value


def sha(value, where):
    if not isinstance(value, str) or not SHA_RE.match(value):
        raise Refused(f"{where}: not a full lowercase commit SHA ({value!r})")
    return value


def hash_value(value, where):
    if not isinstance(value, str) or not HASH_RE.match(value):
        raise Refused(f"{where}: not a digest of 64 lowercase hex characters ({value!r})")
    return value


def timestamp(value, where):
    if not isinstance(value, str) or not TIME_RE.match(value):
        raise Refused(f"{where}: not a UTC timestamp like 2026-01-31T12:00:00Z ({value!r})")
    try:
        return datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise Refused(f"{where}: not a real date ({value!r})")


def evidence_ref(value, where):
    # The patterns above slow down with length; a long enough entry stalls the check.
    if isinstance(value, str) and len(value) > EVIDENCE_MAX_CHARS:
        raise Refused(f"{where}: evidence is longer than {EVIDENCE_MAX_CHARS} characters")
    if not isinstance(value, str) or not (FILE_REF_RE.match(value) or RUN_REF_RE.match(value) or TEST_REF_RE.match(value)):
        raise Refused(f"{where}: evidence must be 'path:line[: <summary>]', 'path:start-end[: <summary>]', 'runtime:<command> "
                      f"-> <result>' or 'test:<command> @<full SHA> -> exit <code>[: <summary>]', each result as its own entry, never in the "
                      f"summary of another ({value!r})")
    # A result is counted only as its own test: entry, so one written inside another entry could hide a failure.
    # A failed test may quote what it likes: it counts anyway.
    test = TEST_REF_RE.match(value)
    if test and int(test.group(3)) == 0:
        if _RESULT_IN_COMMAND.search(test.group(1)) or _ANY_RESULT.search(test.group(4) or ""):
            raise Refused(f"{where}: a passing test holds another result; give it its own entry ({value!r})")
    if RUN_REF_RE.match(value) and _TEST_AT_COMMIT.search(value):
        raise Refused(f"{where}: a runtime: entry holds a test result; give it its own test: entry ({value!r})")
    return value


def test_ref(value, head, where):
    """(command, exit code) of a test reference, or None for other evidence. A result from another commit is refused."""
    match = TEST_REF_RE.match(value)
    if not match:
        return None
    if match.group(2) != head:
        raise Refused(f"{where}: stale test result: it ran on {match.group(2)}, the evidence is for {head}")
    return match.group(1), int(match.group(3))


# --------------------------------------------------------------------------- the pinned diff

def _git_path(raw, prefix=b""):
    """A path as git prints it: optionally C-quoted, after an a/ or b/ prefix."""
    if raw.startswith(b'"') and raw.endswith(b'"') and len(raw) > 1:
        named = {b"a": 7, b"b": 8, b"t": 9, b"n": 10, b"v": 11, b"f": 12, b"r": 13, b'"': 34, b"\\": 92}
        raw = re.sub(rb'\\([0-7]{3}|[abtnvfr"\\])',
                     lambda m: bytes([named[m[1]] if m[1] in named else int(m[1], 8) & 255]), raw[1:-1])
    if not raw.startswith(prefix):
        raise Refused(f"diff: a path lacks the {prefix.decode()} prefix; write the diff with git's default prefixes")
    return raw[len(prefix):].decode("utf-8", "surrogateescape")


def changed_paths(data):
    """The paths a git diff changes. Hunks are counted out, so text inside the change can't name a file."""
    lines = data.split(b"\n")
    if lines[-1] == b"":
        lines.pop()
    if not lines or not lines[0].startswith(b"diff --git "):
        raise Refused("diff: must be the output of git diff, starting with 'diff --git'")
    paths, old, new = set(), 0, 0
    section = None  # where the current file's part starts, and how many paths were known then

    def named():
        if section and not section[1]:
            raise Refused(f"diff: the change at line {section[0]} names no file; use git's default prefixes")
    for number, line in enumerate(lines, 1):
        if line.startswith(b"\\ "):
            continue  # "No newline at end of file"
        if old or new:
            mark = line[:1]
            if mark not in (b" ", b"+", b"-"):
                raise Refused(f"diff: line {number} breaks a hunk")
            old -= mark != b"+"
            new -= mark != b"-"
            if old < 0 or new < 0:
                raise Refused(f"diff: line {number} breaks a hunk")
            continue
        hunk = HUNK_RE.match(line)
        if hunk:
            old, new = (1 if n is None else int(n) for n in hunk.groups())
        elif line.startswith(b"diff --git "):
            named()
            section = [number, False]
            rest = line[len(b"diff --git "):]
            half = len(rest) // 2
            left, right = rest[:half], rest[half + 1:]
            quote = b'"' if left.startswith(b'"') else b""
            if left.startswith(quote + b"a/") and right == quote + b"b/" + left[len(quote) + 2:]:
                section[1] = True
                paths.add(_git_path(left, b"a/"))  # the only line that names a mode-only or binary change
        elif line.startswith((b"--- ", b"+++ ")):
            name = line[4:].rstrip(b"\t")
            if name != b"/dev/null":
                section[1] = True
                paths.add(_git_path(name, b"a/" if line.startswith(b"-") else b"b/"))
        elif line.startswith((b"rename from ", b"rename to ", b"copy to ")):
            section[1] = True
            paths.add(_git_path(line.split(b" ", 2)[2]))
        elif not line.startswith(DIFF_META):
            raise Refused(f"diff: line {number} is not part of a plain git diff")
    if old or new:
        raise Refused("diff: ends inside a hunk")
    named()
    return paths


def read_bytes(path):
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise Refused(f"{path}: cannot read ({exc})")


# --------------------------------------------------------------------------- intent

def intent_body(intent):
    return {k: v for k, v in intent.items() if k != "intent_hash"}


def intent_hash(intent):
    return digest(intent_body(intent))


def validate_intent(intent, where="intent"):
    keys(intent, INTENT_KEYS, where)
    if intent["schema"] != INTENT_SCHEMA:
        raise Refused(f"{where}.schema: expected {INTENT_SCHEMA}")
    text(intent["intent_id"], f"{where}.intent_id")
    text(intent["title"], f"{where}.title")
    reqs = intent["requirements"]
    if not isinstance(reqs, list) or not reqs:
        raise Refused(f"{where}.requirements: must be a non-empty list")
    seen = set()
    for i, req in enumerate(reqs):
        w = f"{where}.requirements[{i}]"
        keys(req, REQUIREMENT_KEYS, w)
        rid = ident(req["id"], f"{w}.id")
        if rid in seen:
            raise Refused(f"{w}.id: duplicate requirement id {rid}")
        seen.add(rid)
        text(req["statement"], f"{w}.statement")
        str_list(req["acceptance_criteria"], f"{w}.acceptance_criteria", allow_empty=False)
    str_list(intent["constraints"], f"{where}.constraints")
    str_list(intent["non_goals"], f"{where}.non_goals")
    str_list(intent["approved_scope"], f"{where}.approved_scope", allow_empty=False)
    for i, prefix in enumerate(intent["approved_scope"]):
        if prefix.startswith("/") or ".." in prefix.split("/"):
            raise Refused(f"{where}.approved_scope[{i}]: must be a repository-relative path prefix")
    choice(intent["risk_tier"], RISK_TIERS, f"{where}.risk_tier")
    if "intent_hash" in intent:
        hash_value(intent["intent_hash"], f"{where}.intent_hash")
        if intent["intent_hash"] != intent_hash(intent):
            raise Refused(f"{where}.intent_hash: does not match the content; the intent changed after it was frozen")
    return intent


# --------------------------------------------------------------------------- receipt

def receipt_body(receipt):
    return {k: v for k, v in receipt.items() if k != "seal"}


def provenance(value, where):
    keys(value, PROVENANCE_KEYS, where)
    text(value["identity"], f"{where}.identity")
    text(value["session"], f"{where}.session")
    text(value["host"], f"{where}.host")
    choice(value["separation"], SEPARATION, f"{where}.separation")


def validate_receipt(receipt, where="receipt", require_seal=False):
    keys(receipt, RECEIPT_KEYS, where)
    if receipt["schema"] != RECEIPT_SCHEMA:
        raise Refused(f"{where}.schema: expected {RECEIPT_SCHEMA}")
    for field in ("run_id", "attempt_id", "role_id"):
        ident(receipt[field], f"{where}.{field}")
    if receipt["role"] != "blind-reviewer":
        raise Refused(f"{where}.role: an observed-spec receipt must come from role blind-reviewer")
    provenance(receipt["provenance"], f"{where}.provenance")
    text(receipt["repo"], f"{where}.repo")
    sha(receipt["base_sha"], f"{where}.base_sha")
    sha(receipt["head_sha"], f"{where}.head_sha")
    if receipt["base_sha"] == receipt["head_sha"]:
        raise Refused(f"{where}: base_sha equals head_sha; there is no change to review")
    hash_value(receipt["requirement_hash"], f"{where}.requirement_hash")
    hash_value(receipt["input_snapshot_hash"], f"{where}.input_snapshot_hash")
    choice(receipt["confidence"], CONFIDENCE, f"{where}.confidence")
    text(receipt["uncertainty"], f"{where}.uncertainty")
    str_list(receipt["contamination"], f"{where}.contamination")
    spec = receipt["observed_spec"]
    keys(spec, OBSERVED_KEYS, f"{where}.observed_spec")
    text(spec["summary"], f"{where}.observed_spec.summary")
    findings = spec["findings"]
    if not isinstance(findings, list) or not findings:
        raise Refused(f"{where}.observed_spec.findings: must be a non-empty list")
    seen = set()
    for i, f in enumerate(findings):
        w = f"{where}.observed_spec.findings[{i}]"
        keys(f, FINDING_KEYS, w)
        fid = ident(f["id"], f"{w}.id")
        if fid in seen:
            raise Refused(f"{w}.id: duplicate finding id {fid}")
        seen.add(fid)
        text(f["claim"], f"{w}.claim")
        label = choice(f["label"], LABELS, f"{w}.label")
        choice(f["confidence"], CONFIDENCE, f"{w}.confidence")
        if not isinstance(f["evidence"], list):
            raise Refused(f"{w}.evidence: must be a list")
        for j, ref in enumerate(f["evidence"]):
            test_ref(evidence_ref(ref, f"{w}.evidence[{j}]"), receipt["head_sha"], f"{w}.evidence[{j}]")
        if label in ("observed", "inferred") and not f["evidence"]:
            raise Refused(f"{w}: an {label} finding needs at least one evidence reference")
        if label == "unknown" and "check" not in f:
            raise Refused(f"{w}: an unknown finding needs a 'check' saying what would settle it")
        if "check" in f:
            text(f["check"], f"{w}.check")
    started = timestamp(receipt["started_at"], f"{where}.started_at")
    finished = timestamp(receipt["finished_at"], f"{where}.finished_at")
    if finished < started:
        raise Refused(f"{where}: finished_at is before started_at")
    check_seal(receipt, finished, "observed spec", where, require_seal)
    return receipt


def check_seal(doc, finished, what, where, required):
    if "seal" in doc:
        seal = doc["seal"]
        keys(seal, SEAL_KEYS, f"{where}.seal")
        hash_value(seal["digest"], f"{where}.seal.digest")
        sealed = timestamp(seal["sealed_at"], f"{where}.seal.sealed_at")
        if sealed < finished:
            raise Refused(f"{where}: sealed_at is before finished_at")
        if seal["digest"] != digest(receipt_body(doc)):
            raise Refused(f"{where}: seal digest does not match the content; the {what} was changed after sealing")
    elif required:
        raise Refused(f"{where}: the {what} is not sealed")


def validate_tests(design, where="tests", require_seal=False):
    """The test design: written from the intent alone, and sealed before anyone starts to build."""
    keys(design, TEST_DESIGN_KEYS, where)
    if design["schema"] != TEST_DESIGN_SCHEMA:
        raise Refused(f"{where}.schema: expected {TEST_DESIGN_SCHEMA}")
    for field in ("run_id", "role_id"):
        ident(design[field], f"{where}.{field}")
    if design["role"] != "test-designer":
        raise Refused(f"{where}.role: a test design must come from role test-designer")
    provenance(design["provenance"], f"{where}.provenance")
    text(design["repo"], f"{where}.repo")
    sha(design["base_sha"], f"{where}.base_sha")
    hash_value(design["intent_hash"], f"{where}.intent_hash")
    for field, spec, unique in (("tests", TEST_KEYS, "id"), ("files", TEST_FILE_KEYS, "path")):
        items = design[field]
        if not isinstance(items, list) or not items:
            raise Refused(f"{where}.{field}: must be a non-empty list")
        seen = set()
        for i, item in enumerate(items):
            w = f"{where}.{field}[{i}]"
            keys(item, spec, w)
            if field == "tests":
                ident(item["id"], f"{w}.id")
                text(item["requirement_id"], f"{w}.requirement_id")
                # The longest result this command can be cited with.
                ref = f"test:{text(item['command'], w + '.command')} @{'0' * 64} -> exit 255"
                match = TEST_REF_RE.match(ref) if len(ref) <= EVIDENCE_MAX_CHARS else None
                if not match or match.group(1) != item["command"] or _RESULT_IN_COMMAND.search(item["command"]):
                    raise Refused(f"{w}.command: cannot be cited as test evidence ({item['command']!r})")
            else:
                if not isinstance(item["path"], str) or not PATH_RE.match(item["path"]):
                    raise Refused(f"{w}.path: must be a repository-relative path ({item['path']!r})")
                hash_value(item["digest"], f"{w}.digest")
            if item[unique] in seen:
                raise Refused(f"{w}.{unique}: duplicate {item[unique]}")
            seen.add(item[unique])
    check_seal(design, timestamp(design["finished_at"], f"{where}.finished_at"), "test design", where, require_seal)
    return design


def seal_receipt(receipt, sealed_at=None):
    validate = validate_tests if receipt.get("schema") == TEST_DESIGN_SCHEMA else validate_receipt
    validate(receipt)
    if "seal" in receipt:
        raise Refused("already sealed; a sealed file is never re-sealed")
    if sealed_at is None:
        sealed_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sealed = dict(receipt)
    sealed["seal"] = {"digest": digest(receipt_body(receipt)), "sealed_at": sealed_at}
    return validate(sealed, require_seal=True)


# --------------------------------------------------------------------------- leakage

def normalize(value):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", value.lower()).split())


def strings(obj, skip=()):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k not in skip:
                yield from strings(v, skip)
    elif isinstance(obj, list):
        for v in obj:
            yield from strings(v, skip)
    elif isinstance(obj, str):
        yield obj


def leakage(intent, receipt):
    """Requirement ids, the ticket id and requirement wording found in the blind receipt."""
    found = []
    tokens = [r["id"] for r in intent["requirements"]] + [intent["intent_id"]]
    phrases = [intent["title"]]
    for r in intent["requirements"]:
        phrases += [r["statement"], *r["acceptance_criteria"]]
    phrases += intent["constraints"] + intent["non_goals"]
    phrases = [p for p in (normalize(p) for p in phrases) if len(p.split()) >= LEAK_MIN_WORDS]
    # requirement_hash is the opaque commitment the reviewer is allowed to hold.
    for s in strings(receipt, skip=("requirement_hash", "seal")):
        for tok in tokens:
            if re.search(r"(?<![A-Za-z0-9_-])" + re.escape(tok) + r"(?![A-Za-z0-9_-])", s, re.IGNORECASE):
                found.append(f"id {tok!r}")
        norm = normalize(s)
        for p in phrases:
            if p in norm:
                found.append(f"requirement text {p!r}")
    return sorted(set(found))


# --------------------------------------------------------------------------- reconcile

def in_scope(ref, scope):
    # runtime and test evidence carry no path
    return not FILE_REF_RE.match(ref) or path_in_scope(ref.split(":", 1)[0], scope)


def path_in_scope(path, scope):
    return any(path == p.rstrip("/") or path.startswith(p.rstrip("/") + "/") for p in scope)


def check_test_design(intent, receipt, rec, design, test_root):
    """High risk: the commands each requirement's sealed tests run. Refused unless sealed before the build."""
    if design is None:
        raise Refused("high risk needs the sealed test design (--tests)")
    validate_tests(design, "tests", require_seal=True)
    if design["intent_hash"] != intent_hash(intent):
        raise Refused("intent changed: the tests were designed from a different intent hash")
    for field in ("run_id", "repo", "base_sha"):
        if design[field] != receipt[field]:
            raise Refused(f"tests.{field} does not match the observed spec's")
    if not timestamp(design["seal"]["sealed_at"], "tests.seal.sealed_at") < timestamp(
            rec["builder"]["started_at"], "reconciliation.builder.started_at"):
        raise Refused("tests sealed after the build started: requirements-first tests are sealed before implementation")
    designer = design["provenance"]
    for who, identity, role_id in (("builder", rec["builder"]["identity"], rec["builder"]["role_id"]),
                                   ("blind reviewer", receipt["provenance"]["identity"], receipt["role_id"])):
        if same_party(designer["identity"], identity) or same_party(design["role_id"], role_id):
            raise Refused(f"same identity: the test designer must not be the {who}")
    commands = {r["id"]: [] for r in intent["requirements"]}
    for t in design["tests"]:
        if t["requirement_id"] not in commands:
            raise Refused(f"tests: {t['id']} names {t['requirement_id']!r}, which is not a requirement in the intent")
        commands[t["requirement_id"]].append(t["command"])
    untested = [rid for rid, c in commands.items() if not c]
    if untested:
        raise Refused("requirement(s) without a designed test: " + ", ".join(untested))
    if test_root is not None:
        if not test_root:
            raise Refused("--test-root is empty")
        root = Path(test_root).resolve()
        for f in design["files"]:
            path = (root / f["path"]).resolve()
            if root not in path.parents:
                raise Refused(f"tests: {f['path']} leaves the test root")
            if hashlib.sha256(read_bytes(path)).hexdigest() != f["digest"]:
                raise Refused(f"tests: {f['path']} changed after the test design was sealed")
    return commands


def reconcile(intent, receipt, rec, head=None, diff=None, tests=None, test_root=None):
    """Return (report lines, eligible). Raises Refused on any failed check."""
    validate_intent(intent)
    validate_receipt(receipt, "observed", require_seal=True)
    keys(rec, RECONCILIATION_KEYS, "reconciliation")
    if rec["schema"] != RECONCILIATION_SCHEMA:
        raise Refused(f"reconciliation.schema: expected {RECONCILIATION_SCHEMA}")
    for field in ("run_id", "attempt_id", "role_id"):
        ident(rec[field], f"reconciliation.{field}")
    if rec["role"] != "reconciler":
        raise Refused("reconciliation.role: must be reconciler")
    provenance(rec["provenance"], "reconciliation.provenance")
    keys(rec["reviewer"], REVIEWER_REF_KEYS, "reconciliation.reviewer")
    keys(rec["builder"], BUILDER_KEYS, "reconciliation.builder")
    ident(rec["builder"]["role_id"], "reconciliation.builder.role_id")
    text(rec["builder"]["identity"], "reconciliation.builder.identity")
    text(rec["builder"]["session"], "reconciliation.builder.session")
    built = timestamp(rec["builder"]["started_at"], "reconciliation.builder.started_at")
    hash_value(rec["intent_hash"], "reconciliation.intent_hash")
    hash_value(rec["observed_digest"], "reconciliation.observed_digest")
    sha(rec["head_sha"], "reconciliation.head_sha")
    revealed = timestamp(rec["revealed_at"], "reconciliation.revealed_at")
    reconciled = timestamp(rec["reconciled_at"], "reconciliation.reconciled_at")

    # Same run, same attempt.
    for field in ("run_id", "attempt_id"):
        if rec[field] != receipt[field]:
            raise Refused(f"reconciliation.{field} {rec[field]!r} does not match the observed spec's {receipt[field]!r}")

    # Frozen intent: the hash the reviewer held and the hash the reconciler used must be today's.
    current = intent_hash(intent)
    if receipt["requirement_hash"] != current:
        raise Refused("intent changed: the observed spec was produced against a different intent hash; "
                      "re-authorize the new intent and review again")
    if rec["intent_hash"] != current:
        raise Refused("intent changed: the reconciliation names a different intent hash")

    # Pinned head.
    if receipt["head_sha"] != rec["head_sha"]:
        raise Refused("stale head: the observed spec and the reconciliation name different head SHAs")
    if head is not None:
        sha(head, "--head")
        if head != receipt["head_sha"]:
            raise Refused(f"stale head: evidence is for {receipt['head_sha']}, the branch is at {head}")

    # The exact diff the reviewer read.
    paths = None
    if diff is not None:
        if hashlib.sha256(diff).hexdigest() != receipt["input_snapshot_hash"]:
            raise Refused("input snapshot: the diff is not the one the blind reviewer read (input_snapshot_hash differs)")
        paths = changed_paths(diff)

    # Sealed before the reveal, and this exact sealed artifact.
    if rec["observed_digest"] != receipt["seal"]["digest"]:
        raise Refused("reconciliation.observed_digest does not match the sealed observed spec")
    sealed_at = timestamp(receipt["seal"]["sealed_at"], "observed.seal.sealed_at")
    if not sealed_at < revealed:
        raise Refused("sealed after reveal: the observed spec must be sealed before the requirements are revealed")
    if reconciled < revealed:
        raise Refused("reconciliation: reconciled_at is before revealed_at")

    # Identities.
    rp, cp = receipt["provenance"], rec["provenance"]
    if rec["reviewer"]["role_id"] != receipt["role_id"] or rec["reviewer"]["identity"] != rp["identity"]:
        raise Refused("forged reviewer identity: the reconciliation's reviewer does not match the sealed receipt")
    if same_party(cp["identity"], rp["identity"]) or same_party(rec["role_id"], receipt["role_id"]):
        raise Refused("same identity: the reconciler must not be the blind reviewer")
    bp = rec["builder"]
    for who, identity, role_id in (("blind reviewer", rp["identity"], receipt["role_id"]),
                                   ("reconciler", cp["identity"], rec["role_id"])):
        if same_party(bp["identity"], identity) or same_party(bp["role_id"], role_id):
            raise Refused(f"same identity: the builder must not be the {who}")
    if timestamp(receipt["started_at"], "observed.started_at") < built:
        raise Refused("the blind review started before the build did")

    # High risk: tests designed from the intent and sealed before the build.
    tier = intent["risk_tier"]
    if tier == "high":
        commands = check_test_design(intent, receipt, rec, tests, test_root)
    elif tests is not None or test_root is not None:
        raise Refused("--tests and --test-root belong to high risk; the intent says " + tier)

    parties = [(bp["session"], None), (rp["session"], rp["separation"]), (cp["session"], cp["separation"])]
    if tier == "high":
        parties.append((tests["provenance"]["session"], tests["provenance"]["separation"]))
    same_session = False
    for i, (session, separation) in enumerate(parties):
        for other_session, other_separation in parties[i + 1:]:
            if same_party(session, other_session):
                same_session = True
                if {separation, other_separation} - {None, "simulated"}:
                    raise Refused("one session claimed as independent: label separation 'simulated'")

    # Leakage into the blind receipt.
    leaks = leakage(intent, receipt)
    if leaks:
        raise Refused("leakage: the blind receipt contains " + "; ".join(leaks))

    findings = {f["id"]: f for f in receipt["observed_spec"]["findings"]}
    req_ids = [r["id"] for r in intent["requirements"]]
    scope = intent["approved_scope"]

    def in_diff(ref):
        return paths is None or not FILE_REF_RE.match(ref) or ref.split(":", 1)[0] in paths

    # Outcomes: one per requirement, each from the fixed vocabulary, with evidence where it matters.
    outcomes = rec["outcomes"]
    if not isinstance(outcomes, list):
        raise Refused("reconciliation.outcomes: must be a list")
    by_req, used = {}, set()
    for i, o in enumerate(outcomes):
        w = f"reconciliation.outcomes[{i}]"
        keys(o, OUTCOME_KEYS, w)
        rid = o["requirement_id"]
        if rid not in req_ids:
            raise Refused(f"{w}.requirement_id: {rid!r} is not a requirement in the intent")
        if rid in by_req:
            raise Refused(f"{w}: second outcome for {rid}")
        choice(o["outcome"], OUTCOMES, f"{w}.outcome")
        if o["outcome"] == "unexpected":
            raise Refused(f"{w}.outcome: 'unexpected' is for observed behaviour no requirement asked for; "
                          "list it under unexpected")
        if not isinstance(o["evidence"], list) or not isinstance(o["observed_findings"], list):
            raise Refused(f"{w}: evidence and observed_findings must be lists")
        results = {}
        for j, ref in enumerate(o["evidence"]):
            result = test_ref(evidence_ref(ref, f"{w}.evidence[{j}]"), receipt["head_sha"], f"{w}.evidence[{j}]")
            if result:
                results[result[0]] = max(result[1], results.get(result[0], 0))
        seen_results = {}
        for fid in o["observed_findings"]:
            if not isinstance(fid, str) or fid not in findings:
                raise Refused(f"{w}.observed_findings: {fid!r} is not a finding in the sealed observed spec")
            used.add(fid)
            for ref in findings[fid]["evidence"]:  # a failure the blind reviewer saw counts too
                result = test_ref(ref, receipt["head_sha"], f"{w}.observed_findings")
                if result:
                    seen_results[result[0]] = max(result[1], seen_results.get(result[0], 0))
        if "note" in o:
            text(o["note"], f"{w}.note")
        for ref in o["evidence"]:
            if not in_diff(ref):
                raise Refused(f"{w}: evidence {ref} is not in the pinned diff")
        if o["outcome"] in ("matched", "partial"):
            if not o["evidence"]:
                raise Refused(f"{w}: {o['outcome']} without evidence references")
            backing = [fid for fid in o["observed_findings"] if findings[fid]["label"] in ("observed", "inferred")]
            if not backing:
                raise Refused(f"{w}: {o['outcome']} must cite an observed or inferred finding from the sealed spec")
            for ref in o["evidence"]:
                if not in_scope(ref, scope):
                    raise Refused(f"{w}: evidence {ref} is outside the approved scope")
            if o["outcome"] == "matched" and any([*results.values(), *seen_results.values()]):
                raise Refused(f"{w}: matched, but a cited test failed")
            if tier == "high":
                if not set(commands[rid]) & results.keys():
                    raise Refused(f"{w}: high risk needs the result of a sealed requirements-first test")
                skipped = [c for c in commands[rid] if c not in results]
                if o["outcome"] == "matched" and skipped:
                    raise Refused(f"{w}: matched without the result of the sealed test {skipped[0]!r}")
        by_req[rid] = o
    missing = [rid for rid in req_ids if rid not in by_req]
    if missing:
        raise Refused("requirement(s) without an outcome: " + ", ".join(missing))

    # Unexpected: observed behaviour no requirement covers. Reported, never approved.
    unexpected = rec["unexpected"]
    if not isinstance(unexpected, list):
        raise Refused("reconciliation.unexpected: must be a list")
    flagged = set()
    for i, u in enumerate(unexpected):
        w = f"reconciliation.unexpected[{i}]"
        keys(u, UNEXPECTED_KEYS, w)
        if u["outcome"] != "unexpected":
            raise Refused(f"{w}.outcome: must be 'unexpected'")
        if not isinstance(u["finding_id"], str) or u["finding_id"] not in findings:
            raise Refused(f"{w}.finding_id: {u['finding_id']!r} is not a finding in the sealed observed spec")
        text(u["note"], f"{w}.note")
        flagged.add(u["finding_id"])
    unaccounted = sorted(set(findings) - used - flagged)
    if unaccounted:
        raise Refused("observed finding(s) neither mapped to a requirement nor listed as unexpected: "
                      + ", ".join(unaccounted))
    for fid, f in findings.items():
        for ref in f["evidence"]:
            if not in_diff(ref):
                raise Refused(f"finding {fid}: evidence {ref} is not in the pinned diff")
        outside = [ref for ref in f["evidence"] if not in_scope(ref, scope)]
        if outside and fid not in flagged:
            raise Refused(f"unexpected scope not reported: finding {fid} touches {outside[0]}, "
                          "outside the approved scope")

    reported = {ref.split(":", 1)[0] for fid in flagged for ref in findings[fid]["evidence"] if FILE_REF_RE.match(ref)}
    for path in sorted(paths or ()):
        if not path_in_scope(path, scope) and path not in reported:
            raise Refused(f"unexpected scope not reported: the change touches {path}, outside the approved scope, "
                          "and no unexpected finding cites it")

    str_list(rec["blocking_findings"], "reconciliation.blocking_findings")

    # Report and eligibility. Eligibility is a rule, never an average of confidences.
    lines = [f"INTENT {current} risk={tier}", f"HEAD {receipt['head_sha']}"
             + ("" if head else " (not pinned: pass --head)")]
    for rid in req_ids:
        lines.append(f"OUTCOME {rid} {by_req[rid]['outcome']}")
    for u in unexpected:
        lines.append(f"UNEXPECTED {u['finding_id']}: {u['note']} (reported, not approved)")
    for b in rec["blocking_findings"]:
        lines.append(f"BLOCKING {b}")
    if receipt["contamination"]:
        lines.append(f"CONTAMINATION {len(receipt['contamination'])} recorded: "
                     + "; ".join(receipt["contamination"]))
    lines.append("INDEPENDENCE " + ("simulated: one session, prompt-level separation only; not independent"
                                    if same_session else
                                    f"claimed {cp['separation']} (self-reported, not verified)"))
    reasons = []
    for rid in req_ids:
        if by_req[rid]["outcome"] in NOT_ELIGIBLE_OUTCOMES:
            reasons.append(f"{rid} is {by_req[rid]['outcome']}")
    if unexpected:
        reasons.append(f"{len(unexpected)} unexpected behaviour(s) need the owner's decision")
    if rec["blocking_findings"]:
        reasons.append(f"{len(rec['blocking_findings'])} blocking finding(s)")
    if head is None:
        reasons.append("head not pinned")
    if diff is None:
        reasons.append("diff not checked: pass --diff")
    if tier == "high" and test_root is None:
        reasons.append("sealed test files not checked: pass --test-root")
    if reasons:
        lines.append("ELIGIBILITY not-eligible")
        lines += [f"REASON {r}" for r in reasons]
    else:
        lines.append("ELIGIBILITY eligible")
    lines.append("NOTE eligibility feeds the normal independent review and CI; it never marks Done, "
                 "merges, deploys or activates anything")
    return lines, not reasons


# --------------------------------------------------------------------------- CLI

def main(argv=None):
    parser = argparse.ArgumentParser(prog="spec_verify.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("hash-intent", help="print the intent manifest's content hash")
    p.add_argument("intent")
    p = sub.add_parser("validate-intent", help="check an intent manifest")
    p.add_argument("intent")
    p = sub.add_parser("validate-receipt", help="check an observed-spec review receipt")
    p.add_argument("receipt")
    p = sub.add_parser("validate-tests", help="check a test design")
    p.add_argument("tests")
    p = sub.add_parser("hash-input", help="check a git diff and print the input_snapshot_hash for it")
    p.add_argument("diff")
    p = sub.add_parser("sealed-text", help="print the exact text a seal covers, without a trailing newline")
    p.add_argument("sealed")
    p = sub.add_parser("seal", help="add the digest and sealed_at to an observed-spec receipt or a test design")
    p.add_argument("receipt")
    p.add_argument("--out", help="write the sealed receipt here (must not exist); default stdout")
    p = sub.add_parser("reconcile-check", help="check a reconciliation against the intent and sealed spec")
    p.add_argument("intent")
    p.add_argument("observed")
    p.add_argument("reconciliation")
    p.add_argument("--head", help="the branch's current head SHA; required for an eligible result")
    p.add_argument("--diff", help="the diff the blind reviewer read; required for an eligible result")
    p.add_argument("--tests", help="high risk: the sealed test design")
    p.add_argument("--test-root", help="high risk: the checkout whose test files must still match the design")
    args = parser.parse_args(argv)

    try:
        if args.cmd == "hash-intent":
            intent = validate_intent(load(args.intent))
            print(intent_hash(intent))
        elif args.cmd == "validate-intent":
            intent = validate_intent(load(args.intent))
            print(f"OK intent {intent_hash(intent)} requirements={len(intent['requirements'])} "
                  f"risk={intent['risk_tier']}")
        elif args.cmd == "validate-receipt":
            receipt = validate_receipt(load(args.receipt))
            print(f"OK receipt {'sealed ' + receipt['seal']['digest'] if 'seal' in receipt else 'unsealed'} "
                  f"findings={len(receipt['observed_spec']['findings'])}")
        elif args.cmd == "validate-tests":
            design = validate_tests(load(args.tests))
            print(f"OK tests {'sealed ' + design['seal']['digest'] if 'seal' in design else 'unsealed'} "
                  f"tests={len(design['tests'])} files={len(design['files'])}")
        elif args.cmd == "hash-input":
            data = read_bytes(args.diff)
            changed_paths(data)
            print(hashlib.sha256(data).hexdigest())
        elif args.cmd == "sealed-text":
            doc = load(args.sealed)
            validate = validate_tests if doc.get("schema") == TEST_DESIGN_SCHEMA else validate_receipt
            validate(doc, require_seal=True)
            sys.stdout.buffer.write(canonical(receipt_body(doc)))
        elif args.cmd == "seal":
            sealed = seal_receipt(load(args.receipt))
            out = json.dumps(sealed, indent=2, ensure_ascii=False) + "\n"
            if args.out:
                target = Path(args.out)
                try:
                    with open(target, "x", encoding="utf-8") as f:
                        f.write(out)
                except FileExistsError:
                    raise Refused(f"{args.out}: already exists; a seal never overwrites a file")
                except OSError as exc:
                    raise Refused(f"{args.out}: cannot write ({exc})")
                print(f"SEALED {sealed['seal']['digest']} at {sealed['seal']['sealed_at']} -> {args.out}")
            else:
                sys.stdout.write(out)
        elif args.cmd == "reconcile-check":
            lines, eligible = reconcile(load(args.intent), load(args.observed), load(args.reconciliation),
                                        head=args.head, diff=read_bytes(args.diff) if args.diff else None,
                                        tests=load(args.tests) if args.tests else None, test_root=args.test_root)
            print("\n".join(lines))
            return 0 if eligible else 3
    except Refused as exc:
        print(f"REFUSED {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # fail closed: an unexpected error is a refusal, never a pass
        print(f"REFUSED internal error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
