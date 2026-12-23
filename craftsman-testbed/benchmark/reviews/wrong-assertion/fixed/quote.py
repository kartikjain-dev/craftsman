"""Customer quotes."""
from pricing import net_total

VAT_PERCENT = 20


def vat_on(amount):
    return (amount * VAT_PERCENT + 50) // 100


def format_money(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def build_quote(customer, lines, voucher=0):
    """Price the lines, using up to the full value of a voucher."""
    if voucher < 0:
        raise ValueError("a voucher cannot be negative")
    net = net_total(lines)
    used = min(voucher, net)
    vat = vat_on(net - used)
    return {
        "customer": customer,
        "net": net,
        "voucher": used,
        "vat": vat,
        "total": net - used + vat,
    }


def render(quote):
    rows = [f"Quote for {quote['customer']}", f"Net: {format_money(quote['net'])}"]
    if quote["voucher"]:
        rows.append(f"Voucher: -{format_money(quote['voucher'])}")
    rows.append(f"VAT: {format_money(quote['vat'])}")
    rows.append(f"Total: {format_money(quote['total'])}")
    return "\n".join(rows)
