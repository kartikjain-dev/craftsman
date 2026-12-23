import unittest

from claims import ClaimStore, User

BOSS = User("kim", "manager", "ops")
STAFF = User("lee", "staff", "ops")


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
