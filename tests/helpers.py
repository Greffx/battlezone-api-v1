"""Helpers shared by the unit and e2e suites."""
import json
import warnings
from pathlib import Path
from unittest.mock import MagicMock


def load_directory(directory: str) -> dict:
    fixtures = {}

    for path_file in Path(directory).rglob("*.json"):

        with open(path_file, "r", encoding="utf-8") as f:
            try:
                data = json.load(f)
                if isinstance(data, dict):
                    for key in data:
                        if key in fixtures:
                            warnings.warn(f"Duplicated key '{key}' find on file {path_file}")
                    fixtures.update(data)
            except json.JSONDecodeError:
                print(f"Error when reading {path_file}: Invalid Json")

    return fixtures


def service_mock(service_cls, **answers):
    """Stand up the instance a patched service class will hand the controller.

    A controller builds its service inside the handler (`service = XService()`),
    so a test that patches the class has to say what the instance answers. That
    is three lines every time — build the mock, set the answers, hand it to the
    class — and the only part that differs is the answers.

    An exception is what the method raises and anything else is what it
    returns, because a controller test only ever asks one of those two
    questions of a service.

    Args:
        service_cls (MagicMock): the patched service class
        **answers: one entry per method of the service; an exception instance
            becomes its `side_effect`, any other value its `return_value`
    Returns:
        MagicMock: the instance the controller under test will get
    """
    service = MagicMock()

    for method, answer in answers.items():
        if isinstance(answer, type) and issubclass(answer, BaseException):
            # The class, not an instance: it would fall through to
            # `return_value` and the method would hand the exception back
            # instead of raising it, which reads as a passing test.
            raise TypeError(
                f"{method}: pass the exception instance, not {answer.__name__}"
            )

        if isinstance(answer, BaseException):
            getattr(service, method).side_effect = answer
        else:
            getattr(service, method).return_value = answer

    service_cls.return_value = service

    return service
