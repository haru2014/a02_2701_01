"""가계부 데이터와 서비스 입출력 계약."""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from .errors import ValidationError
from .validators import (
    TransactionType, day_of_month, normalize_name, normalize_tag, normalize_tags, parse_date,
    month_bounds, parse_month, parse_type, positive_int, require_date, require_memo,
)


def require_fields(record: dict[str, Any], required: set[str]) -> None:
    # 누락뿐 아니라 알 수 없는 필드도 거부해 잘못된 저장 형식을 조용히 무시하지 않는다.
    if set(record) != required:
        raise ValidationError("저장 레코드의 필드 구성이 올바르지 않습니다.", "원본 스키마를 확인하거나 정상 백업을 복원하세요.")


@dataclass(frozen=True, slots=True, kw_only=True)
class TransactionDraft:
    # ID가 발급되기 전의 입력 계약이다. 필드 이름을 명시해 생성하고, 생성 후 직접 대입은 막는다.
    date: date
    type: TransactionType
    category: str
    amount: int
    memo: str = ""
    tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # 타입 힌트와 별개로 실제 값을 검증한다. frozen 객체의 최초 정규화에는 명시적 대입을 쓴다.
        require_date(self.date)
        parse_type(self.type)
        object.__setattr__(self, "amount", positive_int(self.amount))
        object.__setattr__(self, "category", normalize_name(self.category))
        object.__setattr__(self, "tags", normalize_tags(self.tags))
        require_memo(self.memo)


@dataclass(frozen=True, slots=True, kw_only=True)
class Transaction(TransactionDraft):
    # 저장할 거래에는 초안의 필드에 고유 ID와 최초 생성 시각을 추가한다.
    id: str
    created_at: datetime

    def __post_init__(self) -> None:
        # slots=True인 dataclass 상속에서도 동작하도록 부모를 명시한다.
        TransactionDraft.__post_init__(self)
        object.__setattr__(self, "id", normalize_name(self.id, "ID"))
        # 같은 날짜 거래의 순서를 비교할 수 있도록 시간대를 UTC로 통일한다.
        if (not isinstance(self.created_at, datetime) or self.created_at.tzinfo is None
                or self.created_at.utcoffset() != timedelta(0)):
            raise ValidationError("최초 생성 시각은 UTC 시각이어야 합니다.", "UTC 시간대 정보를 포함해 저장하세요.")
        object.__setattr__(self, "created_at", self.created_at.astimezone(timezone.utc))

    @property
    def sort_key(self) -> tuple[date, datetime, str]:
        # 거래 날짜가 같아도 생성 시각과 ID로 순서를 결정한다. 저장소는 이 키의 내림차순을 유지한다.
        return self.date, self.created_at, self.id

    def to_record(self) -> dict[str, Any]:
        # JSON에 바로 담을 수 없는 date·datetime·tuple을 문자열·배열로 바꾼다.
        return {
            "id": self.id, "type": self.type, "date": self.date.isoformat(),
            "amount": self.amount, "category": self.category, "memo": self.memo,
            "tags": list(self.tags),
            "created_at": self.created_at.isoformat(timespec="microseconds"),
        }

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> Transaction:
        require_fields(record, {"id", "type", "date", "amount", "category", "memo", "tags", "created_at"})
        # 저장된 금액은 문자열을 자동 변환하지 않는다. JSON의 true도 금액으로 받지 않는다.
        if type(record["amount"]) is not int or not isinstance(record["tags"], list):
            raise ValidationError("저장된 금액 또는 태그 타입이 잘못되었습니다.", "금액은 정수, 태그는 JSON 배열이어야 합니다.")
        if not isinstance(record["created_at"], str):
            raise ValidationError("생성 시각 형식이 잘못되었습니다.", "UTC ISO 시각 문자열을 사용하세요.")
        # 생성자를 다시 통과시키므로 파일에서 읽은 데이터도 __post_init__ 검증을 받는다.
        return cls(
            id=record["id"], type=parse_type(record["type"]), date=parse_date(record["date"]),
            amount=record["amount"], category=record["category"], memo=record["memo"],
            tags=tuple(record["tags"]), created_at=datetime.fromisoformat(record["created_at"]),
        )


@dataclass(frozen=True, slots=True)
class Category:
    # 카테고리는 거래와 반복 규칙이 참조하는 등록 이름이다.
    name: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", normalize_name(self.name))

    def to_record(self) -> dict[str, Any]:
        return {"name": self.name}

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> Category:
        require_fields(record, {"name"})
        return cls(name=record["name"])


@dataclass(frozen=True, slots=True)
class Budget:
    # 월당 하나의 양수 예산을 저장한다. 양수 제한은 사용률 계산의 0 나눗셈도 방지한다.
    month: str
    amount: int

    def __post_init__(self) -> None:
        parse_month(self.month)
        object.__setattr__(self, "amount", positive_int(self.amount, "예산"))

    def to_record(self) -> dict[str, Any]:
        return {"month": self.month, "amount": self.amount}

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> Budget:
        require_fields(record, {"month", "amount"})
        if type(record["amount"]) is not int:
            raise ValidationError("저장된 예산은 정수여야 합니다.", "정수 금액을 가진 예산 파일을 복원하세요.")
        return cls(month=record["month"], amount=record["amount"])


@dataclass(frozen=True, slots=True)
class SearchCriteria:
    # None은 조건을 지정하지 않았다는 뜻이다. 시작일·종료일은 각각 단독으로도 사용할 수 있다.
    from_date: date | None = None
    to_date: date | None = None
    category: str | None = None
    type: TransactionType | None = None
    query: str | None = None
    tag: str | None = None

    def __post_init__(self) -> None:
        if self.from_date is not None:
            require_date(self.from_date)
        if self.to_date is not None:
            require_date(self.to_date)
        if self.from_date is not None and self.to_date is not None and self.from_date > self.to_date:
            raise ValidationError("시작일이 종료일보다 늦습니다.", "-from 날짜가 -to 날짜보다 늦지 않게 입력하세요.")
        if self.category is not None:
            object.__setattr__(self, "category", normalize_name(self.category))
        if self.type is not None:
            parse_type(self.type)
        if self.query is not None:
            require_memo(self.query)
        if self.tag is not None:
            object.__setattr__(self, "tag", normalize_tag(self.tag))

    def matches(self, transaction: Transaction) -> bool:
        # 미지정 조건은 통과시키고 지정한 조건은 AND로 결합한다. 날짜 양끝도 포함한다.
        # 메모는 대소문자를 무시한 부분 검색, 태그는 개별 값의 정확한 일치이다.
        return (
            (self.from_date is None or transaction.date >= self.from_date)
            and (self.to_date is None or transaction.date <= self.to_date)
            and (self.category is None or transaction.category == self.category)
            and (self.type is None or transaction.type == self.type)
            and (self.query is None or self.query.casefold() in transaction.memo.casefold())
            and (self.tag is None or self.tag in transaction.tags)
        )


@dataclass(frozen=True, slots=True)
class TransactionChanges:
    # None: 기존 값 유지 / "": 메모 비우기 / (): 태그 비우기라는 서로 다른 요청을 표현한다.
    date: date | None = None
    type: TransactionType | None = None
    category: str | None = None
    amount: int | None = None
    memo: str | None = None
    tags: tuple[str, ...] | None = None

    def to_updates(self) -> dict[str, Any]:
        # truthy 여부로 거르면 빈 메모·태그까지 빠진다. None인지로 미지정 필드만 제외한다.
        return {field.name: getattr(self, field.name) for field in fields(self)
                if getattr(self, field.name) is not None}


@dataclass(frozen=True, slots=True)
class MonthlySummary:
    # 계산 결과를 출력 계층에 전달한다. count로 거래 없는 달과 수입만 있는 달을 구분한다.
    month: str
    count: int
    total_income: int
    total_expense: int
    top_expenses: tuple[tuple[str, int], ...]
    budget: int | None

    @property
    def balance(self) -> int:
        return self.total_income - self.total_expense

    @property
    def usage_percent(self) -> Decimal | None:
        if self.budget is None:
            return None
        # 금액 합계는 정수로 유지하고 비율을 표시할 때만 Decimal로 나눈다.
        return Decimal(self.total_expense) * 100 / Decimal(self.budget)

    @property
    def over_budget(self) -> int:
        # 예산과 정확히 같은 경우에는 초과 금액이 0이므로 경고하지 않는다.
        return 0 if self.budget is None else max(0, self.total_expense - self.budget)


@dataclass(frozen=True, slots=True, kw_only=True)
class RecurringRule:
    # 실제 거래와 별도로 저장하는 월별 생성 규칙이다. 등록만으로 거래를 추가하지 않는다.
    id: str
    name: str
    day: int
    type: TransactionType
    category: str
    amount: int
    created_at: datetime
    memo: str = ""
    tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", normalize_name(self.id, "ID"))
        object.__setattr__(self, "name", normalize_name(self.name, "반복 내역"))
        object.__setattr__(self, "day", day_of_month(self.day))
        parse_type(self.type)
        object.__setattr__(self, "category", normalize_name(self.category))
        object.__setattr__(self, "amount", positive_int(self.amount))
        object.__setattr__(self, "tags", normalize_tags(self.tags))
        require_memo(self.memo)
        if (not isinstance(self.created_at, datetime) or self.created_at.tzinfo is None
                or self.created_at.utcoffset() != timedelta(0)):
            raise ValidationError("반복 내역 생성 시각은 UTC여야 합니다.", "UTC 시간대가 포함된 시각을 사용하세요.")
        object.__setattr__(self, "created_at", self.created_at.astimezone(timezone.utc))

    def transaction_for_month(self, month: str, created_at: datetime) -> Transaction:
        start, end = month_bounds(month)
        # 동일 규칙·월은 재실행해도 동일 ID를 사용한다. 별도 생성 이력 파일 갱신이 필요 없다.
        transaction_id = str(uuid5(NAMESPACE_URL, f"budget_app/recurring/{self.id}/{month}"))
        # 31일 규칙도 짧은 달에는 28·29·30일로 보정해 다음 달로 넘어가지 않게 한다.
        return Transaction(
            id=transaction_id, created_at=created_at,
            date=start.replace(day=min(self.day, end.day)), type=self.type,
            category=self.category, amount=self.amount, memo=self.memo, tags=self.tags,
        )

    def to_record(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "day": self.day, "type": self.type,
            "category": self.category, "amount": self.amount, "memo": self.memo,
            "tags": list(self.tags), "created_at": self.created_at.isoformat(timespec="microseconds"),
        }

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> RecurringRule:
        require_fields(record, {"id", "name", "day", "type", "category", "amount", "memo", "tags", "created_at"})
        # 파일을 복원할 때도 금액·기준일·태그·시각의 저장 타입을 엄격하게 확인한다.
        if (type(record["amount"]) is not int or type(record["day"]) is not int
                or not isinstance(record["tags"], list) or not isinstance(record["created_at"], str)):
            raise ValidationError("반복 내역의 저장 타입이 잘못되었습니다.", "정상 반복 규칙 파일을 복원하세요.")
        return cls(
            id=record["id"], name=record["name"], day=record["day"],
            type=record["type"], category=record["category"], amount=record["amount"],
            memo=record["memo"], tags=tuple(record["tags"]),
            created_at=datetime.fromisoformat(record["created_at"]),
        )


@dataclass(frozen=True, slots=True)
class RecurringGenerationResult:
    # CLI가 새로 만든 건수와 이미 존재하여 건너뛴 건수를 따로 표시할 수 있게 한다.
    month: str
    generated: int
    skipped: int
