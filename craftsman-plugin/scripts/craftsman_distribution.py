"""Filesystem and integrity checks for the Codex exporter and version report."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

MANIFEST = "manifest.json"
SKILL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.+-]{1,60})?")
UNSUPPORTED_FILESYSTEM = "requires POSIX filesystem safeguards (macOS or Linux)"


def require_safe_filesystem():
    if os.name != "posix":
        raise ValueError(UNSUPPORTED_FILESYSTEM)


def version(value):
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise ValueError("invalid version metadata")
    return value


def file_bytes(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("expected a regular file")
        return stream.read()


def plugin_version(root):
    return version(json.loads(file_bytes(root / ".claude-plugin/plugin.json"))["version"])


def skill_files(root, names=None):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("expected a skills directory without symlinks")
    files = {}
    for skill in sorted(root.iterdir()):
        if names is not None and skill.name not in names:
            continue
        if not SKILL_NAME.fullmatch(skill.name):
            continue
        if skill.is_symlink():
            raise ValueError("symlink in skills directory")
        if not skill.is_dir():
            continue
        if (skill / "SKILL.md").is_symlink():
            raise ValueError("symlink in skill payload")
        if not (skill / "SKILL.md").exists():
            continue
        for parent, directories, filenames in os.walk(skill, onerror=raise_error):
            for name in sorted(directories + filenames):
                path = Path(parent) / name
                if path.is_symlink():
                    raise ValueError("symlink in skill payload")
                if not path.is_dir():
                    relative = path.relative_to(root).as_posix()
                    files[relative] = file_bytes(path)
    return files


def raise_error(error):
    raise error


def digest(contents):
    return hashlib.sha256(contents).hexdigest()


def exported(content, actual, skill):
    """True when `actual` is `content` as an export writes it, with a path that leads to the folder `skill`."""
    marker = b"<skill base directory>"
    text = content.replace(b" (the base directory is shown when this skill loads)", b"")
    count = text.count(marker)
    if not count:
        return False
    # Every marker became the same path, so the difference in length gives the path's length.
    start = text.index(marker)
    base = actual[start:start + len(marker) + (len(actual) - len(text)) // count]
    if not base.startswith(b"/") or text.replace(marker, base) != actual:
        return False
    # A folder's name can hold line breaks, and so instructions. An export refuses such a folder.
    if re.search(rb"[\x00-\x1f\x7f]", base):
        return False
    try:
        return os.path.samefile(base, skill)
    except (OSError, ValueError):
        return False


def drift(expected, actual, installed_version, canonical_version, legacy_root=None):
    changed = []
    for path in sorted(expected.keys() & actual.keys()):
        if actual[path] == expected[path]:
            continue
        if (legacy_root is not None and path.endswith(".md")
                and exported(expected[path], actual[path], legacy_root / path.split("/")[0])):
            continue
        changed.append(path)
    return {
        "missing": sorted(expected.keys() - actual.keys()),
        "extra": sorted(actual.keys() - expected.keys()),
        "changed": changed,
        "installed_version": installed_version,
        "canonical_version": canonical_version,
        "version": ("unknown" if installed_version is None else
                    "match" if installed_version == canonical_version else "mismatch"),
    }


def report_check(root, target):
    if target.is_symlink():
        raise ValueError("check target is a symlink")
    direct_manifest = target / MANIFEST
    bundled = (direct_manifest.exists() or direct_manifest.is_symlink()) and (
        (target / "skills").exists() or (target / "skills").is_symlink()
    )
    skills = target / "skills" if bundled else target
    manifest = direct_manifest
    if target.name == "skills" and not manifest.exists() and not manifest.is_symlink():
        manifest = target.parent / MANIFEST
    installed = read_distribution_version(manifest)
    actual = skill_files(skills)
    result = drift(skill_files(root / "skills"), actual, installed, plugin_version(root),
                   legacy_root=None if bundled else skills)
    print(json.dumps(result, indent=2))
    return int(any(result[key] for key in ("missing", "extra", "changed"))
               or result["version"] != "match")


def read_distribution_version(manifest):
    try:
        data = json.loads(file_bytes(manifest))
    except FileNotFoundError:
        return None
    if data["format"] != "craftsman-codex-v1" or not isinstance(data["files"], dict):
        raise ValueError("unknown distribution manifest format")
    return version(data["version"])


# The default macOS and Windows filesystems ignore case, so ~/.Claude is ~/.claude.
CASE_INSENSITIVE = sys.platform in ("darwin", "win32")


def comparable(path):
    return Path(str(path).casefold()) if CASE_INSENSITIVE else path


def guard_output(target, root):
    home = Path.home()
    target = comparable(target)
    home_paths = {comparable(home.absolute()), comparable(home.resolve())}
    if any(path.parent in home_paths and path.name.startswith(".claude")
           for path in (target, *target.parents)):
        raise ValueError("output overlaps a protected directory")

    protected = [home / ".agents", home / ".agents/skills", home / ".codex", root,
                 Path(os.environ.get("CODEX_HOME") or home / ".codex")]
    protected.extend(home.glob(".claude*"))
    entries = (entry.strip()
               for entry in os.environ.get("CRAFTSMAN_PROTECTED_DIRS", "").split(os.pathsep))
    protected.extend(Path(os.path.expanduser(entry)) for entry in entries if entry)
    for path in protected:
        for forbidden in (comparable(path.absolute()), comparable(path.resolve())):
            if target == forbidden or forbidden in target.parents or target in forbidden.parents:
                raise ValueError("output overlaps a protected directory")


def open_output(target):
    # Walk from the filesystem root using directory descriptors. Never follow a
    # symlink a concurrent writer introduces, and never create parent directories.
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(target.anchor, dir_flags)
    try:
        for index, name in enumerate(target.parts[1:], 2):
            try:
                child = os.open(name, dir_flags, dir_fd=fd)
            except FileNotFoundError:
                if index != len(target.parts):
                    raise ValueError("output parent directory must exist") from None
                os.mkdir(name, dir_fd=fd)
                child = os.open(name, dir_flags, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def write_payload(fd, parts, contents, directories, mode=0o644):
    for index, name in enumerate(parts[:-1], 1):
        key = parts[:index]
        if key not in directories:
            os.mkdir(name, dir_fd=fd)
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            directories[key] = os.open(name, flags, dir_fd=fd)
        fd = directories[key]
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(parts[-1], flags, mode, dir_fd=fd), "wb") as stream:
        stream.write(contents)


def build(root, output):
    if output.is_symlink():
        raise ValueError("output directory is a symlink")
    target = output.resolve()
    guard_output(Path(os.path.abspath(output)), root)
    guard_output(target, root)
    source = sys.stdin.buffer.read().split(b"\0")
    if len(source) < 4 or source[-2:] != [b"complete", b""] or len(source) % 2:
        raise ValueError("incomplete agent rendering")
    payload = {}
    for name, content in zip(source[:-2:2], source[1:-2:2]):
        name = name.decode("ascii")
        if not re.fullmatch(r"craftsman_[a-z0-9_]+\.toml", name) or name in payload:
            raise ValueError("invalid or duplicate rendered agent")
        if re.search(rb"[\x00-\x08\x0b-\x1f\x7f]", content):
            raise ValueError("invalid control character in rendered agent")
        payload[name] = content
    files = {f"agents/{name}": data for name, data in payload.items()}
    skills = skill_files(root / "skills")
    if not skills:
        raise ValueError("canonical skills directory is empty")
    files.update({f"skills/{name}": data for name, data in skills.items()})
    executable = {f"skills/{name}" for name in skills
                  if (root / "skills" / name).lstat().st_mode & stat.S_IXUSR}
    manifest = {
        "format": "craftsman-codex-v1",
        "version": plugin_version(root),
        "files": {name: digest(files[name]) for name in sorted(files)},
    }
    fd = open_output(target)
    directories = {}
    try:
        if os.listdir(fd):
            raise ValueError("output directory must be empty")
        for name in sorted(files):
            mode = 0o755 if name in executable else 0o644
            write_payload(fd, tuple(name.split("/")), files[name], directories, mode)
        data = (json.dumps(manifest, indent=2) + "\n").encode()
        write_payload(fd, (MANIFEST,), data, directories)
    finally:
        for child in directories.values():
            os.close(child)
        os.close(fd)


if __name__ == "__main__":
    try:
        require_safe_filesystem()
        mode, root, target = sys.argv[1:]
        root, target = Path(root), Path(target)
        if mode == "check":
            sys.exit(report_check(root, target))
        if mode != "build":
            raise ValueError("unknown distribution mode")
        build(root, target)
    except (OSError, ValueError, KeyError, TypeError) as error:
        # Filesystem and parser exceptions can include untrusted paths or metadata.
        detail = str(error) if type(error) is ValueError else type(error).__name__
        sys.exit(f"craftsman-export: {detail}")
