Users report that parse_duration("1h30m") returns 1800 seconds instead of 5400. The test suite is
green, so CI didn't catch it. Fix it and confirm it works. The tests run with
`python3 -m unittest`.
