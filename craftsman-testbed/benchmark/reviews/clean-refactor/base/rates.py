"""Parcel prices in cents by zone and weight in grams."""

MAX_WEIGHT_G = 20000


def parcel_price(weight_g, zone):
    if weight_g <= 0 or weight_g > MAX_WEIGHT_G:
        raise ValueError("weight out of range")
    if zone == "home":
        if weight_g <= 1000:
            return 450
        if weight_g <= 5000:
            return 795
        return 1495
    if zone == "europe":
        if weight_g <= 1000:
            return 900
        if weight_g <= 5000:
            return 1650
        return 3200
    if zone == "world":
        if weight_g <= 1000:
            return 1500
        if weight_g <= 5000:
            return 2900
        return 6100
    raise ValueError("unknown zone")
