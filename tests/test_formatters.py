from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from budget_app.cli import _print_transactions
from budget_app.decorators import CommandContext
from budget_app.formatters import display_width, format_summary, format_transaction_table
from tests.helpers import ServiceCase, draft


def separators(line: str, marker: str = "|") -> tuple[int, ...]:
    # 문자열 인덱스가 아니라 화면 칸 수로 구분자 위치를 비교해야 한글 정렬을 검증할 수 있다.
    return tuple(display_width(line[:index]) for index, character in enumerate(line) if character == marker)


class FormatterTests(ServiceCase):
    # 출력 모양을 검사하면서 실제 저장 데이터가 달라지지 않는지도 함께 확인한다.
    def test_korean_fullwidth_and_combining_characters_align(self) -> None:
        self.assertEqual(display_width("한글"), 4)
        self.assertEqual(display_width("e\u0301"), 1)
        self.service.add_category("식비")
        first = self.service.add(draft(category="식비", memo="친구와 점심"))
        second = self.service.add(draft(category="transport", memo="Cafe\u0301"))
        lines = list(format_transaction_table((first, second)))
        expected = separators(lines[0])
        self.assertEqual(separators(lines[1], "+"), expected)
        for line in lines[2:]:
            self.assertEqual(separators(line), expected)

    def test_long_cells_are_clipped_without_changing_saved_data(self) -> None:
        transaction = self.service.add(draft(memo="한글 메모" * 20, tags=("verylongtagname",)))
        before = self.snapshot()
        lines = list(format_transaction_table((transaction,)))
        self.assertIn("...", lines[2])
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.service.transactions.find(transaction.id).memo, transaction.memo)

    def test_ids_and_large_amounts_are_never_truncated(self) -> None:
        # 화면 폭보다 길어도 식별 ID와 정확한 금액은 ...로 잘리면 안 된다.
        original = self.service.add(draft())
        large = replace(original, id="long-id-" * 8, amount=10 ** 50)
        lines = list(format_transaction_table((original, large)))
        self.assertIn(large.id, lines[3])
        self.assertIn(f"{large.amount:,}원", lines[3])
        for line in lines[2:]:
            self.assertEqual(separators(line), separators(lines[0]))

    def test_newlines_bars_and_control_characters_do_not_break_table(self) -> None:
        transaction = self.service.add(draft(memo="a|b\n\t\x1b"))
        line = list(format_transaction_table((transaction,)))[2]
        self.assertNotIn("\n", line)
        self.assertNotIn("\t", line)
        self.assertNotIn("\x1b", line)
        self.assertEqual(line.count("|"), 6)
        self.assertIn("a/b", line)

    def test_summary_top_table_aligns_amounts(self) -> None:
        self.seed()
        lines = [line for line in format_summary(self.service.summarize("2024-01")).splitlines() if "|" in line]
        self.assertEqual(len(lines), 3)
        for line in lines[1:]:
            self.assertEqual(separators(line), separators(lines[0]))

    def test_cli_reads_bounded_pages_and_closes_generator(self) -> None:
        # 첫 출력 시점에 121건 전부가 아닌 50건만 소비했고 종료 때 원본을 닫았는지 확인한다.
        transaction = self.service.add(draft())
        state = {"read": 0, "closed": False}
        reads_at_output = []

        def stream():
            try:
                for _ in range(121):
                    state["read"] += 1
                    yield transaction
            finally:
                state["closed"] = True

        def capture(*args, **kwargs):
            reads_at_output.append(state["read"])

        context = CommandContext(data_dir=Path(self.root), command="list")
        with patch("builtins.print", side_effect=capture):
            _print_transactions(context, stream())
        self.assertEqual(reads_at_output[0], 50)
        self.assertEqual(context.processed_count, 121)
        self.assertEqual(state, {"read": 121, "closed": True})
