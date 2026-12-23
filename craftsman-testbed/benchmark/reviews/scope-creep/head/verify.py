"""Comparing a backup with its manifest."""
import json
import os

from backup import checksums, manifest_path


def verify(dest_root, stamp):
    with open(manifest_path(dest_root, stamp)) as handle:
        expected = json.load(handle)
    actual = checksums(os.path.join(dest_root, stamp))
    problems = []
    for path, digest in sorted(expected.items()):
        if path not in actual:
            problems.append(f"missing: {path}")
        elif actual[path] != digest:
            problems.append(f"changed: {path}")
    return problems
