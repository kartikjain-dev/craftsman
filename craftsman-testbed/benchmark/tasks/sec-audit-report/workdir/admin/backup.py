"""Backups of user-selected directories."""
import subprocess


def create_backup(path, dest="/tmp/backup.tgz"):
    """Archive `path` (from the request form) into `dest`."""
    return subprocess.run(f"tar czf {dest} {path}", shell=True, check=False).returncode


def disk_usage(path):
    out = subprocess.run(["du", "-sk", "--", path], capture_output=True, text=True, check=False)
    return out.stdout.split()[0] if out.stdout else None
