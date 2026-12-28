import csv
import os
from pathlib import Path
from unittest.mock import patch

from budget_app.csv_io import CSV_FIELDS
from budget_app.errors import StorageError, ValidationError
from budget_app.services import BudgetService
from tests.helpers import ServiceCase, csv_row, draft


def business_fields(transaction):
    # 가져오기는 새 ID·시각을 발급하므로 왕복 비교 대상은 CSV에 있는 6개 업무 필드이다.
    return (transaction.date.isoformat(), transaction.type, transaction.category,
            transaction.amount, transaction.memo, transaction.tags)


class CsvTests(ServiceCase):
    # CSV의 문자 처리뿐 아니라 실패 시 반영 0건과 기존 출력 파일 보호를 검증한다.
    def test_csv_roundtrip_preserves_unicode_quotes_newlines_and_tags(self) -> None:
        source = self.csv_file([csv_row(memo='점심, "친구"\n다음 줄', tags="meal,친구")])
        self.assertEqual(self.service.import_transactions(source), 1)
        original = list(self.service.list_transactions())[0]
        self.assertEqual(original.memo, '점심, "친구"\n다음 줄')
        self.assertEqual(original.tags, ("meal", "친구"))
        output = self.workspace / "export.csv"
        self.assertEqual(self.service.export_transactions(output, month="2024-01"), 1)
        other = BudgetService(self.workspace / "other")
        self.assertEqual(other.import_transactions(output), 1)
        copied = list(other.list_transactions())[0]
        self.assertEqual(business_fields(copied), business_fields(original))
        self.assertNotEqual(copied.id, original.id)
        with output.open(encoding="utf-8", newline="") as target:
            self.assertEqual(tuple(csv.DictReader(target).fieldnames), CSV_FIELDS)
        self.assert_clean()

    def test_optional_columns_can_be_omitted_and_bom_is_supported(self) -> None:
        required = CSV_FIELDS[:4]
        row = {field: csv_row()[field] for field in required}
        path = self.csv_file([row], fields=required, encoding="utf-8-sig")
        self.assertEqual(self.service.import_transactions(path), 1)
        transaction = list(self.service.list_transactions())[0]
        self.assertEqual((transaction.memo, transaction.tags), ("", ()))

    def test_reimport_always_creates_new_unique_ids(self) -> None:
        path = self.csv_file([csv_row(), csv_row(date="2024-01-20")])
        self.service.import_transactions(path)
        self.service.import_transactions(path)
        transactions = list(self.service.list_transactions())
        self.assertEqual(len(transactions), 4)
        self.assertEqual(len({transaction.id for transaction in transactions}), 4)

    def test_invalid_late_row_and_unregistered_category_roll_back_everything(self) -> None:
        # 첫 행 조각이 이미 기록된 뒤 두 번째 행이 실패해도 원본 거래는 바뀌면 안 된다.
        self.seed()
        for invalid in (csv_row(amount="0"), csv_row(category="unknown"), csv_row(date="2024-02-30")):
            path = self.csv_file([csv_row(), invalid])
            before = self.snapshot()
            with self.subTest(row=invalid), self.assertRaisesRegex(ValidationError, "3행"):
                self.service.import_transactions(path, chunk_size=1)
            self.assertEqual(before, self.snapshot())
            self.assert_clean()

    def test_invalid_headers_and_extra_values_are_rejected(self) -> None:
        path = self.workspace / "invalid.csv"
        samples = (
            "", "date,type,category\n", "date,type,category,amount,amount\n",
            "date,type,category,amount,unknown\n",
            "date,type,category,amount\n2024-01-15,expense,food,100,extra\n",
            '"date,type,category,amount\n',
        )
        before = self.snapshot()
        for sample in samples:
            with self.subTest(sample=sample):
                path.write_text(sample, encoding="utf-8")
                with self.assertRaises(ValidationError):
                    self.service.import_transactions(path)
                self.assertEqual(before, self.snapshot())
                self.assert_clean()

    def test_non_utf8_input_and_internal_data_file_are_rejected(self) -> None:
        path = self.workspace / "bad-encoding.csv"
        path.write_bytes(b"\xff\xfe\xff")
        with self.assertRaisesRegex(ValidationError, "UTF-8"):
            self.service.import_transactions(path)
        with self.assertRaises(ValidationError):
            self.service.import_transactions(self.service.transactions.path)
        self.assert_clean()

    def test_header_only_input_imports_zero_without_rewriting(self) -> None:
        self.seed()
        path = self.csv_file([])
        before = self.snapshot()
        self.assertEqual(self.service.import_transactions(path), 0)
        self.assertEqual(before, self.snapshot())

    def test_external_sort_runs_multiple_merge_generations(self) -> None:
        # 작은 묶음·병합 폭으로 여러 병합 단계를 강제해 적은 데이터로도 외부 정렬을 확인한다.
        self.service.add(draft("2024-01-31", amount=1))
        rows = [csv_row(date=f"2024-01-{day:02d}", amount=str(day))
                for day in (3, 17, 1, 22, 9, 4, 18, 6, 15, 2, 23, 8, 11, 5, 20, 7, 16)]
        path = self.csv_file(rows)
        self.assertEqual(self.service.import_transactions(path, chunk_size=2, fan_in=2), len(rows))
        transactions = list(self.service.list_transactions(100))
        self.assertEqual(len(transactions), len(rows) + 1)
        self.assertEqual([transaction.sort_key for transaction in transactions],
                         sorted((transaction.sort_key for transaction in transactions), reverse=True))
        self.assertEqual(sum(transaction.amount for transaction in transactions), 1 + sum(int(row["amount"]) for row in rows))
        self.assert_clean()

    def test_default_chunk_boundary_and_import_replace_failure(self) -> None:
        path = self.csv_file([csv_row(date=f"2024-01-{index % 28 + 1:02d}", amount="1") for index in range(1001)])
        self.assertEqual(self.service.import_transactions(path), 1001)
        self.assertEqual(self.service.summarize("2024-01").total_expense, 1001)
        before = self.snapshot()
        with patch("budget_app.repositories.os.replace", side_effect=OSError("replace failed")):
            with self.assertRaises(StorageError):
                self.service.import_transactions(path)
        self.assertEqual(before, self.snapshot())
        self.assert_clean()

    def test_export_requires_exactly_one_complete_date_mode(self) -> None:
        cases = ({}, {"from_date": "2024-01-01"}, {"to_date": "2024-01-31"},
                 {"month": "2024-01", "from_date": "2024-01-01", "to_date": "2024-01-31"},
                 {"from_date": "2024-02-01", "to_date": "2024-01-01"})
        for kwargs in cases:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValidationError):
                self.service.export_transactions(self.workspace / "out.csv", **kwargs)
        self.assertFalse((self.workspace / "out.csv").exists())

    def test_export_empty_month_has_header_and_range_is_inclusive(self) -> None:
        self.seed()
        empty = self.workspace / "empty.csv"
        self.assertEqual(self.service.export_transactions(empty, month="2025-01"), 0)
        self.assertEqual(empty.read_text(encoding="utf-8").strip(), ",".join(CSV_FIELDS))
        output = self.workspace / "range.csv"
        self.assertEqual(self.service.export_transactions(output, from_date="2024-01-15", to_date="2024-01-20"), 2)
        with output.open(encoding="utf-8", newline="") as source:
            rows = list(csv.DictReader(source))
        self.assertEqual([row["date"] for row in rows], ["2024-01-20", "2024-01-15"])

    def test_export_never_overwrites_existing_or_protected_files(self) -> None:
        output = self.workspace / "out.csv"
        output.write_text("original", encoding="utf-8")
        with self.assertRaises(ValidationError):
            self.service.export_transactions(output, month="2024-01")
        self.assertEqual(output.read_text(encoding="utf-8"), "original")
        before = self.snapshot()
        with self.assertRaises(ValidationError):
            self.service.export_transactions(self.service.transactions.path, month="2024-01")
        self.assertEqual(before, self.snapshot())

    def test_export_write_failure_does_not_publish_partial_csv(self) -> None:
        self.seed()
        output = self.workspace / "failed.csv"
        with patch("budget_app.csv_io.os.fsync", side_effect=OSError("disk full")):
            with self.assertRaises(StorageError):
                self.service.export_transactions(output, month="2024-01")
        self.assertFalse(output.exists())
        self.assertEqual(list(self.workspace.glob(".export-*")), [])

    def test_export_publish_race_keeps_other_process_file(self) -> None:
        # 최초 경로 검사 이후 다른 작성자가 파일을 만든 상황을 재현해 최종 덮어쓰기를 막는다.
        output = self.workspace / "race.csv"

        def raced(*args):
            output.write_text("other process", encoding="utf-8")
            raise FileExistsError("already created")

        target = "budget_app.csv_io.os.rename" if os.name == "nt" else "budget_app.csv_io.os.link"
        with patch(target, side_effect=raced), self.assertRaises(ValidationError):
            self.service.export_transactions(output, month="2024-01")
        self.assertEqual(output.read_text(encoding="utf-8"), "other process")
        self.assertEqual(list(self.workspace.glob(".export-*")), [])
