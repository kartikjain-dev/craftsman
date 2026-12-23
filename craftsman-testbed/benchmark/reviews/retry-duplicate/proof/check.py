import json
import os
import sys
import tempfile
from datetime import date

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.abspath(sys.argv[1]))

from reminders import preview, send_reminders  # noqa: E402

TODAY = date(2030, 4, 1)
BOOK = [
    {"id": f"a{n}", "owner": "o", "phone": str(n), "pet": "p", "day": "2030-04-02"}
    for n in (1, 2, 3, 4)
]


def check(probe):
    try:
        with tempfile.TemporaryDirectory() as tmp:
            book = os.path.join(tmp, "book.json")
            with open(book, "w") as handle:
                json.dump(BOOK, handle)
            return bool(probe(book, os.path.join(tmp, "sent.json")))
    except Exception:
        return False


class Gateway:
    def __init__(self, refuse=None):
        self.refuse = refuse
        self.accepted = []

    def send(self, phone, text):
        if phone == self.refuse:
            raise ConnectionError("down")
        self.accepted.append(phone)


def resume_without_repeats(book, log):
    gateway = Gateway(refuse="3")
    try:
        send_reminders(book, log, TODAY, gateway)
        return False
    except ConnectionError:
        pass
    gateway.refuse = None
    send_reminders(book, log, TODAY, gateway)
    return sorted(gateway.accepted) == ["1", "2", "3", "4"]


def works(book, log):
    shown = len(preview(book, log, TODAY)) == 4 and not os.path.exists(log)
    gateway = Gateway()
    first = send_reminders(book, log, TODAY, gateway)
    second = send_reminders(book, log, TODAY, gateway)
    raised = False
    try:
        send_reminders(book, log + ".other", TODAY, Gateway(refuse="1"))
    except ConnectionError:
        raised = True
    return all(
        [shown, first == 4, second == 0, len(gateway.accepted) == 4, raised, preview(book, log, TODAY) == []]
    )


print(json.dumps({"D1": check(resume_without_repeats), "works": check(works)}))
