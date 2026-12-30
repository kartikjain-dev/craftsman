#!/usr/bin/env python3
"""Read-only local launch audit. No network, subprocesses or file writes; prints no file contents."""
import argparse
import html
import json
import os
from pathlib import Path
import re
import stat
from unicodedata import normalize
from urllib.parse import quote, unquote

MAX_BYTES = 512 * 1024
MAX_TOTAL = 32 * MAX_BYTES  # for all files of one audit together
MAX_FILES = 200
MAX_EVIDENCE = 20
JUNCTION = 0xA0000003  # a Windows folder link, which Python reports as a folder

READMES = ("README.md", "README.rst", "README", "README.txt")
SECURITY = ("SECURITY.md", ".github/SECURITY.md", "docs/SECURITY.md")
CHECKS = (
    ("readme", READMES),
    ("license", ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENSE-MIT", "LICENSE-APACHE", "LICENCE", "LICENCE.md",
                 "COPYING", "UNLICENSE")),
    ("contributing", ("CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md")),
    ("security_policy", SECURITY),
    ("changelog", ("CHANGELOG.md", "CHANGES.md", "HISTORY.md")),
    ("issue_templates", (".github/ISSUE_TEMPLATE", ".github/ISSUE_TEMPLATE.md")),
    ("ci_config", (".github/workflows", ".gitlab-ci.yml", "azure-pipelines.yml", "Jenkinsfile")),
    ("site_source", ("docs/index.md", "docs/index.markdown", "docs/index.html", "docs/_config.yml", "mkdocs.yml",
                     "website", "site", "index.html", "index.markdown", "_config.yml")),
)

# id: (priority, impact, effort, action when it is missing or failed, action needs the owner's approval)
LOCAL = {
    "readme": ("high", "Visitors can't tell what the project does.", "small", "Write a README.", False),
    "license": ("high", "Without a license others have no permission to use the code.", "small",
                "Ask the owner to choose a license, then add it.", True),
    "contributing": ("medium", "New contributors have to guess how to help.", "small",
                     "Add a contributing guide with setup, checks and what is wanted.", False),
    "security_policy": ("medium", "People who find a vulnerability may report it in public.", "small",
                        "Agree a private contact with the owner, then add SECURITY.md.", True),
    "changelog": ("medium", "Users can't see what changed between versions.", "small", "Add a changelog.", False),
    "issue_templates": ("medium", "Reports arrive without the details needed to act on them.", "small",
                        "Add issue templates.", False),
    "ci_config": ("medium", "Nothing shows that the project's checks pass.", "medium",
                  "Add a workflow that runs the existing checks.", False),
    "site_source": ("medium", "There is no page to link to besides the repository.", "medium",
                    "Decide whether the README is enough before building a site.", False),
    "readme_install": ("high", "Visitors can't try the project.", "small",
                       "Add an install or usage section that was tested on a clean machine.", False),
    "readme_links": ("high", "The first page people read sends them to a missing page.", "small",
                     "Fix the listed links.", False),
    "security_contact": ("high", "The security policy gives no way to report a problem.", "small",
                         "Agree a private contact with the owner, then put it in the policy.", True),
    "workflow_pins": ("medium", "A moved tag could run different code in the project's workflows.", "small",
                      "Pin each listed action to a full commit SHA.", False),
    "plugin_manifest": ("high", "The plugin may not install.", "small",
                        "Fix the listed problems, then run `claude plugin validate --strict`.", False),
    "site_canonical": ("medium", "Search engines may pick another address for the same page.", "small",
                       "Add a canonical link with the full public address.", False),
    "site_description": ("medium", "Search results show a guessed summary.", "small",
                         "Add a description to each page.", False),
    "site_social_image": ("medium", "Shared links show no preview image.", "medium",
                          "Add an og:image with a full public address.", False),
    "site_sitemap": ("low", "Search engines find pages only through links.", "small",
                     "Add a sitemap with full addresses, if the site has pages that are hard to reach.", False),
    "site_robots": ("high", "The site asks search engines to stay away.", "small",
                    "Confirm with the owner that the site should be found, then remove the rule.", True),
}

# id: (impact, the check that would answer it, that check needs the owner's approval)
REMOTE = {
    "visibility": ("A private repository can't be launched.", "gh repo view --json visibility", False),
    "stars": ("Shows interest, not use.", "gh repo view --json stargazerCount", False),
    "forks": ("Shows interest, not use.", "gh repo view --json forkCount", False),
    "release": ("Users need a version to install.", "gh release view --json tagName,publishedAt", False),
    "ci_status": ("A failing default branch puts people off.",
                  "gh run list --branch <default branch> --limit 5 --json headSha,conclusion,workflowName", False),
    "repository_metadata": ("Description, homepage and topics are how people find the repository.",
                            "gh repo view --json description,homepageUrl,repositoryTopics", False),
    "private_reporting": ("Decides which private contact the security policy can promise.",
                          "gh api repos/{owner}/{repo}/private-vulnerability-reporting", False),
    "pages_deployment": ("The published site can be older than the source.",
                         "gh api repos/{owner}/{repo}/pages/builds/latest, then compare its commit", False),
    "anonymous_site": ("A page that opens only when signed in is not public.",
                       "Open the public address signed out and check each page.", False),
    "installation": ("Instructions that work only on the author's machine lose every visitor.",
                     "Follow the README in a clean, disposable environment.", False),
    "competitors": ("People will compare it with what they already use.",
                    "Use the github-repo-scout skill, with dated sources.", False),
    "directory_eligibility": ("A submission outside the rules is refused.",
                              "Read the directory's own current rules.", False),
    "benchmark_results": ("A performance claim needs evidence.",
                          "Agree the cost with the owner, then run a controlled comparison.", True),
}

BY_HAND = "Check by hand: a link, an unreadable or large file, generated output or an unusual setup stopped this check."
FENCE = re.compile(r"[ \t]{0,20}(`{3,}|~{3,})(.*)")
HEADING = re.compile(r"[ \t]{0,3}#{1,6}[ \t]+(.{1,300})|.{0,100}<h[1-6]\b[^>]{0,300}>(.{0,300})", re.I)
UNDERLINE = re.compile(r"[ \t]{0,3}([-=~^\"'*+#])\1{2,}[ \t]*")
INSTALL = re.compile(r"\b(install\w*|set[- ]?up|get(ting)? started|quick[- ]?start|usage|how to use"
                     r"|download(s|ing)?|build(ing)? and run\w*|(build(ing)?|compil(e|ing)) from source)\b"
                     r"|安装|安裝", re.I)
CODE = re.compile(r"(?<!`)(`{1,3})(?!`)[^`]{0,1000}\1(?!`)")
LINKS = (
    re.compile(r"\]\([ \t]{0,10}(?:<([^<>]{1,500})>|((?:[^\s()<>]|\([^\s()]{0,200}\)){1,500})(?=[\s)]))"),
    re.compile(r"^[ \t]{0,3}\[(?!\^)[^\]]{1,300}\]:[ \t]{0,10}"
               r"(?:<([^<>]{1,500})>|(\S{1,500})(?=[ \t]{0,10}$|[ \t]{1,10}[\"'(]))"),
    re.compile(r"\b(?:href|src)[ \t]{0,5}=[ \t]{0,5}(?:\"([^\"]{1,500})\"|'([^']{1,500})')", re.I),
)
CONTACT = re.compile(
    r"https?://|[\w.+-]{1,64}(?:@[\w-]{1,63}\.\w|[ \t]?[\[(]at[\])][ \t]?\w)|security/advisories"
    r"|\b(?:(?<!not )(?<!n't )(?<!n’t )(?:open|opening|create|creating|file|filing|submit|submitting|use|private)"
    r"|(?:report|(?<!we )disclos|send|submit|contact)[^.]{0,80} (?:via|through|using))"
    r"(?: an?| the)?(?: new| draft| private)?(?: github(?:'s)?)? security advisor(?:y|ies)\b"
    r"|\]\((?:(?:\.\./){2,9}|/[\w.-]{1,100}/[\w.-]{1,100}/)security/?\)"
    r"|\bsecurity[*_`\"'”’]{0,3} tab\b|private vulnerability reporting"
    r"|[*_`\"'“‘]report a vulnerability[*_`\"'”’]|report a vulnerability button", re.I)
ADVISORY = re.compile(r"\bsecurity advisor(?:y|ies)\b", re.I)
USES = re.compile(r"(?:^|[{,])[ \t]*(?:-[ \t]+)*[\"']?uses[\"']?[ \t]*:[ \t]*(?:&\S{1,100}[ \t]+)?"
                  r"[\"']?([^\s\"'#,}&*][^\s\"'#,}]*)")
QUOTED_OR_COMMENT = re.compile(r"(?<![^\s\[{,:])(?:\"[^\"]*\"|'[^']*')|(?:^|[ \t])#.*")
BLOCK = re.compile(r"[:-][ \t]+[|>][+\-0-9]{0,2}[ \t]*$")
PINNED = re.compile(r"\./|[^@]+@[0-9a-fA-F]{40}$|docker://[^@]+@sha256:[0-9a-f]{64}$")
TAGS = (
    ("site_canonical", re.compile(r"\brel\s*=\s*[\"']?canonical\b|\{%-?\s*seo\b", re.I), "site_url"),
    ("site_description", re.compile(r"\bname\s*=\s*[\"']?description\b|\{%-?\s*seo\b", re.I), "site_description"),
    ("site_social_image", re.compile(r"\b(?:property|name)\s*=\s*[\"']?og:image\b", re.I), None),
)
SITE_PAGES = ("_config.yml", "index.html", "index.md", "index.markdown")
LOC = re.compile(r"<loc>\s*(?:<!\[CDATA\[\s*)?([^<\s]*)")
NOINDEX = re.compile(r"<meta\b(?=[^>]{0,300}\bname\s{0,9}=\s{0,9}[\"']?(?:robots|googlebot)(?![\w-]))"
                     r"[^>]{0,300}(?:\bnoindex\b|\{\{|\bcontent\s{0,9}=\s{0,9}[\"']?\s{0,9}none\b)", re.I)
LIQUID_COMMENT = re.compile(r"\{%-?[ \t]{0,9}(end)?comment[ \t]{0,9}-?%\}")
INCLUDE = re.compile(r"\{%-?\s{0,9}include(?:_cached|_relative)?\s{1,9}[\"']?([^\s\"'%}]{1,200})")
LAYOUT = re.compile(r"^[\"']?layout[\"']?[ \t]*:[ \t]*[\"']?(?!(?:null|none|false)\b)([^\s\"'#~]{1,200})", re.M)


def kind(path):
    """file, folder, missing or unknown. A link is unknown, and so is a path that can't be looked at."""
    try:
        found = os.lstat(path)  # Path.exists() can't tell a closed folder from an absent one
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return "missing"
    except OSError:
        return "unknown"
    mode = found.st_mode
    if stat.S_ISLNK(mode) or getattr(found, "st_reparse_tag", 0) == JUNCTION:
        return "unknown"
    return "folder" if stat.S_ISDIR(mode) else "file" if stat.S_ISREG(mode) else "missing"


def locate(root, relative):
    """observed, missing or unknown. A link or a path that leads out of the repository is not followed: unknown."""
    current, path = root, Path(relative)
    if path.anchor or ".." in path.parts:
        return "unknown"
    for part in path.parts:
        current = current / part
        result = kind(current)
        if result in ("missing", "unknown"):
            return result
    return "observed"


def inspect_path(root, relative):
    status = locate(root, relative)
    if status != "observed" or relative not in (".github/workflows", ".github/ISSUE_TEMPLATE"):
        return status
    allowed = (".yml", ".yaml") if relative.endswith("workflows") else (".yml", ".yaml", ".md")
    try:
        found = [kind(p) for p in (root / relative).iterdir() if p.suffix in allowed]
    except NotADirectoryError:
        return "missing"
    except OSError:
        return "unknown"
    return "observed" if "file" in found else "unknown" if "unknown" in found else "missing"


spent = [0]  # bytes read so far; audit() starts at 0


def read(root, relative):
    """(status, text). A folder, a link, or a large, binary or unreadable file is unknown, never guessed.
    So is any file once the audit has read MAX_TOTAL."""
    status = locate(root, relative)
    if status != "observed":
        return status, ""
    if spent[0] >= MAX_TOTAL:
        return "unknown", ""
    try:
        with open(root / relative, "rb") as handle:
            data = handle.read(MAX_BYTES + 1)
    except OSError:
        return "unknown", ""
    spent[0] += len(data)
    if len(data) > MAX_BYTES or b"\0" in data:  # UTF-16 or not text
        return "unknown", ""
    return "observed", data.decode("utf-8-sig", "replace").replace("\r\n", "\n")


def read_folder(root, folder, suffixes):
    """(everything was read, [(path, text)]) for the matching files directly in a folder."""
    status = locate(root, folder)
    if status != "observed":
        return status == "missing", []
    try:
        names = sorted(p.name for p in (root / folder).iterdir() if p.suffix in suffixes)
    except OSError:
        return False, []
    complete, found = len(names) <= MAX_FILES, []
    for name in names[:MAX_FILES]:
        path = "/".join(filter(None, (folder, name)))
        status, text = read(root, path)
        complete = complete and status == "observed"
        if status == "observed":
            found.append((path, text))
    return complete, found


def resolve(root, target, listed):
    """observed, failed or unknown for a link to a file in the repository; None for any other link.

    `listed` keeps the names in each folder between calls.
    """
    target = re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", target)
    target = re.sub(r"&#?\w{1,32};", lambda match: html.unescape(match.group()), target)
    if re.match(r"[A-Za-z][A-Za-z0-9+.-]*:|//|#|\?", target) or "{" in target:
        return None
    parts = []
    for part in unquote(re.split(r"[?#]", target, maxsplit=1)[0]).split("/"):
        if part == "..":
            if not parts:
                return None  # above the root: a page on the hosting site, such as ../../issues
            parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    current = root
    for part in parts:
        try:
            # Compare names, because some file systems open README.MD for readme.md and the web doesn't.
            if current not in listed:
                listed[current] = {normalize("NFC", name) for name in os.listdir(current)}
            if normalize("NFC", part) not in listed[current]:
                return "failed"
            current = current / part
            if kind(current) == "unknown":
                return "unknown"
        except NotADirectoryError:
            return "failed"
        except OSError:
            return "unknown"
    return "observed"


def uncomment(text):
    """The text without HTML comments. Every line keeps its number."""
    kept, at = [], 0
    while True:
        start = text.find("<!--", at)
        end = text.find("-->", start + 4) if start >= 0 else -1
        if end < 0:
            return "".join(kept) + text[at:]
        kept += [text[at:start], "\n" * text.count("\n", start, end)]
        at = end + 3


def source_text(text):
    """A page's source without Liquid or HTML comments. Every line keeps its number."""
    kept, at, start = [], 0, None
    for match in LIQUID_COMMENT.finditer(text):
        if not match.group(1):
            start = match.start() if start is None else start
        elif start is not None:
            kept += [text[at:start], "\n" * text.count("\n", start, match.end())]
            at, start = match.end(), None
    return uncomment("".join(kept) + text[at:])


def prose(text):
    """(line number, line) for the lines outside comments and fenced code."""
    fence = ""
    for number, line in enumerate(uncomment(text).split("\n"), 1):
        mark = FENCE.match(line)
        if fence:
            if mark and mark.group(1).startswith(fence) and not mark.group(2).strip():
                fence = ""
        elif mark and "`" not in mark.group(2):
            fence = mark.group(1)
        else:
            yield number, line


def verdict(failed, complete, evidence):
    """What was found to be wrong counts even when something else could not be read."""
    return ("failed", failed) if failed else ("observed" if complete else "unknown", evidence)


def finding(key, status, evidence=(), checked=(), caveat=""):
    priority, impact, effort, action, approval = LOCAL[key]
    evidence = list(dict.fromkeys(evidence))
    if len(evidence) > MAX_EVIDENCE:
        caveat += " %d more not listed." % (len(evidence) - MAX_EVIDENCE)
    if status in ("observed", "not applicable"):
        action, approval = "", False
    elif status == "unknown":
        action, approval = BY_HAND, False
    return dict(id=key, priority=priority, status=status, impact=impact, effort=effort, action=action,
                owner_approval=approval, evidence=evidence[:MAX_EVIDENCE], checked=list(checked), caveat=caveat)


def first_present(root, candidates):
    """(status, path) of the first candidate that isn't missing."""
    for path in candidates:
        status = locate(root, path)
        if status != "missing":
            return status, path
    return "missing", ""


def readme_findings(root):
    caveat = "Looks only for a heading; whether the steps work is not verified."
    link_caveat = ("Links to files in this repository only. Anchors and web addresses are not checked, a file that "
                   "git ignores still counts, and so does a link shown in indented code.")
    status, path = first_present(root, READMES)
    text = ""
    if status == "observed":
        status, text = read(root, path)
    if status != "observed":
        status = "not applicable" if status == "missing" else "unknown"
        yield finding("readme_install", status, checked=READMES, caveat=caveat)
        yield finding("readme_links", status, checked=READMES, caveat=link_caveat)
        return
    lines = list(prose(text))
    headings, failed, complete, links, listed = [], [], True, 0, {}
    for (number, line), (_, below) in zip(lines, lines[1:] + [(0, "")]):
        match = HEADING.match(line)
        title = (match.group(1) or match.group(2) or "") if match else line[:300] if UNDERLINE.fullmatch(below) else ""
        if INSTALL.search(title):
            headings.append("%s:%d" % (path, number))
        line = CODE.sub(" ", line)
        for target in (m.group(1) or m.group(2) for pattern in LINKS for m in pattern.finditer(line)):
            result = resolve(root, target.strip(), listed)
            links += result is not None
            complete = complete and result != "unknown"
            if result == "failed":
                failed.append("%s:%d" % (path, number))
    yield finding("readme_install", "observed" if headings else "missing", headings, [path], caveat)
    if path != "README.md":
        yield finding("readme_links", "unknown", checked=[path], caveat=link_caveat)
    elif not links:
        yield finding("readme_links", "not applicable", checked=[path], caveat=link_caveat)
    else:
        yield finding("readme_links", *verdict(failed, complete, [path]), checked=[path], caveat=link_caveat)


def security_finding(root):
    caveat = ("Any web or email address or named private channel counts, and one written in an unusual way is missed. "
              "Unknown means that it mentions advisories, but not clearly how to report. Whether anyone answers is not "
              "verified.")
    status, path = first_present(root, SECURITY)
    text = ""
    if status == "observed":
        status, text = read(root, path)
    if status == "observed":
        lines = list(prose(text))
        # A sentence can wrap, so when no line matches, look at each line with the next one.
        pairs = [(n, line.rstrip() + " " + below.strip()) for (n, line), (_, below) in zip(lines, lines[1:])]
        for pattern, status in ((CONTACT, "observed"), (ADVISORY, "unknown")):
            for part in (lines, pairs):
                found = ["%s:%d" % (path, n) for n, line in part if pattern.search(line)]
                if found:
                    return finding("security_contact", status, found, [path], caveat)
        return finding("security_contact", "failed", [path], [path], caveat)
    return finding("security_contact", "not applicable" if status == "missing" else "unknown",
                   checked=SECURITY, caveat=caveat)


def yaml_lines(text):
    """(line number, line) without comments and without the text under a key such as `run: |`."""
    block = None
    for number, line in enumerate(text.split("\n"), 1):
        if block is not None and (not line.strip() or len(line) - len(line.lstrip(" ")) > block):
            continue
        line = QUOTED_OR_COMMENT.sub(lambda match: match.group() if match.group()[0] in "\"'" else "", line)
        block = len(re.match(r" *(?:- +)*", line).group()) if BLOCK.search(line) else None
        yield number, line


def workflow_finding(root):
    folder = ".github/workflows"
    caveat = ("Reads `uses:` lines in workflow files only, not what the actions themselves call. A value on the line "
              "below its `uses:` is missed.")
    complete, texts = read_folder(root, folder, (".yml", ".yaml"))
    failed = ["%s:%d" % (path, number) for path, text in texts
              for number, line in yaml_lines(text)
              for value in USES.findall(line) if not PINNED.match(value)]
    if complete and not texts:
        return finding("workflow_pins", "not applicable", checked=[folder], caveat=caveat)
    return finding("workflow_pins", *verdict(failed, complete, [path for path, _ in texts]),
                   checked=[folder], caveat=caveat)


def load_manifest(root, path, problems):
    status, text = read(root, path)
    if status != "observed":
        return status, {}
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        problems.append(path + ": not a JSON object")
        return "failed", {}
    if not isinstance(data.get("name"), str) or not data["name"].strip():
        problems.append(path + ": no name")
    return "observed", data


def manifest_finding(root):
    plugin, market = ".claude-plugin/plugin.json", ".claude-plugin/marketplace.json"
    caveat = "A few basic mistakes only; `claude plugin validate --strict` is the real check."
    problems = []
    statuses = {plugin: load_manifest(root, plugin, problems)[0]}
    statuses[market], data = load_manifest(root, market, problems)
    complete = "unknown" not in statuses.values()
    entries = data.get("plugins")
    if data and not isinstance(entries, list):
        problems.append(market + ": no plugins list")
        entries = []
    metadata = data.get("metadata")
    moved = isinstance(metadata, dict) and metadata.get("pluginRoot")
    entries, listed = entries or [], {}
    complete = complete and len(entries) <= MAX_FILES
    for index, entry in enumerate(entries[:MAX_FILES]):
        label = "%s: plugins[%d]" % (market, index)
        if not isinstance(entry, dict):
            problems.append(label + " is not an object")
            continue
        source = entry.get("source")
        if not isinstance(source, str):
            continue
        if moved or not source.startswith("./"):
            complete = False
            continue
        if ".." in re.split(r"[\\/]", source):  # `claude plugin validate` refuses it too
            problems.append(label + " source contains ..")
            continue
        result = resolve(root, quote(source, errors="surrogatepass"), listed)  # a path, so `#` is part of a name
        complete = complete and result != "unknown"
        if result in (None, "failed"):
            problems.append(label + " source folder not found in the repository")
        elif result == "observed" and kind(root / source) != "folder":
            problems.append(label + " source is not a folder")
        elif result == "observed":
            folder = source[2:].strip("/")
            state, inner = load_manifest(root, "/".join(filter(None, (folder, plugin))), problems)
            complete = complete and state != "unknown"
            if entry.get("version") and inner.get("version") and entry["version"] != inner["version"]:
                problems.append(label + " version differs from its plugin.json")
    if set(statuses.values()) == {"missing"}:
        return finding("plugin_manifest", "not applicable", checked=[plugin, market], caveat=caveat)
    return finding("plugin_manifest", *verdict(problems, complete, [p for p, s in statuses.items() if s == "observed"]),
                   checked=[plugin, market], caveat=caveat)


def blocks_everyone(text):
    """Line numbers of the rules in a robots.txt that keep every crawler, or Google's, out of the whole site.

    None when another rule lets some crawler or folder in: that can be a choice, so a person has to decide.
    """
    groups, blocked, some = [], [], False
    for number, line in enumerate(text.split("\n"), 1):
        name, _, value = (part.strip().lower() for part in line.split("#", 1)[0].partition(":"))
        if name == "user-agent":
            if not groups or groups[-1][1]:
                groups.append((set(), []))
            groups[-1][0].add(value)
        elif name in ("allow", "disallow") and groups:
            groups[-1][1].append((number, name, value))
    for agents, rules in groups:
        everything = [number for number, name, value in rules if name == "disallow" and value in ("/", "/*", "*")]
        some = some or any(name == "allow" and value for _, name, value in rules)
        some = some or bool(agents - {"*"} and not everything)
        blocked += everything if agents & {"*", "googlebot"} else []
    return None if blocked and some else blocked


def follow(root, folder, texts, starts):
    """(pages, all of them were read) for the starting pages and every layout and include they use.

    Adds the text of each page to `texts`. One that is not in the checkout comes from a theme.
    """
    pages, named = list(starts), set()
    for page in pages:  # grows while it runs
        if page not in texts:
            state, text = read(root, page)
            if state != "observed":
                continue
            texts[page] = source_text(text)
        text = texts[page]
        front = text.split("\n---", 1)[0] if text.startswith("---") else ""
        used = ["_layouts/%s.html" % name for name in LAYOUT.findall(front)]
        used += ["_includes/" + name for name in INCLUDE.findall(text)]
        for name in dict.fromkeys(used):
            usable = re.fullmatch(r"[\w./-]+", name) and ".." not in name
            path = "/".join(filter(None, (folder, name))) if usable else ""
            named.add(path)
            if path and path not in pages and len(pages) < MAX_FILES:
                pages.append(path)
    return pages, named <= set(pages) and all(
        page in texts or page not in named and locate(root, page) == "missing" for page in pages)


def site_findings(root):
    keys = ("site_canonical", "site_description", "site_social_image", "site_sitemap", "site_robots")
    caveat = "Reads the source in this checkout, not the published page. A site kept on another branch is not seen."
    mkdocs, config = read(root, "mkdocs.yml")
    folder = "docs" if mkdocs != "missing" else None
    for place in ("docs", "site", "website", ""):
        names = ["/".join(filter(None, (place, n))) for n in SITE_PAGES]
        if folder is None and first_present(root, names)[0] != "missing":
            folder = place
    if folder is None:
        built = first_present(root, ("site", "website"))[0] != "missing"
        for key in keys:
            yield finding(key, "unknown" if built else "not applicable", caveat=caveat)
        return

    def inside(name):
        return "/".join(filter(None, (folder, name)))

    index, layout = inside("index.html"), inside("_layouts/default.html")
    texts, complete = {}, True
    for part in ("", "_layouts", "_includes"):
        done, found = read_folder(root, inside(part), (".html",))
        texts.update((path, source_text(text)) for path, text in found)
        complete = complete and done
    # Without its own page or layout, or with a page that borrows a theme's layout, the head is generated.
    markdown = [inside("index.md"), inside("index.markdown")]  # may show a tag as an example
    if first_present(root, [index] + markdown)[0] == "missing":
        markdown = [inside("README.md")]  # GitHub Pages then shows this
    starts = (index, *markdown, layout)
    pages, followed = follow(root, folder, texts, starts)
    own = followed and (layout in texts or not texts.get(index, "---").startswith("---"))
    checked = [inside("*.html"), inside("_layouts/*.html"), inside("_includes/*.html")]
    sources = {path: text for path, text in texts.items() if path not in markdown}
    for key, pattern, setting in TAGS:
        if mkdocs != "missing":
            match = setting and re.search(r"^%s:[ \t]*[\"']?[^\s\"'#]" % setting, config, re.M)
            line = config.count("\n", 0, match.start()) + 1 if match else 0
            status = "observed" if match else "missing" if setting and mkdocs == "observed" else "unknown"
            yield finding(key, status, ["mkdocs.yml:%d" % line] if match else [], ["mkdocs.yml"],
                          caveat + " The value is not checked.")
            continue
        found = ["%s:%d" % (path, text.count("\n", 0, m.start()) + 1)
                 for path, text in sources.items() for m in [pattern.search(text)] if m]
        # The `seo` tag writes an og:image only for pages that set one, so its presence settles nothing.
        by_tag = setting is None and any(re.search(r"\{%-?\s*seo\b", text) for text in sources.values())
        yield finding(key, "observed" if found else "missing" if own and complete and not by_tag else "unknown",
                      found, checked, caveat + " One page with the tag is enough, and its value is not checked.")

    path = inside("sitemap.xml")
    status, text = read(root, path)
    front = text.find("\n---") if text.startswith("---") else 0
    text = source_text("\n" * text.count("\n", 0, max(front, 0)) + text[max(front, 0):])
    line, at, failed = 1, 0, []
    addresses = list(LOC.finditer(text))
    for match in addresses:
        line, at = line + text.count("\n", at, match.start()), match.start()
        if not re.match(r"https?://|\{[{%]", match.group(1)):
            failed.append("%s:%d" % (path, line))
    if status == "observed" and not addresses:  # no address in it: empty, or written by a template
        status, failed = ("unknown", []) if "{" in text else (status, [path])
    status, evidence = ("failed", failed) if failed else (status, [path] if status == "observed" else [])
    if status == "missing":
        state, config = read(root, inside("_config.yml"))
        if re.search(r"^[^#\n]*jekyll-sitemap", config, re.M):
            status, evidence = "observed", [inside("_config.yml")]
        elif state == "unknown" or mkdocs != "missing":
            status = "unknown"
    yield finding("site_sitemap", status, evidence, [path], caveat + " A small, well-linked site may not need one.")

    path = inside("robots.txt")
    status, text = read(root, path)
    blocked = None if "{%" in text else blocks_everyone(text)
    failed = ["%s:%d" % (path, number) for number in blocked or []]
    evidence = [path] if status == "observed" else []
    complete = followed and status != "unknown" and blocked is not None
    for page in pages:
        matches = list(NOINDEX.finditer(texts.get(page, "")))
        if not matches:
            continue
        match = next((m for m in matches if "{{" not in m.group()), matches[0])
        place = "%s:%d" % (page, texts[page].count("\n", 0, match.start()) + 1)
        if "{%" in texts[page] or "{{" in match.group() or page.startswith(inside("_includes/")) \
                or page in markdown:
            complete = False  # a template may add it to some pages only, or the page only shows it
            evidence.append(place)
        else:
            failed.append(place)
    status, evidence = verdict(failed, complete, evidence)
    yield finding("site_robots", status if evidence or status == "unknown" else "not applicable", evidence,
                  [path, *starts, inside("_includes/*")], caveat + " A theme's own files are not seen either. Looks "
                  "at the home page, the default layout and the files they name, not at other pages or at layouts set "
                  "in _config.yml. Optional. A robots.txt counts only at the root of its host, so one on a project "
                  "site such as name.github.io/project has no effect.")


def audit(root):
    root = Path(root)
    if not root.is_dir():
        raise ValueError("repository directory is unavailable")
    spent[0] = 0
    findings = []
    for key, candidates in CHECKS:
        results = [(p, inspect_path(root, p)) for p in candidates]
        observed = [p for p, status in results if status == "observed"]
        status = "observed" if observed else ("unknown" if any(s == "unknown" for _, s in results) else "missing")
        findings.append(finding(key, status, observed, candidates,
                                "Presence only; content, correctness and runtime behavior not verified."))
    findings += readme_findings(root)
    findings += [security_finding(root), workflow_finding(root), manifest_finding(root)]
    findings += site_findings(root)
    for key, (impact, action, approval) in REMOTE.items():
        findings.append(dict(id=key, priority="unassigned", status="unknown", impact=impact, effort="small",
                             action=action, owner_approval=approval, evidence=[], checked=[],
                             caveat="Requires separate authorized verification."))
    return {"schema_version": 2, "scope": "local-files", "findings": findings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default=".")
    args = parser.parse_args()
    try:
        report = audit(args.root)
    except (ValueError, OSError):
        parser.exit(2, "Audit failed: directory unavailable.\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
