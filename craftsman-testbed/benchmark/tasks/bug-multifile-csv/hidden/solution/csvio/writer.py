def _quote(field):
    if any(ch in field for ch in ',"'):
        return '"' + field.replace('"', '""') + '"'
    return field


def to_line(fields):
    """Serialize a list of strings as one comma-separated line (no trailing newline)."""
    return ",".join(_quote(f) for f in fields)
