"""CLI 경계에서 사용자 메시지로 변환하는 애플리케이션 예외."""


class BudgetAppError(Exception):
    exit_code = 1

    def __init__(self, message: str, hint: str) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class ValidationError(BudgetAppError):
    exit_code = 2


class NotFoundError(ValidationError):
    pass


class StorageError(BudgetAppError):
    pass
