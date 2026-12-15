Implement `parse(line)` in each of `feeds/feed_01.py` to `feeds/feed_10.py`. Each feed has its own
specification in `docs/feed_NN.md`. Later clauses can withdraw or change earlier ones, and the
wording differs between documents, so read every document in full before writing its parser. Work
through the feeds in order. The result is
`{"ref": str, "date": "YYYY-MM-DD", "cents": int}`. `python3 -m unittest` only checks that each
module defines `parse`; the documents define the behaviour.
