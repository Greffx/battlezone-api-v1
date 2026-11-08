"""
@module: conftest of the unit tests
"""

import faulthandler
import sys

import pytest
from _pytest.faulthandler import fault_handler_stderr_fd_key

# A test that waits for a thread or a lock that never comes ends the run with the stack of every
# thread instead of freezing it: `pytest-timeout` is not a dependency of the project.
HANG_SECONDS = 120


@pytest.fixture(autouse=True)
def dump_the_stacks_and_exit_when_a_test_hangs(request):
    """Arm the watchdog of the standard library for each test and disarm it at its end.

    The dump goes to the stderr that pytest saved before it captured the output of the tests: the
    capture would swallow it and the run would end without a word.
    """
    stderr = request.config.stash.get(fault_handler_stderr_fd_key, sys.__stderr__)
    faulthandler.dump_traceback_later(HANG_SECONDS, exit=True, file=stderr)

    yield

    faulthandler.cancel_dump_traceback_later()
