"""서비스 결과를 콘솔 문자열로 바꾸는 출력 계층."""

from .errors import BudgetAppError
from .models import Budget, MonthlySummary, Transaction


def format_error(error: BudgetAppError) -> str:
    return f"[오류] {error.message}\n[힌트] {error.hint}"


def _single_line(value: str) -> str:
    return value.replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")


def format_transaction(transaction: Transaction) -> str:
    return (
        f"{transaction.id} | {transaction.date.isoformat()} | {transaction.type:<7} | "
        f"{_single_line(transaction.category)} | {transaction.amount:,}원 | "
        f"{_single_line(transaction.memo)} | {','.join(transaction.tags)}"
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
    for index, (category, amount) in enumerate(summary.top_expenses, 1):
        lines.append(f"{index}) {_single_line(category)} {amount:,}원")
    return "\n".join(lines)
