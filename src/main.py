"""
@module: entrypoint
"""

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from api.controllers.status_controller import status_controller
from api.controllers.user_controller import user_controller

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(status_controller)
app.include_router(user_controller)
