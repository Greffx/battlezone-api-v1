"""
@module: entrypoint
"""

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware
from logging_config import setup_logging
from exception_handlers import register_exception_handlers


from api.controllers.status_controller import status_controller
setup_logging()

app = FastAPI()
register_exception_handlers(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(status_controller)
