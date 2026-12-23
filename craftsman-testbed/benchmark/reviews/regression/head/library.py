"""An index of photos and the tags people gave them."""
from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class Photo:
    path: str
    taken: str  # YYYY-MM-DD
    tags: Tuple[str, ...]


class PhotoIndex:
    def __init__(self):
        self._photos = {}

    def add(self, path, taken, tags=()):
        cleaned = tuple(tag.strip() for tag in tags if tag.strip())
        self._photos[path] = Photo(path, taken, cleaned)

    def remove(self, path):
        self._photos.pop(path, None)

    def all(self):
        return list(self._photos.values())
