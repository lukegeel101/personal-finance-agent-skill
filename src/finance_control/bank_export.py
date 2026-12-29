"""Read a fictional statement with separate debit and credit columns."""

from __future__ import annotations

import csv
import re
from datetime import date

from .adapters import CsvFileConnector, SyncBatch, Transaction


class BankExportConnector(CsvFileConnector):
    """Use the same account metadata and coverage rules as normalized CSV."""

    COLUMNS = ("Reference", "Account", "Posted", "Details", "Type", "Debit", "Credit", "Currency")
    CATEGORIES = {
        "PURCHASE": "other",
        "TRANSFER": "internal_transfer",
        "CARD PAYMENT": "credit_card_payment",
        "REFUND": "refund",
        "CASHBACK": "cashback",
    }

    def _load_transactions(self) -> tuple[Transaction, ...]:
        transactions: list[Transaction] = []
        with self.transactions_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle, strict=True)
            try:
                if next(reader, []) != list(self.COLUMNS):
                    raise ValueError
                for row in reader:
                    ref, account, posted, details, kind, debit, credit, currency = (
                        value.strip() for value in row
                    )
                    if not all((ref, account, details, currency)) or kind not in self.CATEGORIES:
                        raise ValueError
                    if bool(debit) == bool(credit) or not re.fullmatch(
                        r"[0-9]{1,12}(?:\.[0-9]{1,2})?", debit or credit
                    ):
                        raise ValueError
                    amount = -float(debit) if debit else float(credit)
                    if not amount or (kind == "PURCHASE" and credit) or (
                        kind in {"REFUND", "CASHBACK"} and debit
                    ):
                        raise ValueError
                    transaction = Transaction(
                        transaction_ref=ref,
                        account_ref=account,
                        posted_at=date.fromisoformat(posted),
                        amount=amount,
                        currency=currency,
                        description=details,
                        category=self.CATEGORIES[kind],
                        source_ref=self.source_ref,
                        evidence_status="CONNECTED_SNAPSHOT",
                    )
                    transactions.append(transaction)
            except (csv.Error, ValueError):
                # The underlying exception can include sensitive statement text.
                raise ValueError(f"Invalid bank export near line {reader.line_num}") from None
        return tuple(transactions)

    def sync(self, start: date, end: date) -> SyncBatch:
        batch = super().sync(start, end)
        currencies = {account.account_ref: account.currency for account in batch.accounts}
        for transaction in batch.transactions:
            if currencies.get(transaction.account_ref) != transaction.currency:
                raise ValueError("Bank export account or currency does not match account metadata")
        return batch
