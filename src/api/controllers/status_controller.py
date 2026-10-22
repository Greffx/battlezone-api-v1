"""
@module: status_controller
"""
from http import HTTPStatus

from fastapi import APIRouter, Response

status_controller = APIRouter()


@status_controller.get("/status")
def get_status():
    """
    Method just for testing purposes

    Returns:
        str: Ok
    """
    return Response(status_code=HTTPStatus.OK, content="Ok")
