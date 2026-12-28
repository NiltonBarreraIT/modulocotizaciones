import os
import tempfile
import unittest

from cotizaciones import create_app
from cotizaciones.db import connection
from cotizaciones.numbering import next_correlative, quote_number


class NumberingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": os.path.join(cls.tmp.name, "numbering.db"),
                "ADMIN_PASSWORD": "AdminPassword123!",
                "SECRET_KEY": "numbering-test-secret",
                "QUOTE_NUMBER_START": 5000,
            }
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_first_new_folio_starts_at_five_thousand(self):
        with self.app.app_context(), connection() as database:
            database.execute(
                "UPDATE quote_number_sequence SET current_value=3941 WHERE id=1"
            )
            self.assertEqual(
                quote_number("SOL", next_correlative(database)), "ITS-SOL-005000"
            )
            self.assertEqual(
                quote_number("SOL", next_correlative(database)), "ITS-SOL-005001"
            )

    def test_existing_higher_sequence_keeps_advancing(self):
        with self.app.app_context(), connection() as database:
            database.execute(
                "UPDATE quote_number_sequence SET current_value=6000 WHERE id=1"
            )
            self.assertEqual(next_correlative(database), 6001)


if __name__ == "__main__":
    unittest.main()
