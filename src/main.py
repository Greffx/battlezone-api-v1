"""
@module: entrypoint
"""

from fastapi import FastAPI

from api.controllers.status_controller import status_controller
app = FastAPI()
app.include_router(status_controller)
