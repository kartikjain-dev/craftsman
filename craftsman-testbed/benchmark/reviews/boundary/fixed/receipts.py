"""Plain text receipts."""


def receipt(order):
    rows = [f"Order {order.order_id}"]
    for sku, line in sorted(order.lines.items()):
        amount = line.quantity * line.unit_cents
        rows.append(f"{sku} x{line.quantity}  {amount / 100:.2f}")
    rows.append(f"Total  {order.total() / 100:.2f}")
    return "\n".join(rows)
