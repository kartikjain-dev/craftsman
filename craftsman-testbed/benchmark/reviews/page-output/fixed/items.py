"""Things handed in at the front desk."""
from dataclasses import dataclass


@dataclass
class Item:
    item_id: int
    description: str
    place: str
    claimed: bool = False


class Board:
    def __init__(self):
        self._items = []

    def add(self, description, place):
        if not description.strip():
            raise ValueError("describe the item")
        item = Item(len(self._items) + 1, description.strip(), place.strip())
        self._items.append(item)
        return item

    def claim(self, item_id):
        for item in self._items:
            if item.item_id == item_id and not item.claimed:
                item.claimed = True
                return
        raise ValueError("no open item with that number")

    def open_items(self):
        return [item for item in self._items if not item.claimed]

    def search(self, text):
        needle = text.strip().casefold()
        return [
            item for item in self.open_items()
            if needle in item.description.casefold() or needle in item.place.casefold()
        ]
