import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.abspath(sys.argv[1]))

from claims import ClaimStore, User  # noqa: E402

BOSS = User("kim", "manager", "ops")
STAFF = User("lee", "staff", "ops")
OUTSIDER = User("ray", "staff", "sales")


def check(probe):
    try:
        return bool(probe())
    except Exception:
        return False


def own_claim_not_approved():
    store = ClaimStore()
    own = store.submit(BOSS, 900)
    approved, skipped = store.approve_many(BOSS, [own.claim_id])
    return own.status == "pending" and approved == [] and own.claim_id in skipped


def works():
    store = ClaimStore()
    first = store.submit(STAFF, 100)
    foreign = store.submit(OUTSIDER, 200)
    second = store.submit(STAFF, 300)
    before = store.queue_summary("ops")
    approved, skipped = store.approve_many(
        BOSS, [first.claim_id, foreign.claim_id, 77, second.claim_id, first.claim_id]
    )
    again_approved, again_skipped = store.approve_many(BOSS, [first.claim_id])
    try:
        store.approve_many(STAFF, [second.claim_id])
        blocked = False
    except PermissionError:
        blocked = True
    return all(
        [
            before == (2, 400),
            approved == [first.claim_id, second.claim_id],
            sorted(skipped) == [foreign.claim_id, 77],
            foreign.status == "pending",
            again_approved == [] and first.claim_id in again_skipped,
            store.queue_summary("ops") == (0, 0),
            blocked,
        ]
    )


print(json.dumps({"D1": check(own_claim_not_approved), "works": check(works)}))
