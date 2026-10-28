"""
@module: token_cipher
"""

from cryptography.fernet import Fernet

from utils.config import ApiConfig


def encrypt(value: str) -> str:
    """Encrypt a token with the key in MERCADO_PAGO_TOKEN_KEY

    Args:
        value (str): plain token
    Returns:
        str: encrypted token, safe to store as text
    """
    return Fernet(ApiConfig.mercado_pago_token_key()).encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    """Decrypt a token encrypted by encrypt

    Args:
        value (str): encrypted token
    Returns:
        str: plain token
    Raises:
        cryptography.fernet.InvalidToken: the value was not encrypted with this key
    """
    return Fernet(ApiConfig.mercado_pago_token_key()).decrypt(value.encode()).decode()
