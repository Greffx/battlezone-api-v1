"""
@module: store credit request schemas
"""

from typing import Optional

from pydantic import Field, field_validator

from api.schemas.common_schemas import ApiModel, refuse_offensive_text
from application.domain.enums.store_credit_reason import StoreCreditReason


class StoreCreditEntryRequest(ApiModel):
    """A movement the organizer keys in at the counter.

    `amountCents` is signed, which is the whole of the direction: positive
    grants credit, negative consumes it. There is no separate "kind" field and
    no reason that implies a sign, so the one number says what happens and a
    report can add the column up without knowing what five words mean.

    `reason` only accepts the three reasons a person keys in. The three
    tournament ones belong to the transactions that start and close a
    tournament, and the refusal of those comes from the service with a sentence saying so,
    rather than from a 422 that only names the enum.
    """

    amount_cents: int
    reason: StoreCreditReason
    # Mandatory for `manual` and `adjustment`, which is a rule about the
    # reason and therefore enforced in the service, where the reason means
    # something. Here it is only trimmed and length-checked.
    note: Optional[str] = Field(default=None, max_length=255)

    @field_validator("note")
    @classmethod
    def strip_note(cls, value: Optional[str]) -> Optional[str]:
        """Trim the note, and treat a blank one as no note at all.

        Args:
            value (Optional[str]): note as it arrived
        Returns:
            Optional[str]: trimmed note, or None when nothing was typed
        Raises:
            PydanticCustomError: `offensive_name`, the player reads the note
        """
        if value is None:
            return None

        return refuse_offensive_text(value).strip() or None
