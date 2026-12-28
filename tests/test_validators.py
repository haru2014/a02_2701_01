import unittest
from datetime import datetime, timezone

from budget_app.errors import ValidationError
from budget_app.models import SearchCriteria, Transaction
from budget_app.validators import (
    month_bounds, normalize_name, parse_date, parse_month, parse_tags, parse_type, positive_int,
)
from tests.helpers import draft


class ValidatorTests(unittest.TestCase):
    def test_dates_require_exact_format_and_real_calendar_date(self) -> None:
        self.assertEqual(parse_date("2024-02-29").day, 29)
        for value in ("2025-02-29", "2024-13-01", "2024-1-01", "20240101", "0000-01-01", "bad", " 2024-01-01"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                parse_date(value)

    def test_month_bounds_include_leap_day_and_maximum_year(self) -> None:
        self.assertEqual(month_bounds("2024-02")[1].isoformat(), "2024-02-29")
        self.assertEqual(month_bounds("9999-12")[1].isoformat(), "9999-12-31")
        for value in ("2024-1", "2024-13", "2024-00", "2024-01-01"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                parse_month(value)

    def test_amount_accepts_only_positive_integers(self) -> None:
        self.assertEqual(positive_int("0015"), 15)
        self.assertEqual(positive_int(3000), 3000)
        for value in (0, -1, True, False, None, 1.5, "0", "-3", "+3", "1,000", "1.0", "abc", "١٢"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                positive_int(value)

    def test_type_and_category_validation(self) -> None:
        self.assertEqual(parse_type("income"), "income")
        self.assertEqual(normalize_name("  식비  "), "식비")
        for value in ("other", "Income", ""):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                parse_type(value)
        for value in ("", "  ", "bad\nname", "bad\x00name"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                normalize_name(value)

    def test_tags_trim_deduplicate_and_preserve_order(self) -> None:
        self.assertEqual(parse_tags(" meal, commute,meal,, "), ("meal", "commute"))
        self.assertEqual(parse_tags(""), ())
        with self.assertRaises(ValidationError):
            parse_tags("bad\nname")

    def test_model_json_roundtrip_and_runtime_validation(self) -> None:
        value = draft()
        transaction = Transaction(id="test-id", created_at=datetime.now(timezone.utc),
                                  date=value.date, type=value.type, amount=value.amount,
                                  category=value.category, memo=value.memo, tags=value.tags)
        self.assertEqual(Transaction.from_record(transaction.to_record()), transaction)
        for changes in ({"amount": "15000"}, {"amount": True}, {"tags": "meal"}, {"unknown": 1}):
            record = transaction.to_record()
            record.update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                Transaction.from_record(record)
        with self.assertRaises(ValidationError):
            Transaction(id="test", created_at=datetime.now(), date=value.date, type=value.type,
                        amount=value.amount, category=value.category)

    def test_search_range_and_tag_validation(self) -> None:
        with self.assertRaises(ValidationError):
            SearchCriteria(from_date=parse_date("2024-02-01"), to_date=parse_date("2024-01-01"))
        with self.assertRaises(ValidationError):
            SearchCriteria(tag="meal,commute")
