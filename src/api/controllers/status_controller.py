from fastapi import APIRouter

status_controller = APIRouter()


@status_controller.get("/status")
def get_status():
    return "Ok"
