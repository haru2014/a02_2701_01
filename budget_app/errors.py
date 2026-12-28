"""CLI 경계에서 사용자 메시지로 변환하는 애플리케이션 예외."""


class BudgetAppError(Exception):
    # 하위 계층은 원인과 해결 힌트를 전달하고, 화면 출력은 CLI 경계에서 담당한다.
    # 별도로 지정하지 않은 실행 오류의 종료 코드는 1이다.
    exit_code = 1

    def __init__(self, message: str, hint: str) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class ValidationError(BudgetAppError):
    # 옵션·값·업무 규칙을 고쳐 다시 요청할 수 있는 사용 오류를 구분한다.
    exit_code = 2


class NotFoundError(ValidationError):
    # 없는 ID도 사용 오류이므로 ValidationError의 종료 코드 2를 그대로 따른다.
    pass


class StorageError(BudgetAppError):
    # 파일 손상·권한·디스크 등의 오류는 기본 실행 오류 코드 1을 사용한다.
    pass
