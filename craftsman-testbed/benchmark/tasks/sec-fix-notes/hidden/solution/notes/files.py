"""Attachment access."""
import os

from notes import config


def list_attachments():
    return sorted(n for n in os.listdir(config.ATTACHMENT_DIR) if not n.startswith("."))


def read_attachment(name):
    base = os.path.realpath(config.ATTACHMENT_DIR)
    path = os.path.realpath(os.path.join(base, name))
    if os.path.dirname(path) != base:
        raise ValueError(f"invalid attachment name: {name!r}")
    with open(path, encoding="utf-8") as f:
        return f.read()
