"""서비스 결과를 콘솔 문자열로 바꾸는 출력 계층."""

from typing import Iterator, Sequence
from unicodedata import category as unicode_category, combining, east_asian_width

from .errors import BudgetAppError
from .models import Budget, MonthlySummary, RecurringRule, Transaction


def format_error(error: BudgetAppError) -> str:
    return f"[오류] {error.message}\n[힌트] {error.hint}"


def _single_line(value: str) -> str:
    # 저장값은 바꾸지 않고 화면에서만 제어 문자와 구분자를 처리해 표 구조가 깨지지 않게 한다.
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
    # len()과 화면의 칸 수는 다를 수 있다. 한글·전각은 2칸, 결합 문자는 추가 폭 0으로 계산한다.
    return sum(0 if combining(character) or unicode_category(character) in ("Mn", "Me", "Cf")
               else 2 if east_asian_width(character) in ("W", "F") else 1
               for character in value)


def _fit_cell(value: str, width: int, right: bool = False) -> str:
    if display_width(value) > width:
        # ...의 3칸을 남기고 문자 단위로 자른다. 전각 문자 중간을 반쪽으로 잘라 계산하지 않는다.
        prefix = []
        used = 0
        for character in value:
            size = display_width(character)
            if used + size > width - 3:
                break
            prefix.append(character)
            used += size
        value = "".join(prefix) + "..."
    # 숫자는 앞에 공백을 붙여 오른쪽 정렬하고 일반 텍스트는 뒤에 붙여 왼쪽 정렬한다.
    padding = " " * (width - display_width(value))
    return padding + value if right else value + padding


def _table_lines(
    headers: tuple[str, ...], rows: Sequence[tuple[str, ...]], base_widths: tuple[int, ...],
    *, right_columns: tuple[int, ...] = (), full_columns: tuple[int, ...] = (),
) -> Iterator[str]:
    # 전달된 묶음 안에서만 너비를 계산한다. 거래 CLI의 호출자는 최대 50건을 전달한다.
    values = [tuple(_single_line(value) for value in row) for row in rows]
    widths = list(base_widths)
    for index in full_columns:
        # ID·금액은 축약하면 식별·계산 정보를 잃으므로 필요하면 열 자체를 늘린다.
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
    # 열 너비·오른쪽 정렬·전체 표시 열을 한곳에서 지정하여 목록·검색·수정 출력에 재사용한다.
    yield from _table_lines(
        ("ID", "날짜", "타입", "카테고리", "금액", "메모", "태그"), rows,
        (36, 10, 7, 10, 12, 14, 10), right_columns=(4,), full_columns=(0, 4),
    )


def format_transaction(transaction: Transaction) -> str:
    # 한 건만 필요한 호출에서는 공통 표의 헤더·구분선을 제외한 데이터 행을 사용한다.
    return list(format_transaction_table((transaction,)))[2]


def format_recurring_table(rules: Sequence[RecurringRule]) -> Iterator[str]:
    # 규칙의 기준일은 실제 날짜와 구분해 '매월 31일'의 의미로 표시한다.
    rows = [(rule.id, rule.name, f"{rule.day}일", rule.type, rule.category,
             f"{rule.amount:,}원", rule.memo, ",".join(rule.tags)) for rule in rules]
    yield from _table_lines(
        ("ID", "이름", "매월", "타입", "카테고리", "금액", "메모", "태그"), rows,
        (36, 10, 4, 7, 10, 12, 10, 8), right_columns=(2, 5), full_columns=(0, 5),
    )


def format_budget(month: str, budget: Budget | None) -> str:
    return f"{month} 예산: {budget.amount:,}원" if budget else f"{month}: 예산 미설정"


def format_summary(summary: MonthlySummary) -> str:
    # 집계는 이미 서비스에서 끝났다. 여기서는 데이터 없음·예산 경고·표 모양만 구성한다.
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
