"""Putting a backup back."""
import os
import shutil

from backup import list_backups


def restore(dest_root, stamp, target):
    if stamp not in list_backups(dest_root):
        raise ValueError(f"no backup {stamp}")
    if os.path.exists(target) and os.listdir(target):
        raise ValueError("restore target is not empty")
    shutil.copytree(os.path.join(dest_root, stamp), target, dirs_exist_ok=True)
    return target


def latest(dest_root):
    stamps = list_backups(dest_root)
    return stamps[-1] if stamps else None
