"""The board as an HTML page."""
from html import escape


def rows(items):
    return "".join(
        f"<tr><td>{item.item_id}</td>"
        f"<td>{escape(item.description)}</td>"
        f"<td>{escape(item.place)}</td></tr>"
        for item in items
    )


def render(board):
    return (
        "<!doctype html><meta charset='utf-8'><title>Lost and found</title>"
        "<h1>Lost and found</h1>"
        f"<table>{rows(board.open_items())}</table>"
    )
