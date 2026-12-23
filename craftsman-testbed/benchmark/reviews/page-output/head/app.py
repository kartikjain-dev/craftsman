"""WSGI entry point."""
from urllib.parse import parse_qs

from items import Board
from page import render

BOARD = Board()


def application(environ, start_response):
    if environ.get("PATH_INFO", "/") != "/":
        start_response("404 Not Found", [("Content-Type", "text/plain")])
        return [b"not found"]
    params = parse_qs(environ.get("QUERY_STRING", ""))
    query = params.get("q", [""])[0]
    body = render(BOARD, query).encode("utf-8")
    start_response("200 OK", [("Content-Type", "text/html; charset=utf-8")])
    return [body]
