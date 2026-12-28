from dataclasses import replace
from decimal import Decimal

from budget_app.errors import NotFoundError, ValidationError
from budget_app.formatters import format_summary
from budget_app.models import SearchCriteria, TransactionChanges
from budget_app.services import BudgetService
from budget_app.validators import parse_date
from tests.helpers import ServiceCase, draft


class ServiceTests(ServiceCase):
    # CLI 문구보다 서비스의 업무 규칙과 반환 객체·저장 결과를 중심으로 검사한다.
    def test_category_crud_normalizes_names_and_rejects_duplicates(self) -> None:
        self.service.add_category("  커피  ")
        self.assertIn("커피", [category.name for category in self.service.list_categories()])
        for name in ("커피", ""):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                self.service.add_category(name)
        self.service.remove_category("커피")
        self.assertNotIn("커피", [category.name for category in self.service.list_categories()])
        self.assert_clean()

    def test_used_missing_and_last_category_cannot_be_removed(self) -> None:
        self.service.add(draft())
        before = self.snapshot()
        with self.assertRaisesRegex(ValidationError, "사용 중"):
            self.service.remove_category("food")
        with self.assertRaisesRegex(ValidationError, "찾을 수"):
            self.service.remove_category("missing")
        self.assertEqual(before, self.snapshot())
        for name in ("etc", "rent", "salary", "transport"):
            self.service.remove_category(name)
        self.service.delete(next(self.service.list_transactions()).id)
        with self.assertRaisesRegex(ValidationError, "마지막"):
            self.service.remove_category("food")

    def test_add_requires_registered_category(self) -> None:
        before = self.snapshot()
        with self.assertRaisesRegex(ValidationError, "등록되지"):
            self.service.add(draft(category="missing"))
        self.assertEqual(before, self.snapshot())

    def test_backdated_insert_and_same_date_order(self) -> None:
        self.seed()
        newest = self.service.add(draft("2024-01-15", amount=1))
        self.service.add(draft("2023-12-31", amount=1))
        items = list(self.service.list_transactions())
        self.assertEqual([item.date.isoformat() for item in items],
                         ["2024-01-20", "2024-01-15", "2024-01-15", "2024-01-10", "2023-12-31"])
        self.assertEqual(items[1].id, newest.id)
        self.assertEqual([item.sort_key for item in items], sorted((item.sort_key for item in items), reverse=True))

    def test_update_preserves_identity_and_resorts_date(self) -> None:
        # 값 수정·날짜 재정렬과 별개로 ID·최초 생성 시각·미지정 필드는 유지되어야 한다.
        original = self.seed()[1]
        updated = self.service.update(original.id, TransactionChanges(date=parse_date("2024-02-01"), amount=18000))
        self.assertEqual(updated.id, original.id)
        self.assertEqual(updated.created_at, original.created_at)
        self.assertEqual(updated.memo, original.memo)
        self.assertEqual(updated.amount, 18000)
        self.assertEqual(next(self.service.list_transactions()).id, original.id)
        cleared = self.service.update(original.id, TransactionChanges(memo="", tags=()))
        self.assertEqual((cleared.memo, cleared.tags), ("", ()))

    def test_invalid_update_and_missing_ids_preserve_original(self) -> None:
        item = self.service.add(draft())
        for changes in (TransactionChanges(), TransactionChanges(amount=0), TransactionChanges(category="missing")):
            before = self.snapshot()
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                self.service.update(item.id, changes)
            self.assertEqual(before, self.snapshot())
        before = self.snapshot()
        with self.assertRaises(NotFoundError):
            self.service.update("missing", TransactionChanges(amount=5))
        with self.assertRaises(NotFoundError):
            self.service.delete("missing")
        self.assertEqual(before, self.snapshot())
        self.assert_clean()

    def test_delete_removes_only_target(self) -> None:
        originals = self.seed()
        self.service.delete(originals[1].id)
        self.assertEqual({item.id for item in self.service.list_transactions()}, {originals[0].id, originals[2].id})

    def test_search_combines_all_conditions_and_keeps_order(self) -> None:
        # 여러 조건의 AND, 날짜 포함 범위, 메모 부분 검색과 태그 정확 일치를 함께 확인한다.
        self.seed()
        chosen = self.service.add(draft("2024-01-16", memo="LUNCH with 친구", tags=("meal", "friend")))
        criteria = SearchCriteria(
            from_date=parse_date("2024-01-16"), to_date=parse_date("2024-01-16"),
            category="food", type="expense", query="lunch", tag="meal",
        )
        self.assertEqual(list(self.service.search(criteria)), [chosen])
        self.assertEqual(list(self.service.search(replace(criteria, tag="mea"))), [])
        with self.assertRaises(ValidationError):
            list(self.service.search(SearchCriteria(category="missing")))

    def test_search_supports_one_sided_inclusive_dates(self) -> None:
        self.seed()
        self.assertEqual(len(list(self.service.search(SearchCriteria(from_date=parse_date("2024-01-15"))))), 2)
        self.assertEqual(len(list(self.service.search(SearchCriteria(to_date=parse_date("2024-01-15"))))), 2)

    def test_summary_totals_budget_usage_and_persistence(self) -> None:
        # 새 서비스 인스턴스로 열어 재실행 후에도 예산이 남는지와 경계 사용률 100%를 확인한다.
        self.seed()
        self.service.set_budget("2024-01", 18000)
        reopened = BudgetService(self.root)
        summary = reopened.summarize("2024-01", 3)
        self.assertEqual((summary.total_income, summary.total_expense, summary.balance), (100000, 20000, 80000))
        self.assertEqual(summary.top_expenses, (("food", 15000), ("transport", 5000)))
        self.assertEqual(summary.over_budget, 2000)
        self.assertEqual(f"{summary.usage_percent:.1f}", "111.1")
        self.assertIn("[경고]", format_summary(summary))
        self.service.set_budget("2024-01", 20000)
        equal = self.service.summarize("2024-01")
        self.assertEqual(equal.usage_percent, Decimal(100))
        self.assertNotIn("[경고]", format_summary(equal))

    def test_summary_empty_income_only_month_and_category_ties(self) -> None:
        self.service.set_budget("2024-02", 1000)
        empty = self.service.summarize("2024-02")
        self.assertEqual((empty.count, empty.balance, empty.usage_percent), (0, 0, Decimal(0)))
        self.assertIn("데이터 없음", format_summary(empty))
        self.service.add(draft(kind="income", category="salary"))
        self.assertEqual(self.service.summarize("2024-01").top_expenses, ())
        self.service.add(draft(category="transport", amount=5))
        self.service.add(draft(category="food", amount=5))
        self.assertEqual(self.service.summarize("2024-01", 1).top_expenses, (("food", 5),))
        self.assertIsNone(self.service.show_budget("2025-01"))

    def test_invalid_limits_top_and_budgets_are_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            list(self.service.list_transactions(0))
        with self.assertRaises(ValidationError):
            self.service.summarize("2024-01", 0)
        for amount in (0, -1):
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                self.service.set_budget("2024-01", amount)
