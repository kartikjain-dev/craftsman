# Optimization profiles (`cw.profile.v1`, draft)

A profile says how much context, tooling and output a task should use. Profiles are data for a
router, a session launcher or a person to read. **Nothing in Craftsman loads or activates one**, and
the numbers are starting points, not measured results.

| Profile | Use it for | MCP tools kept | Escalates to |
|---|---|---|---|
| `economy` | Small, clearly scoped changes with a deterministic check | Only those the task names | `balanced` |
| `balanced` | Features, ordinary bugs, reviews | Only those the task names | `deep`, after asking |
| `deep` | Architecture, security-sensitive or repeatedly failing work | All the host allows | Asks the owner |
| `local-first` | Work that must stay on local models and data | None | Asks the owner |

```bash
python3 craftsman-plugin/scripts/profiles.py list
python3 craftsman-plugin/scripts/profiles.py validate
python3 craftsman-plugin/scripts/profiles.py run --repo-default economy
python3 craftsman-plugin/scripts/profiles.py resolve economy --host host.json --task-mcp mcp__tracker__get
```

`host.json` holds what the host already allows, as exact names:

```json
{"tools": ["Read", "Edit", "Bash"], "mcp_tools": ["mcp__tracker__get"], "deny": ["Bash(git push *)"], "approval_gates": ["merge", "deploy"]}
```

## Run policy

`run-policy.json` (`cw.run-policy.v1`, draft) says which model, effort, review and verification go with each
profile version. It is separate from the profiles, which stay independent of the model. Any change to a value in
it needs a new map `version`: the line a run records names the map by it.

| Profile | Model | Effort | Review | Verification |
|---|---|---|---|---|
| `economy` | Sonnet | medium | one independent | focused |
| `balanced` | Sonnet; Opus when the task is unclear | medium | one independent | focused |
| `deep` | Opus | high | blind, then reconciled | focused, with stage receipts |
| `local-first` | a local model | none | one independent, also local; a cloud review needs the owner's yes | cited lines |

`profiles.py run` takes the pinned profile (`--pin`), else the repository's default (`--repo-default`), else
`balanced`, and prints the choice as JSON. A pin leaves a repository default of `deep` or `local-first` only with
the owner's approval, which the caller states with `--leave-approved`. `--unclear` takes the map's stronger model. A
pinned model (`--model`) beats the map, except on a local run, which it could move to a cloud; a cloud run refuses
`local` and `ollama/` names, and no other name is checked against a provider. The `record` field is one line to put
in the run's log, so that what was asked for can be read beside what ran:

```text
profile balanced@0.2.0 (default); run-policy 0.1.0; requested model sonnet, effort medium; cloud run
```

Keep the `ref` for the whole run; a change of profile starts a new attempt. The map only adds to a review: what
the change's risk asks for still applies. It has no key for an approval gate, a permission or a spending limit,
so a profile cannot loosen one. Nothing here starts a run or switches a model.

### Reading ids and versions from another program

`profiles.py list --json` validates every shipped profile, then prints their identity:

```json
{"schema": "cw.profile.v1", "profiles": [{"id": "economy", "version": "0.1.0", "ref": "economy@0.1.0"}]}
```

For `cw.profile.v1`, `schema`, `id`, `version` and `ref` keep their names and meaning, and the order
is fixed: `economy`, `balanced`, `deep`, `local-first`. New keys may be added, so ignore unknown ones.
Exit code 1 means a profile is invalid: use none of them. Record `ref` with a decision, because a
changed profile always gets a new version. Reading `id` and `version` straight from
`profiles/<id>.json` gives the same values without the validation.

## Rules the validator enforces

- **Narrow only.** There is no field for allowing a tool or changing a permission mode, and unknown
  keys are errors. `resolve` returns a subset of the host's tools, the union of both deny lists and
  the host's approval gates unchanged. An MCP tool the task needs but cannot have is listed under
  `unavailable_mcp_tools`; it is never added.
- **Safety and evidence survive.** `preserve` must list security rules, approval gates, exact
  errors, exit codes and original evidence. Compression must keep the original and must never touch
  errors, failed commands, security findings or a diff under review.
- **Budgets are soft.** Going over one is reported, or asked about. It never stops work, cuts an
  instruction file or skips a check.
- **Local stays local.** `local-first` denies web and MCP tools and cannot escalate by itself. In the run policy
  it alone runs locally, is reviewed locally and is verified by cited lines.
- **Deep asks.** A profile that moves up to `deep` needs approval, and the run policy cannot drop `deep`'s blind
  review or stage receipts.
- **No copied prompts.** A profile names existing skills. `smallest-change-first` and
  `integration-first` already cover reuse and minimal changes; `caveats-and-status` and
  `commit-craft` are always on.

## Fields

| Field | Meaning |
|---|---|
| `id`, `version` | Referenced together as `economy@0.1.0`. Any change to a value needs a new version |
| `skills` | `always`, and `on_demand` when the skill's own description applies |
| `mcp_tools` | `source`: `none`, `task_declared` or `host`. `defer_schemas` loads a tool's schema only when it is needed |
| `deny_tools` | Extra denials, as exact names or a prefix ending in `*` |
| `instruction_budget` | Target size of the first request, in tokens |
| `discovery` | Order of lookup from cheapest to most expensive, files to open before planning, and web use |
| `output_compression` | `none`, or `native` (the CLI's own output limits). A third-party engine needs its own evaluation and a new schema version |
| `verbosity` | Style of prose only; errors and evidence are quoted in full |
| `compaction` | Context size at which to compact (at least 10,000 and above the instruction budget), and what the summary must carry |
| `soft_token_budget` | Cache writes and output per session, kept apart because they are priced differently |
| `escalation` | When to move up, to which profile, and whether that needs approval |
| `preserve` | Fixed list; see the rules above |

A host applies these with its own settings. In Claude Code, for example, the compaction size maps to
`CLAUDE_CODE_AUTO_COMPACT_WINDOW`, which accepts 100,000 tokens or more (so a host must refuse a
smaller profile value there, not raise it silently), and `max_result_chars` for
shell output maps to `BASH_MAX_OUTPUT_LENGTH`. Check that the full output is still retrievable
before lowering that limit. Keep account, repository and product values in private
[workspace overlays](../skills/workspace-overlays/SKILL.md), not here.

To stop using a profile, launch the next session without it. There is no state to undo.
