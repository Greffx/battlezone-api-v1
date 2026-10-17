"""
@module: exceptions class
"""

from http import HTTPStatus


class CommonException(Exception):
    """
    Config Exception
    """

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class ConfigException(CommonException):
    """
    Config Exception
    """


class RepositoryException(CommonException):
    """
    Repository Exception
    """

class ProcessingError(CommonException):
    """Processing Error"""

class BaseApiException(Exception):
    """
    Base Api Exception for general exceptions
    """

    def __init__(
        self,
        error_message: str,
        status_code: int,
    ):
        super().__init__(error_message)
        self.error_message = error_message
        self.status_code = status_code

class InvalidEmailException(BaseApiException):
    """
    InvalidEmailException class
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.BAD_REQUEST)

class UserException(BaseApiException):
    """
    UserException class
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.BAD_REQUEST)

class UnauthorizedException(BaseApiException):
    """
    UnauthorizedException class
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.UNAUTHORIZED)

class ForbiddenException(BaseApiException):
    """
    ForbiddenException class
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.FORBIDDEN)

class EmailNotVerifiedException(BaseApiException):
    """
    EmailNotVerifiedException class, raised when the credentials are right
    but the account email was not confirmed yet
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.FORBIDDEN)

class NotFoundException(BaseApiException):
    """
    NotFoundException class
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.NOT_FOUND)

class ConflictException(BaseApiException):
    """
    ConflictException class
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.CONFLICT)

class PlanLimitException(BaseApiException):
    """
    PlanLimitException class, raised when the plan does not allow the operation
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.FORBIDDEN)

class SubscriptionException(BaseApiException):
    """
    SubscriptionException class
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.BAD_REQUEST)

class TournamentException(BaseApiException):
    """
    TournamentException class, raised when the tournament data breaks a rule
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.BAD_REQUEST)


class ExternalServiceException(BaseApiException):
    """
    ExternalServiceException class, raised when a third party service is down.

    It tells the client the failure is not its fault and that retrying, or
    falling back to manual input, is the way forward.
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.SERVICE_UNAVAILABLE)
