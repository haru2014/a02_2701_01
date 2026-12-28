"""UTF-8 CSV 교환과 메모리 사용량을 제한한 외부 병합 정렬."""

from __future__ import annotations

import csv
import heapq
import os
import tempfile
from contextlib import ExitStack, closing, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import AbstractSet, Iterable, Iterator
from uuid import uuid4

from .errors import StorageError, ValidationError
from .models import Transaction
from .repositories import (
    TransactionRepository, iter_transactions_file, storage_error, write_staging_records,
)
from .validators import normalize_name, parse_date, parse_tags, parse_type, positive_int

CSV_FIELDS = ("date", "type", "category", "amount", "memo", "tags")
REQUIRED_FIELDS = frozenset(CSV_FIELDS[:4])


def _check_protected(path: Path, protected_paths: Iterable[Path]) -> None:
    resolved = path.resolve()
    if any(resolved == protected.resolve() for protected in protected_paths):
        raise ValidationError("CSV 경로로 내부 저장 파일을 사용할 수 없습니다.", "JSONL 데이터 파일과 다른 CSV 경로를 지정하세요.")


def export_csv(
    output: Path,
    transactions: Iterator[Transaction],
    protected_paths: Iterable[Path],
) -> int:
    temporary: Path | None = None
    try:
        _check_protected(output, protected_paths)
        if output.exists() or output.is_symlink():
            raise ValidationError(f"출력 경로가 이미 존재합니다: {output}", "기존 파일을 보존하도록 새로운 출력 파일명을 지정하세요.")
        descriptor, filename = tempfile.mkstemp(prefix=".export-", suffix=".tmp", dir=output.parent)
        temporary = Path(filename)
        count = 0
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as target, closing(transactions):
            writer = csv.DictWriter(target, fieldnames=CSV_FIELDS)
            writer.writeheader()
            for transaction in transactions:
                writer.writerow({
                    "date": transaction.date.isoformat(), "type": transaction.type,
                    "category": transaction.category, "amount": transaction.amount,
                    "memo": transaction.memo, "tags": ",".join(transaction.tags),
                })
                count += 1
            target.flush()
            os.fsync(target.fileno())
        # Windows의 rename은 기존 대상을 덮어쓰지 않는다.
        # POSIX에서는 hard link로 같은 비덮어쓰기 계약을 유지한다.
        try:
            if os.name == "nt":
                os.rename(temporary, output)
            else:
                os.link(temporary, output)
        except FileExistsError as exc:
            raise ValidationError(f"출력 파일이 이미 존재합니다: {output}", "새로운 출력 파일명을 사용하세요.") from exc
        return count
    except (OSError, UnicodeError) as exc:
        raise storage_error(output, exc) from exc
    finally:
        transactions.close()
        if temporary is not None:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)


def _row_to_transaction(row: dict[str, str], categories: AbstractSet[str]) -> Transaction:
    category = normalize_name(row["category"])
    if category not in categories:
        raise ValidationError(f"등록되지 않은 카테고리입니다: {category}", "category add로 카테고리를 먼저 등록하세요.")
    return Transaction(
        id=str(uuid4()), created_at=datetime.now(timezone.utc),
        date=parse_date(row["date"]), type=parse_type(row["type"]), category=category,
        amount=positive_int(row["amount"]), memo=row.get("memo", "") or "",
        tags=parse_tags(row.get("tags", "") or ""),
    )


def _merge_runs(inputs: list[Path], output: Path) -> None:
    with ExitStack() as stack:
        streams = [stack.enter_context(closing(iter_transactions_file(path))) for path in inputs]
        merged = stack.enter_context(closing(heapq.merge(*streams, key=lambda item: item.sort_key, reverse=True)))
        write_staging_records(output, (transaction.to_record() for transaction in merged))


def import_csv(
    source: Path,
    repository: TransactionRepository,
    categories: AbstractSet[str],
    protected_paths: Iterable[Path],
    *,
    chunk_size: int = 1000,
    fan_in: int = 32,
) -> int:
    """잠금은 호출자가 보유한다. 모든 검증과 정렬이 끝난 뒤 한 번만 반영한다."""
    positive_int(chunk_size, "정렬 묶음 크기")
    if fan_in < 2 or fan_in > 32:
        raise ValidationError("병합 폭은 2~32여야 합니다.", "표준 병합 폭 32를 사용하세요.")
    try:
        _check_protected(source, protected_paths)
        with source.open("r", encoding="utf-8-sig", newline="") as csv_file, tempfile.TemporaryDirectory(
            prefix=".import-", dir=repository.path.parent, ignore_cleanup_errors=True,
        ) as workspace_name:
            workspace = Path(workspace_name)
            reader = csv.DictReader(csv_file, strict=True)
            fields = reader.fieldnames
            if (not fields or len(set(fields)) != len(fields)
                    or not REQUIRED_FIELDS.issubset(fields) or not set(fields).issubset(CSV_FIELDS)):
                raise ValidationError(
                    f"CSV 헤더가 올바르지 않습니다: {source}",
                    "필수 열 date,type,category,amount와 선택 열 memo,tags만 중복 없이 사용하세요.",
                )
            chunk: list[Transaction] = []
            count = 0
            run_count = 0
            try:
                for row in reader:
                    try:
                        if None in row or any(row.get(field) is None for field in REQUIRED_FIELDS):
                            raise ValidationError("열 개수가 맞지 않습니다.", "헤더와 각 행의 열 개수 및 CSV 따옴표를 확인하세요.")
                        transaction = _row_to_transaction(row, categories)
                    except ValidationError as exc:
                        raise ValidationError(f"{source}, {reader.line_num}행: {exc.message}", exc.hint) from exc
                    chunk.append(transaction)
                    count += 1
                    if len(chunk) >= chunk_size:
                        chunk.sort(key=lambda item: item.sort_key, reverse=True)
                        write_staging_records(workspace / f"r0-{run_count}.jsonl", (item.to_record() for item in chunk))
                        run_count += 1
                        chunk.clear()
            except csv.Error as exc:
                raise ValidationError(
                    f"CSV를 해석할 수 없습니다: {source}, {reader.line_num}행 ({exc})",
                    "쉼표·따옴표·줄바꿈을 CSV 규칙에 맞게 수정하세요.",
                ) from exc

            if chunk:
                chunk.sort(key=lambda item: item.sort_key, reverse=True)
                write_staging_records(workspace / f"r0-{run_count}.jsonl", (item.to_record() for item in chunk))
                run_count += 1
                chunk.clear()
            if count == 0:
                return 0

            # 경로 목록 전체를 보관하지 않고 정수 인덱스로 묶음을 순회한다.
            generation = 0
            while run_count > 1:
                next_count = 0
                for start in range(0, run_count, fan_in):
                    inputs = [workspace / f"r{generation}-{index}.jsonl"
                              for index in range(start, min(start + fan_in, run_count))]
                    output = workspace / f"r{generation + 1}-{next_count}.jsonl"
                    _merge_runs(inputs, output)
                    for path in inputs:
                        path.unlink()
                    next_count += 1
                generation += 1
                run_count = next_count

            repository.merge(iter_transactions_file(workspace / f"r{generation}-0.jsonl"))
            return count
    except UnicodeError as exc:
        raise ValidationError(f"CSV가 UTF-8이 아닙니다: {source}", "UTF-8 또는 UTF-8 BOM 형식으로 다시 저장하세요.") from exc
    except csv.Error as exc:
        raise ValidationError(f"CSV 형식이 올바르지 않습니다: {source} ({exc})", "헤더와 CSV 따옴표를 확인하세요.") from exc
    except OSError as exc:
        raise StorageError(f"CSV 파일을 처리할 수 없습니다: {source} ({exc})", "입력 경로·권한·CSV 형식을 확인하세요.") from exc
