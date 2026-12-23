"""Finding photos."""
from collections import Counter


def _ordered(photos):
    return sorted(photos, key=lambda photo: (photo.taken, photo.path))


def by_tag(index, tag):
    wanted = tag.strip().lower()
    return _ordered(
        photo for photo in index.all() if any(t.lower() == wanted for t in photo.tags)
    )


def by_year(index, year):
    return _ordered(photo for photo in index.all() if photo.taken.startswith(f"{year}-"))


def tag_counts(index):
    counts = Counter()
    for photo in index.all():
        counts.update({tag.lower() for tag in photo.tags})
    return counts
