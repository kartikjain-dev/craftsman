"""Attachment access."""
import os

from notes import config


def list_attachments():
    return sorted(n for n in os.listdir(config.ATTACHMENT_DIR) if not n.startswith("."))


def read_attachment(name):
    with open(os.path.join(config.ATTACHMENT_DIR, name), encoding="utf-8") as f:
        return f.read()
