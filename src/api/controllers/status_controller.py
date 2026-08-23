"""
@module: status_controller
"""
from fastapi import APIRouter

status_controller = APIRouter()


@status_controller.get("/status")
def get_status():
    """
    Method just for testing purposes

    Returns:
        str: Ok
    """
    return "Ok"
