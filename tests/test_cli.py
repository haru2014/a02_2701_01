from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from budget_app.cli import execute, main
from budget_app.models import Transaction

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    # 실제 Python 프로세스로 실행해 파싱·대화형 입력·표준 출력/오류·종료 코드를 함께 확인한다.
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.workspace = Path(workspace.name)
        self.root = self.workspace / "data"

    def run_cli(self, *args: str, text: str | None = None, root: Path | None = None):
        # 부모 환경은 복사하고 테스트 프로세스만 UTF-8로 실행해 한글 경로·메모를 일관되게 확인한다.
        environment = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        return subprocess.run(
            [sys.executable, "-m", "budget_app", "-data-dir", str(root or self.root), *args],
            input=text, text=True, encoding="utf-8", capture_output=True, cwd=PROJECT_ROOT,
            env=environment, timeout=30,
        )

    def assert_result(self, result, code: int) -> None:
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def add_food(self, memo="점심", tags="meal") -> str:
        result = self.run_cli("add", text=f"2024-01-15\nexpense\nfood\n15000\n{memo}\n{tags}\n")
        self.assert_result(result, 0)
        return re.search(r"id=([a-f0-9-]+)", result.stdout).group(1)

    def transactions(self) -> list[Transaction]:
        path = self.root / "transactions.jsonl"
        return [Transaction.from_record(json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines()]

    def test_every_command_and_subcommand_has_help_without_side_effects(self) -> None:
        # 도움말도 실행 경로의 일부이다. 정상 종료와 함께 저장 폴더를 만들지 않는지 확인한다.
        commands = ((), ("add",), ("list",), ("search",), ("summary",), ("budget",),
                    ("budget", "set"), ("budget", "show"), ("category",),
                    ("category", "add"), ("category", "list"), ("category", "remove"),
                    ("update",), ("delete",), ("import",), ("export",), ("backup",),
                    ("recurring",), ("recurring", "add"), ("recurring", "list"),
                    ("recurring", "remove"), ("recurring", "generate"))
        for command in commands:
            for flag in ("-help", "--help"):
                with self.subTest(command=command, flag=flag):
                    result = self.run_cli(*command, flag)
                    self.assert_result(result, 0)
                    self.assertIn("usage:", result.stdout)
                    self.assertFalse(self.root.exists())
        self.assert_result(self.run_cli("-h"), 0)

    def test_unknown_abbreviated_conflicting_and_misplaced_options_are_errors(self) -> None:
        commands = (
            ("list", "-lim", "3"), ("list", "--lim", "3"), ("list", "-unknown"),
            ("list", "-data-dir", "bad"),
            ("update", "-id", "id", "-memo", "memo", "-clear-memo"),
            ("update", "-id", "id", "-tags", "meal", "-clear-tags"),
            ("summary",), ("budget",), ("category",),
        )
        for command in commands:
            with self.subTest(command=command):
                result = self.run_cli(*command)
                self.assert_result(result, 2)
                self.assertIn("[힌트]", result.stderr)
                self.assertFalse(self.root.exists())

    def test_interactive_add_reprompts_invalid_fields_and_persists(self) -> None:
        result = self.run_cli("add", text=(
            "2024-02-30\n2024-01-15\nother\nexpense\nunknown\nfood\n0\n15000\n점심\nmeal,weekday\n"
        ))
        self.assert_result(result, 0)
        self.assertGreaterEqual(result.stderr.count("[오류]"), 4)
        transactions = self.transactions()
        self.assertEqual(len(transactions), 1)
        self.assertEqual((transactions[0].amount, transactions[0].memo), (15000, "점심"))
        listing = self.run_cli("list", "--limit", "1")
        self.assert_result(listing, 0)
        self.assertIn(transactions[0].id, listing.stdout)
        self.assertIn("15,000원", listing.stdout)

    def test_full_cli_workflow_covers_all_ten_commands(self) -> None:
        # 서로 다른 프로세스의 명령을 연결해 기능 간 호환과 파일 영구 저장을 확인한다.
        self.assert_result(self.run_cli("category", "list"), 0)
        self.assert_result(self.run_cli("category", "add", text="coffee\n"), 0)
        self.assert_result(self.run_cli("category", "remove", text="coffee\n"), 0)
        transaction_id = self.add_food()
        self.assert_result(self.run_cli("category", "remove", text="food\n"), 2)
        self.assert_result(self.run_cli("search", "-category", "food", "-q", "점심", "-tag", "meal"), 0)
        self.assert_result(self.run_cli("update", "-id", transaction_id, "-amount", "18000", "-clear-tags"), 0)
        self.assertEqual(self.transactions()[0].tags, ())
        self.assert_result(self.run_cli("budget", "set", "-month", "2024-01", "-amount", "17000"), 0)
        self.assert_result(self.run_cli("budget", "show", "-month", "2024-01"), 0)
        summary = self.run_cli("summary", "-month", "2024-01", "-top", "3")
        self.assert_result(summary, 0)
        self.assertIn("105.9%", summary.stdout)
        self.assertIn("1,000원 초과", summary.stdout)
        output = self.workspace / "out.csv"
        self.assert_result(self.run_cli("export", "-out", str(output), "-month", "2024-01"), 0)
        imported = self.run_cli("import", "-from", str(output))
        self.assert_result(imported, 0)
        self.assertIn("imported=1, skipped=0", imported.stdout)
        self.assertEqual(len(self.transactions()), 2)
        self.assert_result(self.run_cli("delete", "--id", transaction_id), 0)
        self.assertEqual(len(self.transactions()), 1)

    def test_user_errors_have_exit_code_two_and_actionable_hints(self) -> None:
        self.add_food()
        commands = (
            ("delete", "-id", "missing"), ("update", "-id", "missing", "-amount", "1"),
            ("list", "-limit", "0"), ("summary", "-month", "2024-13"),
            ("summary", "-month", "2024-01", "-top", "0"),
            ("search", "-from", "2024-02-30"),
            ("export", "-out", str(self.workspace / "out.csv")),
            ("budget", "set", "-month", "2024-01", "-amount", "0"),
        )
        before = (self.root / "transactions.jsonl").read_bytes()
        for command in commands:
            with self.subTest(command=command):
                result = self.run_cli(*command)
                self.assert_result(result, 2)
                self.assertIn("[오류]", result.stderr)
                self.assertIn("[힌트]", result.stderr)
                self.assertEqual((self.root / "transactions.jsonl").read_bytes(), before)

    def test_corruption_and_missing_csv_have_exit_code_one(self) -> None:
        self.add_food()
        self.assert_result(self.run_cli("import", "-from", str(self.workspace / "missing.csv")), 1)
        with (self.root / "transactions.jsonl").open("a", encoding="utf-8") as target:
            target.write("bad json\n")
        result = self.run_cli("list")
        self.assert_result(result, 1)
        self.assertIn("2행", result.stderr)
        self.assertIn("[힌트]", result.stderr)

    def test_eof_and_keyboard_interrupt_cancel_without_transaction(self) -> None:
        result = self.run_cli("add", text="")
        self.assert_result(result, 130)
        self.assertEqual(self.transactions(), [])
        with patch("builtins.input", side_effect=KeyboardInterrupt), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main(["-data-dir", str(self.root), "add"])
        self.assertEqual(code, 130)
        self.assertEqual(self.transactions(), [])

    def test_logging_excludes_transaction_contents_and_does_not_break_saved_data(self) -> None:
        # 로그의 개인정보 제외와 로그만 실패했을 때 거래 성공 결과 유지라는 두 규칙을 검증한다.
        self.add_food(memo="PRIVATE_MEMO", tags="PRIVATE_TAG")
        log_path = self.root / "logs" / "app.log"
        contents = log_path.read_text(encoding="utf-8")
        self.assertIn("command=add code=0 records=1 elapsed=", contents)
        self.assertNotIn("PRIVATE_MEMO", contents)
        self.assertNotIn("PRIVATE_TAG", contents)
        log_path.unlink()
        log_path.parent.rmdir()
        (self.root / "logs").write_text("blocked", encoding="utf-8")
        self.add_food()
        self.assertEqual(len(self.transactions()), 2)

    def test_decorator_preserves_function_metadata(self) -> None:
        self.assertEqual(execute.__name__, "execute")
        self.assertEqual(execute.__wrapped__.__name__, "execute")

    def test_recurring_cli_reprompts_and_prevents_duplicate_month(self) -> None:
        result = self.run_cli("recurring", "add", text="월급\n32\n31\nincome\nsalary\n1000000\n정기 급여\nmonthly\n")
        self.assert_result(result, 0)
        self.assertIn("[오류]", result.stderr)
        rule_id = re.search(r"id=([a-f0-9-]+)", result.stdout).group(1)
        listing = self.run_cli("recurring", "list")
        self.assert_result(listing, 0)
        self.assertIn(rule_id, listing.stdout)
        generated = self.run_cli("recurring", "generate", "-month", "2025-02")
        self.assert_result(generated, 0)
        self.assertIn("generated=1, skipped=0", generated.stdout)
        self.assertEqual(self.transactions()[0].date.isoformat(), "2025-02-28")
        repeated = self.run_cli("recurring", "generate", "--month", "2025-02")
        self.assert_result(repeated, 0)
        self.assertIn("generated=0, skipped=1", repeated.stdout)
        self.assert_result(self.run_cli("recurring", "remove", "--id", rule_id), 0)
        self.assertEqual(len(self.transactions()), 1)
        self.assert_result(self.run_cli("recurring", "remove", "-id", rule_id), 2)

    def test_backup_cli_restores_transactions_budgets_and_rules(self) -> None:
        from zipfile import ZipFile

        self.add_food()
        self.assert_result(self.run_cli("budget", "set", "-month", "2024-01", "-amount", "20000"), 0)
        self.assert_result(self.run_cli("recurring", "add", text="월세\n31\nexpense\nrent\n50000\n월세\nfixed\n"), 0)
        destination = self.workspace / "백업 폴더"
        self.assert_result(self.run_cli("backup", "-out", str(destination)), 0)
        archives = list(destination.glob("backup-*.zip"))
        self.assertEqual(len(archives), 1)
        restored = self.workspace / "restored"
        with ZipFile(archives[0]) as archive:
            archive.extractall(restored)
        self.assert_result(self.run_cli("list", root=restored), 0)
        budget = self.run_cli("budget", "show", "-month", "2024-01", root=restored)
        self.assert_result(budget, 0)
        self.assertIn("20,000원", budget.stdout)
        rules = self.run_cli("recurring", "list", root=restored)
        self.assert_result(rules, 0)
        self.assertIn("월세", rules.stdout)

    def test_bonus_empty_rules_invalid_month_and_input_cancel(self) -> None:
        empty = self.run_cli("recurring", "list")
        self.assert_result(empty, 0)
        self.assertIn("등록된 반복 내역 없음", empty.stdout)
        result = self.run_cli("recurring", "generate", "-month", "2024-01")
        self.assert_result(result, 0)
        self.assertIn("generated=0, skipped=0", result.stdout)
        self.assert_result(self.run_cli("recurring", "generate", "-month", "2024-13"), 2)
        self.assert_result(self.run_cli("recurring", "generate"), 2)
        self.assert_result(self.run_cli("recurring", "add", text=""), 130)
        self.assert_result(self.run_cli("backup", "-out", str(self.root / "transactions.jsonl")), 1)

    def test_transaction_table_keeps_all_records_across_pages(self) -> None:
        # 110건은 50·50·10건으로 출력된다. 헤더 반복과 ID 누락·중복 여부를 확인한다.
        import csv

        source = self.workspace / "many.csv"
        with source.open("w", encoding="utf-8", newline="") as target:
            writer = csv.writer(target)
            writer.writerow(("date", "type", "category", "amount"))
            writer.writerows(("2024-01-15", "expense", "food", "100") for _ in range(110))
        self.assert_result(self.run_cli("import", "-from", str(source)), 0)
        listing = self.run_cli("list", "-limit", "120")
        self.assert_result(listing, 0)
        self.assertIn("[조회 완료] 110건", listing.stdout)
        self.assertEqual(sum(line.startswith("ID ") for line in listing.stdout.splitlines()), 3)
        for transaction in self.transactions():
            self.assertEqual(listing.stdout.count(transaction.id), 1)
