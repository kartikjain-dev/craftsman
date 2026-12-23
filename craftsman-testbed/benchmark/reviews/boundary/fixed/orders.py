"""Orders of a small online shop. Prices are in cents."""
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, Optional


@dataclass
class Line:
    quantity: int
    unit_cents: int
    returned: int = 0


@dataclass
class Order:
    order_id: str
    lines: Dict[str, Line] = field(default_factory=dict)
    delivered: Optional[date] = None

    def add(self, sku, quantity, unit_cents):
        if quantity < 1 or unit_cents < 0:
            raise ValueError("bad order line")
        if sku in self.lines:
            raise ValueError("item already on the order")
        self.lines[sku] = Line(quantity, unit_cents)

    def total(self):
        return sum(line.quantity * line.unit_cents for line in self.lines.values())

    def mark_delivered(self, day):
        if self.delivered is not None:
            raise ValueError("already delivered")
        self.delivered = day
