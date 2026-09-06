"""
@module: user_controller
"""
from fastapi import APIRouter

user_controller = APIRouter()


@user_controller.post("/user")
def post_user():
    pass
