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

@status_controller.get("/test")
def get_test():
    """
    Method just for testing purposes

    Returns:
        str: test
    """
    return "test"

@status_controller.get("/erro")
async def testar_erro():
    """Endpoint de teste: dispara um erro proposital para validar o logging."""
    raise RuntimeError("Teste de logging — erro proposital")
