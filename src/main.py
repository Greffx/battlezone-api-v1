"""
@module: entrypoint
"""

import logging
from http import HTTPStatus

from fastapi import FastAPI, Request
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse

from api.controllers.auth_controller import auth_controller
from api.controllers.company_controller import company_controller
from api.controllers.organizer_controller import organizer_controller
from api.controllers.address_controller import address_controller
from api.controllers.notification_controller import notification_controller
from api.controllers.organizer_registration_controller import (
    organizer_registration_controller,
)
from api.controllers.organizer_tournament_controller import organizer_tournament_controller
from api.controllers.plan_controller import plan_controller
from api.controllers.player_controller import player_controller
from api.controllers.registration_controller import registration_controller
from api.controllers.status_controller import status_controller
from api.controllers.subscriptions_controller import subscriptions_controller
from api.controllers.tournament_controller import tournament_controller
from api.controllers.user_controller import user_controller
from api.schemas.common_schemas import BaseResponse
from api.webhooks.abacate_pay_webhooks import abacate_pay_webhook
# from logging_config import setup_logging
from utils.exceptions.common_exceptions import BaseApiException

# setup_logging()

app = FastAPI()

logger = logging.getLogger(__name__)

# todo: liberar algumas coisas
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://battlezone-bay.vercel.app", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(status_controller)
app.include_router(user_controller)
app.include_router(auth_controller)
app.include_router(organizer_controller)
app.include_router(company_controller)
app.include_router(address_controller)
app.include_router(plan_controller)
app.include_router(subscriptions_controller)
app.include_router(tournament_controller)
app.include_router(organizer_tournament_controller)
app.include_router(registration_controller)
app.include_router(player_controller)
app.include_router(organizer_registration_controller)
app.include_router(notification_controller)
app.include_router(abacate_pay_webhook)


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


@app.exception_handler(BaseApiException)
def api_exception_handler(request: Request, exc: BaseApiException) -> JSONResponse:
    """API exception handler"""
    logger.error("An error occurred: %s on %s", exc, request.method)
    return JSONResponse(
        status_code=exc.status_code,
        content=BaseResponse.from_exception(exc).model_dump(by_alias=True),
    )
