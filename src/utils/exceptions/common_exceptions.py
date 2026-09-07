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
