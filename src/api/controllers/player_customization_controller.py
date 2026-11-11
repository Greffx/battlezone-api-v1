"""
@module: player_customization_controller
"""

from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, Depends, File, Header, Response, UploadFile

from api.mappers import customization_mapper
from api.schemas.customization_request_schemas import CustomizationUpdateRequest
from api.schemas.customization_response_schemas import MyCustomizationResponse
from api.validation.user_auth import get_current_user
from application.domain.models.user import User
from application.services.customization_service import CustomizationService
from application.services.player_avatar_service import PlayerAvatarService
from application.services.public_image_storage import MAX_BYTES
from utils.image_response import image_response

# Included before player_controller, whose `/{player_id}` would otherwise be tried first.
player_customization_controller = APIRouter(prefix="/players", tags=["customization"])


@player_customization_controller.get("/me/customization", response_model=MyCustomizationResponse)
def get_my_customization(user: User = Depends(get_current_user)) -> MyCustomizationResponse:
    """Read everything the screen to edit the profile uses

    Who has no player row yet receives the defaults, and no row is created.

    Args:
        user (User): logged-in user, resolved from the bearer token
    Returns:
        MyCustomizationResponse: the player, what is equipped, the settings and the possessions
    Raises:
        NotFoundException: 404 when the account is an organizer
    """
    service = CustomizationService()

    return customization_mapper.to_my_response(service.get_my_customization(user))


@player_customization_controller.patch(
    "/me/customization", response_model=MyCustomizationResponse
)
def update_my_customization(
    body: CustomizationUpdateRequest, user: User = Depends(get_current_user)
) -> MyCustomizationResponse:
    """Save the fields sent of the profile; the others are left as they are

    Args:
        body (CustomizationUpdateRequest): partial body
        user (User): logged-in user, resolved from the bearer token
    Returns:
        MyCustomizationResponse: the same body as the GET, after the save
    Raises:
        ForbiddenException: 403 when the account is an organizer
        NotFoundException: 404 when a possession or the decklist is not the player's own
        UnprocessableException: 422 `wrong_kind`, `too_many_emblems`, `duplicate_emblems`
            or `invalid_showcases`
    """
    service = CustomizationService()

    return customization_mapper.to_my_response(
        service.update_my_customization(user, customization_mapper.to_changes(body))
    )


@player_customization_controller.put("/me/avatar", status_code=HTTPStatus.NO_CONTENT)
def put_my_avatar(
    file: UploadFile = File(...), user: User = Depends(get_current_user)
) -> Response:
    """Replace the photo of the logged-in player with the one already cropped by the screen

    Args:
        file (UploadFile): jpeg, png or webp, up to 2 MB, with the bytes of its type
        user (User): logged-in user, resolved from the bearer token
    Returns:
        Response: empty 204 response
    Raises:
        PayloadTooLargeException: 413 `too_large`
        UnsupportedMediaTypeException: 415 `invalid_format`
        UnprocessableException: 422 `unsafe_image` when the photo looks like adult content
        ExternalServiceException: 503 `moderation_unavailable` when the check is down
        ForbiddenException: 403 when the account is an organizer
    """
    # One byte past the limit is enough to know the file is too large without reading the rest.
    PlayerAvatarService().save(
        user, content=file.file.read(MAX_BYTES + 1), content_type=file.content_type or ""
    )

    return Response(status_code=HTTPStatus.NO_CONTENT)


@player_customization_controller.delete("/me/avatar", status_code=HTTPStatus.NO_CONTENT)
def delete_my_avatar(user: User = Depends(get_current_user)) -> Response:
    """Remove the photo of the logged-in player, also when there was none

    Args:
        user (User): logged-in user, resolved from the bearer token
    Returns:
        Response: empty 204 response
    Raises:
        ForbiddenException: 403 when the account is an organizer
    """
    PlayerAvatarService().delete(user)

    return Response(status_code=HTTPStatus.NO_CONTENT)


@player_customization_controller.get("/{player_id}/avatar")
def get_player_avatar(
    player_id: int, if_none_match: Optional[str] = Header(default=None)
) -> Response:
    """Read the photo of a player. Open to anyone, like the public profile

    Args:
        player_id (int): player id
        if_none_match (Optional[str]): the tag of the photo the client already has
    Returns:
        Response: the image streamed from the open file, or 304 when the client has this one
    Raises:
        NotFoundException: 404 when the player does not exist or has no photo
    """
    handle, media_type = PlayerAvatarService().read(player_id)

    return image_response(handle, media_type, if_none_match)
