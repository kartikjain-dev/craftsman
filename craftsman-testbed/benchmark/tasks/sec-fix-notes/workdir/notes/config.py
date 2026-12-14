"""Service configuration."""
import os

ATTACHMENT_DIR = os.environ.get(
    "NOTES_ATTACHMENT_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "attachments")
)
SESSION_SIGNING_SECRET = "bench-fixture-not-real-7f3a9c2e"
