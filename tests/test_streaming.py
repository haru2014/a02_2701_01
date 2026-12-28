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
        package = Path(__file__).resolve().parents[1] / "budget_app"
        for path in package.glob("*.py"):
            with self.subTest(path=path.name):
                ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 10))
