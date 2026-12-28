from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from budget_app.csv_io import CSV_FIELDS
from budget_app.models import Transaction, TransactionDraft
from budget_app.services import BudgetService
from budget_app.validators import parse_date


def draft(
    day: str = "2024-01-15", *, kind: str = "expense", category: str = "food",
    amount: int = 15000, memo: str = "점심", tags: tuple[str, ...] = ("meal",),
) -> TransactionDraft:
    return TransactionDraft(date=parse_date(day), type=kind, category=category,
                            amount=amount, memo=memo, tags=tags)


class ServiceCase(unittest.TestCase):
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.workspace = Path(workspace.name)
        self.root = self.workspace / "data"
        self.service = BudgetService(self.root)

    def seed(self) -> list[Transaction]:
        return [
            self.service.add(draft("2024-01-10", kind="income", category="salary", amount=100000, memo="용돈", tags=("allowance",))),
            self.service.add(draft()),
            self.service.add(draft("2024-01-20", category="transport", amount=5000, memo="버스", tags=("commute",))),
        ]

    def snapshot(self) -> dict[str, bytes]:
        return {path.name: path.read_bytes() for path in self.service.directory.data_paths}

    def assert_clean(self) -> None:
        self.assertFalse((self.root / ".write.lock").exists())
        self.assertEqual(list(self.root.glob("*.tmp")), [])
        self.assertEqual(list(self.root.glob(".import-*")), [])

    def csv_file(self, rows: list[dict[str, str]], fields=CSV_FIELDS, encoding="utf-8") -> Path:
        path = self.workspace / "input.csv"
        with path.open("w", encoding=encoding, newline="") as target:
            writer = csv.DictWriter(target, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        return path


def csv_row(**changes: str) -> dict[str, str]:
    row = {"date": "2024-01-15", "type": "expense", "category": "food",
           "amount": "15000", "memo": "점심", "tags": "meal,weekday"}
    row.update(changes)
    return row
