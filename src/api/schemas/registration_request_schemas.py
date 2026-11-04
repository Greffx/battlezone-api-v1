"""
@module: registration request schemas
"""

from pydantic import Field, field_validator

from api.schemas.common_schemas import ApiModel
from application.domain.enums.registration_status import RegistrationStatus

# The two moves the organizer has over a registration. The rest of the
# lifecycle belongs to the player, so asking for it is a malformed request.
ORGANIZER_STATUSES = (RegistrationStatus.CHECKED_IN, RegistrationStatus.CANCELLED)

# A batch is a screen full of names, not an import. The organizer list is one
# tournament, and the largest field the platform allows is nowhere near this,
# so the cap only stops a single request from asking the database to write an
# unbounded number of rows in one transaction.
MAX_BATCH_CHECK_IN = 200


class RegistrationCreateRequest(ApiModel):
    """Body of the sign-up. It is optional: it only matters when the sign-up lands in the queue."""

    accept_waitlist_rules: bool = False


class RegistrationUpdateRequest(ApiModel):
    """Body used by the organizer to check a player in or to remove one."""

    status: RegistrationStatus

    @field_validator("status")
    @classmethod
    def manageable_status(cls, value: RegistrationStatus) -> RegistrationStatus:
        """Refuse a status the organizer is not the one to set."""
        if value not in ORGANIZER_STATUSES:
            raise ValueError(
                f"The status must be one of {", ".join(ORGANIZER_STATUSES)}."
            )

        return value


class RegistrationBatchCheckInRequest(ApiModel):
    """Body used by the organizer to check a whole selection of players in.

    One field, the registrations the screen has ticked:
    `{"registrationIds": [12, 13, 14]}`. There is no status here, unlike the
    single-registration body: this route does one thing, and removing players
    one by one is what the other one is for.
    """

    registration_ids: list[int] = Field(min_length=1, max_length=MAX_BATCH_CHECK_IN)

    @field_validator("registration_ids")
    @classmethod
    def positive_ids(cls, value: list[int]) -> list[int]:
        """Refuse an id no registration could ever have."""
        if any(registration_id <= 0 for registration_id in value):
            raise ValueError("A registration id must be a positive number.")

        return value
