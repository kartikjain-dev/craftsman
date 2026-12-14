#!/usr/bin/env python3
"""Wall-clock latency of pretooluse-dependency-guard per Bash call, end to end
(bash wrapper + python helper + git), in a throwaway repo with an origin.

    python3 latency.py [N]     N calls per command (default 200)

Prints median and p95 in milliseconds for each command. No network, no installs.
Not part of run-checks.sh: timings depend on the machine and its load.
"""
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD = os.path.join(HERE, "..", "..", "craftsman-plugin", "hooks", "pretooluse-dependency-guard")
COMMANDS = [
    ("non-matching", "ls -la src && git status --short"),
    ("non-matching", "pytest -q tests/test_app.py"),
    ("matching", "npm i --ignore-scripts zod@3.23.8"),
    ("matching", "npx -y cowsay hello"),
]


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    proj = tempfile.mkdtemp(prefix="guard-latency-")
    origin = proj + ".origin.git"
    env = dict(os.environ, HOME=os.path.join(proj, "home"), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    env.pop("CRAFTSMAN_DEPENDENCY_GUARD", None)
    try:
        run = lambda *a: subprocess.run(a, cwd=proj, env=env, capture_output=True, check=True)
        run("git", "init", "-q")
        run("git", "init", "-q", "--bare", origin)
        os.makedirs(os.path.join(proj, "docs", "decisions"))
        with open(os.path.join(proj, "docs", "decisions", "0001-zod.md"), "w") as f:
            f.write("---\nid: 0001\nstate: APPROVED_IMPLEMENTATION\nscope: x\npackages: [zod]\necosystem: npm\n"
                    "paths: [\"**\"]\nversions: \"3.23.8\"\nintegrity: sha512-ZmFrZXpvZDM=\npreflight: passed 2026-12-14\n"
                    "approved_by: owner\napproved_on: 2026-12-14\n---\n")
        run("git", "add", "-A")
        run("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x")
        run("git", "remote", "add", "origin", origin)
        run("git", "push", "-q", "origin", "HEAD:refs/heads/main")
        run("git", "fetch", "-q", "origin")
        run("git", "remote", "set-head", "origin", "main")
        print("guard latency, %d calls each (ms)" % n)
        print("%-13s %-40s %8s %8s %8s" % ("kind", "command", "median", "p95", "max"))
        for kind, cmd in COMMANDS:
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": proj}).encode()
            times = []
            for _ in range(n):
                t = time.perf_counter()
                subprocess.run(["bash", GUARD], input=payload, env=env, capture_output=True)
                times.append((time.perf_counter() - t) * 1000)
            times.sort()
            p95 = times[max(0, int(round(0.95 * len(times))) - 1)]
            print("%-13s %-40s %8.1f %8.1f %8.1f" % (kind, cmd[:40], statistics.median(times), p95, times[-1]))
    finally:
        shutil.rmtree(proj, ignore_errors=True)
        shutil.rmtree(origin, ignore_errors=True)


if __name__ == "__main__":
    main()
