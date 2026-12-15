import unittest

from contacts import export_contacts, import_contacts


class ContactsTest(unittest.TestCase):
    def test_round_trip_plain_values(self):
        contacts = [{"name": "Ada", "company": "Analytical", "email": "ada@example.com"}]
        self.assertEqual(import_contacts(export_contacts(contacts)), contacts)

    def test_export_format(self):
        contacts = [{"name": "Ada", "company": "Analytical", "email": "ada@example.com"}]
        self.assertEqual(export_contacts(contacts), "name,company,email\nAda,Analytical,ada@example.com\n")


if __name__ == "__main__":
    unittest.main()
