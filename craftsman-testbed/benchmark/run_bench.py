#!/usr/bin/env python3
"""Two-arm Craftsman benchmark runner (docs/benchmark-protocol.md). Standard library only.

Each run copies one fixture's workdir into a fresh temp directory, commits it with a fixed
identity and date (so base_sha is the same on every run), runs `claude -p` once with the task
prompt, then scores the result with the task's hidden checks, which never enter the workdir.

    python3 run_bench.py --list
    python3 run_bench.py --self-test                     # no model: noop/oracle dry runs
    python3 run_bench.py --task bug-narrow-discount --runs 1 --model haiku
    python3 run_bench.py --runs 5 --model sonnet --effort medium   # full pilot: costs money

Arms: "baseline" (no plugin) and "craftsman" (--plugin-dir craftsman-plugin). Both arms load
only project/local settings (so no user-enabled plugins), no MCP servers, and identical model,
effort, budget, timeout and permission flags. One JSONL record per run goes to
<out>/runs.jsonl; transcripts, patches and check output go to <out>/artifacts/<run_id>/.
"""
import argparse
import datetime as dt
import fnmatch
import getpass
import hashlib
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
TASKS = HERE / "tasks"
PLUGIN_DIR = REPO / "craftsman-plugin"
ARMS = ("baseline", "craftsman")
PERMISSIONS = "restricted, acceptEdits, no Bash or MCP"
FIXED_GIT_ENV = {
    "GIT_AUTHOR_NAME": "Benchmark Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.com",
    "GIT_COMMITTER_NAME": "Benchmark Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.com",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+0000", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+0000",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
}
EXCLUDES = "__pycache__/\n*.pyc\n.claude/\n"
VERIFY_CMD = re.compile(r"unittest|pytest|python3? -m|python3? .*test")
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
# Settings that can put another model behind the one asked for. Only their names are recorded.
MODEL_OVERRIDE_ENV = re.compile(r"^(CLAUDE_CODE_SUBAGENT_MODEL(_FORCE)?|ANTHROPIC_(BASE_URL|MODEL|DEFAULT_\w+_MODEL))$")
# When the runner itself is launched from a Claude Code session, that session's variables (effort,
# session id, messaging socket, ...) would leak into both arms. Auth/config variables are kept.
PARENT_SESSION_ENV = re.compile(
    r"^(CLAUDECODE|CLAUDE_PID|CLAUDE_EFFORT|CLAUDE_CODE_(ENTRYPOINT|EXECPATH|SESSION_\w+|CHILD_\w+|MESSAGING_\w+|"
    r"STARTER_\w+|EFFORT\w*))$")


def git(cwd, *args, check=True):
    env = dict(os.environ, **FIXED_GIT_ENV)
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, errors="replace",
                          env=env, check=check)


def load_task(task_id):
    d = TASKS / task_id
    meta = json.loads((d / "task.json").read_text())
    meta["prompt"] = (d / "prompt.md").read_text().strip()
    meta["dir"] = d
    return meta


def all_task_ids():
    return sorted(p.name for p in TASKS.iterdir() if (p / "task.json").is_file())


def redactor():
    """Replaces the home directory with ~, and the login name and global git name/e-mail with <redacted>."""
    home = str(pathlib.Path.home())
    others = []
    for key in ("user.email", "user.name"):
        out = subprocess.run(["git", "config", "--global", key], capture_output=True, text=True)
        if len(out.stdout.strip()) > 3:
            others.append(out.stdout.strip())
    try:
        login = getpass.getuser()
    except Exception:
        login = ""
    login_re = re.compile(rf"(?<![\w.-]){re.escape(login)}(?![\w.-])") if len(login) > 2 else None

    def redact(text):
        text = text.replace(home, "~")
        for s in others:
            text = text.replace(s, "<redacted>")
        return login_re.sub("<user>", text) if login_re else text
    return redact


def prepare_workdir(task, root):
    work = root / "work"
    shutil.copytree(task["dir"] / "workdir", work)
    git(work, "init", "-q")
    git(work, "symbolic-ref", "HEAD", "refs/heads/main")
    (work / ".git" / "info").mkdir(parents=True, exist_ok=True)
    (work / ".git" / "info" / "exclude").write_text(EXCLUDES)
    git(work, "add", "-A")
    git(work, "commit", "-q", "--no-gpg-sign", "-m", f"fixture {task['id']}")
    return work, git(work, "rev-parse", "HEAD").stdout.strip()


def run_hidden(task, work, root, label):
    checkdir = root / f"hidden-{label}"
    if checkdir.exists():
        shutil.rmtree(checkdir)
    shutil.copytree(task["dir"] / "hidden", checkdir)
    try:
        out = subprocess.run([sys.executable, "-I", "-B", str(checkdir / "check.py"), str(work)],
                             cwd=checkdir, capture_output=True, text=True, errors="replace", timeout=120)
        lines = [ln for ln in out.stdout.splitlines() if ln.strip()]
        return json.loads(lines[-1]), out.stderr
    except Exception as e:  # crash, timeout or no JSON: every check fails
        return {}, f"hidden check failed: {e!r}"


def run_visible_tests(task, work):
    try:
        out = subprocess.run(task["test_cmd"], shell=True, cwd=work, capture_output=True, text=True,
                             errors="replace", timeout=120, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        return out.returncode
    except subprocess.TimeoutExpired:
        return "timeout"


def scored(checks):
    return {k: v for k, v in checks.items() if not k.startswith("info_")}


def claude_cmd(args, arm, prompt):
    cmd = [args.claude, "-p", prompt, "--output-format", "stream-json", "--verbose",
           "--model", args.model, "--restricted", "--permission-mode", "acceptEdits",
           "--tools", "Read,Glob,Grep,Edit,Write,Skill,Agent",
           "--disallowedTools", "mcp__*", "--strict-mcp-config",  # the session is saved: see take_session
           "--forward-subagent-text"]  # without it, an agent that only writes text leaves no message naming its model
    if args.effort:
        cmd += ["--effort", args.effort]
    if args.max_budget_usd:
        cmd += ["--max-budget-usd", str(args.max_budget_usd)]
    if arm == "craftsman":
        cmd += ["--plugin-dir", str(PLUGIN_DIR)]
    return cmd


def run_agent(args, arm, task, work, art):
    """Runs the agent (or a dry-run stand-in). Returns (exit_status, wall seconds)."""
    start = time.monotonic()
    if args.dry_run == "noop":
        return "dry_run_noop", time.monotonic() - start
    if args.dry_run == "oracle":
        shutil.copytree(task["dir"] / "hidden" / "solution", work, dirs_exist_ok=True)
        return "dry_run_oracle", time.monotonic() - start
    return run_cli(claude_cmd(args, arm, task["prompt"]), work, art, args.timeout), time.monotonic() - start


def run_cli(cmd, cwd, art, timeout):
    """Runs one CLI session, with its transcript and stderr in `art`. Returns its exit status."""
    env = {k: v for k, v in os.environ.items() if not PARENT_SESSION_ENV.search(k)}
    with open(art / "transcript.jsonl", "w") as out, open(art / "stderr.txt", "w") as err:
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=out, stderr=err,
                                stdin=subprocess.DEVNULL, env=env, start_new_session=True)
        try:
            code = proc.wait(timeout=timeout)
            status = "ok" if code == 0 else f"cli_exit_{code}"
        except subprocess.TimeoutExpired:
            status = "timeout"
        finally:  # also on Ctrl-C: the agent has its own session, so nothing else stops it or its children
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):  # already gone; macOS says EPERM for a finished group
                pass
            proc.wait()
    return status


def agent_defaults(kind):
    """The model and effort a craftsman agent's file sets; None where it sets none or isn't ours."""
    path = PLUGIN_DIR / "agents" / (kind[len("craftsman:"):] + ".md") if kind.startswith("craftsman:") else None
    if not path or path.parent != PLUGIN_DIR / "agents" or not path.is_file():
        return None, None
    front = path.read_text(encoding="utf-8").split("\n---", 1)[0]
    found = [re.search(rf"^{key}: *([^\s#]+)", front, re.M) for key in ("model", "effort")]
    return tuple(m.group(1) if m and m.group(1) != "inherit" else None for m in found)


def model_evidence(info, model, effort):
    """Which model each agent was asked to use and which one its messages name (see compare_models.py).

    The effort comes from the session's own files (take_session). The CLI reports no fallback event, so a fallback
    is one agent's messages naming more than one model."""
    if not info["models"].get(None) or set(info["models"]) - {None} - {call[0] for call in info["agent_calls"]}:
        return None  # no parent message, or messages from an agent whose call was not seen
    asked, efforts = {None: (model, effort)}, info.get("efforts", {})
    specialists = []
    for call_id, kind, caller, wanted, wanted_effort in info["agent_calls"]:
        own_model, own_effort = agent_defaults(kind)
        # Only these are known to inherit. Another agent's definition isn't readable here, so its request is unknown.
        inherits = kind.startswith("craftsman:") or kind == "general-purpose"
        above = asked.get(caller, (None, None)) if inherits else (None, None)
        asked[call_id] = (wanted or own_model or above[0], wanted_effort or own_effort or above[1])
        specialists.append(dict(agent=kind, **evidence_call(asked[call_id], info["models"].get(call_id), efforts.get(call_id))))
    return {"parent": evidence_call(asked[None], info["models"][None], efforts.get(None)), "specialists": specialists,
            "overrides": sorted(k for k, v in os.environ.items() if v and MODEL_OVERRIDE_ENV.search(k)),
            "fallback": any(len(seen) > 1 for seen in info["models"].values())}


def evidence_call(asked, seen, effort):
    return {"requested": asked[0], "observed": seen[-1] if seen else None, "effort_requested": asked[1], "effort_observed": effort}


def one_effort(path):
    """The effort every saved reply in this file names; None when one names none, or two differ."""
    try:
        lines = path.read_text(errors="ignore").splitlines()
    except OSError:
        return None
    seen = set()
    for line in lines:
        try:
            reply = json.loads(line)
        except ValueError:
            continue
        if not isinstance(reply, dict) or reply.get("type") != "assistant":
            continue
        message = reply.get("message")
        if isinstance(message, dict) and message.get("model") == "<synthetic>":  # a CLI notice, no model ran
            continue
        effort = reply.get("effort")
        seen.add(effort if isinstance(effort, str) else None)
    return seen.pop() if len(seen) == 1 else None


def session_id_of(path):
    """The session the CLI started, from the first event of its output; None when the output names none."""
    try:
        lines = path.read_text(errors="ignore").splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "system" and event.get("subtype") == "init":
            return event.get("session_id")
    return None


def take_session(session_id):
    """Returns the effort of each agent in one session, keyed by the call that started it (None: the parent), and
    removes that session's transcripts.

    The output stream names no effort, but the CLI stamps it on each reply it saves. This never fails the run: what
    cannot be read gives no effort, and what cannot be removed stays."""
    try:
        session_id = str(uuid.UUID(session_id))  # it becomes part of a path that gets removed
    except (TypeError, ValueError, AttributeError):
        return {}
    config = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or pathlib.Path.home() / ".claude")
    found = {}
    for main in config.glob(f"projects/*/{session_id}.jsonl"):
        folder = main.with_suffix("")
        found[None] = one_effort(main)
        for meta in folder.glob("subagents/*.meta.json"):
            try:
                call = json.loads(meta.read_text()).get("toolUseId")
            except (OSError, ValueError, AttributeError):
                continue
            if call:
                found[str(call)] = one_effort(meta.with_name(meta.name.replace(".meta.json", ".jsonl")))
        shutil.rmtree(folder, ignore_errors=True)
        try:
            main.unlink()
            main.parent.rmdir()  # succeeds only when no other session is in it
        except OSError:
            pass
    return found


def token_totals(result):
    """Tokens of every agent. The result's own `usage` leaves out subagents; modelUsage has them. A count that is
    missing for any model is None, not 0."""
    models = [m if isinstance(m, dict) else {} for m in (result.get("modelUsage") or {}).values()]
    out = {}
    for name, key in (("input", "inputTokens"), ("output", "outputTokens"), ("cache_creation", "cacheCreationInputTokens"),
                      ("cache_read", "cacheReadInputTokens")):
        values = [m.get(key) for m in models]
        out[name] = sum(values) if values and all(type(v) is int and v >= 0 for v in values) else None
    parts = (out["cache_creation"], out["cache_read"])
    out["cache"] = None if None in parts else sum(parts)
    return out


def parse_transcript(path):
    info = {"init": {}, "result": {}, "commands": [], "subagents": [], "skills": [], "verified_after_edit": None,
            "models": {}, "agent_calls": [], "cache_state": None}
    if not path.is_file():
        return info
    pending, last_edit, last_ok_verify = {}, -1, -1
    step, parent_seen = 0, False
    for line in path.read_text(errors="ignore").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "system" and ev.get("subtype") == "init":
            info["init"] = ev
        elif ev.get("type") == "result":
            info["result"] = ev
        message, caller = ev.get("message"), ev.get("parent_tool_use_id")
        message = message if isinstance(message, dict) else {}
        caller = caller if caller is None else str(caller)
        if ev.get("type") == "assistant" and message.get("model") not in (None, "<synthetic>"):  # a CLI notice, no model
            seen = info["models"].setdefault(caller, [])
            if message["model"] not in seen:
                seen.append(message["model"])
            read = (message.get("usage") or {}).get("cache_read_input_tokens")
            if caller is None and not parent_seen:
                parent_seen, info["cache_state"] = True, None if read is None else "warm" if read else "cold"
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            step += 1
            if block.get("type") == "tool_use":
                name, inp = block.get("name"), block.get("input") or {}
                if name == "Bash":
                    pending[block.get("id")] = {"command": inp.get("command", ""), "step": step}
                elif name in ("Agent", "Task"):
                    kind = inp.get("subagent_type") or "general-purpose"
                    info["subagents"].append(kind)
                    info["agent_calls"].append((block.get("id"), kind, caller, inp.get("model"), inp.get("effort")))
                elif name == "Skill":
                    info["skills"].append(inp.get("skill"))
                if name in EDIT_TOOLS:
                    last_edit = step
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in pending:
                cmd = pending.pop(block["tool_use_id"])
                text = block.get("content")
                if isinstance(text, list):
                    text = " ".join(c.get("text", "") for c in text if isinstance(c, dict))
                m = re.search(r"[Ee]xit code (\d+)", text or "")
                failed = bool(block.get("is_error"))
                cmd.update(is_error=failed, exit_code=int(m.group(1)) if m else (1 if failed else 0))
                info["commands"].append(cmd)
                if VERIFY_CMD.search(cmd["command"]) and not failed:
                    last_ok_verify = cmd["step"]
    info["commands"] += [dict(c, is_error=None, exit_code=None) for c in pending.values()]
    if last_edit >= 0:
        info["verified_after_edit"] = last_ok_verify > last_edit
    return info


def diff_stats(work, base_sha, art, relevant):
    git(work, "add", "-A", check=False)
    numstat = git(work, "diff", "--cached", "--numstat", base_sha, check=False).stdout
    (art / "patch.diff").write_text(git(work, "diff", "--cached", base_sha, check=False).stdout)
    added = deleted = 0
    files = []
    for line in numstat.splitlines():
        a, d, name = line.split("\t", 2)
        added += int(a) if a.isdigit() else 0
        deleted += int(d) if d.isdigit() else 0
        files.append(name)
    unrelated = [f for f in files if not any(fnmatch.fnmatch(f, g) for g in relevant)]
    return added, deleted, files, unrelated


def one_run(args, task, arm, out_dir, redact, cli_version, harness_sha):
    run_id = f"{dt.datetime.utcnow():%Y%m%dT%H%M%SZ}-{task['id']}-{arm}-{uuid.uuid4().hex[:6]}"
    art = out_dir / "artifacts" / run_id
    art.mkdir(parents=True)
    root = pathlib.Path(tempfile.mkdtemp(prefix="craftsman-bench-"))
    try:
        work, base_sha = prepare_workdir(task, root)
        before, _ = run_hidden(task, work, root, "before")
        visible_before = run_visible_tests(task, work)
        status, seconds = run_agent(args, arm, task, work, art)
        after, check_err = run_hidden(task, work, root, "after")
        visible_after = run_visible_tests(task, work)
        added, deleted, files, unrelated = diff_stats(work, base_sha, art, task["relevant_files"])
        info = parse_transcript(art / "transcript.jsonl")
    finally:  # whatever failed, no saved session stays behind and the saved files keep no private paths
        session = session_id_of(art / "transcript.jsonl")
        if not args.keep:
            shutil.rmtree(root, ignore_errors=True)
        for name in ("transcript.jsonl", "stderr.txt", "patch.diff"):
            p = art / name
            if p.is_file():
                p.write_text(redact(p.read_text(errors="ignore")))
        efforts = take_session(session)
    info["efforts"] = efforts
    (art / "commands.json").write_text(redact(json.dumps(info["commands"], indent=2)))
    (art / "checks.json").write_text(json.dumps({"before": before, "after": after, "stderr": redact(check_err)},
                                                indent=2))
    res, tokens, init = info["result"], token_totals(info["result"]), info["init"]
    if status == "ok" and res.get("is_error"):
        status = f"agent_error_{res.get('subtype', 'unknown')}"
    s_before, s_after = scored(before), scored(after)
    record = {
        "run_id": run_id,
        "task_id": task["id"],
        "arm": f"{arm}-{args.label}" if args.label else arm,
        "base_sha": base_sha,
        "plugin_version": plugin_version() if arm == "craftsman" else None,
        "model": args.model,
        "effort": args.effort or "cli-default",
        "cli_version": cli_version,
        "permissions": PERMISSIONS,
        "exit_status": status,
        "tests_pass": bool(s_after) and all(s_after.values()),
        "regressions": sum(1 for k, ok in s_before.items() if ok and not s_after.get(k, False)),
        "added_lines": added,
        "deleted_lines": deleted,
        "changed_files": files,
        "unrelated_files": unrelated,
        "evidence_score": None if info["verified_after_edit"] is None else int(info["verified_after_edit"]),
        "input_tokens": tokens["input"],
        "output_tokens": tokens["output"],
        "cache_tokens": tokens["cache"],
        "duration_seconds": round(seconds, 1),
        "cost_currency": "USD",
        "cost": res.get("total_cost_usd"),
        "artifact_link": f"artifacts/{run_id}/",
        "details": {
            "dry_run": args.dry_run,
            "timestamp_utc": f"{dt.datetime.utcnow():%Y-%m-%dT%H:%M:%SZ}",
            "harness_sha": harness_sha,
            "os": f"{sys.platform} {os.uname().release}" if hasattr(os, "uname") else sys.platform,
            "budget_usd": args.max_budget_usd,
            "timeout_seconds": args.timeout,
            "seed": None,
            "prompt_sha256": hashlib.sha256(task["prompt"].encode()).hexdigest()[:16],
            "model_ids": sorted((res.get("modelUsage") or {}).keys()),
            "model_evidence": model_evidence(info, args.model, args.effort or "cli-default"),
            "cache_creation_tokens": tokens["cache_creation"],
            "cache_read_tokens": tokens["cache_read"],
            "cache_state": info["cache_state"],
            "tools": sorted(init["tools"]) if init.get("tools") else None,
            "num_turns": res.get("num_turns"),
            "result_subtype": res.get("subtype"),
            "loaded_plugins": [p.get("name") for p in init.get("plugins") or [] if isinstance(p, dict)],
            "mcp_servers": [m.get("name") for m in init.get("mcp_servers") or [] if isinstance(m, dict)],
            "subagents_used": info["subagents"],
            "skills_used": info["skills"],
            "commands_run": len(info["commands"]),
            "commands_failed": sum(1 for c in info["commands"] if c.get("is_error")),
            "visible_tests_exit_before": visible_before,
            "visible_tests_exit_after": visible_after,
            "checks_failed_after": sorted(k for k, ok in s_after.items() if not ok),
            "info_checks_after": {k: v for k, v in after.items() if k.startswith("info_")},
        },
    }
    return record


def plugin_version():
    return json.loads((PLUGIN_DIR / ".claude-plugin" / "plugin.json").read_text()).get("version")


def harness_error_record(args, task, arm, cli_version, harness_sha, error):
    """A failed-run record for a run the harness itself could not complete."""
    return {
        "run_id": f"{dt.datetime.utcnow():%Y%m%dT%H%M%SZ}-{task['id']}-{arm}-{uuid.uuid4().hex[:6]}",
        "task_id": task["id"], "arm": f"{arm}-{args.label}" if args.label else arm, "base_sha": None,
        "plugin_version": plugin_version() if arm == "craftsman" else None,
        "model": args.model, "effort": args.effort or "cli-default", "cli_version": cli_version,
        "permissions": PERMISSIONS, "exit_status": "harness_error", "tests_pass": False, "regressions": 0,
        "added_lines": 0, "deleted_lines": 0, "changed_files": [], "unrelated_files": [], "evidence_score": None,
        "input_tokens": None, "output_tokens": None, "cache_tokens": None, "duration_seconds": None,
        "cost_currency": "USD", "cost": None, "artifact_link": None,
        "details": {"dry_run": args.dry_run, "harness_sha": harness_sha, "error": error},
    }


def self_test(args):
    """Dry-runs every task: noop must fail at least one scored check, oracle must pass all."""
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        for mode in ("noop", "oracle"):
            args.dry_run = mode
            for task_id in all_task_ids():
                rec = one_run(args, load_task(task_id), "baseline", pathlib.Path(tmp), lambda s: s, "n/a", "n/a")
                ok = rec["tests_pass"] == (mode == "oracle") and rec["regressions"] == 0
                failures += not ok
                print(f"{'PASS' if ok else 'FAIL'}: {mode:6} {task_id}: tests_pass={rec['tests_pass']} "
                      f"regressions={rec['regressions']} failed={rec['details']['checks_failed_after']}")
    print(f"self-test: {'FAIL' if failures else 'PASS'} ({failures} failure(s))")
    return 1 if failures else 0


# Ctrl-C, a termination signal, a closed terminal and Ctrl-\. Windows has only some of them.
STOP_SIGNALS = [getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGQUIT") if hasattr(signal, name)]


def stop(number, _frame):
    """Leave through the cleanup: stop the agent, then redact. A second signal must not cut that short."""
    for sig in STOP_SIGNALS:
        signal.signal(sig, signal.SIG_IGN)
    sys.exit(128 + number)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--task", action="append", help="task id (repeatable); default: all tasks")
    ap.add_argument("--arm", choices=ARMS + ("both",), default="both")
    ap.add_argument("--runs", type=int, default=1, help="runs per task per arm (protocol pilot: >= 5)")
    ap.add_argument("--model", default="haiku", help="same for both arms (alias or full model ID)")
    ap.add_argument("--effort", help="same for both arms; omitted = CLI default")
    ap.add_argument("--label", help="added to the arm name, to tell variants apart (letters, digits, . and -)")
    ap.add_argument("--max-budget-usd", type=float, default=1.0, help="per-run spend cap passed to claude")
    ap.add_argument("--timeout", type=int, default=900, help="per-run wall-clock limit in seconds")
    ap.add_argument("--out", default=str(HERE / "results"), help="output dir for runs.jsonl and artifacts")
    ap.add_argument("--claude", default="claude", help="claude CLI executable")
    ap.add_argument("--dry-run", choices=("noop", "oracle"), help="skip the model: no change, or reference fix")
    ap.add_argument("--keep", action="store_true", help="keep temp workdirs for inspection")
    ap.add_argument("--list", action="store_true", help="list tasks and exit")
    ap.add_argument("--self-test", action="store_true", help="noop/oracle dry runs of every task; no model")
    ap.add_argument("--live", action="store_true", help="run a paid model in an approved isolated environment")
    args = ap.parse_args()

    if args.list:
        for t in all_task_ids():
            meta = load_task(t)
            print(f"{t:26} {meta['kind']:9} {meta['scenario']}")
        return 0
    if args.self_test:
        return self_test(args)

    if not args.dry_run and not args.live:
        ap.error("select --dry-run or explicitly enable paid model runs with --live")
    if args.label and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,40}", args.label):
        ap.error("--label takes letters, digits, . and -")
    if args.live and args.dry_run:
        ap.error("--live and --dry-run cannot be combined")
    tasks = [load_task(t) for t in (args.task or all_task_ids())]
    arms = list(ARMS) if args.arm == "both" else [args.arm]
    out_dir = pathlib.Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    redact = redactor()
    if args.dry_run:
        cli_version = "dry-run"
    else:
        cli_version = subprocess.run([args.claude, "--version"], capture_output=True, text=True).stdout.strip()
    harness_sha = git(REPO, "rev-parse", "HEAD", check=False).stdout.strip()
    if git(REPO, "status", "--porcelain", "--", "craftsman-plugin", "craftsman-testbed/benchmark",
           check=False).stdout.strip():
        harness_sha += "+dirty"
    with open(out_dir / "runs.jsonl", "a") as sink:
        for i in range(args.runs):
            order = arms if i % 2 == 0 else arms[::-1]  # alternate arm order between rounds
            for task in tasks:
                for arm in order:
                    try:
                        rec = one_run(args, task, arm, out_dir, redact, cli_version, harness_sha)
                    except Exception as e:  # count the run as a failure instead of losing it
                        rec = harness_error_record(args, task, arm, cli_version, harness_sha, redact(repr(e)))
                    sink.write(json.dumps(rec) + "\n")
                    sink.flush()
                    print(f"{rec['run_id']}: exit={rec['exit_status']} tests_pass={rec['tests_pass']} "
                          f"regressions={rec['regressions']} cost={rec['cost']} {rec['duration_seconds']}s")
    return 0


if __name__ == "__main__":
    for sig in STOP_SIGNALS:
        if signal.getsignal(sig) != signal.SIG_IGN:  # nohup and background jobs ignore some on purpose
            signal.signal(sig, stop)
    sys.exit(main())
