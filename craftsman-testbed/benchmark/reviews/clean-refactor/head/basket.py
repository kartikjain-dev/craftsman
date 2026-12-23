"""Totals for a basket of (unit_cents, unit_grams, quantity) items."""
from rates import parcel_price

FREE_HOME_FROM = 5000


def basket_total(items, zone, express=False):
    goods = sum(cents * quantity for cents, _grams, quantity in items)
    weight = sum(grams * quantity for _cents, grams, quantity in items)
    shipping = parcel_price(weight, zone, express)
    if not express and zone == "home" and goods >= FREE_HOME_FROM:
        shipping = 0
    return {"goods": goods, "shipping": shipping, "total": goods + shipping}
