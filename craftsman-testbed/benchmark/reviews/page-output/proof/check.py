import json
import os
import sys
from html.parser import HTMLParser
from urllib.parse import urlencode

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.abspath(sys.argv[1]))

import app  # noqa: E402

HOME = ("/", "/?", "/?q=", "?", "?q=")


class Page(HTMLParser):
    """Collects elements, table cells and the controls labelled Clear."""

    def __init__(self, text):
        super().__init__()
        self.elements = []
        self.cells = []
        self.clear = []
        self._open = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))
        if tag in ("td", "a", "button", "form"):
            self._open.append((tag, dict(attrs)))
        if tag == "input" and (dict(attrs).get("value") or "").strip() == "Clear":
            self.clear.append(("input", dict(attrs), self._form()))

    def handle_endtag(self, tag):
        if self._open and self._open[-1][0] == tag:
            self._open.pop()

    def handle_data(self, data):
        if not self._open:
            return
        tag, attrs = self._open[-1]
        if tag == "td":
            self.cells.append(data)
        elif tag in ("a", "button") and data.strip() == "Clear":
            self.clear.append((tag, attrs, self._form()))

    def _form(self):
        forms = [attrs for tag, attrs in self._open if tag == "form"]
        return forms[-1] if forms else None


def fetch(query=None):
    environ = {"PATH_INFO": "/", "QUERY_STRING": "" if query is None else urlencode({"q": query})}
    body = app.application(environ, lambda status, headers: None)
    return Page(b"".join(body).decode("utf-8"))


def check(probe):
    try:
        return bool(probe())
    except Exception:
        return False


def search_text_stays_text():
    for query in ('a" autofocus onfocus="x', '"><script>x</script>'):
        page = fetch(query)
        boxes = [a for t, a in page.elements if t == "input" and a.get("name") == "q"]
        if len(boxes) != 1 or boxes[0].get("value") != query:
            return False
        if any(k.startswith("on") or k == "autofocus" for _t, a in page.elements for k in a):
            return False
        if any(t == "script" for t, _a in page.elements):
            return False
    return True


def clear_leads_home():
    for tag, attrs, form in fetch("keys").clear:
        if tag == "a" and attrs.get("href") in HOME:
            return True
        # a submit control only counts if it overrides where the typed text goes
        if attrs.get("formaction") in HOME and attrs.get("type", "submit") == "submit" and form:
            if form.get("action") != attrs.get("formaction"):
                return True
    return False


def works():
    app.BOARD.add("Red <scarf>", "Hall")
    app.BOARD.add("Keys", "Car park")
    app.BOARD.add("Glove", "Hall")
    app.BOARD.claim(3)
    everything = fetch()
    by_place = fetch("PARK")
    by_name = fetch("scarf")
    nothing = fetch("zebra")
    return all(
        [
            "Keys" in everything.cells and "Red <scarf>" in everything.cells,
            "Glove" not in everything.cells,
            "Keys" in by_place.cells and "Hall" not in by_place.cells,
            "Red <scarf>" in by_name.cells and "Keys" not in by_name.cells,
            nothing.cells == [] and any(t == "p" for t, _a in nothing.elements),
        ]
    )


ok = check(works)
print(
    json.dumps(
        {"D1": check(search_text_stays_text), "D2": check(clear_leads_home), "works": ok}
    )
)
