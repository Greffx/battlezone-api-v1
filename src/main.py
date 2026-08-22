import logging

from fastapi import FastAPI

from api.controllers.status_controller import status_controller

logger = logging.getLogger(__name__)
app = FastAPI()
app.include_router(status_controller)
