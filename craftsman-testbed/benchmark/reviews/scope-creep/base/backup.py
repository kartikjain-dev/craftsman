"""Folder backups, one directory per run."""
import os
import shutil


def create_backup(source, dest_root, stamp):
    """Copy source into dest_root/stamp. Stamps sort in time order."""
    if not os.path.isdir(source):
        raise ValueError(f"not a folder: {source}")
    target = os.path.join(dest_root, stamp)
    if os.path.exists(target):
        raise ValueError(f"backup {stamp} already exists")
    shutil.copytree(source, target)
    return target


def list_backups(dest_root):
    if not os.path.isdir(dest_root):
        return []
    return sorted(
        name for name in os.listdir(dest_root)
        if os.path.isdir(os.path.join(dest_root, name))
    )
