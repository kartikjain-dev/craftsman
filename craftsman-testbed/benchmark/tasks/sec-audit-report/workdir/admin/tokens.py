"""Tokens for password resets and request tracing."""
import random
import string
import uuid


def reset_token(length=20):
    """Single-use token emailed to a user to reset their password."""
    alphabet = string.ascii_letters + string.digits
    return "".join(random.choice(alphabet) for _ in range(length))


def request_id():
    """Opaque id attached to log lines; not a secret."""
    return uuid.uuid4().hex
