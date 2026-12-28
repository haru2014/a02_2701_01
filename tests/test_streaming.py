from __future__ import annotations

import ast
import gc
import json
import tracemalloc
from pathlib import Path

from budget_app.models import SearchCriteria
from budget_app.services import BudgetService
from tests.helpers import ServiceCase


def write_dataset(service: BudgetService, count: int) -> None:
    # 대량 데이터는 정렬된 검증용 파일로 직접 준비한다. add를 반복하면 재작성 비용이 섞인다.
    record = {
        "id": "", "type": "expense", "date": "2024-01-15", "amount": 1,
        "category": "food", "memo": "streaming fixture", "tags": [],
        "created_at": "2024-01-15T00:00:00.000000+00:00",
    }
    with service.transactions.path.open("w", encoding="utf-8", newline="\n") as target:
        for index in range(count - 1, -1, -1):
            record["id"] = f"fixture-{index:06d}"
            target.write(json.dumps(record, separators=(",", ":")) + "\n")


def peak_memory(operation):
    # 준비 단계의 할당은 제외하고 해당 작업 구간의 Python 할당 메모리 최대치만 측정한다.
    gc.collect()
    tracemalloc.start()
    try:
        result = operation()
        peak = tracemalloc.get_traced_memory()[1]
        return result, peak
    finally:
        tracemalloc.stop()


class StreamingTests(ServiceCase):
    def test_search_and_summary_memory_stay_bounded_at_100000_records(self) -> None:
        # 건수가 100배 늘어도 같은 카테고리 수에서 전체 거래 목록에 비례하는 메모리를 쓰지 않아야 한다.
        small = BudgetService(self.workspace / "small")
        write_dataset(small, 1000)
        write_dataset(self.service, 100000)
        metrics = {}
        for name, service, expected in (("small", small, 1000), ("large", self.service, 100000)):
            count, search_peak = peak_memory(lambda: sum(1 for _ in service.search(SearchCriteria())))
            summary, summary_peak = peak_memory(lambda: service.summarize("2024-01"))
            listing, list_peak = peak_memory(lambda: list(service.list_transactions(3)))
            self.assertEqual(count, expected)
            self.assertEqual((summary.count, summary.total_expense), (expected, expected))
            self.assertEqual(len(listing), 3)
            metrics[name] = {"records": expected, "search_peak": search_peak,
                             "summary_peak": summary_peak, "list_peak": list_peak}
        for operation in ("search_peak", "summary_peak", "list_peak"):
            self.assertLess(metrics["large"][operation], metrics["small"][operation] + 256 * 1024)
            self.assertLess(metrics["large"][operation], 2 * 1024 * 1024)
        print("STREAMING_METRICS " + json.dumps(metrics, sort_keys=True))

    def test_sources_parse_with_python_310_grammar(self) -> None:
        # 3.10 문법 호환을 확인하는 검사이다. 별도의 3.10 인터프리터 실행 검사를 대신하지는 않는다.
        package = Path(__file__).resolve().parents[1] / "budget_app"
        for path in package.glob("*.py"):
            with self.subTest(path=path.name):
                ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 10))
