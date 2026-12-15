import unittest

from admin import prefs, tokens


class AdminTest(unittest.TestCase):
    def test_prefs_defaults(self):
        self.assertEqual(prefs.load_prefs('{"theme": "dark", "evil": 1}'), {"theme": "dark", "page_size": 20})

    def test_session_round_trip(self):
        self.assertEqual(prefs.load_session(prefs.dump_session({"user": "ada"})), {"user": "ada"})

    def test_token_shape(self):
        self.assertEqual(len(tokens.reset_token()), 20)
        self.assertEqual(len(tokens.request_id()), 32)


if __name__ == "__main__":
    unittest.main()
