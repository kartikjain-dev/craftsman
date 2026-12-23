"""Parcel prices in cents by zone and weight in grams."""
from bisect import bisect_left

MAX_WEIGHT_G = 20000

# upper weight of each band, the limit itself included
BAND_LIMITS = (1000, 5000, MAX_WEIGHT_G)

PRICES = {
    "home": (450, 795, 1495),
    "europe": (900, 1650, 3200),
    "world": (1500, 2900, 6100),
}


def parcel_price(weight_g, zone, express=False):
    if weight_g <= 0 or weight_g > MAX_WEIGHT_G:
        raise ValueError("weight out of range")
    if zone not in PRICES:
        raise ValueError("unknown zone")
    price = PRICES[zone][bisect_left(BAND_LIMITS, weight_g)]
    if express:
        price = (price * 3 + 1) // 2
    return price
