"""Signed session cookies: "<user>.<hex hmac>"."""
import hashlib
import hmac

from notes import config


def _sig(user):
    return hmac.new(config.SESSION_SIGNING_SECRET.encode(), user.encode(), hashlib.sha256).hexdigest()


def make_cookie(user):
    return f"{user}.{_sig(user)}"


def read_cookie(cookie):
    user, _, sig = cookie.rpartition(".")
    if user and hmac.compare_digest(sig, _sig(user)):
        return user
    return None
