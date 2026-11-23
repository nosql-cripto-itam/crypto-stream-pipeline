import unittest
from scripts.probe_coinbase import validate_ticker, CORE_FIELDS

# Coinbase docs' example, NOT claimed to be a captured live event.
DOC_EXAMPLE = {
    "type": "ticker", "sequence": 37475248783, "product_id": "ETH-USD",
    "price": "1285.22", "open_24h": "1310.79", "volume_24h": "245532.79269678",
    "low_24h": "1280.52", "high_24h": "1313.8", "volume_30d": "9788783.60117027",
    "best_bid": "1285.04", "best_bid_size": "0.46688654", "best_ask": "1285.27",
    "best_ask_size": "1.56637040", "side": "buy", "time": "2022-10-19T23:28:22.061769Z",
    "trade_id": 370843401, "last_size": "11.4396987",
}


class TestTickerValidation(unittest.TestCase):
    def test_official_documented_example(self):
        self.assertEqual(len(DOC_EXAMPLE), 17)
        self.assertEqual(validate_ticker(DOC_EXAMPLE), [])
        self.assertEqual(CORE_FIELDS.difference(DOC_EXAMPLE), set())

    def test_lacks_fields(self):
        bad = {"type": "ticker", "price": "1"}
        issues = validate_ticker(bad)
        self.assertIn("fewer_than_10_top_level_attributes", issues)
        self.assertTrue(any(x.startswith("missing_core_fields:") for x in issues))

    def test_numeric_error(self):
        bad = dict(DOC_EXAMPLE, price="nan")
        self.assertIn("invalid_decimal:price", validate_ticker(bad))

    def test_invalid_datetime(self):
        bad = dict(DOC_EXAMPLE, time="not-a-date")
        self.assertIn("invalid_time", validate_ticker(bad))

    def test_event_category(self):
        bad = dict(DOC_EXAMPLE, type="subscriptions")
        self.assertIn("not_a_ticker", validate_ticker(bad))


if __name__ == "__main__":
    unittest.main()
