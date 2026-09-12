"""
@module: token types enums
"""

from enum import StrEnum


class TokenType(StrEnum):
    """Finalidade de um token JWT emitido pela API.

    Separar as finalidades impede que o link de confirmacao de email
    sirva como credencial de acesso, e vice-versa.
    """

    ACCESS = "access"
    EMAIL_VERIFICATION = "email_verification"
