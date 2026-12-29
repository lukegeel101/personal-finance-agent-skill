from __future__ import annotations

import json
import sys
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from finance_control import BankExportConnector, deduplicate_transactions, purchase_spending


SAMPLE = ROOT / "data" / "sample"
EXPORT = SAMPLE / "bank-export.csv"
START, END = date(2026, 7, 1), date(2026, 7, 31)


def connector(path: Path = EXPORT) -> BankExportConnector:
    return BankExportConnector(SAMPLE / "accounts.json", path, "mock-csv-source")


class BankExportTests(unittest.TestCase):
    def test_purchase_total_ignores_non_purchase_activity(self):
        config = json.loads((ROOT / "config" / "finance.example.json").read_text(encoding="utf-8"))
        excluded = set(config["analysis"]["exclude_from_purchase_spending"])
        batch = connector().sync(START, END)
        self.assertTrue(connector().read_only)
        self.assertEqual({"mock-csv-source"}, {tx.source_ref for tx in batch.transactions})
        self.assertEqual({"CONNECTED_SNAPSHOT"}, {tx.evidence_status for tx in batch.transactions})
        self.assertEqual(
            [(tx.category, tx.amount) for tx in batch.transactions],
            [("other", -18.75), ("internal_transfer", -90.0), ("credit_card_payment", -25.0),
             ("refund", 3.0), ("cashback", 1.25)],
        )
        purchases = purchase_spending(batch.transactions, excluded)
        self.assertEqual([("bank-a", "Example Books, West")],
                         [(tx.transaction_ref, tx.description) for tx in purchases])

    def test_coverage_uses_only_rows_in_the_inclusive_window(self):
        batch = connector().sync(date(2026, 7, 5), date(2026, 7, 9))
        self.assertEqual(date(2026, 7, 8), batch.actual_oldest)
        self.assertEqual(date(2026, 7, 9), batch.actual_newest)
        empty = connector().sync(START, START)
        self.assertIsNone(empty.actual_oldest)
        self.assertIsNone(empty.actual_newest)

    def test_confirmed_duplicate_wins_regardless_of_import_order(self):
        purchase = connector().sync(START, END).transactions[0]
        confirmed = replace(purchase, source_ref="mock-statement", transaction_ref="statement-a",
                            evidence_status="CONFIRMED")
        for records in ([purchase, confirmed], [confirmed, purchase]):
            self.assertEqual([confirmed], deduplicate_transactions(records))

    def test_bad_rows_fail_without_echoing_the_description(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "broken.csv"
            header, purchase, *_ = EXPORT.read_text(encoding="utf-8").splitlines()
            for old, new in [
                ("18.75,", "18.75,2"), ("18.75", ""), ("18.75", "-1"), ("18.75", "NaN"),
                ("18.75", "1.234"), ("07-08", "02-30"), ("PURCHASE", "UNKNOWN"),
                ("PURCHASE", "REFUND"), (",USD", ""), ("USD", "EUR"),
                ("acct-checking-example", "unknown"), ('West"', 'West'),
            ]:
                with self.subTest(replacement=new):
                    path.write_text(header + "\n" + purchase.replace(old, new), encoding="utf-8")
                    with self.assertRaises(ValueError) as caught:
                        connector(path).sync(START, END)
                    self.assertNotIn("Example Books", str(caught.exception))
