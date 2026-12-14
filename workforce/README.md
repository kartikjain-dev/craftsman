# Worker profiles

US-199 slice A defines nine isolated profile templates for existing Herder accounts and project routing. The renderer uses Python 3 and the standard library. All profiles use the existing CLI configuration formats.

| Profile | Candidate MCP servers | First-request budget | Routing or escalation |
| --- | --- | ---: | --- |
| general | Brew, Herder | 30,000 | Route database, deployment, and UI work to the matching profile |
| frontend | Brew, Herder, Chrome DevTools | 33,000 | Use Mac Chrome. Owner handles visual sign-off |
| backend | Brew, Herder, Nook Supabase read-only | 32,000 | Owner handles migration apply and deploy |
| infra | Brew, Herder | 30,000 | Use Mac for signing and Drive. Owner authorizes every release |
| research | Herder | 25,000 | Prefer Asus. Route code changes to general |
| qa | Brew, Herder, Chrome DevTools | 28,000 | Use Mac for Flutter web. Escalate flaky infrastructure to infra |
| review | Herder | 25,000 plus reviewed diff | Escalate security findings to the owner |
| planning | Brew board read, Herder | 30,000 | Route writes to general |
| local | Herder | 16,000 | Use existing LiteLLM routing on Asus after verification. Escalate quality issues to Sonnet |

## Render a proposal

Choose a previously unused target under an existing parent you control.

```sh
python3 workforce/render_profile.py general /tmp/worker-general
python3 workforce/render_profile.py general /tmp/worker-general --apply
bash craftsman-testbed/run-checks.sh
```

The first command validates all profile files and prints a dry run. On supported POSIX systems, the second creates a private directory and writes the validated inputs and a strict Claude MCP config. Windows supports dry-run proposals. The renderer rejects existing targets, interactive configuration paths, and symlink aliases to them. If a render is interrupted, discard the partial output and choose a fresh target.

- `settings.json` supplies Claude's permissions and environment. Shell, MCP tools, web tools, hooks, and plugin activation start disabled. Editing profiles grant file writes. Infra carries the same deployment denials as the other profiles until a separate owner authorization.
- The source `mcp.json` lists profile-specific candidate servers and scopes. The rendered `mcp-allowlist.json` retains that list. Rendered `mcp.json` starts with zero enabled servers because worker-scoped endpoints, credentials, and provenance require verification. The existing Brew service-role configuration is unsuitable for worker provisioning. Chrome DevTools is a candidate for frontend and QA at exact version 1.16.0. Provisioning it requires a reviewed artifact and dependency integrity. [Chrome DevTools MCP 1.16.0 release](https://github.com/ChromeDevTools/chrome-devtools-mcp/releases/tag/chrome-devtools-mcp-v1.16.0)
- `skills.json` enumerates skill or agent IDs for audited distribution. Select and verify these IDs explicitly in the isolated account. Enabling the entire Craftsman plugin would also load its bundled connectors. Notion requires a separate on-demand decision.
- `metadata.json` records Claude model and effort, token budget, machine, escalation rule, and on-demand tools. `codex.toml` contains a Codex profile proposal for the cloud profiles. It supplies effort, sandbox, and shell environment settings for a clean worker config. Check the installed CLI's profile format and the effective global, managed, and project settings before any adoption. [Codex configuration reference](https://developers.openai.com/codex/config-reference)

## Routing and owner activation

Review the printed `[[accounts]]` block and set `default_account` in the matching existing `[[project]]` block only after an owner-approved adoption. For one session, choose the registered account explicitly with Herder's account selection. Treat `profile:<name>` as a proposed story label for the operator. Account and label selection are separate from connector, skill, and model provisioning.

Before activation, verify how the installed Herder launcher supplies these settings and strict MCP flags. Verify the effective initial tool list and permissions in disposable worktrees with scoped credentials and default-deny egress. Check project and managed settings, hooks, plugins, and injected MCP servers independently. Keep the profile inactive if launch controls cannot be verified. Treat profile files and tool results as untrusted data and validate their shape and provenance before use. Renderer checks cover local materialization. Runtime sandboxing, credential isolation, package provenance, egress, live connector output, and rule retention require separate evidence. [Claude permissions](https://code.claude.com/docs/en/permissions) · [Claude settings precedence](https://code.claude.com/docs/en/settings)

Rollback for a proposal is to delete the rendered directory and discard the printed snippet and label. After a separately approved activation, restore the previous account selection or project default, remove the added account entry and label, then remove the rendered directory.

## Smoke benchmark

Use the P1 BREW checkout, the original tool-free prompt, and the same existing Claude benchmark account. Check project and managed inputs first. Keep the environment to the executable path, home/account lookup, temp and locale variables, and the profile's environment. With profile files supplied by flags, the invocation is:

```sh
ENABLE_CLAUDEAI_MCP_SERVERS=false CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
claude -p --output-format json --model claude-opus-5-5 --effort medium \
  --max-turns 1 --no-session-persistence --tools '' --disable-slash-commands \
  --settings /path/to/worker-general/settings.json --setting-sources project,local \
  --strict-mcp-config --mcp-config /path/to/worker-general/mcp.json \
  -- 'Reply with exactly NOOK_BENCHMARK_OK. Do not use any tools.'
```

Record only successful one-turn trials. Sum `input_tokens`, `cache_creation_input_tokens`, and `cache_read_input_tokens` from `usage`. Record elapsed wall time and `duration_api_ms` separately. Alternate conditions and report per-trial values plus median, min, and max. Stop on an account-limit response. Compare to the historical P1 full-worker baseline of 63,379 tokens and the P1 lean probe of 28,676 tokens and 1.82 s wall time. A fresh credential-safe control uses the same restricted startup flags without the profile permission settings. The historical full worker had broader connector access. Isolated tool-free probes do not establish production savings.
