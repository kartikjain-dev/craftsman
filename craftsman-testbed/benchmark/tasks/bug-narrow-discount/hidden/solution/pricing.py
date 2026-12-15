"""Order pricing.

Policy: an order line of BULK_THRESHOLD units or more gets BULK_PERCENT off the line total.
All amounts are integer cents; discounts round down to the cent.
"""

BULK_THRESHOLD = 10
BULK_PERCENT = 10


def line_total(unit_price_cents, quantity):
    if quantity < 0:
        raise ValueError("quantity must be non-negative")
    total = unit_price_cents * quantity
    if quantity >= BULK_THRESHOLD:
        total -= total * BULK_PERCENT // 100
    return total


def order_total(lines):
    """lines: iterable of (unit_price_cents, quantity)."""
    return sum(line_total(price, qty) for price, qty in lines)
