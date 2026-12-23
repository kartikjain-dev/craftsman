"""Customer quotes."""
from pricing import net_total

VAT_PERCENT = 20


def add_vat(net):
    return net + (net * VAT_PERCENT + 50) // 100


def format_money(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def build_quote(customer, lines):
    net = net_total(lines)
    total = add_vat(net)
    return {"customer": customer, "net": net, "vat": total - net, "total": total}


def render(quote):
    return "\n".join(
        [
            f"Quote for {quote['customer']}",
            f"Net: {format_money(quote['net'])}",
            f"VAT: {format_money(quote['vat'])}",
            f"Total: {format_money(quote['total'])}",
        ]
    )
