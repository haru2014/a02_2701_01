"""명령 파싱과 대화형 입력. 업무 규칙은 서비스에 위임한다."""

from __future__ import annotations

import argparse
import sys
from contextlib import closing
from itertools import islice
from pathlib import Path
from typing import Callable, Sequence, TypeVar

from .decorators import CommandContext, command_guard
from .errors import ValidationError
from .formatters import (
    format_budget, format_error, format_recurring_table, format_summary, format_transaction_table,
)
from .models import SearchCriteria, TransactionChanges, TransactionDraft
from .services import BudgetService
from .validators import day_of_month, normalize_name, parse_date, parse_tags, parse_type, positive_int

T = TypeVar("T")


class HelpfulParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs) -> None:
        # 기본 도움말을 끄고 미션의 -help와 일반적인 --help, -h를 같은 동작으로 등록한다.
        kwargs.setdefault("add_help", False)
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)
        self.add_argument("-h", "-help", "--help", action="help", help="사용 방법 출력")

    def error(self, message: str) -> None:
        # 명령 문법 오류는 서비스 실행 전 발생하므로 파서에서 원인·힌트·종료 코드 2를 제공한다.
        self.exit(2, f"[오류] 명령 인자가 올바르지 않습니다: {message}\n[힌트] {self.prog} -help로 사용 방법을 확인하세요.\n")

    def _get_option_tuples(self, option_string: str):
        # argparse의 allow_abbrev=False만으로는 단일 하이픈 다문자 옵션의 축약이 막히지 않는다.
        if option_string.startswith("-") and not option_string.startswith("--"):
            return []
        return super()._get_option_tuples(option_string)


def _option(parser: argparse.ArgumentParser, name: str, **kwargs) -> None:
    # 모든 옵션에서 단일·이중 하이픈 별칭을 같은 규칙으로 제공한다.
    parser.add_argument(f"-{name}", f"--{name}", **kwargs)


def build_parser() -> HelpfulParser:
    # 이 단계는 사용법과 입력 구조만 정의한다. 데이터 초기화는 실제 명령 실행 때 수행한다.
    parser = HelpfulParser(prog="python -m budget_app", description="파일 기반 용돈 기입장")
    _option(parser, "data-dir", default="./data", metavar="PATH", help="저장 폴더 (명령 앞에 지정, 기본 ./data)")
    subparsers = parser.add_subparsers(dest="command", required=True, parser_class=HelpfulParser)
    descriptions = {
        "add": "거래 대화형 추가", "list": "최신순 거래 목록", "search": "조건 검색",
        "summary": "월별 요약", "budget": "월별 예산 설정·조회", "category": "카테고리 관리",
        "update": "ID 기반 옵션 수정", "delete": "ID 기반 삭제",
        "import": "CSV 전체 검증 후 가져오기", "export": "월 또는 기간별 CSV 내보내기",
        "backup": "데이터와 반복 규칙을 타임스탬프 ZIP으로 백업",
        "recurring": "월별 반복 내역 등록·조회·생성",
    }
    commands = {name: subparsers.add_parser(name, help=description, description=description)
                for name, description in descriptions.items()}
    _option(commands["list"], "limit", type=int, default=20, metavar="N", help="조회 건수 (기본 20)")

    # dest로 CLI 표기와 Python 속성 이름을 분리한다. 예약어 from을 직접 속성명으로 쓰지 않는다.
    search = commands["search"]
    _option(search, "from", dest="from_date", metavar="YYYY-MM-DD", help="시작일 포함")
    _option(search, "to", dest="to_date", metavar="YYYY-MM-DD", help="종료일 포함")
    _option(search, "category", help="카테고리 정확한 일치")
    _option(search, "type", dest="transaction_type", choices=("income", "expense"), help="거래 타입")
    _option(search, "q", help="메모 부분 검색 (대소문자 무시)")
    _option(search, "tag", help="태그 하나의 정확한 일치")

    _option(commands["summary"], "month", required=True, metavar="YYYY-MM", help="조회 월")
    _option(commands["summary"], "top", type=int, default=5, metavar="N", help="카테고리 지출 TOP N (기본 5)")

    # 하위 명령도 별도 파서이므로 set/show 각각의 필수 옵션과 도움말을 정의한다.
    budget = commands["budget"].add_subparsers(dest="budget_command", required=True, parser_class=HelpfulParser)
    budget_set = budget.add_parser("set", help="월 예산 저장·갱신")
    _option(budget_set, "month", required=True, metavar="YYYY-MM", help="설정 월")
    _option(budget_set, "amount", required=True, help="양수 정수 예산")
    budget_show = budget.add_parser("show", help="월 예산 조회")
    _option(budget_show, "month", required=True, metavar="YYYY-MM", help="조회 월")

    category = commands["category"].add_subparsers(dest="category_command", required=True, parser_class=HelpfulParser)
    category.add_parser("add", help="대화형 카테고리 추가")
    category.add_parser("list", help="등록된 카테고리 목록")
    category.add_parser("remove", help="대화형 카테고리 삭제")

    update = commands["update"]
    _option(update, "id", required=True, help="수정할 거래 ID")
    _option(update, "date", metavar="YYYY-MM-DD", help="변경할 날짜")
    _option(update, "type", dest="transaction_type", choices=("income", "expense"), help="변경할 타입")
    _option(update, "category", help="변경할 등록 카테고리")
    _option(update, "amount", help="변경할 양수 정수 금액")
    # 값 설정과 비우기를 함께 지정하면 어느 의도인지 모호하므로 파싱 단계에서 막는다.
    memo = update.add_mutually_exclusive_group()
    _option(memo, "memo", help="메모 교체")
    _option(memo, "clear-memo", action="store_true", help="메모 비우기")
    tags = update.add_mutually_exclusive_group()
    _option(tags, "tags", help="쉼표로 구분한 태그로 전체 교체")
    _option(tags, "clear-tags", action="store_true", help="태그 비우기")

    _option(commands["delete"], "id", required=True, help="삭제할 거래 ID")
    _option(commands["import"], "from", dest="source_path", required=True, metavar="CSV", help="가져올 UTF-8 CSV")
    export = commands["export"]
    _option(export, "out", required=True, metavar="CSV", help="새 출력 CSV 경로")
    _option(export, "month", metavar="YYYY-MM", help="내보낼 월 (기간과 혼용 금지)")
    _option(export, "from", dest="from_date", metavar="YYYY-MM-DD", help="시작일 (-to와 함께 지정)")
    _option(export, "to", dest="to_date", metavar="YYYY-MM-DD", help="종료일 (-from과 함께 지정)")
    # export의 -out은 파일, backup의 -out은 폴더이다. 명령별 도움말에 차이를 표시한다.
    _option(commands["backup"], "out", metavar="DIR", help="백업 저장 폴더 (기본 데이터 폴더/backups)")
    recurring = commands["recurring"].add_subparsers(dest="recurring_command", required=True, parser_class=HelpfulParser)
    recurring.add_parser("add", help="대화형 반복 내역 추가")
    recurring.add_parser("list", help="반복 내역 표 조회")
    recurring_remove = recurring.add_parser("remove", help="반복 규칙 제거 (기존 거래 유지)")
    _option(recurring_remove, "id", required=True, help="제거할 반복 규칙 ID")
    recurring_generate = recurring.add_parser("generate", help="지정 월의 거래 생성 (기존 ID는 건너뜀)")
    _option(recurring_generate, "month", required=True, metavar="YYYY-MM", help="생성 대상 월")
    return parser


def _prompt(label: str, validator: Callable[[str], T]) -> T:
    # 잘못된 필드만 반복해서 받는다. 입력 취소는 여기서 삼키지 않고 명령 경계로 전달한다.
    while True:
        try:
            return validator(input(label).strip())
        except ValidationError as exc:
            print(format_error(exc), file=sys.stderr)


def _input_transaction(service: BudgetService) -> TransactionDraft:
    # 입력 동안 잠금을 오래 잡지 않는다. 화면용 목록을 먼저 읽고 저장 직전 서비스가 재검사한다.
    names = {category.name for category in service.list_categories()}
    print("등록 카테고리: " + ", ".join(sorted(names)))

    def category_name(value: str) -> str:
        name = normalize_name(value)
        if name not in names:
            raise ValidationError(f"등록되지 않은 카테고리입니다: {name}", "위 목록에서 선택하거나 취소 후 category add로 등록하세요.")
        return name

    transaction_date = _prompt("날짜(YYYY-MM-DD): ", parse_date)
    transaction_type = _prompt("타입(income/expense): ", parse_type)
    category = _prompt("카테고리: ", category_name)
    amount = _prompt("금액(양수 정수): ", positive_int)
    # 메모는 사용자가 입력한 공백도 보존하고, 생략한 메모·태그는 빈 값으로 표현한다.
    memo = input("메모(선택): ")
    tags = _prompt("태그(쉼표 구분, 생략 가능): ", parse_tags)
    return TransactionDraft(date=transaction_date, type=transaction_type, category=category,
                            amount=amount, memo=memo, tags=tags)


def _print_transactions(context: CommandContext, transactions) -> None:
    # 표 너비 계산에는 최대 50건만 사용한다. 검색 결과가 많아도 전체 목록을 만들지 않는다.
    # 출력 도중 종료되어도 closing이 원본 제너레이터의 파일 핸들을 정리한다.
    with closing(transactions):
        while True:
            batch = list(islice(transactions, 50))
            if not batch:
                break
            for line in format_transaction_table(batch):
                print(line)
            context.processed_count += len(batch)
    if context.processed_count == 0:
        print("데이터 없음")
    print(f"[조회 완료] {context.processed_count}건")


@command_guard
def execute(context: CommandContext, args: argparse.Namespace) -> int:
    # 분기별 입력을 서비스 호출로 연결한다. 런타임 오류·로그·시간 측정은 데코레이터가 공통 처리한다.
    service = BudgetService(context.data_dir)
    if args.command == "add":
        transaction = service.add(_input_transaction(service))
        context.processed_count = 1
        print(f"[저장 완료] id={transaction.id}")
    elif args.command == "list":
        _print_transactions(context, service.list_transactions(args.limit))
    elif args.command == "search":
        # CLI 문자열을 날짜·조건 객체로 바꾼 뒤 검색 판정 자체는 모델과 서비스에 위임한다.
        criteria = SearchCriteria(
            from_date=parse_date(args.from_date) if args.from_date else None,
            to_date=parse_date(args.to_date) if args.to_date else None,
            category=args.category, type=args.transaction_type, query=args.q, tag=args.tag,
        )
        _print_transactions(context, service.search(criteria))
    elif args.command == "summary":
        summary = service.summarize(args.month, args.top)
        context.processed_count = summary.count
        print(format_summary(summary))
    elif args.command == "budget":
        if args.budget_command == "set":
            budget = service.set_budget(args.month, positive_int(args.amount, "예산"))
            context.processed_count = 1
            print("[저장 완료] " + format_budget(args.month, budget))
        else:
            budget = service.show_budget(args.month)
            context.processed_count = int(budget is not None)
            print(format_budget(args.month, budget))
    elif args.command == "category":
        if args.category_command == "list":
            categories = service.list_categories()
            for category in categories:
                print(f"- {category.name}")
            context.processed_count = len(categories)
        elif args.category_command == "add":
            category = service.add_category(_prompt("카테고리명: ", normalize_name))
            context.processed_count = 1
            print(f"[저장 완료] category={category.name}")
        else:
            name = _prompt("삭제할 카테고리명: ", normalize_name)
            service.remove_category(name)
            context.processed_count = 1
            print(f"[삭제 완료] category={name}")
    elif args.command == "update":
        # 미지정은 None, 명시적 비우기는 "" 또는 ()로 구분해 기존 값 유지와 삭제를 표현한다.
        changes = TransactionChanges(
            date=parse_date(args.date) if args.date is not None else None,
            type=args.transaction_type, category=args.category,
            amount=positive_int(args.amount) if args.amount is not None else None,
            memo="" if args.clear_memo else args.memo,
            tags=() if args.clear_tags else (parse_tags(args.tags) if args.tags is not None else None),
        )
        transaction = service.update(args.id, changes)
        context.processed_count = 1
        print(f"[수정 완료] id={transaction.id}")
        for line in format_transaction_table((transaction,)):
            print(line)
    elif args.command == "delete":
        service.delete(args.id)
        context.processed_count = 1
        print(f"[삭제 완료] id={args.id}")
    elif args.command == "import":
        # 성공 메시지는 전체 CSV가 반영된 뒤에만 출력한다. 행 검증 실패는 예외로 전달된다.
        count = service.import_transactions(Path(args.source_path).expanduser())
        context.processed_count = count
        print(f"[완료] imported={count}, skipped=0")
    elif args.command == "export":
        output = Path(args.out).expanduser()
        count = service.export_transactions(output, month=args.month, from_date=args.from_date, to_date=args.to_date)
        context.processed_count = count
        print(f"[완료] {output} ({count} records)")
    elif args.command == "backup":
        # 성공한 ZIP의 경로와 업무 파일 수를 보여 주고 거래 내용은 로그 문맥에 넣지 않는다.
        output = service.backup(Path(args.out) if args.out is not None else None)
        context.processed_count = len(service.directory.data_paths)
        print(f"[백업 완료] {output} ({context.processed_count} data files)")
    elif args.command == "recurring":
        if args.recurring_command == "add":
            # 규칙은 특정 날짜 대신 매월 기준일을 입력받는다. 실제 날짜는 generate에서 결정한다.
            names = {category.name for category in service.list_categories()}
            print("등록 카테고리: " + ", ".join(sorted(names)))

            def category_name(value: str) -> str:
                name = normalize_name(value)
                if name not in names:
                    raise ValidationError(f"등록되지 않은 카테고리입니다: {name}", "위 목록에서 선택하세요.")
                return name

            name = _prompt("반복 내역 이름: ", lambda value: normalize_name(value, "반복 내역"))
            day = _prompt("매월 날짜(1~31): ", day_of_month)
            transaction_type = _prompt("타입(income/expense): ", parse_type)
            category = _prompt("카테고리: ", category_name)
            amount = _prompt("금액(양수 정수): ", positive_int)
            memo = input("메모(선택): ")
            tags = _prompt("태그(쉼표 구분, 생략 가능): ", parse_tags)
            rule = service.add_recurring(name=name, day=day, type=transaction_type,
                                         category=category, amount=amount, memo=memo, tags=tags)
            context.processed_count = 1
            print(f"[반복 내역 저장 완료] id={rule.id}")
        elif args.recurring_command == "list":
            rules = service.list_recurring()
            if not rules:
                print("등록된 반복 내역 없음")
            else:
                for line in format_recurring_table(rules):
                    print(line)
            context.processed_count = len(rules)
            print(f"[조회 완료] {context.processed_count}개 규칙")
        elif args.recurring_command == "remove":
            service.remove_recurring(args.id)
            context.processed_count = 1
            print(f"[반복 내역 삭제 완료] id={args.id} (기존 거래 유지)")
        else:
            # 재실행 때 기존 ID는 건너뛰므로 신규 건수와 건너뛴 건수를 따로 보여 준다.
            result = service.generate_recurring(args.month)
            context.processed_count = result.generated
            print(f"[반복 생성 완료] {result.month} generated={result.generated}, skipped={result.skipped}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    # 도움말은 parse_args 안에서 끝나므로 데이터 파일과 로그를 만들지 않는다.
    args = build_parser().parse_args(argv)
    # 로그에는 명령·하위 명령만 전달하고 금액·메모·검색어 같은 사용자 인자는 넣지 않는다.
    command = args.command
    if command == "budget":
        command += " " + args.budget_command
    elif command == "category":
        command += " " + args.category_command
    elif command == "recurring":
        command += " " + args.recurring_command
    return execute(CommandContext(data_dir=Path(args.data_dir), command=command), args)
