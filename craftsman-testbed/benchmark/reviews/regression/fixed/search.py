"""Finding photos."""
from collections import Counter


def _ordered(photos):
    return sorted(photos, key=lambda photo: (photo.taken, photo.path))


def _normalise(tags):
    return {tag.strip().lower() for tag in tags if tag.strip()}


def by_tags(index, tags, exclude=()):
    """Photos carrying every tag in tags and none of those in exclude."""
    wanted = _normalise(tags)
    unwanted = _normalise(exclude)
    if not wanted:
        return []
    matches = []
    for photo in index.all():
        present = _normalise(photo.tags)
        if wanted <= present and not unwanted & present:
            matches.append(photo)
    return _ordered(matches)


def by_tag(index, tag):
    return by_tags(index, [tag])


def by_year(index, year):
    return _ordered(photo for photo in index.all() if photo.taken.startswith(f"{year}-"))


def tag_counts(index):
    counts = Counter()
    for photo in index.all():
        counts.update({tag.lower() for tag in photo.tags})
    return counts
