# L2 discovery: CSV export for reports

Date: 2026-12-14 · Timebox used: 9 min (extension: none) · Policy: defaults

## 1. Need
Users download the monthly report as CSV. Out of scope: XLSX, scheduling.

## 2. Internal reuse
app/reports.py:12 builds rows (VERIFIED). Stdlib `csv` writes them (VERIFIED, https://docs.python.org/3/library/csv.html, accessed 2026-12-14).

## 3. Candidates
| # | Option | Version | Official URL (date) | Approach | Replaces / enhances / adds | Data flow & auth scopes | New deps | Status |
|---|---|---|---|---|---|---|---|---|
| A | Reuse existing + stdlib csv | — | app/reports.py | in-code | adds export | local | none | VERIFIED |
| B | Build custom | — | — | in-code | — | local | none | ASSUMED |
| C | Defer | — | — | — | — | — | none | — |
Fewer than 3 credible external candidates: stdlib covers it.

## 4. Comparison matrix
| Option | Coverage | Gaps | Effort (S/M/L) | Ops burden | Maturity | Security | Licence | Data export | Lock-in | Cost EUR | Resources | Migration / rollback |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | full | none | S | none | stdlib | CSV injection to handle | PSF | yes | none | 0 | none | revert |

## 5. Recommendation
A.

## 6. Minimal integration architecture
- Stays in our code: all

## 7. Optional adjacent capabilities (not in scope)
none

## 8. Risks, unknowns, blocked
- CSV formula injection (ASSUMED risk).

## 9. Smallest pilot
One endpoint. Acceptance: a test downloads a CSV whose rows match monthly_report().

## 10. Decision options
- [ ] Reuse — A

## 11. State
STATE: APPROVED_IMPLEMENTATION
