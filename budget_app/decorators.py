"""명령 경계의 예외 처리, 소요 시간, 개인정보를 제외한 실행 기록."""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from time import perf_counter
from typing import Callable, Concatenate, ParamSpec

from .errors import BudgetAppError, StorageError
from .formatters import format_error

P = ParamSpec("P")


@dataclass(slots=True)
class CommandContext:
    data_dir: Path
    command: str
    processed_count: int = 0


def _log_result(context: CommandContext, code: int, seconds: float) -> None:
    """로그 실패는 업무 결과를 바꾸지 않는다. 사용자 입력 내용은 기록하지 않는다."""
    try:
        log_dir = context.data_dir.expanduser() / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        record = logging.LogRecord(
            name="budget_app", level=logging.INFO, pathname=__file__, lineno=0,
            msg="command=%s code=%d records=%d elapsed=%.6fs",
            args=(context.command, code, context.processed_count, seconds), exc_info=None,
        )
        message = logging.Formatter("%(asctime)s %(levelname)s %(message)s").format(record)
        with (log_dir / "app.log").open("a", encoding="utf-8") as log_file:
            log_file.write(message + "\n")
    except (OSError, UnicodeError, RuntimeError):
        pass


def command_guard(
    handler: Callable[Concatenate[CommandContext, P], int],
) -> Callable[Concatenate[CommandContext, P], int]:
    @wraps(handler)
    def wrapped(context: CommandContext, *args: P.args, **kwargs: P.kwargs) -> int:
        start = perf_counter()
        code = 1
        try:
            code = handler(context, *args, **kwargs)
        except BudgetAppError as exc:
            print(format_error(exc), file=sys.stderr)
            code = exc.exit_code
        except (KeyboardInterrupt, EOFError):
            print("[취소] 입력을 취소했습니다. 입력 중인 내용은 저장하지 않았습니다.", file=sys.stderr)
            code = 130
        except (OSError, UnicodeError) as exc:
            error = StorageError(f"파일 또는 입출력을 처리할 수 없습니다: {exc}", "파일 경로·권한·인코딩을 확인하세요.")
            print(format_error(error), file=sys.stderr)
            code = error.exit_code
        except Exception as exc:
            error = StorageError(
                f"예상하지 못한 실행 오류입니다 ({type(exc).__name__}).",
                "입력값과 저장 파일을 확인하고, 오류가 반복되면 테스트를 실행해 주세요.",
            )
            print(format_error(error), file=sys.stderr)
            code = error.exit_code
        finally:
            _log_result(context, code, perf_counter() - start)
        return code

    return wrapped
