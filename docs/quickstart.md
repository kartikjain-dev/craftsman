---
title: Getting started
description: Install Craftsman, try a small fix in a disposable project, review evidence and troubleshoot.
---
# Getting started with Craftsman

Craftsman is a Claude Code plugin that guides engineering workflows. Start in a disposable project without credentials. Read the [safety guide](safety.html) before enabling integrations.

## 1. Install

Installing is tested on macOS only. Installing on Windows and Linux has not been tested. See [compatibility](compatibility.html).

Check that `claude plugin --help` works. On Windows, Git for Windows provides Bash for the hooks.

~~~sh
claude plugin marketplace add kartikjain-dev/craftsman
claude plugin install craftsman@craftsman
~~~

Restart Claude Code or open a fresh session. Run:

~~~text
/craftsman:doctor
/craftsman:init
~~~

Inspect any proposed project files before approving. You can decline optional integrations, including graphify and MCP servers. The core workflow does not require them.

## 2. Try a narrow, reproducible fix

In a disposable Git repository with Python 3, create `total.py`:

~~~python
def total(items):
    return sum(items) + 1
~~~

Create `test_total.py`:

~~~python
import unittest
from total import total

class TotalTest(unittest.TestCase):
    def test_total(self):
        self.assertEqual(total([2, 3]), 5)

    def test_empty(self):
        self.assertEqual(total([]), 0)
~~~

Run `python3 -m unittest -v` (or `python -m unittest -v` on Windows). The supplied fixture is intentionally faulty. Commit the fixture locally before trying a fix, if you want a clean diff baseline.

In Claude Code, enter:

~~~text
/craftsman:quick Fix total.py so the existing tests pass. Do not edit the tests or unrelated files. Run the tests and report what was verified.
~~~

This is a practice fixture, not a measured benchmark. You should inspect the actual response rather than expect an exact transcript.

## 3. Verify independently

- Run the same tests yourself and record the actual output.
- Inspect `git diff` and `git status --short`. Confirm the patch addresses the cause without unrelated edits.
- Compare the agent's completion report against the test evidence. Do not accept unsupported claims.
- For more involved tasks, explore `/craftsman:orchestrate` and the [use cases](use-cases.html).

## 4. Troubleshoot or remove

Use `claude plugin list` and `/craftsman:doctor` to check the installation. Restart Claude Code if commands are missing. Review the [plugin reference](https://github.com/kartikjain-dev/craftsman/blob/main/craftsman-plugin/README.md) for requirements, optional integrations, session-only use and the documented Codex export.

To remove the plugin, disable or uninstall it through Claude Code's plugin manager and restart. Review any approved project-specific files separately rather than deleting them blindly.

[Report feedback on GitHub](https://github.com/kartikjain-dev/craftsman/issues). Share sanitized reproducible examples, never private source or credentials.
