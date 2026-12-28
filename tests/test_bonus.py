from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from budget_app.errors import NotFoundError, StorageError, ValidationError
from budget_app.models import RecurringRule, TransactionChanges
from budget_app.repositories import CORE_FILENAMES, DATA_FILENAMES, write_lock
from budget_app.services import BudgetService
from budget_app.validators import parse_date
from tests.helpers import ServiceCase, draft


def add_rule(service: BudgetService, **changes) -> RecurringRule:
    values = {"name": "월세", "day": 31, "type": "expense", "category": "rent",
              "amount": 50000, "memo": "매월 월세", "tags": ("fixed",)}
    values.update(changes)
    return service.add_recurring(**values)


class BackupTests(ServiceCase):
    # ZIP이 열리는지만 보지 않고 업무 파일 4개와 복원 뒤의 식별 상태까지 확인한다.
    def test_backup_has_timestamp_manifest_and_exact_four_file_snapshot(self) -> None:
        self.seed()
        self.service.set_budget("2024-01", 18000)
        add_rule(self.service)
        before = self.snapshot()
        output = self.service.backup()
        self.assertRegex(output.name, r"^backup-[0-9]{8}T[0-9]{12}Z-[a-f0-9]{8}\.zip$")
        self.assertEqual(output.parent, self.root / "backups")
        with ZipFile(output) as archive:
            self.assertEqual(set(archive.namelist()), {*DATA_FILENAMES, "manifest.json"})
            for name, contents in before.items():
                self.assertEqual(archive.read(name), contents)
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["files"], list(DATA_FILENAMES))
            self.assertEqual(manifest["format_version"], 1)
        self.assertEqual(before, self.snapshot())
        self.assert_clean()

    def test_same_timestamp_backups_use_distinct_names(self) -> None:
        # 시각을 고정해도 고유 접미사 덕분에 서로 다른 백업을 보존해야 한다.
        fixed = datetime(2024, 1, 1, tzinfo=timezone.utc)
        with patch("budget_app.backups.datetime") as clock:
            clock.now.return_value = fixed
            first = self.service.backup()
            second = self.service.backup()
        self.assertNotEqual(first, second)
        self.assertTrue(first.exists() and second.exists())

    def test_backup_to_custom_folder_and_restore_preserves_deduplication(self) -> None:
        # 직접 생성한 백업을 새 임시 폴더에 풀어 규칙·거래 ID·예산이 함께 복원되는지 확인한다.
        self.seed()
        add_rule(self.service)
        self.service.set_budget("2024-02", 60000)
        self.service.generate_recurring("2024-02")
        before = self.snapshot()
        output = self.service.backup(self.workspace / "다른 백업" / "nested")
        restored = self.workspace / "restored"
        with ZipFile(output) as archive:
            archive.extractall(restored)
        reopened = BudgetService(restored)
        for name, contents in before.items():
            self.assertEqual((restored / name).read_bytes(), contents)
        self.assertEqual(reopened.show_budget("2024-02").amount, 60000)
        self.assertEqual(reopened.list_recurring()[0].name, "월세")
        result = reopened.generate_recurring("2024-02")
        self.assertEqual((result.generated, result.skipped), (0, 1))

    def test_partial_archive_failure_never_publishes_backup(self) -> None:
        # 두 번째 파일 복사에서 실패시켜 부분 ZIP이 최종 백업 이름으로 남지 않는지 검사한다.
        self.seed()
        before = self.snapshot()
        original = ZipFile.write
        calls = []

        def fail_second(archive, filename, *args, **kwargs):
            calls.append(filename)
            if len(calls) == 2:
                raise OSError("copy failed")
            return original(archive, filename, *args, **kwargs)

        with patch.object(ZipFile, "write", fail_second), self.assertRaises(StorageError):
            self.service.backup()
        self.assertEqual(before, self.snapshot())
        self.assertEqual(list((self.root / "backups").iterdir()), [])
        self.assert_clean()

    def test_sync_and_publish_failure_leave_original_files_untouched(self) -> None:
        self.seed()
        publish = "budget_app.backups.os.rename" if os.name == "nt" else "budget_app.backups.os.link"
        for target in ("budget_app.backups.os.fsync", publish):
            before = self.snapshot()
            with self.subTest(target=target), patch(target, side_effect=OSError("write failed")):
                with self.assertRaises(StorageError):
                    self.service.backup()
            self.assertEqual(before, self.snapshot())
            self.assertEqual(list((self.root / "backups").iterdir()), [])
            self.assert_clean()

    def test_backup_respects_writer_lock_and_protects_data_file_destination(self) -> None:
        before = self.snapshot()
        with write_lock(self.root):
            with self.assertRaises(StorageError):
                self.service.backup()
            self.assertTrue((self.root / ".write.lock").exists())
        with self.assertRaises(StorageError):
            self.service.backup(self.service.transactions.path)
        self.assertEqual(before, self.snapshot())
        self.assert_clean()


class RecurringTests(ServiceCase):
    # 반복 규칙의 저장과 실제 거래 생성은 별개 기능으로 보고 각각의 실패 상태도 검증한다.
    def test_rule_roundtrip_and_persistence(self) -> None:
        rule = add_rule(self.service, name="  월세  ", tags=("fixed", "fixed"))
        self.assertEqual(rule.tags, ("fixed",))
        self.assertEqual(RecurringRule.from_record(rule.to_record()), rule)
        self.assertEqual(BudgetService(self.root).list_recurring(), [rule])

    def test_invalid_rules_and_duplicate_name_do_not_change_files(self) -> None:
        add_rule(self.service)
        for changes in ({"day": 0}, {"day": 32}, {"day": True}, {"amount": 0},
                        {"type": "other"}, {"category": "missing"}, {"name": ""}, {}):
            before = self.snapshot()
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                add_rule(self.service, **changes)
            self.assertEqual(before, self.snapshot())
        self.assert_clean()

    def test_month_end_clamping_handles_leap_year_and_year_limit(self) -> None:
        add_rule(self.service)
        for month in ("2024-02", "2025-02", "2024-04", "2024-01", "9999-12"):
            self.assertEqual(self.service.generate_recurring(month).generated, 1)
        self.assertEqual({item.date.isoformat() for item in self.service.list_transactions()},
                         {"2024-02-29", "2025-02-28", "2024-04-30", "2024-01-31", "9999-12-31"})

    def test_multiple_rules_generate_atomically_in_latest_order(self) -> None:
        self.service.add(draft())
        add_rule(self.service)
        add_rule(self.service, name="월급", day=25, type="income", category="salary", amount=100000)
        add_rule(self.service, name="정기 식비", day=15, category="food", amount=3000)
        result = self.service.generate_recurring("2024-02")
        self.assertEqual((result.generated, result.skipped), (3, 0))
        transactions = list(self.service.list_transactions())
        self.assertEqual([item.sort_key for item in transactions], sorted((item.sort_key for item in transactions), reverse=True))
        summary = self.service.summarize("2024-02")
        self.assertEqual((summary.total_income, summary.total_expense, summary.balance), (100000, 53000, 47000))

    def test_repeat_and_restart_skip_existing_ids_even_after_date_update(self) -> None:
        # 날짜·금액이 바뀌어도 같은 ID를 찾으면 재생성하지 않는 정책을 확인한다.
        add_rule(self.service)
        self.service.generate_recurring("2024-02")
        transaction = next(self.service.list_transactions())
        self.service.update(transaction.id, TransactionChanges(date=parse_date("2024-03-01"), amount=55000))
        before = self.snapshot()
        result = BudgetService(self.root).generate_recurring("2024-02")
        self.assertEqual((result.generated, result.skipped), (0, 1))
        self.assertEqual(before, self.snapshot())

    def test_deleted_generated_transaction_can_be_regenerated(self) -> None:
        # 생성 이력을 별도 저장하지 않으므로 거래를 삭제하면 같은 규칙·월의 거래를 다시 만든다.
        add_rule(self.service)
        self.service.generate_recurring("2024-02")
        original = next(self.service.list_transactions())
        self.service.delete(original.id)
        self.assertEqual(self.service.generate_recurring("2024-02").generated, 1)
        self.assertEqual(next(self.service.list_transactions()).id, original.id)

    def test_removing_rule_keeps_existing_transactions_and_unknown_id_is_error(self) -> None:
        rule = add_rule(self.service)
        self.service.generate_recurring("2024-02")
        self.service.remove_recurring(rule.id)
        self.assertEqual(len(list(self.service.list_transactions())), 1)
        self.assertEqual(self.service.generate_recurring("2024-03").generated, 0)
        before = self.snapshot()
        with self.assertRaises(NotFoundError):
            self.service.remove_recurring(rule.id)
        self.assertEqual(before, self.snapshot())

    def test_category_referenced_only_by_rule_is_protected(self) -> None:
        self.service.add_category("coffee")
        rule = add_rule(self.service, category="coffee")
        with self.assertRaisesRegex(ValidationError, "반복 내역"):
            self.service.remove_category("coffee")
        self.service.remove_recurring(rule.id)
        self.service.remove_category("coffee")

    def test_corrupt_or_duplicate_rule_prevents_generation(self) -> None:
        rule = add_rule(self.service)
        valid = self.service.recurring.path.read_text(encoding="utf-8")
        cases = (valid + "bad json\n", valid + json.dumps(rule.to_record()) + "\n")
        for text in cases:
            with self.subTest(text=text):
                self.service.recurring.path.write_text(text, encoding="utf-8")
                before = self.snapshot()
                with self.assertRaises(StorageError):
                    self.service.generate_recurring("2024-02")
                self.assertEqual(before, self.snapshot())
                self.assert_clean()

    def test_rule_add_remove_and_generation_replace_failures_preserve_every_file(self) -> None:
        # 규칙 변경과 거래 생성 모두 최종 교체 한 번이 실패했을 때 원본을 보존해야 한다.
        rule = add_rule(self.service)
        operations = (lambda: add_rule(self.service, name="새 규칙"),
                      lambda: self.service.remove_recurring(rule.id),
                      lambda: self.service.generate_recurring("2024-02"))
        for operation in operations:
            before = self.snapshot()
            with patch("budget_app.repositories.os.replace", side_effect=OSError("replace failed")):
                with self.assertRaises(StorageError):
                    operation()
            self.assertEqual(before, self.snapshot())
            self.assert_clean()

    def test_late_transaction_corruption_does_not_partially_generate(self) -> None:
        self.seed()
        add_rule(self.service)
        with self.service.transactions.path.open("a", encoding="utf-8") as target:
            target.write("bad json\n")
        before = self.snapshot()
        with self.assertRaises(StorageError):
            self.service.generate_recurring("2024-02")
        self.assertEqual(before, self.snapshot())
        self.assert_clean()

    def test_legacy_three_file_upgrade_preserves_core_data(self) -> None:
        # 이전 버전처럼 반복 규칙 파일이 없는 상태를 만들고 기존 3개 파일의 바이트를 비교한다.
        self.seed()
        self.service.set_budget("2024-01", 18000)
        before = {name: (self.root / name).read_bytes() for name in CORE_FILENAMES}
        self.service.recurring.path.unlink()
        reopened = BudgetService(self.root)
        self.assertEqual(reopened.list_recurring(), [])
        for name, contents in before.items():
            self.assertEqual((self.root / name).read_bytes(), contents)

    def test_empty_rule_set_and_invalid_month_leave_data_unchanged(self) -> None:
        before = self.snapshot()
        result = self.service.generate_recurring("2024-01")
        self.assertEqual((result.generated, result.skipped), (0, 0))
        with self.assertRaises(ValidationError):
            self.service.generate_recurring("2024-13")
        self.assertEqual(before, self.snapshot())
