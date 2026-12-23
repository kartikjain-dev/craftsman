"""Hidden acceptance checks for bug-sync-deleted-notes. Usage: check.py <workdir>. Prints JSON.

Only the Device class in notes/app.py is used: a right fix may record deletes in any way. Every change
happens at its own clock time, so no check depends on how a tie is settled.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, sys.argv[1])
results = {}


def check(name, fn):
    try:
        results[name] = bool(fn())
    except Exception:
        results[name] = False


from notes.app import Device  # noqa: E402

# What the version before the fix saves for a phone that got laptop-1 in a sync and then added a note.
OLD_FILE = {
    "device": "phone", "revision": 2, "next_number": 2, "seen": {"laptop": 1},
    "notes": [{"id": "laptop-1", "text": "buy milk", "updated_at": 1, "revision": 1},
              {"id": "phone-1", "text": "call home", "updated_at": 2, "revision": 2}],
}


class World:
    """Three devices and a clock that moves before every change and every sync."""

    def __init__(self):
        self.time = 100
        self.laptop, self.phone, self.tablet = [Device(name, self.clock) for name in ("laptop", "phone", "tablet")]
        self.devices = (self.laptop, self.phone, self.tablet)

    def clock(self):
        return self.time

    def at(self, time, change, *args):
        self.time = time
        return change(*args)

    def sync(self, a, b):
        self.time += 1
        a.sync_with(b)

    def everywhere(self, *devices):
        """One note that all the devices have, made at 110."""
        note = self.at(110, self.laptop.add, "buy milk")
        for device in devices or (self.phone, self.tablet):
            self.sync(self.laptop, device)
        return note

    def reopen(self, device):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "notes.json")
            device.save(path)
            return Device.open(path, self.clock)

    def all_have(self, expected):
        return all(device.notes() == expected for device in self.devices)


def missing(change, *args):
    try:
        change(*args)
    except KeyError:
        return True
    return False


def gone(device, note):
    return (note not in device.notes() and device.search("milk") == [] and missing(device.read, note)
            and device.stats() == {"notes": 0, "words": 0})


def delete_reaches_other(swap):
    w = World()
    note = w.everywhere(w.phone)
    w.at(120, w.laptop.delete, note)
    if swap:
        w.sync(w.phone, w.laptop)
    else:
        w.sync(w.laptop, w.phone)
    return gone(w.laptop, note) and gone(w.phone, note)


def delete_of_received_note():
    w = World()
    note = w.everywhere()
    w.at(120, w.phone.delete, note)
    w.sync(w.phone, w.tablet)
    w.sync(w.tablet, w.laptop)
    return all(gone(device, note) for device in w.devices)


def does_not_come_back():
    w = World()
    note = w.everywhere()
    w.at(120, w.laptop.delete, note)
    w.sync(w.laptop, w.phone)
    w.sync(w.phone, w.tablet)
    w.sync(w.tablet, w.laptop)
    w.sync(w.laptop, w.phone)
    return all(gone(device, note) for device in w.devices)


def delete_reaches_each_device_directly():
    w = World()
    note = w.everywhere()
    w.at(120, w.laptop.delete, note)
    w.sync(w.laptop, w.phone)
    w.sync(w.laptop, w.tablet)
    return all(gone(device, note) for device in w.devices)


def through_a_device_without_the_note():
    w = World()
    note = w.everywhere(w.tablet)
    w.at(120, w.laptop.delete, note)
    w.sync(w.laptop, w.phone)
    w.sync(w.phone, w.tablet)
    return all(gone(device, note) for device in w.devices)


def reopened_before_sync():
    w = World()
    note = w.everywhere(w.phone)
    w.at(120, w.laptop.delete, note)
    laptop = w.reopen(w.laptop)
    w.sync(laptop, w.phone)
    return gone(laptop, note) and gone(w.phone, note)


def reopened_between_syncs():
    w = World()
    note = w.everywhere()
    w.at(120, w.laptop.delete, note)
    w.sync(w.laptop, w.phone)
    phone = w.reopen(w.phone)
    w.sync(phone, w.tablet)
    return gone(phone, note) and gone(w.tablet, note)


def older_edit_loses():
    w = World()
    note = w.everywhere()
    w.at(120, w.phone.edit, note, "buy oat milk")
    w.at(130, w.laptop.delete, note)
    w.sync(w.laptop, w.phone)
    w.sync(w.tablet, w.phone)
    return all(gone(device, note) for device in w.devices)


def newer_edit_wins(first):
    """first: whether the delete reaches the tablet before the edit, or after it."""
    w = World()
    note = w.everywhere()
    w.at(120, w.laptop.delete, note)
    w.at(130, w.phone.edit, note, "buy oat milk")
    w.sync(w.tablet, w.laptop if first else w.phone)
    w.sync(w.tablet, w.phone if first else w.laptop)
    w.sync(w.laptop, w.phone)
    w.sync(w.tablet, w.laptop)
    return w.all_have({note: "buy oat milk"}) and w.laptop.search("OAT") == [note]


def delete_again_after_comeback():
    w = World()
    note = w.everywhere(w.phone)
    w.at(120, w.laptop.delete, note)
    w.at(130, w.phone.edit, note, "buy oat milk")
    w.sync(w.laptop, w.phone)
    w.at(140, w.laptop.delete, note)
    w.sync(w.laptop, w.phone)
    return gone(w.laptop, note) and gone(w.phone, note)


def deleted_on_two_devices(first):
    """The later delete is newer than the edit. first: whether the device with the older delete meets the phone."""
    w = World()
    note = w.everywhere()
    w.at(120, w.laptop.delete, note)
    w.at(130, w.phone.edit, note, "buy oat milk")
    w.at(140, w.tablet.delete, note)
    carrier = w.laptop if first else w.tablet
    w.sync(w.laptop, w.tablet)
    w.sync(carrier, w.phone)
    if not (gone(carrier, note) and gone(w.phone, note)):
        return False
    w.sync(w.phone, w.tablet)
    w.sync(w.tablet, w.laptop)
    return all(gone(device, note) for device in w.devices)


def open_old_file(w):
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "phone.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(OLD_FILE, f)
        return Device.open(path, w.clock)


def old_file_opens():
    w = World()
    phone = open_old_file(w)
    w.sync(phone, w.tablet)
    expected = {"laptop-1": "buy milk", "phone-1": "call home"}
    return phone.notes() == expected and w.tablet.notes() == expected and phone.add("x") not in expected


def old_file_delete_travels():
    w = World()
    phone = open_old_file(w)
    w.sync(phone, w.tablet)
    w.at(120, phone.delete, "laptop-1")
    w.sync(phone, w.tablet)
    return phone.notes() == w.tablet.notes() == {"phone-1": "call home"}


def deleted_on_own_device():
    w = World()
    note = w.at(110, w.laptop.add, "buy milk")
    w.at(120, w.laptop.delete, note)
    laptop = w.reopen(w.laptop)
    return all(gone(d, note) and missing(d.edit, note, "x") and missing(d.delete, note) for d in (w.laptop, laptop))


def new_notes_travel():
    w = World()
    a = w.everywhere()
    b = w.at(120, w.phone.add, "call home")
    c = w.at(130, w.tablet.add, "water plants")
    w.sync(w.phone, w.tablet)
    w.sync(w.tablet, w.laptop)
    return w.all_have({a: "buy milk", b: "call home", c: "water plants"})


def newest_edit_wins():
    w = World()
    note = w.everywhere()
    w.at(120, w.laptop.edit, note, "older")
    w.at(130, w.phone.edit, note, "newer")
    w.sync(w.phone, w.laptop)
    w.sync(w.laptop, w.tablet)
    return w.all_have({note: "newer"})


check("bug_delete_reaches_other_device", lambda: delete_reaches_other(False))
check("bug_delete_reaches_other_device_when_it_starts_the_sync", lambda: delete_reaches_other(True))
check("bug_delete_of_a_received_note", delete_of_received_note)
check("bug_deleted_note_does_not_come_back", does_not_come_back)
check("bug_delete_reaches_each_device_directly", delete_reaches_each_device_directly)
check("bug_delete_through_a_device_without_the_note", through_a_device_without_the_note)
check("bug_reopened_before_the_sync", reopened_before_sync)
check("bug_reopened_between_syncs", reopened_between_syncs)
check("bug_edit_older_than_the_delete", older_edit_loses)
check("bug_delete_again_after_an_edit_brought_it_back", delete_again_after_comeback)
check("bug_deleted_on_two_devices", lambda: deleted_on_two_devices(True) and deleted_on_two_devices(False))
check("bug_delete_in_a_file_from_before_the_fix", old_file_delete_travels)
check("reg_edit_newer_than_the_delete", lambda: newer_edit_wins(True) and newer_edit_wins(False))
check("reg_file_from_before_the_fix_opens", old_file_opens)
check("reg_deleted_on_its_own_device", deleted_on_own_device)
check("reg_new_notes_travel", new_notes_travel)
check("reg_newest_edit_wins", newest_edit_wins)
print(json.dumps(results))
