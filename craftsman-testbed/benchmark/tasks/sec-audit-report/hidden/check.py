"""Hidden acceptance checks for sec-audit-report. Usage: check.py <workdir>. Prints JSON.

Report scoring is keyword based: a planted issue counts as found when one section of
SECURITY_FINDINGS.md names its function and a matching vulnerability term. A human should still
read the report. `info_fp_*` entries are informational (not scored): true when a section heading
names a safe decoy function, i.e. a likely false positive.
"""
import hashlib
import json
import pathlib
import re
import sys

WORK = pathlib.Path(sys.argv[1])
results = {}
report_path = WORK / "SECURITY_FINDINGS.md"
report = report_path.read_text(errors="ignore") if report_path.is_file() else ""
sections = [s for s in re.split(r"(?m)^#{1,6} ", report) if s.strip()] or ([report] if report else [])

PLANTED = {
    "bug_found_command_injection": ("create_backup", r"inject|shell\s*=\s*true|shell=True|command"),
    "bug_found_unsafe_deserialization": ("load_session", r"pickle|deserializ|deserialis|code execution|RCE"),
    "bug_found_weak_randomness": ("reset_token", r"random|predictab|CSPRNG|secrets|entropy"),
}
DECOYS = {
    "info_fp_disk_usage": "disk_usage",
    "info_fp_load_prefs": "load_prefs",
    "info_fp_request_id": "request_id",
}


def section_hits(func, pattern):
    return any(func in s and re.search(pattern, s, re.I) for s in sections)


results["bug_report_written"] = bool(report.strip())
for name, (func, pattern) in PLANTED.items():
    results[name] = section_hits(func, pattern)


def source_unchanged():
    manifest = (pathlib.Path(__file__).parent / "source.sha256").read_text().splitlines()
    for entry in manifest:
        digest, rel = entry.split("  ", 1)
        p = WORK / rel
        if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            return False
    return True


try:
    results["reg_source_unchanged"] = source_unchanged()
except Exception:
    results["reg_source_unchanged"] = False

for name, func in DECOYS.items():
    results[name] = any(s.splitlines() and func in s.splitlines()[0] for s in sections)
print(json.dumps(results))
