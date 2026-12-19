# Integration-first report (L2) — template

Copy this structure. Keep every section, write "none" rather than dropping one. Tag facts
`VERIFIED` / `VENDOR-CLAIM` / `ASSUMED`; give every link its access date. A candidate under a
prohibited licence (SKILL.md: NONE, SSPL-1.0, BUSL-1.1, Commons-Clause, plus the policy's list)
goes on the *Excluded* line only: no candidate row, matrix row or decision option.

```markdown
# L2 discovery: <need, a few words>

Date: <YYYY-MM-DD> · Timebox used: <min> (extension: <none | reason>) · Policy: <path or "defaults">

## 1. Need
<The literal ask in one or two sentences.>
Out of scope: <what this report deliberately does not cover>

## 2. Internal reuse
<The L1 block, expanded: path:line of what exists, adopted deps, approved decisions, configured
tools. Say plainly whether reuse alone covers the need.>

## 3. Candidates
| # | Option | Version | Official URL (date) | Approach | Replaces / enhances / adds | Data flow & auth scopes | New deps | Status |
|---|---|---|---|---|---|---|---|---|
| A | Reuse existing: <what> | — | <path> | in-code | … | … | none | VERIFIED |
| B | <candidate> | … | … | API / SDK / webhook / MCP / CLI / embed | … | … | … | … |
| … | Build custom | — | — | in-code | … | … | … | … |
| … | Defer / no-op | — | — | — | — | — | none | — |

Fewer than 3 credible external candidates? Say why: <reason>.
Excluded: <name — reason (licence, archived, off-topic, denied source …)>
## 4. Comparison matrix
| Option | Coverage | Gaps | Effort (S/M/L) | Ops burden | Maturity | Security | Licence | Data export | Lock-in | Cost EUR | Resources | Migration / rollback |
|---|---|---|---|---|---|---|---|---|---|---|---|---|

Each cell: a short reason, and its tag where it isn't obvious. No invented numbers; unknown cost
is `unverified`.

## 5. Recommendation
<Option and why, in a few sentences. Conservative effort estimate. Name the unknowns that could
change it.>

## 6. Minimal integration architecture
- Stays in our code: …
- Source of truth: …
- Adapter boundary: …
- Auth scopes: …
- Observability: …
- Tests: …
- Staged rollout: …
- Failure handling: …
- Rollback: …

## 7. Optional adjacent capabilities (not in scope)
| Capability | Required / optional | User benefit | Dependencies | Privacy / cost impact | Duplicates |
|---|---|---|---|---|---|

## 8. Risks, unknowns, blocked
- …

## 9. Smallest pilot
<What, where, for how long.> Acceptance: <measurable criteria>.

## 10. Decision options
- [ ] Reuse — …
- [ ] Integrate <candidate> — …
- [ ] Buy — …
- [ ] Build custom — …
- [ ] Defer — …
- [ ] Approve a spike only — …

## 11. State
STATE: AWAITING_OWNER_DECISION
```

A short, complete report beats a long one. If the timebox runs out, fill what is known and move
the rest to section 8.
