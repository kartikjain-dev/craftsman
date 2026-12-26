# Tools considered

None of these is required, and this skill installs none. Licences and latest releases were read on GitHub on
2026-12-26, and no repository was archived. Only the first two and Scorecard were looked at further; for the others only the
licence and release were checked. To add one to a project, use `integration-first` and get the owner's decision.

| Tool | Licence, latest release | For | Decision |
|---|---|---|---|
| [Lighthouse CI](https://github.com/GoogleChrome/lighthouse-ci) | Apache-2.0, v0.18.0 | Speed, accessibility and SEO checks in CI | Not now. Needs Node and Chrome. Existing browser tests with accessibility rules cover the basics. Its "temporary public storage" puts reports on a public address, so don't use that for anything private |
| [Lychee](https://github.com/lycheeverse/lychee) | Apache-2.0, v0.24.2 | Links in documents and pages | Not now. `audit.py` checks the README's links to files, and a browser test can check the site's. The first to consider for many external links; `--offline` checks local files only |
| [asciinema](https://github.com/asciinema/asciinema) | GPL-3.0, v3.2.1 | Recording a real terminal session | When the owner records a demo |
| [VHS](https://github.com/charmbracelet/vhs) | MIT, v2.0.1 | A terminal demo made from a script | When a demo must be repeatable. Say that it is scripted |
| [promptfoo](https://github.com/promptfoo/promptfoo) | MIT, 0.128.0 | Comparing prompts and models | Not now. Use the project's own benchmark if it has one. Runs cost money |
| [Inspect AI](https://github.com/UKGovernmentBEIS/inspect_ai) | MIT, 0.3.298 | Evaluations of models and agents | As for promptfoo |
| [OpenSSF Scorecard](https://github.com/ossf/scorecard) | Apache-2.0, v5.7.0 | Supply-chain practices of a public repository | Read a published score at `api.scorecard.dev` if there is one. The command-line tool needs a GitHub token. A score is a hint, not proof of safety |
| [Gitleaks](https://github.com/gitleaks/gitleaks) | MIT, v8.30.1 | Secrets in files and history | Use it when it is installed already. Otherwise run the project's own secret check before going public |

`audit.py` already reports workflow actions that aren't pinned to a full commit.

Look again when a project has many external links, a site that changes often, or a comparison its own test setup can't
run.
