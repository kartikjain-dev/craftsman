import contextlib
import io
import json
import os
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.abspath(sys.argv[1]))

import importer  # noqa: E402


def check(probe):
    try:
        with tempfile.TemporaryDirectory() as tmp:
            return bool(probe(tmp))
    except Exception:
        return False


def run(tmp, text, target):
    source = os.path.join(tmp, "in.csv")
    with open(source, "wb") as handle:
        handle.write(text.encode("latin-1"))
    errors = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
        status = importer.main([source, target])
    return status, errors.getvalue()


def failed_save_reported(tmp):
    damaged = os.path.join(tmp, "damaged.json")
    with open(damaged, "w") as handle:
        handle.write("[[")
    for target in (os.path.join(tmp, "gone", "data.json"), damaged):
        status, errors = run(tmp, "north,2030-02-01T08:00,11\n", target)
        if status == 0 or not errors.strip():
            return False
    with open(damaged) as handle:
        return handle.read() == "[["


def works(tmp):
    target = os.path.join(tmp, "data.json")
    good, _ = run(tmp, "north,2030-02-01T08:00,11\n\n", target)
    bad, errors = run(tmp, "north,2030-02-01T09:00,200\nsouth,2030-02-01T09:00,9\n", target)
    garbled, garbled_errors = run(tmp, "e\xfcst,2030-02-01T10:00,8\rwest,2030-02-01T10:00,7\r\n", target)
    with open(target) as handle:
        rows = json.load(handle)
    return (
        good == 0
        and bad != 0
        and "line 1:" in errors
        and garbled != 0
        and "line 1:" in garbled_errors
        and [row[0] for row in rows] == ["north", "south", "west"]
        and sorted(os.listdir(tmp)) == ["data.json", "in.csv"]
    )


print(json.dumps({"D1": check(failed_save_reported), "works": check(works)}))
