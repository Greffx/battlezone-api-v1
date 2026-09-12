"""
@module: planos enums
"""

from enum import StrEnum
from typing import Optional


class Plano(StrEnum):
    """Planos de assinatura do organizador."""

    NORMAL = "normal"
    GOLD = "gold"
    DIAMANTE = "diamante"


LIMITE_EMPRESAS: dict[Plano, Optional[int]] = {
    Plano.NORMAL: 1,
    Plano.GOLD: 3,
    Plano.DIAMANTE: None,
}


def limite_empresas(plano: Plano) -> Optional[int]:
    """Quantidade maxima de empresas permitida pelo plano.

    Args:
        plano (Plano): plano do organizador
    Returns:
        Optional[int]: limite de empresas, ou None quando ilimitado
    """
    return LIMITE_EMPRESAS[plano]
