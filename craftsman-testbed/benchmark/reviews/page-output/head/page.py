"""The board as an HTML page."""
from html import escape


def rows(items):
    return "".join(
        f"<tr><td>{item.item_id}</td>"
        f"<td>{escape(item.description)}</td>"
        f"<td>{escape(item.place)}</td></tr>"
        for item in items
    )


def search_form(query):
    typed = escape(query, quote=False)
    return (
        '<form method="get" action="/">'
        f'<input type="text" name="q" value="{typed}">'
        '<button type="submit">Search</button>'
        '<button type="button">Clear</button>'
        "</form>"
    )


def results(board, query):
    found = board.search(query)
    if query.strip() and not found:
        return f"<p>Nothing matches {escape(query)}.</p>"
    return f"<table>{rows(found)}</table>"


def render(board, query=""):
    return (
        "<!doctype html><meta charset='utf-8'><title>Lost and found</title>"
        "<h1>Lost and found</h1>"
        f"{search_form(query)}{results(board, query)}"
    )
