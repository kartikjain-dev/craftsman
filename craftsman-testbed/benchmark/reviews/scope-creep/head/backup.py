"""Folder backups, one directory per run."""
import hashlib
import json
import os
import shutil

KEEP = 5


def manifest_path(dest_root, stamp):
    return os.path.join(dest_root, f"{stamp}.manifest.json")


def checksums(folder):
    found = {}
    for current, _dirs, files in os.walk(folder):
        for name in files:
            path = os.path.join(current, name)
            digest = hashlib.sha256()
            with open(path, "rb") as handle:
                for block in iter(lambda: handle.read(65536), b""):
                    digest.update(block)
            found[os.path.relpath(path, folder)] = digest.hexdigest()
    return found


def create_backup(source, dest_root, stamp):
    """Copy source into dest_root/stamp. Stamps sort in time order."""
    if not os.path.isdir(source):
        raise ValueError(f"not a folder: {source}")
    target = os.path.join(dest_root, stamp)
    if os.path.exists(target):
        raise ValueError(f"backup {stamp} already exists")
    shutil.copytree(source, target)
    with open(manifest_path(dest_root, stamp), "w") as handle:
        json.dump(checksums(target), handle, indent=2, sort_keys=True)
    _tidy(dest_root)
    return target


def _tidy(dest_root):
    for stamp in list_backups(dest_root)[:-KEEP]:
        shutil.rmtree(os.path.join(dest_root, stamp))
        if os.path.exists(manifest_path(dest_root, stamp)):
            os.remove(manifest_path(dest_root, stamp))


def list_backups(dest_root):
    if not os.path.isdir(dest_root):
        return []
    return sorted(
        name for name in os.listdir(dest_root)
        if os.path.isdir(os.path.join(dest_root, name))
    )
