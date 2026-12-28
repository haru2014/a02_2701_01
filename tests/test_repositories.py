import json
from contextlib import closing
from unittest.mock import patch

from budget_app.errors import StorageError
from budget_app.models import TransactionChanges
from budget_app.repositories import DEFAULT_CATEGORIES, write_lock
from budget_app.services import BudgetService
from tests.helpers import ServiceCase, draft


class RepositoryTests(ServiceCase):
    def test_initialization_creates_required_files_and_defaults(self) -> None:
        self.assertEqual(set(self.snapshot()), {"transactions.jsonl", "categories.jsonl", "budgets.jsonl", "recurring.jsonl"})
        self.assertEqual({item.name for item in self.service.list_categories()}, set(DEFAULT_CATEGORIES))
        self.assert_clean()

    def test_reinitialization_preserves_transactions_and_budgets(self) -> None:
        self.seed()
        self.service.set_budget("2024-01", 18000)
        before = self.snapshot()
        reopened = BudgetService(self.root)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(reopened.show_budget("2024-01").amount, 18000)
        self.assertEqual(len(list(reopened.list_transactions())), 3)

    def test_missing_existing_file_is_reported_without_reset(self) -> None:
        self.seed()
        transactions = self.service.transactions.path.read_bytes()
        self.service.budgets.path.unlink()
        with self.assertRaisesRegex(StorageError, "누락"):
            BudgetService(self.root)
        self.assertEqual(self.service.transactions.path.read_bytes(), transactions)
        self.assertFalse(self.service.budgets.path.exists())
        self.assert_clean()

    def test_empty_categories_seed_only_when_transactions_are_empty(self) -> None:
        self.service.categories.path.write_text("", encoding="utf-8")
        BudgetService(self.root)
        self.assertEqual(len(self.service.list_categories()), 5)
        self.service.add(draft())
        self.service.categories.path.write_text("", encoding="utf-8")
        with self.assertRaisesRegex(StorageError, "카테고리"):
            BudgetService(self.root)
        self.assertEqual(self.service.categories.path.read_bytes(), b"")

    def test_late_corruption_aborts_rewrite_and_preserves_original(self) -> None:
        self.seed()
        with self.service.transactions.path.open("a", encoding="utf-8") as target:
            target.write("broken json\n")
        before = self.snapshot()
        with self.assertRaisesRegex(StorageError, "4행"):
            self.service.add(draft("2024-02-01"))
        self.assertEqual(before, self.snapshot())
        self.assert_clean()

    def test_invalid_model_blank_line_and_duplicate_keys_are_storage_errors(self) -> None:
        item = self.service.add(draft())
        record = item.to_record()
        invalid_amount = dict(record, amount=0)
        for text in ("\n", json.dumps(invalid_amount) + "\n", '{"name":"a","name":"b"}\n'):
            with self.subTest(text=text):
                self.service.transactions.path.write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(StorageError, "1행"):
                    list(self.service.transactions.iter_transactions())

    def test_unsorted_transactions_are_not_silently_accepted(self) -> None:
        self.seed()
        lines = self.service.transactions.path.read_text(encoding="utf-8").splitlines()
        self.service.transactions.path.write_text("\n".join(reversed(lines)) + "\n", encoding="utf-8")
        with self.assertRaisesRegex(StorageError, "정렬"):
            list(self.service.transactions.iter_transactions())

    def test_replace_failure_preserves_every_business_file(self) -> None:
        item = self.service.add(draft())
        operations = (
            lambda: self.service.add(draft("2024-02-01")),
            lambda: self.service.update(item.id, TransactionChanges(amount=20000)),
            lambda: self.service.delete(item.id),
            lambda: self.service.add_category("coffee"),
            lambda: self.service.set_budget("2024-01", 18000),
        )
        for operation in operations:
            with self.subTest(operation=operation):
                before = self.snapshot()
                with patch("budget_app.repositories.os.replace", side_effect=OSError("replace failed")):
                    with self.assertRaises(StorageError):
                        operation()
                self.assertEqual(before, self.snapshot())
                self.assert_clean()

    def test_flush_failure_preserves_original_and_releases_lock(self) -> None:
        self.seed()
        before = self.snapshot()
        with patch("budget_app.repositories.os.fsync", side_effect=OSError("disk full")):
            with self.assertRaises(StorageError):
                self.service.add(draft())
        self.assertEqual(before, self.snapshot())
        self.assert_clean()

    def test_lock_blocks_a_second_writer_without_removing_its_lock(self) -> None:
        with write_lock(self.root):
            lock_content = (self.root / ".write.lock").read_bytes()
            with self.assertRaisesRegex(StorageError, "잠금"):
                self.service.add(draft())
            self.assertEqual((self.root / ".write.lock").read_bytes(), lock_content)
        self.service.add(draft())
        self.assert_clean()

    def test_list_limit_reads_only_needed_records_and_closes_source(self) -> None:
        item = self.service.add(draft())
        state = {"read": 0, "closed": False}

        def tracked():
            try:
                for _ in range(100):
                    state["read"] += 1
                    yield item
            finally:
                state["closed"] = True

        with patch.object(self.service.transactions, "iter_transactions", side_effect=tracked):
            self.assertEqual(len(list(self.service.list_transactions(2))), 2)
        self.assertEqual(state, {"read": 2, "closed": True})

    def test_early_search_close_releases_windows_file_handle(self) -> None:
        from budget_app.models import SearchCriteria

        items = self.seed()
        with closing(self.service.search(SearchCriteria())) as results:
            next(results)
        self.service.delete(items[0].id)
        self.assertEqual(len(list(self.service.list_transactions())), 2)
