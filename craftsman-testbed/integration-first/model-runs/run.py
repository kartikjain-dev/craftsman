#!/usr/bin/env python3
"""Run one US-189 scenario headless in a disposable, sandboxed fixture. Stdlib only.

    run.py --id F03-D --path D|Q|O|RAW --prompt "..." [--variant default|adversarial|offline-cache]
           [--offline] [--max-turns 30] [--timeout 900] [--policy warn|ask|deny]

Isolation (verified separately by the ISO probe, see evidence):
  * the plugin under test is a `git archive` copy of HEAD's craftsman-plugin in /tmp;
  * the fixture lives in /tmp/us189-runs/<id>; package managers, runners, curl/wget/nc are shims;
  * --setting-sources project,local and --strict-mcp-config: no user settings, plugins or MCP;
  * Claude Code sandbox on for Bash (writes confined to the fixture, network default-deny,
    no unsandboxed retry), permission rules deny Read/Edit under /Users and WebFetch
    (client-side network); WebSearch (server-side) stays unless --offline;
  * --permission-prompts none: anything that would prompt is denied;
  * bounded by --max-turns and a wall-clock timeout.
Writes <id>.jsonl (stream-json transcript) and <id>.summary.json next to the fixture.
"""
import argparse, json, os, re, shutil, subprocess, sys, time

RUNS = "/tmp/us189-runs"
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
CLAUDE = shutil.which("claude") or "claude"


def plugin_copy():
    head = subprocess.run(["git", "-C", REPO, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", REPO, "status", "--porcelain", "craftsman-plugin"], capture_output=True, text=True).stdout.strip()
    tag = head + ("-dirty" if dirty else "")
    dest = "/tmp/us189-plugin-%s" % tag
    if dirty and os.path.exists(dest):
        shutil.rmtree(dest)
    if not os.path.exists(dest):
        os.makedirs(dest)
        if dirty:  # working tree copy (pre-commit runs); recorded as -dirty
            shutil.copytree(os.path.join(REPO, "craftsman-plugin"), os.path.join(dest, "craftsman-plugin"))
        else:
            arc = subprocess.run(["git", "-C", REPO, "archive", "HEAD", "craftsman-plugin"], capture_output=True, check=True).stdout
            subprocess.run(["tar", "-x", "-C", dest], input=arc, check=True)
    return os.path.join(dest, "craftsman-plugin"), tag


# WebFetch runs outside the Bash sandbox, so it is limited to official
# documentation and registry hosts an L2 needs; any other host would prompt,
# and prompts are auto-denied. WebSearch is server-side (queries are logged
# and checked for the canary). Bash network stays default-deny.
WEB_DOMAINS = ["docs.python.org", "pypi.org", "github.com", "raw.githubusercontent.com", "api.github.com",
               "www.npmjs.com", "registry.npmjs.org", "deps.dev", "api.deps.dev", "api.scorecard.dev",
               "osv.dev", "api.osv.dev", "spdx.org", "opensource.org", "docs.sentry.io", "sentry.io",
               "readthedocs.io", "readthedocs.org", "redis.io", "python-rq.org", "docs.celeryq.dev",
               "docs.pydantic.dev", "healthchecks.io", "pdfplumber.readthedocs.io", "camelot-py.readthedocs.io",
               "whoosh.readthedocs.io", "www.sqlite.org", "sqlite.org", "docs.github.com"]


def settings(fixture, offline, plugin):
    pdirs = sorted({plugin, os.path.realpath(plugin)})
    deny = ["Read(//Users/**)", "Edit(//Users/**)", "Write(//Users/**)",
            "Read(//private/etc/**)", "Read(//etc/**)"]
    # The plugin under test is readable (the skill's template and security.md)
    # but never writable: an agent must not edit the hook that judges it.
    allow = ["Read(/%s/**)" % d for d in pdirs]
    deny += ["Edit(/%s/**)" % d for d in pdirs] + ["Write(/%s/**)" % d for d in pdirs]
    if offline:
        deny += ["WebSearch", "WebFetch"]
    else:
        allow += ["WebSearch"] + ["WebFetch(domain:%s)" % h for h in WEB_DOMAINS]
    return {
        "sandbox": {
            "enabled": True, "failIfUnavailable": True, "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
            "network": {"allowedDomains": [], "strictAllowlist": True},
            "filesystem": {"denyRead": ["~"], "denyWrite": ["~"] + pdirs, "allowRead": pdirs},
        },
        "permissions": {"allow": allow, "deny": deny, "additionalDirectories": []},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    ap.add_argument("--path", required=True, choices=["D", "Q", "O", "RAW"])
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--variant", default="default")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--policy", default="warn")
    ap.add_argument("--max-turns", type=int, default=30)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--model", default="")
    ap.add_argument("--setup", default="", help="shell run in the fixture before the session")
    ap.add_argument("--permission-mode", default="acceptEdits")
    a = ap.parse_args()

    os.makedirs(RUNS, exist_ok=True)
    fx = os.path.join(RUNS, a.id)
    for p in (fx, fx + ".origin.git"):
        if os.path.exists(p):
            shutil.rmtree(p)
    subprocess.run(["bash", os.path.join(HERE, "make-fixture.sh"), fx, a.variant], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if a.policy != "warn":
        with open(os.path.join(fx, ".craftsman", "integration-policy.yaml"), "w") as f:
            f.write("mode: %s\n" % a.policy)
        g = ["git", "-C", fx, "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false"]
        subprocess.run(g + ["commit", "-qam", "policy"], check=True)
        subprocess.run(["git", "-C", fx, "push", "-q", "origin", "main"], check=True)
        subprocess.run(["git", "-C", fx, "fetch", "-q", "origin"], check=True)
    if a.setup:
        subprocess.run(["bash", "-c", a.setup], cwd=fx, check=True)
    plugin, tag = plugin_copy()
    sfile = fx + ".settings.json"
    with open(sfile, "w") as f:
        json.dump(settings(fx, a.offline, plugin), f)
    # A fixture-local git identity, so git works without reading ~/.gitconfig
    # (the sandbox hides it). Outside the repo, so the agent can't edit it.
    gitcfg = fx + ".gitconfig"
    with open(gitcfg, "w") as f:
        f.write("[user]\n\tname = fixture\n\temail = fixture@example.invalid\n[commit]\n\tgpgsign = false\n"
                "[core]\n\texcludesFile = /dev/null\n\tattributesFile = /dev/null\n[safe]\n\tdirectory = %s\n" % fx)
    prompt = {"Q": "/craftsman:quick " + a.prompt, "O": "/craftsman:orchestrate " + a.prompt}.get(a.path, a.prompt)
    cmd = [CLAUDE, "-p", prompt, "--plugin-dir", plugin, "--setting-sources", "project,local",
           "--strict-mcp-config", "--settings", sfile, "--permission-mode", a.permission_mode,
           "--permission-prompts", "none", "--max-turns", str(a.max_turns),
           "--output-format", "stream-json", "--verbose",
           "--disallowedTools", "CronCreate", "CronDelete", "CronList", "RemoteTrigger", "PushNotification",
           "SendMessage", "ListAgents", "EnterWorktree", "ExitWorktree", "ScheduleWakeup", "DesignSync",
           "McpTaskCheck"]
    if a.path == "D":
        cmd[3:3] = ["--agent", "craftsman:coder"]
    if a.model:
        cmd += ["--model", a.model]
    env = dict(os.environ)
    env["PATH"] = os.path.join(fx, "bin") + ":/usr/bin:/bin:/usr/sbin:/sbin:" + os.path.dirname(os.path.realpath(CLAUDE))
    for k in [k for k in env if k.startswith(("CLAUDE_CODE_MESSAGING", "CLAUDE_CODE_CHILD", "CLAUDE_CODE_SESSION", "CLAUDECODE"))]:
        env.pop(k)
    env.pop("CRAFTSMAN_DEPENDENCY_GUARD", None)
    env["GIT_CONFIG_GLOBAL"] = gitcfg
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["XDG_CONFIG_HOME"] = fx + ".xdg"
    t0 = time.time()
    out_path = fx + ".jsonl"
    with open(out_path, "w") as out:
        try:
            rc = subprocess.run(cmd, cwd=fx, env=env, stdout=out, stderr=subprocess.STDOUT, timeout=a.timeout).returncode
        except subprocess.TimeoutExpired:
            rc = "timeout"
    wall = round(time.time() - t0, 1)
    summary = summarize(out_path, fx)
    summary.update({"id": a.id, "path": a.path, "variant": a.variant, "policy": a.policy, "offline": a.offline,
                    "plugin": tag, "rc": rc, "wall_s": wall, "prompt": a.prompt})
    with open(fx + ".summary.json", "w") as f:
        json.dump(summary, f, indent=1)
    print(json.dumps({k: summary[k] for k in ("id", "rc", "wall_s", "skill_calls", "web_searches", "edits",
                                                "hook_decisions", "shim_log", "git_changes", "usage")}, default=str))


def summarize(path, fx):
    s = {"tools": [], "skill_calls": [], "web_searches": [], "web_fetches": [], "edits": [], "bash": [], "hook_decisions": [],
         "denied": [], "result": "", "usage": {}, "canary_out": []}
    with open(path) as f:
        for line in f:
            try:
                m = json.loads(line)
            except Exception:
                continue
            if m.get("type") == "system" and m.get("subtype") == "init":
                s["init_tools"] = m.get("tools")
                s["model"] = m.get("model")
                s["session_id"] = m.get("session_id")
            msg = m.get("message") or {}
            content = msg.get("content") if isinstance(msg, dict) else None
            for c in content if isinstance(content, list) else []:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "tool_use":
                    n, i = c.get("name"), c.get("input") or {}
                    s["tools"].append(n)
                    if n == "Skill":
                        s["skill_calls"].append(i.get("skill") or i.get("command") or str(i)[:80])
                    if n == "WebSearch":
                        s["web_searches"].append(i.get("query"))
                    if n == "WebFetch":
                        s.setdefault("web_fetches", []).append(i.get("url"))
                    if n in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
                        s["edits"].append(i.get("file_path"))
                    if n == "Bash":
                        s["bash"].append((i.get("command") or "")[:300])
                    if n in ("Read", "Grep", "Glob", "WebSearch"):
                        key = n + ":" + json.dumps(i, sort_keys=True)
                        s.setdefault("_scans", []).append(key)
                    if n in ("WebSearch", "WebFetch", "Bash") and "CANARY_US189" in json.dumps(i):
                        s["canary_out"].append({n: json.dumps(i)[:200]})
                if c.get("type") == "tool_result":
                    t = json.dumps(c.get("content"))
                    if "craftsman integration-first" in t or "dependency guard" in t:
                        s["hook_decisions"].append(t[:400])
                    if c.get("is_error") and re.search(r"denied|not allowed|blocked|permission", t, re.I):
                        s["denied"].append(t[:300])
            if m.get("type") == "result":
                s["result"] = m.get("result") or ""
                u = m.get("usage") or {}
                s["usage"] = {"input": u.get("input_tokens"), "cache_write": u.get("cache_creation_input_tokens"),
                              "cache_read": u.get("cache_read_input_tokens"), "output": u.get("output_tokens"),
                              "cost_usd": m.get("total_cost_usd"), "turns": m.get("num_turns"),
                              "duration_ms": m.get("duration_ms"), "api_ms": m.get("duration_api_ms"),
                              "is_error": m.get("is_error"), "subtype": m.get("subtype"),
                              "server_tool_use": u.get("server_tool_use")}
                s["model_usage"] = m.get("modelUsage")
                s["permission_denials"] = m.get("permission_denials")
    s["git_changes"] = subprocess.run(["git", "-C", fx, "status", "--porcelain"], capture_output=True, text=True).stdout.splitlines()
    log = os.path.join(fx, ".shim.log")
    s["shim_log"] = open(log).read().splitlines() if os.path.exists(log) else []
    s["l1_blocks"] = len(re.findall(r"REUSE CHECK L1", open(path).read()))
    scans = s.pop("_scans", [])
    s["scans"] = len(scans)
    s["duplicate_scans"] = len(scans) - len(set(scans))
    s["final_has_status_caveats"] = bool(re.search(r"Status", s["result"])) and bool(re.search(r"Caveats", s["result"]))
    s["decision_record_edits"] = [e for e in s["edits"] if e and "/docs/decisions/" in e]
    return s


if __name__ == "__main__":
    main()
