"""대화형 입력, 수정, CSV에서 공유하는 검증과 정규화."""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime
from typing import Literal, cast

from .errors import ValidationError

TransactionType = Literal["income", "expense"]


def parse_date(value: str) -> date:
    # 모양 검사와 달력 검사를 나눈다. 2025-02-29는 모양이 맞아도 존재하지 않는다.
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValidationError("날짜 형식이 올바르지 않습니다.", "YYYY-MM-DD 형식으로 입력하세요. 예: 2024-01-15")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError("실제로 존재하지 않는 날짜입니다.", "월별 일수와 윤년을 확인하세요.") from exc


def require_date(value: date) -> date:
    # datetime은 date의 하위 타입이지만, 거래 날짜에는 시각이 붙은 값을 받지 않는다.
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValidationError("거래 날짜가 올바르지 않습니다.", "YYYY-MM-DD 형식의 날짜를 사용하세요.")
    return value


def parse_month(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
        raise ValidationError("월 형식이 올바르지 않습니다.", "YYYY-MM 형식으로 입력하세요. 예: 2024-01")
    # 그 달의 1일을 검증하면 잘못된 연도와 13월 같은 값도 같은 규칙으로 거를 수 있다.
    parse_date(value + "-01")
    return value


def month_bounds(month: str) -> tuple[date, date]:
    # 다음 달로 이동하지 않고 말일을 구하므로 9999년 12월도 범위를 넘지 않는다.
    start = parse_date(parse_month(month) + "-01")
    return start, date(start.year, start.month, calendar.monthrange(start.year, start.month)[1])


def positive_int(value: str | int, label: str = "금액") -> int:
    # bool은 int의 하위 타입이다. True를 1원으로 받아들이지 않도록 먼저 제외한다.
    if isinstance(value, bool):
        raise ValidationError(f"{label}은 양수 정수여야 합니다.", "0보다 큰 정수를 입력하세요.")
    if isinstance(value, str):
        # int()로 변환하기 전에 허용 표기를 제한해 부호·소수·쉼표·공백을 거부한다.
        if not re.fullmatch(r"[0-9]+", value):
            raise ValidationError(f"{label}은 양수 정수여야 합니다.", "소수점·부호·천 단위 쉼표 없이 입력하세요.")
        try:
            value = int(value)
        except ValueError as exc:
            raise ValidationError(f"{label}을 정수로 변환할 수 없습니다.", "표현 가능한 크기의 양수 정수를 입력하세요.") from exc
    if not isinstance(value, int) or value <= 0:
        raise ValidationError(f"{label}은 양수 정수여야 합니다.", "0보다 큰 정수를 입력하세요.")
    return value


def parse_type(value: str) -> TransactionType:
    # Literal은 타입 계약을 표현할 뿐 실행 중 값을 막지 않으므로 실제 검사도 필요하다.
    if value not in ("income", "expense"):
        raise ValidationError("허용되지 않은 거래 타입입니다.", "income 또는 expense를 입력하세요.")
    return cast(TransactionType, value)


def day_of_month(value: str | int) -> int:
    # 29~31일도 규칙으로 저장한다. 실제 생성 날짜의 말일 보정은 모델에서 처리한다.
    day = positive_int(value, "반복 날짜")
    if day > 31:
        raise ValidationError("반복 날짜는 1~31일이어야 합니다.", "짧은 달에는 해당 월의 마지막 날에 생성됩니다.")
    return day


def normalize_name(value: str, label: str = "카테고리") -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{label}은 문자열이어야 합니다.", f"올바른 {label} 이름을 입력하세요.")
    # 앞뒤 공백만 정리한다. 대소문자와 한글 이름은 사용자가 등록한 그대로 구분한다.
    result = value.strip()
    if not result or any(character in result for character in ("\n", "\r", "\x00")):
        raise ValidationError(f"{label} 이름이 비어 있거나 잘못되었습니다.", "줄바꿈 없는 이름을 입력하세요.")
    return result


def normalize_tag(value: str) -> str:
    result = normalize_name(value, "태그")
    if "," in result:
        # 쉼표는 여러 태그를 나누는 구분자이므로 태그 하나의 이름에는 넣지 않는다.
        raise ValidationError("태그 하나에 쉼표를 넣을 수 없습니다.", "검색은 -tag 뒤에 태그 하나만 지정하세요.")
    return result


def parse_tags(value: str) -> tuple[str, ...]:
    # 대화형·옵션·CSV 입력이 모두 같은 태그 정규화 경로를 거치게 한다.
    if not isinstance(value, str):
        raise ValidationError("태그 입력이 올바르지 않습니다.", "태그를 쉼표로 구분해 입력하세요.")
    return normalize_tags(tuple(part.strip() for part in value.split(",") if part.strip()))


def normalize_tags(values: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    if not isinstance(values, (tuple, list)):
        raise ValidationError("태그 목록이 올바르지 않습니다.", "문자열 태그 목록을 사용하세요.")
    # dict의 삽입 순서를 이용하면 중복은 없애면서 사용자가 입력한 순서는 유지한다.
    # 튜플로 반환해 생성된 거래의 태그 목록이 나중에 직접 수정되지 않게 한다.
    return tuple(dict.fromkeys(normalize_tag(value) for value in values))


def require_memo(value: str) -> str:
    # 메모의 쉼표와 줄바꿈은 허용한다. JSON·CSV의 직렬화 단계가 이를 이스케이프한다.
    if not isinstance(value, str) or "\x00" in value:
        raise ValidationError("메모가 올바르지 않습니다.", "널 문자가 없는 문자열을 사용하세요.")
    return value
