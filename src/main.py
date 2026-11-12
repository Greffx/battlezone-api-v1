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
from starlette.datastructures import Headers, MutableHeaders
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
from application.services.public_image_storage import MAX_BYTES
from logging_config import AccessLogQueryFilter
# from logging_config import setup_logging
from utils.exceptions.common_exceptions import BaseApiException, PayloadTooLargeException
from utils.sql_db_utils import request_connection

# setup_logging()
logging.getLogger("uvicorn.access").addFilter(AccessLogQueryFilter())

# One connection per request, opened before any route guard (the app comes first in the chain).
# It must stay async: a sync dependency runs on a thread with a copy of the context.
app = FastAPI(redirect_slashes=False, dependencies=[Depends(request_connection)])

logger = logging.getLogger(__name__)

# The biggest body the API takes: a picture of 2 MB and the form around it. Nothing else it
# receives comes near it (the longest is a decklist of a few hundred cards).
MAX_REQUEST_BYTES = MAX_BYTES + 1024 * 1024


class BodyTooLarge(Exception):
    """The body that arrives is bigger than `MAX_REQUEST_BYTES`."""


class BodyLimitMiddleware:
    """Refuse a body that is too large before anything reads it, and so before the login.

    A body that says so in `Content-Length` is refused without a byte of it being read; one that
    does not (chunked) is cut at the limit. Without it a request of 300 MB is received whole and
    answered 401 at the end.
    """

    def __init__(self, inner, limit: int = MAX_REQUEST_BYTES):
        self._inner = inner
        self._limit = limit

    @staticmethod
    async def _refuse(scope, receive, send):
        refusal = PayloadTooLargeException("The request is too large.", reason="too_large")

        await JSONResponse(
            status_code=refusal.status_code,
            content=BaseResponse.from_exception(refusal).model_dump(
                by_alias=True, exclude_none=True
            ),
        )(scope, receive, send)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self._inner(scope, receive, send)
            return

        declared = Headers(scope=scope).get("content-length", "0")

        if declared.isdigit() and int(declared) > self._limit:
            await self._refuse(scope, receive, send)
            return

        received = 0
        refused = False
        started = False

        async def limited_receive():
            nonlocal received, refused
            message = await receive()

            if message["type"] == "http.request":
                received += len(message.get("body", b""))

                if received > self._limit:
                    refused = True
                    raise BodyTooLarge()

            return message

        async def guarded_send(message):
            # The application turns the failure of reading the body into its own answer (a 400
            # when it is parsing it): the refusal takes its place, and the rest is dropped.
            nonlocal started

            if refused:
                if not started:
                    started = True
                    await self._refuse(scope, receive, send)

                return

            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self._inner(scope, limited_receive, guarded_send)
        except BodyTooLarge:
            if not started:
                await self._refuse(scope, receive, send)


# Inside the CORS and the nosniff, so that the refusal carries their headers.
app.add_middleware(BodyLimitMiddleware)
# todo: liberar algumas coisas
app.add_middleware(
    CORSMiddleware,
    # The Vercel link stays while the own domain (BP-79) settles in.
    allow_origins=[
        "https://battlezone.net.br",
        "https://www.battlezone.net.br",
        "https://battlezone-bay.vercel.app",
    ],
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
