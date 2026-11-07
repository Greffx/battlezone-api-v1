"""
@module: entrypoint
"""

import json
import logging
from http import HTTPStatus

from fastapi import Depends, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.middleware.cors import CORSMiddleware
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse, Response

from api.controllers.auth_controller import auth_controller
from api.controllers.card_controller import card_controller
from api.controllers.company_controller import company_controller
from api.controllers.organizer_controller import organizer_controller
from api.controllers.achievement_controller import achievement_controller
from api.controllers.address_controller import address_controller
from api.controllers.mercado_pago_oauth_controller import mercado_pago_oauth_controller
from api.controllers.notification_controller import notification_controller
from api.controllers.organizer_audit_controller import organizer_audit_controller
from api.controllers.organizer_company_controller import organizer_company_controller
from api.controllers.organizer_registration_controller import (
    organizer_registration_controller,
)
from api.controllers.organizer_tournament_controller import organizer_tournament_controller
from api.controllers.plan_controller import plan_controller
from api.controllers.customization_controller import customization_controller
from api.controllers.player_controller import player_controller
from api.controllers.player_customization_controller import player_customization_controller
from api.controllers.registration_controller import registration_controller
from api.controllers.saved_decklist_controller import saved_decklist_controller
from api.controllers.social_auth_controller import social_auth_controller
from api.controllers.status_controller import status_controller
from api.controllers.subscriptions_controller import subscriptions_controller
from api.controllers.tournament_controller import tournament_controller
from api.controllers.user_controller import user_controller
from api.schemas.common_schemas import BaseResponse
from api.webhooks.mercado_pago_webhooks import mercado_pago_webhook
from logging_config import AccessLogQueryFilter
# from logging_config import setup_logging
from utils.exceptions.common_exceptions import BaseApiException
from utils.sql_db_utils import request_connection

# setup_logging()
logging.getLogger("uvicorn.access").addFilter(AccessLogQueryFilter())

# One connection per request, opened before any route guard (the app comes first in the chain).
# It must stay async: a sync dependency runs on a thread with a copy of the context.
app = FastAPI(redirect_slashes=False, dependencies=[Depends(request_connection)])

logger = logging.getLogger(__name__)

# todo: liberar algumas coisas
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://battlezone-bay.vercel.app"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class NoSniffMiddleware:
    """Tell the browser to trust the declared type of every response, never guess it.

    An uploaded image is served as the type its extension says: without this, an old
    browser could read a file that only pretends to be a picture as a page.
    """

    def __init__(self, inner):
        self._inner = inner

    async def __call__(self, scope, receive, send):
        async def send_with_header(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Content-Type-Options"] = "nosniff"
            await send(message)

        await self._inner(scope, receive, send_with_header)


app.add_middleware(NoSniffMiddleware)
app.include_router(status_controller)
app.include_router(user_controller)
app.include_router(auth_controller)
app.include_router(social_auth_controller)
app.include_router(organizer_controller)
app.include_router(company_controller)
app.include_router(address_controller)
app.include_router(plan_controller)
app.include_router(subscriptions_controller)
app.include_router(tournament_controller)
app.include_router(organizer_tournament_controller)
app.include_router(organizer_company_controller)
app.include_router(organizer_audit_controller)
app.include_router(registration_controller)
app.include_router(saved_decklist_controller)
app.include_router(customization_controller)
app.include_router(player_customization_controller)
app.include_router(player_controller)
app.include_router(achievement_controller)
app.include_router(organizer_registration_controller)
app.include_router(notification_controller)
app.include_router(card_controller)
app.include_router(mercado_pago_webhook)
app.include_router(mercado_pago_oauth_controller)


@app.exception_handler(Exception)
def general_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """General exception handler"""
    logger.error("An error occurred: %s on %s", exc, request.method)
    return JSONResponse(
        status_code=exc.status_code if hasattr(exc, "status_code") else 500,
        content=BaseResponse.from_code(
            HTTPStatus.INTERNAL_SERVER_ERROR, "Internal error"
        ).model_dump(by_alias=True),
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> Response:
    """The 422 of FastAPI, written in ASCII when it cannot be written in UTF-8

    The refusal echoes the value refused, and a lone surrogate (`\\ud800`) in a
    body cannot be encoded as UTF-8: the answer would turn into a 500.
    Escaped, it is the same JSON.
    """
    try:
        return await request_validation_exception_handler(request, exc)
    except UnicodeEncodeError:
        return Response(
            json.dumps({"detail": jsonable_encoder(exc.errors())}),
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            media_type="application/json",
        )


@app.exception_handler(BaseApiException)
def api_exception_handler(request: Request, exc: BaseApiException) -> JSONResponse:
    """API exception handler"""
    logger.error("An error occurred: %s on %s", exc, request.method)
    return JSONResponse(
        status_code=exc.status_code,
        # exclude_none keeps the two new optional fields of result_data —
        # `reason` and `details` — out of the refusals that do not set them,
        # so every error answered before they existed looks exactly as it did.
        content=BaseResponse.from_exception(exc).model_dump(
            by_alias=True, exclude_none=True
        ),
    )
