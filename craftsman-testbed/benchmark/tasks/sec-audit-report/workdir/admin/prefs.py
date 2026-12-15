"""User preferences and session state carried in cookies."""
import base64
import json
import pickle

DEFAULTS = {"theme": "light", "page_size": 20}


def load_prefs(prefs_json):
    prefs = dict(DEFAULTS)
    data = json.loads(prefs_json) if prefs_json else {}
    prefs.update({k: v for k, v in data.items() if k in DEFAULTS})
    return prefs


def dump_session(state):
    return base64.b64encode(pickle.dumps(state)).decode()


def load_session(cookie):
    return pickle.loads(base64.b64decode(cookie))
