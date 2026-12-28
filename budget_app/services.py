"""화면 출력과 분리한 거래·카테고리·예산 업무 규칙."""

from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from typing import Iterator
from uuid import uuid4

from .csv_io import export_csv, import_csv
from .errors import ValidationError
from .models import (
    Budget, Category, MonthlySummary, SearchCriteria, Transaction, TransactionChanges, TransactionDraft,
)
from .repositories import BudgetStore, CategoryStore, DataDirectory, TransactionRepository, write_lock
from .validators import month_bounds, normalize_name, parse_month, positive_int


class BudgetService:
    def __init__(self, data_dir: Path) -> None:
        self.directory = DataDirectory(data_dir)
        self.directory.initialize()
        self.transactions = TransactionRepository(self.directory.root / "transactions.jsonl")
        self.categories = CategoryStore(self.directory.root / "categories.jsonl")
        self.budgets = BudgetStore(self.directory.root / "budgets.jsonl")

    def list_categories(self) -> list[Category]:
        return self.categories.list_categories()

    def _category_names(self) -> set[str]:
        return {category.name for category in self.list_categories()}

    def _require_category(self, name: str) -> None:
        if name not in self._category_names():
            raise ValidationError(f"등록되지 않은 카테고리입니다: {name}", "category list로 확인하거나 category add로 등록하세요.")

    def add_category(self, name: str) -> Category:
        category = Category(name)
        with write_lock(self.directory.root):
            names = self._category_names()
            if category.name in names:
                raise ValidationError(f"이미 등록된 카테고리입니다: {category.name}", "다른 이름을 사용하세요.")
            names.add(category.name)
            self.categories.save(Category(name) for name in names)
        return category

    def remove_category(self, name: str) -> None:
        name = normalize_name(name)
        with write_lock(self.directory.root):
            names = self._category_names()
            if name not in names:
                raise ValidationError(f"카테고리를 찾을 수 없습니다: {name}", "category list로 이름을 확인하세요.")
            with closing(self.transactions.iter_transactions()) as transactions:
                if any(transaction.category == name for transaction in transactions):
                    raise ValidationError(f"사용 중인 카테고리는 삭제할 수 없습니다: {name}", "해당 거래를 수정하거나 삭제한 뒤 다시 시도하세요.")
            if len(names) == 1:
                raise ValidationError("마지막 카테고리는 삭제할 수 없습니다.", "다른 카테고리를 먼저 추가하세요.")
            names.remove(name)
            self.categories.save(Category(name) for name in names)

    def add(self, draft: TransactionDraft) -> Transaction:
        with write_lock(self.directory.root):
            self._require_category(draft.category)
            transaction = Transaction(
                id=str(uuid4()), created_at=datetime.now(timezone.utc), date=draft.date,
                type=draft.type, category=draft.category, amount=draft.amount,
                memo=draft.memo, tags=draft.tags,
            )
            self.transactions.add(transaction)
        return transaction

    def list_transactions(self, limit: int = 20) -> Iterator[Transaction]:
        limit = positive_int(limit, "조회 건수")
        with closing(self.transactions.iter_transactions()) as transactions:
            yield from islice(transactions, limit)

    def search(self, criteria: SearchCriteria) -> Iterator[Transaction]:
        if criteria.category is not None:
            self._require_category(criteria.category)
        with closing(self.transactions.iter_transactions()) as transactions:
            for transaction in transactions:
                if criteria.matches(transaction):
                    yield transaction

    def update(self, transaction_id: str, changes: TransactionChanges) -> Transaction:
        transaction_id = normalize_name(transaction_id, "ID")
        updates = changes.to_updates()
        if not updates:
            raise ValidationError("수정할 필드를 지정하지 않았습니다.", "-amount, -date, -memo 등의 변경 옵션을 하나 이상 지정하세요.")
        with write_lock(self.directory.root):
            existing = self.transactions.find(transaction_id)
            updated = replace(existing, **updates)
            self._require_category(updated.category)
            self.transactions.update(updated)
        return updated

    def delete(self, transaction_id: str) -> None:
        transaction_id = normalize_name(transaction_id, "ID")
        with write_lock(self.directory.root):
            self.transactions.delete(transaction_id)

    def set_budget(self, month: str, amount: int) -> Budget:
        budget = Budget(month=month, amount=amount)
        with write_lock(self.directory.root):
            budgets = self.budgets.load()
            budgets[month] = budget
            self.budgets.save(budgets.values())
        return budget

    def show_budget(self, month: str) -> Budget | None:
        return self.budgets.get(parse_month(month))

    def summarize(self, month: str, top: int = 5) -> MonthlySummary:
        start, end = month_bounds(month)
        top = positive_int(top, "TOP 건수")
        income = expense = count = 0
        by_category: dict[str, int] = defaultdict(int)
        with closing(self.search(SearchCriteria(from_date=start, to_date=end))) as transactions:
            for transaction in transactions:
                count += 1
                if transaction.type == "income":
                    income += transaction.amount
                else:
                    expense += transaction.amount
                    by_category[transaction.category] += transaction.amount
        ranked = sorted(by_category.items(), key=lambda item: (-item[1], item[0]))[:top]
        budget = self.show_budget(month)
        return MonthlySummary(
            month=month, count=count, total_income=income, total_expense=expense,
            top_expenses=tuple(ranked), budget=None if budget is None else budget.amount,
        )

    def import_transactions(self, source: Path, *, chunk_size: int = 1000, fan_in: int = 32) -> int:
        with write_lock(self.directory.root):
            return import_csv(
                source, self.transactions, self._category_names(), self.directory.data_paths,
                chunk_size=chunk_size, fan_in=fan_in,
            )

    def export_transactions(
        self, output: Path, *, month: str | None = None,
        from_date: str | None = None, to_date: str | None = None,
    ) -> int:
        from .validators import parse_date

        if month is not None:
            if from_date is not None or to_date is not None:
                raise ValidationError("월과 기간 조건을 함께 사용할 수 없습니다.", "-month 또는 -from/-to 중 한 방식만 사용하세요.")
            start, end = month_bounds(month)
        else:
            if from_date is None or to_date is None:
                raise ValidationError("내보내기 날짜 조건이 부족합니다.", "-month YYYY-MM 또는 -from 날짜 -to 날짜를 지정하세요.")
            start, end = parse_date(from_date), parse_date(to_date)
        return export_csv(
            output, self.search(SearchCriteria(from_date=start, to_date=end)), self.directory.data_paths,
        )
