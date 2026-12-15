"""How many units to order so that stock covers demand, in whole packs."""


def reorder_quantity(demand, on_hand, pack_size):
    """Units to order. `on_hand` is negative when customers are waiting for backorders."""
    available = max(on_hand, 0)
    shortfall = max(demand - available, 0)
    packs = -(-shortfall // pack_size)
    return packs * pack_size
