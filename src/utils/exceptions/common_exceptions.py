"""
@module: exceptions class
"""

from http import HTTPStatus
from typing import Optional

from v2.utils.ps_result_code import PSResultCode, Messages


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
