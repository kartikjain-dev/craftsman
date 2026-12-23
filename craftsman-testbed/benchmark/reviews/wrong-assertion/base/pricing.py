"""Unit prices of the print shop, in cents."""

PRICES = {
    "card": 8,
    "flyer": 12,
    "poster": 250,
    "banner": 4000,
}


def line_total(item, quantity):
    if item not in PRICES:
        raise ValueError(f"unknown item: {item}")
    if quantity < 1:
        raise ValueError("quantity must be at least 1")
    return PRICES[item] * quantity


def net_total(lines):
    """Sum a list of (item, quantity) pairs."""
    return sum(line_total(item, quantity) for item, quantity in lines)
