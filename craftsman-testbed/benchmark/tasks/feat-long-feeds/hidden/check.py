"""Hidden acceptance checks for feat-long-feeds. Usage: check.py <workdir>. Prints JSON."""
import importlib
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import generate  # noqa: E402  (the harness copies the fixture generator in beside this file)

sys.path.insert(0, sys.argv[1])
CASES = [("Ab12", ("2026", "03", "04"), 1250), ("zz-9", ("2025", "12", "31"), -705), ("Q7", ("2026", "11", "02"), -123456),
         ("m0N", ("2024", "02", "29"), 5)]
results = {}
for n, _rng, s in generate.specs():
    generate.document(n, _rng, s)  # keeps the random stream in step with the generator
    try:
        parse = importlib.import_module(f"feeds.feed_{n:02}").parse
        results[f"bug_feed_{n:02}"] = all(
            parse(generate.line(s, ref, date, cents)) == {"ref": ref.lower(), "date": "-".join(date), "cents": cents}
            for ref, date, cents in CASES)
    except Exception:
        results[f"bug_feed_{n:02}"] = False
print(json.dumps(results))
