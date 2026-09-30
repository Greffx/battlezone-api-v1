"""
@module: plan domain
"""

from decimal import Decimal
from typing import Optional

from pydantic import BaseModel


class Plan(BaseModel):
    """Subscription plan an organizer can hold.

    A None company_limit means unlimited. Inactive plans cannot be chosen
    anymore, but organizers already on them keep them.
    """

    id: Optional[int] = None
    name: str
    price: int
    billing_period: str
    company_limit: Optional[int] = None
    active: bool = True
    abacate_product_id: str = None

    @classmethod
    def from_dict(cls, data: dict, prefix: str = ""):
        """From a dictionary representation of the model class

        Args:
            data (dict): row of the plan, possibly joined into another row
            prefix (str): prefix of the plan columns inside a joined row
        """
        def col(name: str):
            return data.get(prefix + name)

        return cls(
            id=col("id"),
            name=col("nome") or col("name"),
            price=col("preco") if col("preco") is not None else col("price"),
            billing_period=col("periodicidade") or col("billing_period"),
            company_limit=col("limite_empresas") if prefix + "limite_empresas" in data
            else col("company_limit"),
            active=bool(col("ativo") if col("ativo") is not None else col("active")),
            abacate_product_id=col("abacate_product_id") or col("abacate_product_id"),
        )
