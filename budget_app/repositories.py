"""JSONL 스트리밍과 파일 단위의 원자적 갱신.

쓰기 잠금은 서비스가 한 업무 작업 전체에 걸쳐 획득한다.
저장소의 갱신 메서드는 잠금 안에서 호출한다.
"""

from __future__ import annotations

import heapq
import json
import os
import tempfile
from contextlib import closing, contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, TypeVar

from .errors import NotFoundError, StorageError, ValidationError
from .models import Budget, Category, RecurringRule, Transaction

T = TypeVar("T")
DEFAULT_CATEGORIES = ("salary", "food", "transport", "rent", "etc")
CORE_FILENAMES = ("transactions.jsonl", "categories.jsonl", "budgets.jsonl")
DATA_FILENAMES = (*CORE_FILENAMES, "recurring.jsonl")


def storage_error(path: Path, exc: OSError | UnicodeError) -> StorageError:
    return StorageError(
        f"파일을 처리할 수 없습니다: {path} ({exc})",
        "경로·접근 권한·남은 디스크 공간을 확인하고, 다른 프로그램이 파일을 열고 있으면 닫아 주세요.",
    )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"중복된 JSON 키: {key}")
        result[key] = value
    return result


def _invalid_constant(value: str) -> None:
    raise ValueError(f"허용되지 않는 JSON 값: {value}")


def iter_models(path: Path, loader: Callable[[dict[str, Any]], T]) -> Iterator[T]:
    """한 줄씩 읽으며, 손상된 레코드는 위치를 붙여 보고한다."""
    try:
        with path.open("r", encoding="utf-8") as source:
            for line_number, line in enumerate(source, 1):
                try:
                    record = json.loads(line, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
                    if not isinstance(record, dict):
                        raise ValueError("JSON 객체가 아닙니다")
                    yield loader(record)
                except (ValueError, TypeError, KeyError, ValidationError) as exc:
                    raise StorageError(
                        f"저장 파일이 손상되었습니다: {path}, {line_number}행 ({exc})",
                        "해당 행을 확인하거나 정상 백업을 복원하세요. 원본은 자동 초기화하지 않습니다.",
                    ) from exc
    except (OSError, UnicodeError) as exc:
        raise storage_error(path, exc) from exc


def iter_transactions_file(path: Path) -> Iterator[Transaction]:
    previous: tuple[Any, ...] | None = None
    with closing(iter_models(path, Transaction.from_record)) as transactions:
        for line_number, transaction in enumerate(transactions, 1):
            key = transaction.sort_key
            if previous is not None and key >= previous:
                raise StorageError(
                    f"거래 파일의 정렬 또는 ID가 잘못되었습니다: {path}, {line_number}행",
                    "거래 날짜·최초 생성 시각·ID 내림차순인 정상 파일을 복원하세요.",
                )
            previous = key
            yield transaction


def _write_records(path: Path, records: Iterable[dict[str, Any]]) -> None:
    iterator = iter(records)
    try:
        with path.open("w", encoding="utf-8", newline="\n") as target:
            for record in iterator:
                target.write(json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
                target.write("\n")
            target.flush()
            os.fsync(target.fileno())
    finally:
        close = getattr(iterator, "close", None)
        if close is not None:
            close()


def write_staging_records(path: Path, records: Iterable[dict[str, Any]]) -> None:
    """아직 공개하지 않은 임시 조각 파일을 기록한다."""
    try:
        _write_records(path, records)
    except (OSError, UnicodeError) as exc:
        raise storage_error(path, exc) from exc


def atomic_write_records(path: Path, records: Iterable[dict[str, Any]]) -> None:
    """동일 폴더의 임시 파일을 완성한 후 대상 파일 하나를 교체한다."""
    temporary: Path | None = None
    try:
        descriptor, filename = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        temporary = Path(filename)
        os.close(descriptor)
        _write_records(temporary, records)
        os.replace(temporary, path)
    except (OSError, UnicodeError) as exc:
        raise storage_error(path, exc) from exc
    finally:
        if temporary is not None:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)


@contextmanager
def write_lock(root: Path) -> Iterator[None]:
    lock_path = root / ".write.lock"
    owned = False
    try:
        root.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise StorageError(
                f"다른 변경 작업이 실행 중이거나 잠금이 남아 있습니다: {lock_path}",
                "실행 중인 가계부를 종료한 뒤 재시도하세요. 강제 종료로 남은 잠금은 README의 복구 안내를 확인하세요.",
            ) from exc
        owned = True
        with os.fdopen(descriptor, "w", encoding="utf-8") as lock_file:
            json.dump({"pid": os.getpid(), "created_at": datetime.now(timezone.utc).isoformat()}, lock_file)
        yield
    except OSError as exc:
        raise storage_error(lock_path, exc) from exc
    finally:
        if owned:
            with suppress(OSError):
                lock_path.unlink(missing_ok=True)


class DataDirectory:
    def __init__(self, root: Path) -> None:
        try:
            self.root = root.expanduser().resolve()
        except OSError as exc:
            raise storage_error(root, exc) from exc

    @property
    def data_paths(self) -> tuple[Path, ...]:
        return tuple(self.root / filename for filename in DATA_FILENAMES)

    def initialize(self) -> None:
        with write_lock(self.root):
            core_paths = tuple(self.root / filename for filename in CORE_FILENAMES)
            present = [path.exists() for path in core_paths]
            if not all(present):
                existing_data = any(path.exists() and path.stat().st_size > 0 for path in self.data_paths)
                if existing_data:
                    missing = ", ".join(path.name for path, exists in zip(core_paths, present) if not exists)
                    raise StorageError(
                        f"기존 저장 파일이 일부 누락되었습니다: {missing}",
                        "같은 시점의 데이터 파일을 백업에서 복원하거나 새 -data-dir 경로로 시작하세요.",
                    )
                for path, exists in zip(core_paths, present):
                    if not exists:
                        atomic_write_records(path, ())

            # 필수 미션 버전의 기존 3개 파일은 유지하고 반복 규칙 파일만 추가한다.
            recurring_path = self.root / "recurring.jsonl"
            if not recurring_path.exists():
                atomic_write_records(recurring_path, ())

            categories = CategoryStore(self.root / "categories.jsonl")
            if not categories.list_categories():
                if ((self.root / "transactions.jsonl").stat().st_size > 0
                        or recurring_path.stat().st_size > 0):
                    raise StorageError(
                        "거래 또는 반복 규칙은 존재하지만 카테고리 파일이 비어 있습니다.",
                        "거래·반복 규칙에 대응하는 정상 카테고리 파일을 복원하세요.",
                    )
                categories.save(Category(name) for name in DEFAULT_CATEGORIES)


class TransactionRepository:
    def __init__(self, path: Path) -> None:
        self.path = path

    def iter_transactions(self) -> Iterator[Transaction]:
        yield from iter_transactions_file(self.path)

    def find(self, transaction_id: str) -> Transaction:
        with closing(self.iter_transactions()) as transactions:
            for transaction in transactions:
                if transaction.id == transaction_id:
                    return transaction
        raise NotFoundError(
            f"거래를 찾을 수 없습니다: {transaction_id}",
            "list 명령으로 ID를 확인한 뒤 다시 실행하세요.",
        )

    def merge(self, incoming: Iterator[Transaction]) -> None:
        with closing(self.iter_transactions()) as existing, closing(incoming):
            merged = heapq.merge(existing, incoming, key=lambda item: item.sort_key, reverse=True)
            with closing(merged):
                atomic_write_records(self.path, (transaction.to_record() for transaction in merged))

    def add(self, transaction: Transaction) -> None:
        def incoming() -> Iterator[Transaction]:
            yield transaction
        self.merge(incoming())

    def _without_id(self, transaction_id: str) -> Iterator[Transaction]:
        found = False
        with closing(self.iter_transactions()) as transactions:
            for transaction in transactions:
                if transaction.id != transaction_id:
                    yield transaction
                elif found:
                    raise StorageError("중복된 거래 ID가 있습니다.", "정상 거래 파일을 복원하세요.")
                else:
                    found = True
        if not found:
            raise NotFoundError(
                f"거래를 찾을 수 없습니다: {transaction_id}", "list 명령으로 올바른 ID를 확인하세요.",
            )

    def update(self, updated: Transaction) -> None:
        with closing(self._without_id(updated.id)) as remaining:
            merged = heapq.merge(remaining, (updated,), key=lambda item: item.sort_key, reverse=True)
            with closing(merged):
                atomic_write_records(self.path, (transaction.to_record() for transaction in merged))

    def delete(self, transaction_id: str) -> None:
        with closing(self._without_id(transaction_id)) as remaining:
            atomic_write_records(self.path, (transaction.to_record() for transaction in remaining))


class CategoryStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def list_categories(self) -> list[Category]:
        result: list[Category] = []
        seen: set[str] = set()
        with closing(iter_models(self.path, Category.from_record)) as categories:
            for category in categories:
                if category.name in seen:
                    raise StorageError(f"중복된 카테고리가 있습니다: {self.path}", "중복 없는 정상 카테고리 파일을 복원하세요.")
                seen.add(category.name)
                result.append(category)
        return sorted(result, key=lambda category: category.name)

    def save(self, categories: Iterable[Category]) -> None:
        ordered = sorted(categories, key=lambda category: category.name)
        atomic_write_records(self.path, (category.to_record() for category in ordered))


class BudgetStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, Budget]:
        result: dict[str, Budget] = {}
        with closing(iter_models(self.path, Budget.from_record)) as budgets:
            for budget in budgets:
                if budget.month in result:
                    raise StorageError(f"같은 월의 예산이 중복되었습니다: {self.path}", "월별로 하나의 예산을 가진 파일을 복원하세요.")
                result[budget.month] = budget
        return result

    def get(self, month: str) -> Budget | None:
        return self.load().get(month)

    def save(self, budgets: Iterable[Budget]) -> None:
        ordered = sorted(budgets, key=lambda budget: budget.month)
        atomic_write_records(self.path, (budget.to_record() for budget in ordered))


class RecurringStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def list_rules(self) -> list[RecurringRule]:
        result: list[RecurringRule] = []
        ids: set[str] = set()
        names: set[str] = set()
        with closing(iter_models(self.path, RecurringRule.from_record)) as rules:
            for rule in rules:
                if rule.id in ids or rule.name in names:
                    raise StorageError(
                        f"반복 내역 ID 또는 이름이 중복되었습니다: {self.path}",
                        "중복 없는 정상 반복 규칙 파일을 복원하세요.",
                    )
                ids.add(rule.id)
                names.add(rule.name)
                result.append(rule)
        return sorted(result, key=lambda rule: (rule.name, rule.id))

    def save(self, rules: Iterable[RecurringRule]) -> None:
        ordered = sorted(rules, key=lambda rule: (rule.name, rule.id))
        atomic_write_records(self.path, (rule.to_record() for rule in ordered))
