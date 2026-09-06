#
# from http import HTTPStatus
#
# from utils.ps_result_code import PSResultCode
#
#
# class CommonException(Exception):
#     """
#     Config Exception
#     """
#
#     def __init__(self, message: str):
#         self.message = message
#         super().__init__(message)
#
# class BaseApiException(Exception):
#     """
#     Base Api Exception for general exceptions
#     """
#
#     def __init__(
#         self,
#         error_message: str,
#         ps_result_code: PSResultCode,
#         status_code: int,
#     ):
#         super().__init__(error_message)
#         self.error_message = error_message
#         self.ps_result_code = ps_result_code
#         self.status_code = status_code
#
# class ConfigException(CommonException):
#     """
#     Config Exception
#     """
#
# class InvalidParameterException(BaseApiException):
#     """
#     Invalid Parameter Exception
#     """
#     def __init__(
#         self, error_message: str = None
#     ):
#         super().__init__(
#             error_message, PSResultCode.INSUFFICIENT_DATA, HTTPStatus.BAD_REQUEST
#         )
#
#
# class ParameterNotFoundException(BaseApiException):
#     """
#     Parameter Not Found Exception
#     """
#     def __init__(
#         self, error_message: str = None
#     ):
#         super().__init__(
#             error_message, PSResultCode.NOT_FOUND, HTTPStatus.NOT_FOUND
#         )
