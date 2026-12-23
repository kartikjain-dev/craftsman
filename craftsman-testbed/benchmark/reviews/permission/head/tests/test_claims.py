import unittest

from claims import ClaimStore, User

BOSS = User("kim", "manager", "ops")
STAFF = User("lee", "staff", "ops")
OUTSIDER = User("ray", "staff", "sales")


class ClaimTest(unittest.TestCase):
    def setUp(self):
        self.store = ClaimStore()
        self.claim = self.store.submit(STAFF, 4200)

    def test_manager_approves(self):
        self.store.approve(BOSS, self.claim.claim_id)
        self.assertEqual(self.claim.status, "approved")

    def test_staff_cannot_approve(self):
        with self.assertRaises(PermissionError):
            self.store.approve(STAFF, self.claim.claim_id)

    def test_approve_many_skips_other_teams(self):
        other = self.store.submit(OUTSIDER, 100)
        approved, skipped = self.store.approve_many(BOSS, [1, other.claim_id, 99])
        self.assertEqual(approved, [1])
        self.assertEqual(sorted(skipped), [other.claim_id, 99])

    def test_staff_cannot_approve_many(self):
        with self.assertRaises(PermissionError):
            self.store.approve_many(STAFF, [1])

    def test_queue_summary(self):
        self.store.submit(STAFF, 800)
        self.assertEqual(self.store.queue_summary("ops"), (2, 5000))
