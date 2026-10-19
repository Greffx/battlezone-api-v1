"""
@module: registration request schemas
"""

from pydantic import field_validator

from api.schemas.common_schemas import ApiModel
from application.domain.enums.registration_status import RegistrationStatus

# The two moves the organizer has over a registration. The rest of the
# lifecycle belongs to the player, so asking for it is a malformed request.
ORGANIZER_STATUSES = (RegistrationStatus.CHECKED_IN, RegistrationStatus.CANCELLED)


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
