"""
@module: task scheduler interface
"""

from typing import Any, Callable, Protocol


class TaskScheduler(Protocol):
    """Something able to run work after the response was already sent.

    The BackgroundTasks object of FastAPI satisfies it by shape, so a
    controller hands its own over and the services stay unaware of HTTP.
    """

    def add_task(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        """Queue work to run once the response is out

        Args:
            func (Callable[..., Any]): work to run
            *args (Any): positional arguments of the call
            **kwargs (Any): keyword arguments of the call
        """
