"""Taking items back."""

RETURN_DAYS = 30


class ReturnError(Exception):
    pass


def request_return(order, sku, quantity, today):
    """Record a return and give the amount to refund, in cents."""
    if order.delivered is None:
        raise ReturnError("the order has not been delivered")
    age = (today - order.delivered).days
    if age < 0 or age >= RETURN_DAYS:
        raise ReturnError("outside the return period")
    line = order.lines.get(sku)
    if line is None:
        raise ReturnError("that item is not on the order")
    if quantity < 1:
        raise ReturnError("return at least one")
    if quantity > line.quantity - line.returned:
        raise ReturnError("more than is left to return")
    line.returned += quantity
    return quantity * line.unit_cents
