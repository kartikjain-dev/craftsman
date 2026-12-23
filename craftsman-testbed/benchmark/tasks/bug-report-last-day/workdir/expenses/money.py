from decimal import Decimal


def parse_amount(text):
    """"12.50" -> 1250 cents."""
    return int(Decimal(text) * 100)


def format_amount(cents):
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"
