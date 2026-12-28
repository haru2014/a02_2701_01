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
    # 실행 공통 정보만 전달한다. 원본 거래 대신 건수를 보관하여 로그에 개인정보가 섞이지 않게 한다.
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
        # logging의 표준 레코드 형식을 사용하되 기록 실패를 화면의 내부 오류 출력으로 번지게 하지 않는다.
        message = logging.Formatter("%(asctime)s %(levelname)s %(message)s").format(record)
        with (log_dir / "app.log").open("a", encoding="utf-8") as log_file:
            log_file.write(message + "\n")
    except (OSError, UnicodeError, RuntimeError):
        # 부가 로그의 실패 때문에 이미 완료된 거래 저장을 실패로 보고하지 않는다.
        pass


def command_guard(
    handler: Callable[Concatenate[CommandContext, P], int],
) -> Callable[Concatenate[CommandContext, P], int]:
    # P는 원래 함수의 인자를, Concatenate는 앞에 붙는 CommandContext의 타입을 표현한다.
    # wraps는 감싼 함수의 이름·문서·타입 정보를 유지한다.
    @wraps(handler)
    def wrapped(context: CommandContext, *args: P.args, **kwargs: P.kwargs) -> int:
        start = perf_counter()
        code = 1
        try:
            # 실제 업무를 수행하고 원래 함수의 종료 코드를 그대로 전달한다.
            code = handler(context, *args, **kwargs)
        except BudgetAppError as exc:
            # 모델·서비스·저장소가 제공한 원인과 힌트를 사용 오류/실행 오류 코드로 변환한다.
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
            # CLI의 마지막 경계에서만 예상 밖 예외를 받아 화면에 스택트레이스가 노출되지 않게 한다.
            error = StorageError(
                f"예상하지 못한 실행 오류입니다 ({type(exc).__name__}).",
                "입력값과 저장 파일을 확인하고, 오류가 반복되면 테스트를 실행해 주세요.",
            )
            print(format_error(error), file=sys.stderr)
            code = error.exit_code
        finally:
            # 성공·실패·취소 모두 시간을 남기되 메모·태그 등 인자 원문은 기록하지 않는다.
            _log_result(context, code, perf_counter() - start)
        return code

    return wrapped
