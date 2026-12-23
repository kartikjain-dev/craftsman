"""Who may do what with an expense claim."""


def can_approve(user, claim):
    """Managers approve their own team's claims, never one they filed."""
    if user.role != "manager":
        return False
    if claim.claimant == user.name:
        return False
    return claim.team == user.team


def can_view(user, claim):
    if claim.claimant == user.name:
        return True
    return user.role == "manager" and claim.team == user.team
