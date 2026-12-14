---
name: reverse-engineer
description: Use when asked to work out how something works from the outside — an undocumented API a web or mobile app calls, an app or binary without source, a file or wire format, a legacy module nobody understands, or an existing system about to be ported or rewritten ("reverse engineer", "how does this app talk to its backend", "what does this binary do", "decompile", "figure out this format", "rebuild this feature like X does it"). Observes first, records evidence with a confidence level for every claim, and pins observed behaviour with characterization tests before anything is rewritten. Read-only until the findings are agreed.
---

# Reverse Engineer

## Overview

Reverse engineering goes wrong in one way: a guess about how the thing works gets written down as
fact, and the rewrite is built on it. This skill keeps three things apart — what was **observed**,
what was **inferred** from observations, and what is still **guessed** — and makes the cheapest
observation first. Source code, logs and traffic you can already see beat decompiling; decompiling
beats guessing.

## Scope check (before anything else)

Only work on systems the user owns or is authorised to inspect: their own apps and services, open
source, files they produced, or a third-party service whose terms allow it. If that is unclear,
ask. Never bypass DRM, licence checks or authentication, never extract another party's keys or
credentials, and never enter credentials to get further — ask the user to sign in themselves.

## Process

1. **State the question.** Specify what you need to know and why in one sentence, such as
   "Which endpoint returns in-stock items for the catalog view?" Stop collecting once you have
   the answer.
2. **Take the cheapest source first**, in this order, and stop at the first one that answers it:
   1. Code and docs already here: the repo, vendored SDKs, generated clients, `graphify` if
      `graphify-out/graph.json` exists, KNOWN_ISSUES.md.
   2. Public material: official docs, OpenAPI/GraphQL schemas the service publishes, SDK source,
      changelogs. Hand lookups to the `researcher` agent.
   3. Runtime observation of a system you can drive (see Techniques).
   4. Static analysis of a build artefact (see Techniques).
3. **Record evidence as you go**, never from memory afterwards. Every claim gets a source: a
   `file:line`, a captured request (method, path, status, a redacted body), a command and its
   output, or a decompiled symbol name.
4. **Grade each claim**: `observed` (seen directly, reproducible), `inferred` (follows from
   observations; say from which), or `guessed` (plausible, untested). Guesses are allowed, but only
   labelled as guesses and paired with the check that would settle them.
5. **Pin the behaviour** before any rewrite or port: hand the observed behaviours to the `tester`
   agent as characterization tests (see below). A rewrite is done when those tests pass against it.
6. **Report** in the format below, then stop. Writing a client, port or replacement is a separate
   request.

## Techniques

Use what is already installed. Installing a tool (jadx, apktool, mitmproxy, Ghidra, …) is adding a
dependency to the user's machine: name it and ask first.

**Web apps and HTTP APIs.** With the bundled `chrome-devtools` MCP server: open the page,
`list_network_requests` while doing the action once, then `get_network_request` on the calls that
matter. Note method, path, query, auth scheme (cookie, bearer, signed header — never copy the
token itself into notes), request and response shape, pagination and error responses. Do each
action twice to separate stable fields from per-request ones (ids, nonces, timestamps). Prefer the
`fetch`/XHR calls over HTML scraping; they are the real API.

**Android apps.** For your own app, the source and `adb logcat` come first. For an APK: `aapt dump
badging` or the manifest (via apktool) gives permissions, components and deep links; jadx gives
readable Java/Kotlin for most non-obfuscated code. Flutter release builds compile Dart to native
code in `libapp.so`, so decompiling them yields little; observe traffic instead.

**iOS and macOS apps and binaries.** `file`, `otool -L` (linked frameworks), `nm` or
`otool -tV` (symbols, disassembly), `strings` (URLs, keys, format markers), `plutil -p` on
`Info.plist` and embedded plists, and `codesign -d --entitlements -` for entitlements. Objective-C
and Swift symbol names often name the feature outright.

**Mobile traffic.** A proxy (mitmproxy, Charles, Proxyman) on a device or emulator you control,
with its CA installed on that device. Apps that pin certificates will refuse it; say so rather than
trying to defeat the pinning on someone else's app.

**File and wire formats.** `xxd`/`hexdump` on two or three samples that differ in one known way;
the bytes that change locate the field. Look for magic numbers, length prefixes, and compression
or archive signatures (`file`, trying `gzip -t`, `unzip -l`, `sqlite3`).

**Legacy code nobody understands.** Run it rather than read it: the entry points, a debugger or
logging at the boundaries, and the `implicit-state-machines` skill when the behaviour lives in a
status column or lifecycle flag.

## Characterization tests

When the findings feed a rewrite, port or refactor, the `tester` agent writes tests that pin what
the current system **does**, not what it should do — including behaviour that looks like a bug,
marked as such in the test name. Record a real input and its real output (redacted), assert the
new code reproduces it, and keep the recording beside the test. A behaviour you could not observe
gets no test; it goes under Open questions instead.

## Output

```
Question: <one sentence>

Findings
| # | Claim | Grade | Evidence |
|---|-------|-------|----------|
| 1 | GET /api/v2/inventory returns in-stock items, paged by `cursor` | observed | captured request #3, response 200 |
| 2 | `cursor` expires after ~15 min | inferred | 401 on a 20-min-old cursor (#7); fresh one works |
| 3 | Rate limit is per account | guessed | check: two accounts in parallel |

Behaviours to pin (for tester): <list, or "none — no rewrite planned">
Open questions: <what is still guessed, and the observation that would settle it>
Not done: <sources skipped and why, tools not installed>
```

Close with Status and Caveats (`caveats-and-status`): what was observed directly versus inferred,
and which parts of the system were never exercised.

## Do not

- Present an inferred or guessed claim without its grade.
- Copy live tokens, cookies, API keys or personal data into notes, tests or fixtures; redact them.
- Start writing the client or replacement before the findings are reported.
- Install analysis tools, or change the system under study, without asking.
