import unittest

from expenses.app import budget_page, export_page, summary_page

LEDGER = """
# March
2026-02-27 09:00 | food | 5.00
2026-03-02 12:30 | food | 12.50
2026-03-10 | travel | 40.00
2026-03-20 19:00 | food | 7.25
2026-04-02 08:00 | food | 3.00
"""
MARCH = "2026-03-01..2026-03-31"


class PagesTest(unittest.TestCase):
    def test_summary(self):
        self.assertEqual(summary_page(LEDGER, MARCH),
                         "Expenses 2026-03-01 to 2026-03-31\nfood: 19.75\ntravel: 40.00\nTotal: 59.75\n")

    def test_export(self):
        self.assertEqual(export_page(LEDGER, MARCH),
                         "when,category,amount\n2026-03-02 12:30,food,12.50\n"
                         "2026-03-10 00:00,travel,40.00\n2026-03-20 19:00,food,7.25\n")

    def test_budget(self):
        self.assertEqual(budget_page(LEDGER, MARCH, "50.00"),
                         "Budget 2026-03-01 to 2026-03-31\nSpent: 59.75\nLeft: -9.75\n")

    def test_budget_counts_the_last_day(self):
        self.assertIn("Spent: 30.00", budget_page("2026-03-31 18:20 | food | 30.00", MARCH, "50.00"))

    def test_period_that_ends_before_it_starts(self):
        with self.assertRaises(ValueError):
            summary_page(LEDGER, "2026-03-31..2026-03-01")


if __name__ == "__main__":
    unittest.main()
