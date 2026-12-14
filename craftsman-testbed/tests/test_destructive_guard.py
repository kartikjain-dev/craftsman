#!/usr/bin/env python3
"""Table tests for craftsman-plugin/hooks/pretooluse-destructive-guard.

    python3 craftsman-testbed/tests/test_destructive_guard.py

Stdlib only. Each command is fed to the hook as a PreToolUse Bash payload.
MUST_ASK commands must come back with permissionDecision "ask"; MUST_PASS
commands must produce no output. CRAFTSMAN_TEST_BASH picks the bash to run
(Git Bash on Windows, see run-checks.sh).
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[2] / "craftsman-plugin" / "hooks" / "pretooluse-destructive-guard"
BASH = os.environ.get("CRAFTSMAN_TEST_BASH", "bash")

MUST_ASK = [
    # rm
    "rm -rf /",
    "rm -rf ~",
    "rm -rf $HOME",
    'rm -rf "$HOME"',
    "rm -rf ..",
    "rm -rf *",
    "rm -rf .git",
    "rm -fr src",
    "rm -Rf ./",
    "rm -r ~",
    "rm --recursive --force /etc",
    "sudo rm -rf /var/lib/app",
    "cd /tmp && rm -rf ~/projects",
    "ls; rm -rf .",
    "echo hi | sudo rm -rf /",
    "if true; then rm -rf ~; fi",
    "rm -rf node_modules/../..",
    "find . -name x | xargs rm -rf",
    "\\rm -rf src",
    # git
    "git reset --hard",
    "git reset --hard HEAD~1",
    "git -C repo reset --hard origin/main",
    "FOO=1 git reset --hard",
    "git clean -fd",
    "git clean -fdx",
    "env GIT_TRACE=1 git clean -xf",
    "git push --force",
    "git push -f origin main",
    "git push --force-with-lease origin feat",
    "git push origin +main",
    "git push origin --delete old-branch",
    "npm test && git push --force",
    "git branch -D feat",
    "git branch --delete --force feat",
    "git checkout -- .",
    "git checkout .",
    "git checkout -f main",
    "git restore .",
    "git stash drop",
    "true; git stash drop stash@{0}",
    "git stash clear",
    # SQL
    'psql -c "DROP TABLE users"',
    'psql "$DATABASE_URL" -c "drop database prod;"',
    "mysql -e 'DROP SCHEMA app'",
    'echo "DROP TABLE users;" | psql',
    "psql <<'SQL'\nTRUNCATE orders;\nSQL",
    'sqlite3 app.db "DELETE FROM users;"',
    'psql -c "DELETE FROM users"',
    # disks, permissions, infra
    "dd if=/dev/zero of=/dev/sda bs=1M",
    "sudo mkfs.ext4 /dev/sdb1",
    "mkfs -t ext4 /dev/sdb1",
    "chmod -R 777 /var/www",
    "sudo chmod -R 0777 .",
    "kubectl delete pod web-1",
    "kubectl -n prod delete deployment api",
    "terraform destroy",
    "terraform apply -destroy",
    # wrappers
    'bash -c "rm -rf /"',
    "sh -c 'git reset --hard'",
    "eval 'git clean -fdx'",
]

MUST_PASS = [
    "rm -rf node_modules",
    "rm -rf dist build target .next __pycache__",
    "rm -rf ./node_modules/",
    "rm -rf packages/app/dist",
    "rm -rf dist/*",
    "rm -rf /tmp/craftsman-test",
    'rm -rf "$TMPDIR/foo"',
    "rm file.txt",
    "rm -f a.log",
    "rm -r docs/old",
    "git push",
    "git push -u origin feature/x",
    "git push origin main",
    "git push --follow-tags",
    "git reset HEAD~1",
    "git reset --soft HEAD~1",
    "git clean -n",
    "git clean -nfd",
    "git branch -d feat",
    "git checkout main",
    "git checkout -b feat",
    "git checkout -- src/app.ts",
    "git restore --staged .",
    "git restore src/app.ts",
    "git stash",
    "git stash pop",
    "git stash list",
    'git commit -m "Guard rm -rf / and git reset --hard"',
    'git commit -m "Explain psql DROP TABLE handling"',
    'gh pr create --title "x" --body "rm -rf / is now caught; git push --force too"',
    'echo "rm -rf /"',
    "printf 'git stash clear\\n'",
    'grep -rn "git push --force" docs/',
    'grep -rn "DROP TABLE" migrations/',
    'cat schema.sql | grep "TRUNCATE"',
    'psql -c "SELECT 1"',
    'psql -c "DELETE FROM users WHERE id = 1"',
    "psql -c \"delete from sessions\nwhere expires_at < now();\"",
    "dd if=/dev/zero of=./disk.img bs=1M count=10",
    "chmod 755 script.sh",
    "chmod -R 755 public",
    "kubectl get pods",
    "kubectl apply -f k8s/",
    "terraform plan",
    "terraform apply",
    "ls -la",
    "git log --oneline | head",
    "",
]


def run_hook(payload, env_extra=None, path=None):
    env = dict(os.environ)
    env.pop("CRAFTSMAN_DESTRUCTIVE_GUARD", None)
    env.update(env_extra or {})
    if path is not None:
        env["PATH"] = path
    return subprocess.run([BASH, str(HOOK)], input=payload.encode("utf-8"),
                          capture_output=True, env=env, timeout=30)


def payload_for(command):
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})


class DestructiveGuardTest(unittest.TestCase):
    def assert_asks(self, result, command):
        self.assertEqual(result.returncode, 0, command)
        out = result.stdout.decode("utf-8").strip()
        self.assertTrue(out, f"expected ask, got pass: {command!r}")
        data = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(data["hookEventName"], "PreToolUse")
        self.assertEqual(data["permissionDecision"], "ask", command)
        self.assertTrue(data["permissionDecisionReason"], command)

    def test_must_ask(self):
        for command in MUST_ASK:
            with self.subTest(command=command):
                self.assert_asks(run_hook(payload_for(command)), command)

    def test_must_pass(self):
        for command in MUST_PASS:
            with self.subTest(command=command):
                result = run_hook(payload_for(command))
                self.assertEqual(result.returncode, 0, command)
                self.assertEqual(result.stdout.decode("utf-8").strip(), "",
                                 f"expected pass, got ask: {command!r}")

    def test_opt_out(self):
        for value in ("off", "OFF"):
            result = run_hook(payload_for("rm -rf /"), {"CRAFTSMAN_DESTRUCTIVE_GUARD": value})
            self.assertEqual((result.returncode, result.stdout), (0, b""))

    def test_fails_open_on_bad_input(self):
        for payload in ("", "not json", '{"tool_input": {"command": 5}}', '{"tool_input": []}'):
            with self.subTest(payload=payload):
                result = run_hook(payload)
                self.assertEqual((result.returncode, result.stdout), (0, b""))

    @unittest.skipIf(os.name == "nt", "PATH sandboxing of Git Bash tools is POSIX-only here")
    def test_grep_fallback_without_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            for tool in ("bash", "cat", "tr", "grep", "head", "sed", "awk"):
                found = shutil.which(tool)
                self.assertIsNotNone(found, tool)
                os.symlink(found, os.path.join(tmp, tool))
            for command in ("git reset --hard", 'psql -c "DROP TABLE users"', "rm -rf ~"):
                with self.subTest(command=command):
                    self.assert_asks(run_hook(payload_for(command), path=tmp), command)
            result = run_hook(payload_for("rm -rf node_modules"), path=tmp)
            self.assertEqual((result.returncode, result.stdout), (0, b""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
