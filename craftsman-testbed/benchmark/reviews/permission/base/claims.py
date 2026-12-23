"""Expense claims and their approval."""
from dataclasses import dataclass

from policy import can_approve, can_view


@dataclass(frozen=True)
class User:
    name: str
    role: str
    team: str


@dataclass
class Claim:
    claim_id: int
    claimant: str
    team: str
    cents: int
    status: str = "pending"
    approved_by: str = ""


class ClaimStore:
    def __init__(self):
        self._claims = {}

    def submit(self, user, cents):
        if cents <= 0:
            raise ValueError("amount must be positive")
        claim = Claim(len(self._claims) + 1, user.name, user.team, cents)
        self._claims[claim.claim_id] = claim
        return claim

    def visible_to(self, user):
        return [c for c in self._claims.values() if can_view(user, c)]

    def approve(self, user, claim_id):
        claim = self._claims[claim_id]
        if not can_approve(user, claim):
            raise PermissionError("you cannot approve this claim")
        if claim.status != "pending":
            raise ValueError("claim is not pending")
        self._mark_approved(claim, user)

    def _mark_approved(self, claim, user):
        claim.status = "approved"
        claim.approved_by = user.name
