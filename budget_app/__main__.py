"""python -m budget_app 진입점."""

import sys

from .cli import main


if __name__ == "__main__":
    # Windows 콘솔과 파이프에서도 한글 입력·출력 인코딩을 UTF-8로 맞춘다.
    # 테스트용 StringIO처럼 reconfigure가 없는 스트림은 그대로 사용한다.
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    # main()의 반환값을 운영체제가 확인할 수 있는 프로세스 종료 코드로 전달한다.
    raise SystemExit(main())
