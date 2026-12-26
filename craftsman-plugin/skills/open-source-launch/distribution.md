# Distribution and contributor onboarding

Official pages read on 2026-12-26. Rules change, so read the channel's own page on the day you prepare something for
it, and note the date. Preparing is not submitting: each submission or post needs the owner's approval for that
channel and that text.

## Before any channel

- [ ] The repository is public, and a signed-out visitor can open every link in the text.
- [ ] The install steps worked in a clean environment on the version being announced.
- [ ] Each claim has a source: a test, a dated result or a file. No numbers that nobody measured.
- [ ] The text names the limits, the supported platforms and what the project sends over the network.
- [ ] Someone can answer questions in the first days.

## Submission checklist, one per channel

| Field | What to record |
|---|---|
| Channel and rules page | The address, and the date you read it |
| Eligible | yes, no or unknown, with the rule that decides it |
| Account or plan needed | What the owner must already have. Never create an account |
| Self-promotion and AI-text rules | Quote the rule's meaning. If text must be written by a person, give facts, not a draft |
| Text | Name, one line, longer description, install command, links |
| Approval | Who approved which text, and when |
| Result | `prepared`, `submitted`, `accepted` or `rejected`, with a receipt |

Being submitted is not being accepted, and a listing is not an endorsement.

### Two channels as examples

- **Claude plugin directory.** Submitted at <https://claude.ai/directory/manage>, which needs a paid plan. First run
  `claude plugin validate ./your-plugin --profile directory --strict`. A marketplace of your own needs no form.
  ([Publish plugins](https://code.claude.com/docs/en/plugins/publish))
- **Show HN.** For something you made that people can try, while you are there to discuss it. Landing pages and lists
  don't qualify, and asking friends for votes or comments is against the rules.
  ([Show HN](https://news.ycombinator.com/showhn.html)) Let the owner write the post.

## Release announcement

1. What changed for the user, in one sentence.
2. Who should upgrade, and what can break an existing setup.
3. How to install, upgrade and go back.
4. Known limits.
5. Links to the changelog, the documentation and the place for questions.

Take every line from the changelog of a version that is already published.

## Reusing the material

| From | To | Check first |
|---|---|---|
| Changelog entry | Release notes, announcement | The version is published |
| Tested example | README section, short demo | It still runs on the current version |
| Recorded result | Blog post | Method, sample size, failures and limits stay with the number |
| Answered question | Documentation | No names or private details; ask before you quote someone |

Rewrite for each channel, because many remove the same text posted twice. Label an illustration as one, and never show
it as a recorded session.

## Contributor onboarding

Follow the path as a stranger, in a clean checkout:

- [ ] The contributing guide names the setup, the check command and how long it takes.
- [ ] Those commands work without the maintainer's own files or accounts.
- [ ] It says which changes are wanted and which need an issue first.
- [ ] A few open issues are small, still valid and say what done looks like.
- [ ] The issue forms ask for the version, the system and the steps.
- [ ] The security policy gives a route that isn't public, or says plainly that there is none yet.
- [ ] Recent outside issues and pull requests got an answer. Note how long it took.

## Never

Buy, trade or automate stars, votes or reviews; use fake accounts; post the same text widely; message people who
didn't ask; speak as a maintainer or community you are not; or claim adoption nobody can check.
