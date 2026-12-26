# Campaign ledger

A dated record of what was measured, submitted and answered. It is private: keep it in the project's private overlay or
storage the owner chose, never in the public repository or this skill. `/craftsman:launch status` only reads it. Ask
before you create one, and report `unavailable` when there is none.

## Format

One Markdown or CSV table, with a new row for each observation. Correct a wrong row by adding another.

| observed_on | kind | item | value | status | receipt | note |
|---|---|---|---|---|---|---|
| 2030-01-15 | metric | stars | 0 | observed | link to the API call or page | |
| 2030-01-15 | metric | installs | | unknown | | no public counter |
| 2030-01-16 | submission | example directory | | submitted | link to the confirmation | waiting for review |
| 2030-01-20 | feedback | issue about setup | | open | link to the issue | second report of this problem |

- `observed_on` is the day someone looked, not the day it happened.
- `kind` is `metric`, `submission`, `post`, `feedback` or `decision`.
- `status` is `observed` or `unknown` for a metric; `prepared`, `submitted`, `accepted` or `rejected` for a submission;
  `drafted`, `approved` or `posted` for a post; `open`, `fixed` or `declined` for feedback; `approved` or `refused` for
  a decision.
- `receipt` is a link or file that proves the row. Without one, a submission stays `prepared` and a post stays
  `approved`.
- **Zero and unknown differ.** Write 0 only when a source returned 0. No access, no counter or a failed request is an
  empty value with `unknown`.
- Leave out credentials, email addresses and private messages.

## Metrics that need no tracking

| Metric | Read it with | Limits |
|---|---|---|
| Stars, forks | `gh repo view --json stargazerCount,forkCount` | Interest, not use |
| Issues and pull requests from others | `gh issue list --state all --limit 1000 --json author,createdAt`, `gh pr list` with the same options | Leave out maintainers and bots. Exactly 1000 rows means there may be more |
| Release downloads | `gh api --paginate 'repos/{owner}/{repo}/releases'`, `download_count` of each asset | Attached files only, not the source archives or installs |
| Views, clones, referrers | `gh api 'repos/{owner}/{repo}/traffic/views'`, also `clones` and `popular/referrers` | Last 14 days only, and needs write access ([traffic API](https://docs.github.com/en/rest/metrics/traffic)) |

Clones include automated ones, so they are not installs. Don't add up two overlapping 14-day windows.

## Feedback loop

1. Group reports by the step where people got stuck: finding, installing, first use, daily use.
2. Fix the step that stops the most people before you look for more visitors.
3. Link the fix in the row, and tell the reporter once it is released.
4. Compare metrics only between equal periods, and don't name a cause that the data can't show.

## Collecting more

No tracking or scheduled job is part of this skill. If the owner wants usage data from the project itself, agree the
following first and stop there: the question it answers, the exact fields, off by default with a clear opt-in, stored
locally, how to see and delete it, and a privacy review by a person. Sending any of it off the user's machine is a
separate decision.
