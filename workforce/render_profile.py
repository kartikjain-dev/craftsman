#!/usr/bin/env python3
"""Validate and render the US-199 worker profile templates."""

import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent / "profiles"
APPLY_SUPPORTED = (
    os.name == "posix"
    and hasattr(os, "O_DIRECTORY")
    and hasattr(os, "O_NOFOLLOW")
    and {os.open, os.mkdir} <= os.supports_dir_fd
)
OWNER_DIRS = (".claude", ".claude-second", ".claude-claude-bufferr", ".codex", ".config/herder")
RELEASE_DENIES = (
    "Bash(*merge.sh*)",
    "Bash(*deploy-vercel.sh*)",
    "Bash(*supabase*db*push*)",
    "Bash(*supabase*deploy*)",
)
ENV = {
    "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
}
OPUS = "claude-opus-5-5"
SONNET = "claude-sonnet-5-5"
BREW_HERDER = ("brew", "herder")
SERVER_SPECS = {
    "brew": {"scope": "worker-scoped"},
    "herder": {"scope": "session-scoped"},
    "supabase": {"scope": "nook-read-only"},
    "chrome-devtools": {"scope": "isolated-browser", "version": "1.16.0"},
}
# Profile data is separate from the trusted maximum grants enforced here.
# Model, effort, budget, machine, escalation, server candidates, skills, on-demand tools, writes
POLICIES = {
    "general": (OPUS, "medium", 30000, "mac-or-asus", "route-by-task",
                BREW_HERDER, ("smallest-change-first",), ("notion",), True),
    "frontend": (OPUS, "medium", 33000, "mac", "owner-visual-signoff",
                 (*BREW_HERDER, "chrome-devtools"),
                 ("ui-craft", "design-everyday-things", "ios-hig-design", "lean-ux",
                  "microinteractions", "refactoring-ui", "steve-jobs-design-review",
                  "top-design", "ux-heuristics", "web-typography"), ("figma", "vercel"), True),
    "backend": (OPUS, "medium", 32000, "mac-or-asus", "owner-db-apply",
                (*BREW_HERDER, "supabase"), ("brew-supabase",), ("supabase-write",), True),
    "infra": (OPUS, "high", 30000, "mac", "owner-release",
              BREW_HERDER, ("brew-apk",), ("vercel-read",), True),
    "research": (SONNET, "medium", 25000, "asus-preferred", "general-for-writes",
                 ("herder",), ("instagram-research", "youtube-research",
                               "github-repo-scout", "deep-research"), ("web-fetch",), False),
    "qa": (SONNET, "medium", 28000, "mac-for-flutter-web", "infra-for-flakes",
           (*BREW_HERDER, "chrome-devtools"), ("agent:tester",), ("playwright",), False),
    "review": (OPUS, "high", 25000, "mac-or-asus", "owner-security-finding",
               ("herder",), ("agent:reviewer",), (), False),
    "planning": (OPUS, "high", 30000, "mac-or-asus", "general-for-writes",
                 BREW_HERDER, ("ideation-first", "agent:Plan"), ("notion-read",), False),
    "local": ("local-via-litellm", None, 16000, "asus", "sonnet-on-quality-miss",
              ("herder",), (), (), False),
}


def expected_files(name):
    model, effort, budget, machine, escalation, servers, skills, on_demand, writes = POLICIES[name]
    allowed_tools = ["Read", "Glob", "Grep"]
    if writes:
        allowed_tools += ["Edit", "Write"]
    files = {
        "settings.json": {
            "env": ENV,
            "enabledPlugins": {"craftsman@craftsman": False},
            "disableAllHooks": True,
            "disableClaudeAiConnectors": True,
            "permissions": {
                "defaultMode": "dontAsk",
                "disableBypassPermissionsMode": "disable",
                "allow": allowed_tools,
                "deny": [*RELEASE_DENIES, "Bash", "WebFetch", "WebSearch", "Agent", "mcp__*"],
            },
        },
        "metadata.json": {
            "schema_version": 1,
            "model": model,
            "effort": effort,
            "first_request_context_budget": budget,
            "machine": machine,
            "escalation": escalation,
            "on_demand_tools": list(on_demand),
        },
        "mcp.json": {
            "allowlist": {
                server: {"scope": "board-read"} if name == "planning" and server == "brew"
                else SERVER_SPECS[server]
                for server in servers
            },
        },
        "skills.json": {"allowlist": list(skills)},
    }
    if name != "local":
        sandbox = "workspace-write" if writes else "read-only"
        files["codex.toml"] = (
            f"[profiles.{name}]\n"
            f'model_reasoning_effort = "{effort}"\n'
            f'sandbox_mode = "{sandbox}"\n'
            'approval_policy = "never"\n'
            'web_search = "disabled"\n'
            f'\n[profiles.{name}.shell_environment_policy]\n'
            'inherit = "none"\n'
        )
    return files


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def validated_files(name, source):
    expected = expected_files(name)
    if {entry.name for entry in source.iterdir()} != expected.keys():
        raise ValueError("unexpected or missing profile files")
    validated = {}
    for filename, policy in expected.items():
        path = source / filename
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"{filename}: expected a regular file")
        raw = path.read_text(encoding="utf-8")
        value = json.loads(raw, object_pairs_hook=unique_object) if filename.endswith(".json") else raw
        # Canonical JSON comparison also distinguishes true, 1 and 1.0.
        if json.dumps(value, sort_keys=True) != json.dumps(policy, sort_keys=True):
            raise ValueError(f"{filename}: schema or profile policy mismatch")
        validated[filename] = value
    return validated


def refuse_owner_dir(target):
    home = Path.home()
    for path in (home / item for item in OWNER_DIRS):
        for protected in (path, path.resolve()):
            protected_name = str(protected).casefold()
            target_name = str(target).casefold()
            if target_name == protected_name or target_name.startswith(protected_name + os.sep):
                raise ValueError("target is inside a protected interactive config directory")


def new_target(path):
    path = path.expanduser()
    if path.is_symlink():
        raise ValueError("target must not be a symlink")
    target = path.resolve()
    refuse_owner_dir(target)
    if not target.parent.is_dir():
        raise ValueError("target parent must already exist")
    if target.exists():
        raise ValueError("target must be a new directory")
    return target


def create_output_dir(target):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    # Open canonical path components without following links introduced after validation.
    parent = os.open(target.anchor, flags)
    try:
        for component in target.parts[1:-1]:
            child = os.open(component, flags, dir_fd=parent)
            os.close(parent)
            parent = child
        os.mkdir(target.name, mode=0o700, dir_fd=parent)
        return os.open(target.name, flags, dir_fd=parent)
    finally:
        os.close(parent)


def render(name, target, apply=False, root=ROOT):
    if apply and not APPLY_SUPPORTED:
        raise ValueError("--apply requires POSIX directory safety support. Use dry-run on this platform.")
    files = validated_files(name, root / name)
    target = new_target(target)
    if apply:
        # The candidate allowlist has no endpoints, commands or credentials. An
        # unprovisioned connector therefore cannot start, including at CLI startup.
        files["mcp-allowlist.json"] = files["mcp.json"]
        files["mcp.json"] = {"mcpServers": {}}
        directory = create_output_dir(target)
        try:
            for filename, value in files.items():
                content = value if isinstance(value, str) else json.dumps(value, indent=2) + "\n"
                fd = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(content)
        finally:
            os.close(directory)
    return target


def proposal(name, target):
    account = f"worker-{name}"
    return (
        "# Proposed account for owner review. Profile files alone do not configure launch flags.\n"
        f'[[accounts]]\nid = "{account}"\nprovider = "claude"\n'
        f'label = "Worker ({name})"\nconfig_dir = {json.dumps(str(target), ensure_ascii=False)}\n'
        "# In the existing [[project]] entry, review this proposed setting:\n"
        f'# default_account = "{account}"\n'
        f"# Proposed story label: profile:{name}"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=POLICIES)
    parser.add_argument("target", type=Path)
    parser.add_argument("--apply", action="store_true", help="write to a new directory")
    args = parser.parse_args()
    try:
        target = render(args.profile, args.target, apply=args.apply)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Profile refused: {error}\n")
    print("Rendered" if args.apply else "Dry run for", json.dumps(str(target)))
    print(proposal(args.profile, target))


if __name__ == "__main__":
    main()
