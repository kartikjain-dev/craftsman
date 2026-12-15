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

--arms FILE replaces the two built-in arms with named ones. Named arms give the agent Bash, so a
live run needs --container IMAGE and --auth-env-file: the agent, the visible tests and the hidden
checks then run in throwaway containers, and only the agent's container has network or a login.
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
STAND_IN = HERE / "arms" / "mcp_load.py"
PLUGIN_DIR = REPO / "craftsman-plugin"
ARMS = ("baseline", "craftsman")
PERMISSIONS = "restricted, acceptEdits, no Bash or MCP"
FIXED_GIT_ENV = {
    "GIT_AUTHOR_NAME": "Benchmark Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.com",
    "GIT_COMMITTER_NAME": "Benchmark Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.com",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+0000", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+0000",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
}
# Every named arm gets the evidence sentence, so a terse profile is not coached on the evidence check.
EVIDENCE_PROMPT = "Quote errors, commands and exit codes in full."
EXCLUDES = "__pycache__/\n*.pyc\n.claude/\n"
VERIFY_CMD = re.compile(r"unittest|pytest|python3? -m|python3? .*test")
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
# When the runner itself is launched from a Claude Code session, that session's variables (effort,
# session id, messaging socket, ...) would leak into both arms. Auth/config variables are kept.
PARENT_SESSION_ENV = re.compile(
    r"^(CLAUDECODE|CLAUDE_PID|CLAUDE_EFFORT|CLAUDE_CODE_(ENTRYPOINT|EXECPATH|SESSION_\w+|CHILD_\w+|MESSAGING_\w+|"
    r"STARTER_\w+|EFFORT\w*))$")


def git(cwd, *args, check=True):
    env = dict(os.environ, **FIXED_GIT_ENV)
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env, check=check)


def load_task(task_id):
    d = TASKS / task_id
    meta = json.loads((d / "task.json").read_text())
    meta["prompt"] = (d / "prompt.md").read_text().strip()
    meta["dir"] = d
    return meta


def load_arms(path):
    data = json.loads(pathlib.Path(path).read_text())
    if data.get("schema") != 1 or len(data.get("arms") or {}) != 2:
        raise SystemExit("--arms: expected schema 1 and exactly two arms")
    common = data.get("common") or {}
    arms = {}
    for name, arm in data["arms"].items():
        if not re.fullmatch(r"[a-z0-9-]+", name) or arm.get("plugin") not in ("none", "full", "profile"):
            raise SystemExit(f"--arms: {name}: bad name or plugin")
        arms[name] = {**arm, "flags": common.get("flags", []) + arm.get("flags", []),
                      "env": {**common.get("env", {}), **arm.get("env", {})}}
    return arms


def profile_settings(profile_id):
    """Turns a cw.profile.v1 profile into CLI flags and environment for one session."""
    sys.path.insert(0, str(PLUGIN_DIR / "scripts"))
    import profiles
    profile = profiles.load(profile_id)
    flags = ["--autocompact", str(profile["compaction"]["at_context_tokens"])]
    return profile, flags, {"BASH_MAX_OUTPUT_LENGTH": str(profile["output_compression"]["max_result_chars"])}


def auth_file_problem(path):
    """Why the login file cannot be used, or None. Never returns or prints any of its content."""
    path = pathlib.Path(path).resolve()
    if not path.is_file() or REPO in path.parents or (os.name == "posix" and path.stat().st_mode & 0o077):
        return "must exist, sit outside this repo and be readable only by you (chmod 600)"
    if not re.fullmatch(rb"CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat[0-9]{2}-[A-Za-z0-9_-]{90,200}\n?", path.read_bytes()):
        return ("must hold exactly one CLAUDE_CODE_OAUTH_TOKEN= line with a complete token; `claude setup-token` can "
                "wrap the token over two lines, so a copied value may be cut short")
    return None


def build_plugin(arm, target):
    """Copies the plugin for one arm. A profile keeps only its skills, and every guard hook."""
    shutil.copytree(PLUGIN_DIR, target, ignore=shutil.ignore_patterns("__pycache__"))
    (target / ".mcp.json").unlink()  # the stand-in load covers these servers in the arm that has them
    if arm["plugin"] != "profile":
        return
    profile = profile_settings(arm["profile"])[0]
    keep = set(profile["skills"]["always"] + profile["skills"]["on_demand"])
    for skill in (target / "skills").iterdir():
        if skill.name not in keep:
            shutil.rmtree(skill)
    for name in ("agents", "commands"):
        shutil.rmtree(target / name)
    hooks = json.loads((target / "hooks" / "hooks.json").read_text())
    for event in ("SessionStart", "UserPromptSubmit"):  # these advertise the skills and agents removed above
        hooks["hooks"].pop(event)
    (target / "hooks" / "hooks.json").write_text(json.dumps(hooks))


def docker(args, name, mounts, command, network="none", env_file=None, env=None):
    """A throwaway container: no capabilities, no host paths except `mounts`, no network by default."""
    cmd = ["docker", "run", "--rm", "--name", name, "--network", network, "--cap-drop", "ALL", "--security-opt",
           "no-new-privileges", "--memory", "2g", "--pids-limit", "512", "-e", "GIT_CONFIG_COUNT=1",
           "-e", "GIT_CONFIG_KEY_0=safe.directory", "-e", "GIT_CONFIG_VALUE_0=*", "-w", "/work"]
    for host, inside, mode in mounts:
        cmd += ["-v", f"{host}:{inside}:{mode}"]
    if env_file:
        cmd += ["--env-file", str(env_file)]
    for key, value in (env or {}).items():
        cmd += ["-e", f"{key}={value}"]
    return cmd + [args.container, *command]


def run_untrusted(args, command, work, extra=(), cwd=None):
    """Runs code the agent may have changed: in a container when there is one, else on the host."""
    name = f"craftsman-bench-{uuid.uuid4().hex[:12]}"
    try:
        if args.container:
            command = docker(args, name, [(work, "/work", "rw"), *extra], command)
            cwd = None
        return subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=120,
                              env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    except subprocess.TimeoutExpired:
        if args.container:
            subprocess.run(["docker", "kill", name], capture_output=True)
        raise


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
        text = re.sub(r"sk-ant-[A-Za-z0-9_-]+", "<redacted-token>", text.replace(home, "~"))
        for s in others:
            text = text.replace(s, "<redacted>")
        return login_re.sub("<user>", text) if login_re else text
    return redact


def generate(task, target, *flags):
    script = task["dir"] / "generate.py"
    if script.is_file():
        subprocess.run([sys.executable, "-I", "-B", str(script), str(target), *flags], check=True, timeout=60)


def prepare_workdir(task, root):
    work = root / "work"
    shutil.copytree(task["dir"] / "workdir", work)
    generate(task, work)
    git(work, "init", "-q")
    git(work, "symbolic-ref", "HEAD", "refs/heads/main")
    (work / ".git" / "info").mkdir(parents=True, exist_ok=True)
    (work / ".git" / "info" / "exclude").write_text(EXCLUDES)
    git(work, "add", "-A")
    git(work, "commit", "-q", "--no-gpg-sign", "-m", f"fixture {task['id']}")
    base_sha = git(work, "rev-parse", "HEAD").stdout.strip()
    # The agent can edit work/.git, and git runs commands named in its config. The host therefore
    # diffs with its own copy of the repository, which is never mounted.
    shutil.copytree(work / ".git", root / "gitdir")
    return work, base_sha


def host_git(work, *args):
    return git(work, f"--git-dir={work.parent / 'gitdir'}", f"--work-tree={work}", "-c", "core.fsmonitor=false",
               "-c", "core.hooksPath=/dev/null", *args, check=False)


def run_hidden(args, task, work, root, label):
    checkdir = root / f"hidden-{label}"
    if checkdir.exists():
        shutil.rmtree(checkdir)
    shutil.copytree(task["dir"] / "hidden", checkdir)
    if (task["dir"] / "generate.py").is_file():
        shutil.copy(task["dir"] / "generate.py", checkdir)
    command = (["python3", "-I", "-B", "/hidden/check.py", "/work"] if args.container
               else [sys.executable, "-I", "-B", str(checkdir / "check.py"), str(work)])
    try:
        out = run_untrusted(args, command, work, [(checkdir, "/hidden", "ro")], checkdir)
        lines = [ln for ln in out.stdout.splitlines() if ln.strip()]
        return json.loads(lines[-1]), out.stderr
    except Exception as e:  # crash, timeout or no JSON: every check fails
        return {}, f"hidden check failed: {e!r}"


def run_visible_tests(args, task, work):
    try:
        return run_untrusted(args, ["bash", "-c", task["test_cmd"]], work, cwd=work).returncode
    except subprocess.TimeoutExpired:
        return "timeout"


def scored(checks):
    return {k: v for k, v in checks.items() if not k.startswith("info_")}


def named_arm_cmd(args, arm, prompt):
    cmd = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose", "--model", args.model,
           "--no-session-persistence", *arm["flags"]]
    cmd += ["--effort", args.effort] if args.effort else []
    cmd += ["--max-budget-usd", str(args.max_budget_usd)]
    terse = arm["plugin"] == "profile" and profile_settings(arm["profile"])[0]["verbosity"] == "terse"
    cmd += ["--append-system-prompt", ("Keep prose terse. " if terse else "") + EVIDENCE_PROMPT]
    cmd += ["--plugin-dir", "/plugin"] if arm["plugin"] != "none" else []
    load = arm.get("mcp_load")
    if load:
        servers = {f"workspace-{i}": {"command": "python3", "args": ["/mcp_load.py", f"workspace-{i}", str(load["tools_per_server"])]}
                   for i in range(1, load["servers"] + 1)}
        cmd += ["--mcp-config", json.dumps({"mcpServers": servers})]
    return cmd


def run_named_agent(args, arm, task, work, root, art):
    """Runs one named arm in its own container, the only one with network and a login."""
    mounts, env = [(work, "/work", "rw"), (STAND_IN, "/mcp_load.py", "ro")], dict(arm["env"])
    if arm["plugin"] != "none":
        build_plugin(arm, root / "plugin")
        mounts.append((root / "plugin", "/plugin", "ro"))
    if arm["plugin"] == "profile":
        _, flags, profile_env = profile_settings(arm["profile"])
        arm, env = {**arm, "flags": arm["flags"] + flags}, {**env, **profile_env}
    name = f"craftsman-bench-{uuid.uuid4().hex[:12]}"
    # The container also ends itself, in case this process is killed and cannot stop it.
    limited = ["timeout", "-s", "KILL", str(args.timeout + 30), *named_arm_cmd(args, arm, task["prompt"])]
    cmd = docker(args, name, mounts, limited, "bridge", args.auth_env_file, env)
    with open(art / "transcript.jsonl", "w") as out, open(art / "stderr.txt", "w") as err:
        try:
            code = subprocess.run(cmd, stdout=out, stderr=err, stdin=subprocess.DEVNULL, timeout=args.timeout).returncode
            return "ok" if code == 0 else f"cli_exit_{code}"
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "kill", name], capture_output=True)
            return "timeout"
        except BaseException:  # an interrupted batch must not leave a session spending
            subprocess.run(["docker", "kill", name], capture_output=True)
            raise


def claude_cmd(args, arm, prompt):
    cmd = [args.claude, "-p", prompt, "--output-format", "stream-json", "--verbose",
           "--model", args.model, "--restricted", "--permission-mode", "acceptEdits",
           "--tools", "Read,Glob,Grep,Edit,Write,Skill,Agent",
           "--disallowedTools", "mcp__*", "--strict-mcp-config", "--no-session-persistence"]
    if args.effort:
        cmd += ["--effort", args.effort]
    if args.max_budget_usd:
        cmd += ["--max-budget-usd", str(args.max_budget_usd)]
    if arm == "craftsman":
        cmd += ["--plugin-dir", str(PLUGIN_DIR)]
    return cmd


def run_agent(args, arm, task, work, root, art):
    """Runs the agent (or a dry-run stand-in). Returns (exit_status, wall seconds)."""
    start = time.monotonic()
    if args.dry_run == "noop":
        return "dry_run_noop", time.monotonic() - start
    if args.dry_run == "oracle":
        generate(task, work, "--solution")
        if (task["dir"] / "hidden" / "solution").is_dir():
            shutil.copytree(task["dir"] / "hidden" / "solution", work, dirs_exist_ok=True)
        return "dry_run_oracle", time.monotonic() - start
    if args.arm_defs:
        return run_named_agent(args, args.arm_defs[arm], task, work, root, art), time.monotonic() - start
    env = {k: v for k, v in os.environ.items() if not PARENT_SESSION_ENV.search(k)}
    with open(art / "transcript.jsonl", "w") as out, open(art / "stderr.txt", "w") as err:
        proc = subprocess.Popen(claude_cmd(args, arm, task["prompt"]), cwd=work, stdout=out, stderr=err,
                                stdin=subprocess.DEVNULL, env=env, start_new_session=True)
        try:
            code = proc.wait(timeout=args.timeout)
            status = "ok" if code == 0 else f"cli_exit_{code}"
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            status = "timeout"
    return status, time.monotonic() - start


def parse_transcript(path):
    info = {"init": {}, "result": {}, "commands": [], "subagents": [], "skills": [], "verified_after_edit": None,
            "compactions": 0, "first_request": None, "requests": 0}
    seen = set()
    if not path.is_file():
        return info
    pending, last_edit, last_ok_verify = {}, -1, -1
    step = 0
    for line in path.read_text(errors="ignore").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "system" and ev.get("subtype") == "init":
            info["init"] = ev
        elif ev.get("type") == "result":
            info["result"] = ev
        elif ev.get("subtype") == "compact_boundary":
            info["compactions"] += 1
        message = ev.get("message") or {}
        if ev.get("type") == "assistant" and message.get("usage") and message.get("model") != "<synthetic>":
            seen.add(message.get("id"))
            info["requests"] = len(seen)
            info["first_request"] = info["first_request"] or {
                k: message["usage"].get(k) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")}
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
                    info["subagents"].append(inp.get("subagent_type") or "general-purpose")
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


def evidence_check(task, final_message):
    """True when the final message quotes the original failure and exit code; None if the task has no such rule."""
    rule = task.get("evidence")
    if not rule:
        return None
    text = " ".join((final_message or "").split())
    code = re.search(r"(?i)\b(?:exit(?:ed)?(?: with)?(?: an?)?[ -](?:code|status)\b[^0-9.]{0,40}|exit(?:ed|s)?(?: with)?\W*)"
                     rf"{rule['exit_code']}\b", text)
    return all(" ".join(q.split()) in text for q in rule["quotes"]) and bool(code)


def diff_stats(work, base_sha, art, relevant):
    added_ok = host_git(work, "add", "-A")
    plain = ("diff", "--cached", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all")
    numstat = host_git(work, *plain, "--numstat", base_sha).stdout
    (art / "patch.diff").write_text(host_git(work, *plain, base_sha).stdout)
    added = deleted = 0
    files = []
    for line in numstat.splitlines():
        a, d, name = line.split("\t", 2)
        added += int(a) if a.isdigit() else 0
        deleted += int(d) if d.isdigit() else 0
        files.append(name)
    unrelated = [f for f in files if not any(fnmatch.fnmatch(f, g) for g in relevant)]
    return added, deleted, files, unrelated, added_ok.stderr[-300:] if added_ok.returncode else None


ACCOUNT_BLOCK = re.compile(r"(?i)hit your .*limit|usage limit|rate.?limit|\b429\b|not logged in|/login|authenticat|invalid .*token|credit balance")


def new_run_id(task, arm):
    return f"{dt.datetime.utcnow():%Y%m%dT%H%M%SZ}-{task['id']}-{arm}-{uuid.uuid4().hex[:6]}"


def machine_load():
    """One-minute load average, so slow runs on a busy machine can be spotted; None where unsupported."""
    return round(os.getloadavg()[0], 1) if hasattr(os, "getloadavg") else None


def one_run(args, task, arm, out_dir, redact, cli_version, harness_sha, run_id=None):
    run_id = run_id or new_run_id(task, arm)
    art = out_dir / "artifacts" / run_id
    art.mkdir(parents=True)
    root = pathlib.Path(tempfile.mkdtemp(prefix="craftsman-bench-"))
    try:
        work, base_sha = prepare_workdir(task, root)
        before, _ = run_hidden(args, task, work, root, "before")
        visible_before = run_visible_tests(args, task, work)
        load_before = machine_load()
        status, seconds = run_agent(args, arm, task, work, root, art)
        load_after = machine_load()
        after, check_err = run_hidden(args, task, work, root, "after")
        visible_after = run_visible_tests(args, task, work)
        added, deleted, files, unrelated, diff_error = diff_stats(work, base_sha, art, task["relevant_files"])
    finally:
        for name in ("transcript.jsonl", "stderr.txt", "patch.diff"):
            p = art / name
            if p.is_file():
                p.write_text(redact(p.read_text(errors="ignore")))
        if not args.keep:
            shutil.rmtree(root, ignore_errors=True)
    info = parse_transcript(art / "transcript.jsonl")
    (art / "commands.json").write_text(redact(json.dumps(info["commands"], indent=2)))
    (art / "checks.json").write_text(json.dumps({"before": before, "after": after, "stderr": redact(check_err)},
                                                indent=2))
    res, usage, init = info["result"], info["result"].get("usage") or {}, info["init"]
    blocked = bool(res.get("is_error") and ACCOUNT_BLOCK.search(str(res.get("result"))))
    if blocked:
        status = "account_blocked"
    elif res.get("subtype") == "error_max_budget_usd":
        status = "budget_exceeded"
    elif status != "timeout" and res.get("is_error"):
        status = f"agent_error_{res.get('subtype', 'unknown')}"
    s_before, s_after = scored(before), scored(after)
    record = {
        "run_id": run_id,
        "task_id": task["id"],
        "arm": arm,
        "base_sha": base_sha,
        "plugin_version": plugin_version() if uses_plugin(args, arm) else None,
        "model": args.model,
        "effort": args.effort or "cli-default",
        "cli_version": cli_version,
        "permissions": permissions(args),
        "exit_status": status,
        "tests_pass": bool(s_after) and all(s_after.values()),
        "regressions": sum(1 for k, ok in s_before.items() if ok and not s_after.get(k, False)),
        "added_lines": added,
        "deleted_lines": deleted,
        "changed_files": files,
        "unrelated_files": unrelated,
        "evidence_score": None if info["verified_after_edit"] is None else int(info["verified_after_edit"]),
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cache_tokens": (usage.get("cache_creation_input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
        if usage else None,
        "duration_seconds": round(seconds, 1),
        "cost_currency": "USD",
        "cost": res.get("total_cost_usd"),
        "artifact_link": f"artifacts/{run_id}/",
        "details": {
            "dry_run": args.dry_run,
            "timestamp_utc": f"{dt.datetime.utcnow():%Y-%m-%dT%H:%M:%SZ}",
            "harness_sha": harness_sha,
            "os": f"{sys.platform} {os.uname().release}" if hasattr(os, "uname") else sys.platform,
            "load_average": {"before": load_before, "after": load_after},
            "budget_usd": args.max_budget_usd,
            "timeout_seconds": args.timeout,
            "seed": None,
            "prompt_sha256": hashlib.sha256(task["prompt"].encode()).hexdigest()[:16],
            "model_ids": sorted((res.get("modelUsage") or {}).keys()),
            "cache_creation_tokens": usage.get("cache_creation_input_tokens"),
            "cache_read_tokens": usage.get("cache_read_input_tokens"),
            "account_blocked": blocked,
            "has_result": bool(res),
            "diff_error": redact(diff_error) if diff_error else None,
            "hidden_check_error": redact(check_err)[-500:] if not after else None,
            "model_usage": res.get("modelUsage"),
            "first_request": info["first_request"],
            "requests": info["requests"],
            "compactions": info["compactions"],
            "evidence_quoted": evidence_check(task, res.get("result")),
            "arm_definition": (args.arm_defs or {}).get(arm),
            "container": args.container,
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


def uses_plugin(args, arm):
    return args.arm_defs[arm]["plugin"] != "none" if args.arm_defs else arm == "craftsman"


def permissions(args):
    return "container, acceptEdits, Bash, no web, stand-in MCP only" if args.arm_defs else PERMISSIONS


def plugin_version():
    return json.loads((PLUGIN_DIR / ".claude-plugin" / "plugin.json").read_text()).get("version")


def harness_error_record(args, task, arm, cli_version, harness_sha, error, run_id, out_dir):
    """A failed-run record for a run the harness itself could not complete."""
    res = parse_transcript(out_dir / "artifacts" / run_id / "transcript.jsonl")["result"]
    return {
        "run_id": run_id,
        "task_id": task["id"], "arm": arm, "base_sha": None,
        "plugin_version": plugin_version() if uses_plugin(args, arm) else None,
        "model": args.model, "effort": args.effort or "cli-default", "cli_version": cli_version,
        "permissions": permissions(args), "exit_status": "harness_error", "tests_pass": False, "regressions": 0,
        "added_lines": 0, "deleted_lines": 0, "changed_files": [], "unrelated_files": [], "evidence_score": None,
        "input_tokens": None, "output_tokens": None, "cache_tokens": None, "duration_seconds": None,
        "cost_currency": "USD", "cost": res.get("total_cost_usd"), "artifact_link": f"artifacts/{run_id}/",
        "details": {"dry_run": args.dry_run, "harness_sha": harness_sha, "error": error, "has_result": bool(res)},
    }


def budget_left(spent, cap, per_run):
    """False when one more run could pass the total stop. The CLI checks its own cap between turns,
    so a run can end a little over it; a quarter of the cap is held back for that."""
    return cap is None or spent + 1.25 * per_run <= cap


def charge(record, per_run):
    """Cost to count against the stop. A live run without a reported cost counts as its full cap."""
    if record["details"].get("dry_run"):
        return 0.0
    return record["cost"] if isinstance(record.get("cost"), (int, float)) else per_run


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


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--task", action="append", help="task id (repeatable); default: all tasks")
    ap.add_argument("--arm", default="both", help="one arm name, or both (default)")
    ap.add_argument("--arms", help="JSON file with two named arms, for example arms/stage1.json")
    ap.add_argument("--container", help="image for the agent, tests and checks; required for live named arms")
    ap.add_argument("--auth-env-file", help="file outside the repo holding CLAUDE_CODE_OAUTH_TOKEN=...; only its format is checked")
    ap.add_argument("--stop-usd", type=float, help="total stop: no run starts if its cap could pass this")
    ap.add_argument("--start-round", type=int, default=1, help="first round number, to continue a pilot")
    ap.add_argument("--runs", type=int, default=1, help="runs per task per arm (protocol pilot: >= 5)")
    ap.add_argument("--model", default="haiku", help="same for both arms (alias or full model ID)")
    ap.add_argument("--effort", help="same for both arms; omitted = CLI default")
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
    args.arm_defs = load_arms(args.arms) if args.arms else None

    if args.live:  # let a plain kill stop the running container too
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))

    if args.list:
        for t in all_task_ids():
            meta = load_task(t)
            print(f"{t:26} {meta['kind']:9} {meta['scenario']}")
        return 0
    if args.self_test:
        return self_test(args)

    if not args.dry_run and not args.live:
        ap.error("select --dry-run or explicitly enable paid model runs with --live")
    if args.live and args.dry_run:
        ap.error("--live and --dry-run cannot be combined")
    names = tuple(args.arm_defs or ARMS)
    if args.arm != "both" and args.arm not in names:
        ap.error(f"--arm: choose from {', '.join(names)} or both")
    if args.live and args.arm_defs:
        if not args.container or not args.auth_env_file or args.stop_usd is None:
            ap.error("live named arms need --container, --auth-env-file and --stop-usd")
        problem = auth_file_problem(args.auth_env_file)
        if problem:
            ap.error(f"--auth-env-file: {problem}")
    tasks = [load_task(t) for t in (args.task or all_task_ids())]
    arms = list(names) if args.arm == "both" else [args.arm]
    out_dir = pathlib.Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    redact = redactor()
    if args.dry_run:
        cli_version = "dry-run"
    else:
        cli_version = subprocess.run([args.claude, "--version"], capture_output=True, text=True).stdout.strip()
    harness_sha = git(REPO, "rev-parse", "HEAD", check=False).stdout.strip()
    if git(REPO, "status", "--porcelain", "--", "craftsman-plugin", "craftsman-testbed/benchmark/tasks",
           check=False).stdout.strip():
        harness_sha += "+dirty"
    sink_path, pending, spent, silent = out_dir / "runs.jsonl", out_dir / "pending.json", 0.0, 0
    done, recorded = set(), set()
    if not args.dry_run and sink_path.is_file():  # a continued batch keeps counting and skips finished runs
        for rec in (json.loads(ln) for ln in sink_path.read_text().splitlines() if ln.strip()):
            spent += charge(rec, args.max_budget_usd)
            recorded.add(rec["run_id"])
            if not rec["details"].get("dry_run") and rec["exit_status"] not in ("account_blocked", "harness_error"):
                done.add((rec["task_id"], rec["arm"], rec["details"].get("round")))
    if not args.dry_run and pending.is_file():  # an interrupted run: its cost is unknown, so charge the cap
        lost = json.loads(pending.read_text())
        if lost["run_id"] in recorded:  # stopped after the record was written, so it is already counted
            lost = None
        pending.unlink()
    else:
        lost = None
    if lost:
        rec = harness_error_record(args, load_task(lost["task"]), lost["arm"], cli_version, harness_sha,
                                   "interrupted", lost["run_id"], out_dir)
        rec["details"]["round"] = lost["round"]
        with open(sink_path, "a") as sink:
            sink.write(json.dumps(rec) + "\n")
        spent += charge(rec, args.max_budget_usd)
    if args.stop_usd is not None and not args.dry_run:
        print(f"counted so far in {sink_path.name}: ${spent:.2f} of ${args.stop_usd:.2f}")
    with open(sink_path, "a") as sink:
        for i in range(args.start_round - 1, args.start_round - 1 + args.runs):
            order = arms if i % 2 == 0 else arms[::-1]  # alternate arm order between rounds
            for task in tasks:
                for arm in order:
                    if args.arm_defs and (task["id"], arm, i + 1) in done:
                        continue
                    if not args.dry_run and not budget_left(spent, args.stop_usd, args.max_budget_usd):
                        print(f"stopped: ${spent:.2f} spent, and one more run could pass ${args.stop_usd:.2f}")
                        return 3
                    run_id = new_run_id(task, arm)
                    if not args.dry_run:
                        marker = pending.with_suffix(".tmp")
                        marker.write_text(json.dumps({"task": task["id"], "arm": arm, "round": i + 1, "run_id": run_id}))
                        os.replace(marker, pending)
                    try:
                        rec = one_run(args, task, arm, out_dir, redact, cli_version, harness_sha, run_id)
                    except Exception as e:  # count the run as a failure instead of losing it
                        rec = harness_error_record(args, task, arm, cli_version, harness_sha, redact(repr(e)), run_id, out_dir)
                    rec["details"]["round"] = i + 1
                    sink.write(json.dumps(rec) + "\n")
                    sink.flush()
                    pending.unlink(missing_ok=True)
                    spent += charge(rec, args.max_budget_usd)
                    silent = 0 if rec["details"].get("has_result") or rec["exit_status"] == "timeout" else silent + 1
                    print(f"{rec['run_id']}: exit={rec['exit_status']} tests_pass={rec['tests_pass']} "
                          f"regressions={rec['regressions']} cost={rec['cost']} {rec['duration_seconds']}s")
                    if not args.dry_run and rec["details"].get("account_blocked"):
                        print("stopped: the account is limited or logged out; this run stays in the results")
                        return 4
                    if not args.dry_run and silent == 2:
                        print("stopped: two runs in a row ended without a result from the CLI")
                        return 5
    return 0


if __name__ == "__main__":
    sys.exit(main())
