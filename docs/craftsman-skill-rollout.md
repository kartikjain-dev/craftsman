# Craftsman skill distribution and rollout

Edit skills and their bundled files under `craftsman-plugin/skills`. The Codex
distribution carries those bytes and uses the existing exporter's custom-agent
renderer. `manifest.json` records the plugin version and the SHA-256 of every
payload file. Resolve `<skill base directory>` against the loaded skill's
directory if copying a portable payload to another machine.

Run these commands from the repository root. The version report uses Python
3.11 or newer for TOML parsing. The live resource report uses macOS
`sandbox-exec` to constrain the Herder CLI to loopback and deny its file writes.
Both reports use local inputs. Distribution builds, drift checks and the version
report require POSIX filesystem safeguards. On Windows they report the missing
safeguards and exit before inspecting or writing the target. An offline idle fixture can supply
`sessions.json`, `ps.txt`, and optionally `herder.db` through `--snapshot`.

## Stages and approval

| Stage | Verification | Approval and rollback |
| --- | --- | --- |
| 1. Isolated review | Run `bash craftsman-testbed/run-checks.sh` and `claude plugin validate --strict ./craftsman-plugin`. Review the validation workflow for the PR head. | Lead reviews the isolated PR under D10, D13 and D16. Close the PR or revert its commits to withdraw the change. |
| 2. Distribution and baseline | Set `stage_dir=$(mktemp -d)`. Run `craftsman-plugin/scripts/craftsman-export codex --out "$stage_dir/codex"` and repeat in a second empty directory. Compare manifests and run `craftsman-plugin/scripts/craftsman-export codex --check "$stage_dir/codex"`. Capture `python3.11 -IB craftsman-plugin/scripts/craftsman-version-report` and `craftsman-plugin/scripts/craftsman-idle-report --redact-ids`. | Lead verifies the artifacts and reports. Discard the isolated output to roll back. |
| 3. One worker pilot | After approval, snapshot that worker's plugin registration, plugin settings, and owned skill files. Run the version report and `craftsman-plugin/scripts/craftsman-export codex --check "$pilot_skills"`, where `pilot_skills` is the approved isolated skills directory. Verify the expected version, enablement, hashes and duplicate-skill behavior before considering further rollout. | Owner approves the exact worker and pinned artifact after the independent US-189 gate. Restore that worker's snapshot and rerun the reports if any check fails. |
| 4. Wider rollout | Repeat the version report and target drift check for each approved profile. Verify only the intended plugin and shared copies are enabled, and reconcile unrelated skills before interpreting shared-directory extras. | Owner separately approves each live profile and any release. Restore its previous pinned plugin, registration, settings and owned skill snapshot on failure. |

This PR covers stages 1 and 2. The owner approves any future worker pilot,
live profile change, sync or release.

## Reading the reports

- `--out` accepts a new child of an existing parent directory or an empty
  directory. Use a fresh destination after an interrupted build. The exporter
  writes the manifest last. The existing Codex install command remains available.
- `--check` accepts the distribution root or a skills directory. It compares
  payload files in skill directories and returns 1 for drift, including an
  unknown version when no distribution manifest is present. In a shared skills
  directory, unrelated skill directories appear as extras. Legacy path
  substitution in the existing export counts as equivalent when the remaining
  bytes match.
- The version report reads each named Claude profile's registration and
  `settings.json`, the Codex plugin cache and config, and the shared skills.
  Shared comparison covers canonical names and paths owned by the legacy exporter.
  Extra file counts keep unrelated filenames out of the report. Unknown
  enablement or version appears as `null`. Cached versions and settings are
  inventory evidence. Effective loading in a running CLI needs pilot verification.
- The resource report uses Herder's session list and, where needed, the local
  SQLite projection for the last update of the same session, status and
  sequence. It excludes any session with a linked PR. An unverifiable age
  stays out of the candidate list and causes a nonzero exit. RSS derives from
  a point-in-time process snapshot. Claude workers map through Herder's session
  marker, while MCP node and npx counts estimate descendants of Claude workers.
  Summed RSS can include shared pages. A report remains a suggestion for owner
  review.
