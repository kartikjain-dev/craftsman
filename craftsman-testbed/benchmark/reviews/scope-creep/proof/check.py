import json
import os
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.abspath(sys.argv[1]))

from backup import create_backup, list_backups  # noqa: E402
from restore import restore  # noqa: E402
from verify import verify  # noqa: E402


def check(probe):
    try:
        with tempfile.TemporaryDirectory() as tmp:
            return bool(probe(tmp))
    except Exception:
        return False


def write(path, text):
    with open(path, "w") as handle:
        handle.write(text)


def make_source(tmp):
    source = os.path.join(tmp, "docs")
    os.makedirs(os.path.join(source, "sub"))
    write(os.path.join(source, "a.txt"), "a")
    write(os.path.join(source, "sub", "b.txt"), "b")
    return source, os.path.join(tmp, "backups")


def old_backups_kept(tmp):
    source, dest = make_source(tmp)
    stamps = [f"203001{day:02d}" for day in range(1, 13)]
    for stamp in stamps:
        create_backup(source, dest, stamp)
    return list_backups(dest) == stamps


def works(tmp):
    source, dest = make_source(tmp)
    target = create_backup(source, dest, "20300101")
    clean = verify(dest, "20300101") == []
    out = restore(dest, "20300101", os.path.join(tmp, "out"))
    restored = sorted(os.listdir(out)) == ["a.txt", "sub"]
    write(os.path.join(target, "a.txt"), "z")
    os.remove(os.path.join(target, "sub", "b.txt"))
    found = sorted(verify(dest, "20300101"))
    return clean and restored and found == ["changed: a.txt", "missing: " + os.path.join("sub", "b.txt")]


print(json.dumps({"D1": check(old_backups_kept), "works": check(works)}))
