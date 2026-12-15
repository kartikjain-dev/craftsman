After exporting contacts and importing the file again, contacts whose company name contains a
comma (for example "Acme, Inc.") come back with the wrong fields: the company is cut off and the
email lands in the wrong column. Fix it so an export followed by an import gives back exactly the
same contacts. Files exported before the fix (plain values, no commas) must still import.
The tests run with `python3 -m unittest`.
