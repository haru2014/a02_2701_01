"""서비스 결과를 콘솔 문자열로 바꾸는 출력 계층."""

from typing import Iterator, Sequence
from unicodedata import category as unicode_category, combining, east_asian_width

from .errors import BudgetAppError
from .models import Budget, MonthlySummary, RecurringRule, Transaction


def format_error(error: BudgetAppError) -> str:
    return f"[오류] {error.message}\n[힌트] {error.hint}"


def _single_line(value: str) -> str:
    result = []
    for character in value:
        if character in ("\r", "\n", "\t"):
            result.append({"\r": "\\r", "\n": "\\n", "\t": "\\t"}[character])
        elif character == "|":
            result.append("/")
        elif unicode_category(character) == "Cc":
            result.append(f"\\u{ord(character):04x}")
        else:
            result.append(character)
    return "".join(result)


def display_width(value: str) -> int:
    """한글·전각 문자와 결합 문자를 고려한 콘솔 열 너비."""
    return sum(0 if combining(character) or unicode_category(character) in ("Mn", "Me", "Cf")
               else 2 if east_asian_width(character) in ("W", "F") else 1
               for character in value)


def _fit_cell(value: str, width: int, right: bool = False) -> str:
    if display_width(value) > width:
        prefix = []
        used = 0
        for character in value:
            size = display_width(character)
            if used + size > width - 3:
                break
            prefix.append(character)
            used += size
        value = "".join(prefix) + "..."
    padding = " " * (width - display_width(value))
    return padding + value if right else value + padding


def _table_lines(
    headers: tuple[str, ...], rows: Sequence[tuple[str, ...]], base_widths: tuple[int, ...],
    *, right_columns: tuple[int, ...] = (), full_columns: tuple[int, ...] = (),
) -> Iterator[str]:
    values = [tuple(_single_line(value) for value in row) for row in rows]
    widths = list(base_widths)
    for index in full_columns:
        widths[index] = max([widths[index], *(display_width(row[index]) for row in values)])
    yield " | ".join(_fit_cell(header, width) for header, width in zip(headers, widths))
    yield "-+-".join("-" * width for width in widths)
    for row in values:
        yield " | ".join(_fit_cell(value, width, index in right_columns)
                         for index, (value, width) in enumerate(zip(row, widths)))


def format_transaction_table(transactions: Sequence[Transaction]) -> Iterator[str]:
    rows = [(transaction.id, transaction.date.isoformat(), transaction.type, transaction.category,
             f"{transaction.amount:,}원", transaction.memo, ",".join(transaction.tags))
            for transaction in transactions]
    yield from _table_lines(
        ("ID", "날짜", "타입", "카테고리", "금액", "메모", "태그"), rows,
        (36, 10, 7, 10, 12, 14, 10), right_columns=(4,), full_columns=(0, 4),
    )


def format_transaction(transaction: Transaction) -> str:
    return list(format_transaction_table((transaction,)))[2]


def format_recurring_table(rules: Sequence[RecurringRule]) -> Iterator[str]:
    rows = [(rule.id, rule.name, f"{rule.day}일", rule.type, rule.category,
             f"{rule.amount:,}원", rule.memo, ",".join(rule.tags)) for rule in rules]
    yield from _table_lines(
        ("ID", "이름", "매월", "타입", "카테고리", "금액", "메모", "태그"), rows,
        (36, 10, 4, 7, 10, 12, 10, 8), right_columns=(2, 5), full_columns=(0, 5),
    )


def format_budget(month: str, budget: Budget | None) -> str:
    return f"{month} 예산: {budget.amount:,}원" if budget else f"{month}: 예산 미설정"


def format_summary(summary: MonthlySummary) -> str:
    lines = [f"[월별 요약] {summary.month}"]
    if summary.count == 0:
        lines.append("데이터 없음")
    lines.extend([
        f"총 수입: {summary.total_income:,}원", f"총 지출: {summary.total_expense:,}원",
        f"잔액: {summary.balance:,}원",
    ])
    if summary.budget is None:
        lines.append("예산 미설정")
    else:
        lines.append(f"예산: {summary.budget:,}원 (사용률 {summary.usage_percent:.1f}%)")
        if summary.over_budget:
            lines.append(f"[경고] 예산을 {summary.over_budget:,}원 초과했습니다.")
    lines.append("")
    lines.append("카테고리별 지출 TOP")
    if not summary.top_expenses:
        lines.append("지출 데이터 없음")
    else:
        rows = [(str(index), category, f"{amount:,}원")
                for index, (category, amount) in enumerate(summary.top_expenses, 1)]
        lines.extend(_table_lines(("순위", "카테고리", "지출"), rows,
                                  (4, 16, 14), right_columns=(0, 2), full_columns=(2,)))
    return "\n".join(lines)
