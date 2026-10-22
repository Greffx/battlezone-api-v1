"""
@module unit.unit_support

Base classes shared by the unit tests.

They hold the arrangement that every test of a layer repeats word for word —
a client and a signed-in account for a controller, a connection and the cursor
it hands out for a repository — so that a test file shows what it is actually
testing and nothing else.
"""

from unittest import TestCase
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from main import app


class ApiTestCase(TestCase):
    """A controller test: a client, a signed-in account, and no leftovers.

    `overrides` is what the class puts in `app.dependency_overrides`, normally
    one guard answering one account; a class that only drives public routes
    leaves it empty.

    Clearing the overrides is registered as a cleanup instead of living in a
    `tearDown`, because `app` is a module-level singleton shared by every test
    file: an override that survives a class signs the next one in as somebody
    else, and that failure lands in a file which never asked for a token. A
    cleanup still runs when a subclass adds a `tearDown` of its own, and when
    the `setUp` of a subclass raises halfway through.
    """

    overrides: dict = {}

    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides.update(self.overrides)
        self.addCleanup(app.dependency_overrides.clear)


class RepositoryTestCase(TestCase):
    """A repository test: a mocked connection and the cursor it hands out.

    Every repository takes its connection through the constructor, asks it for
    a cursor inside a `with`, and reads rows off that cursor. `self._cursor_mock`
    is the one the code under test will get, and `self._conn_mock` is there for
    the assertions about `commit` and `rollback`.

    `repository` names the class under test, so the common case needs no
    `setUp` at all; a class that has to prime the cursor, or to build more than
    the repository, writes a `setUp` that calls `super().setUp()` first.
    """

    repository = None

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock

        if self.repository is not None:
            self.sut = self.repository(connection=self._conn_mock)

    def _executed(self, query: str) -> list:
        """The parameters of every call the cursor got for one query.

        Args:
            query (str): the SQL constant the call was made with
        Returns:
            list: one parameter dict per call, in order
        """
        return [
            call.args[1]
            for call in self._cursor_mock.execute.call_args_list
            if call.args[0] == query
        ]

    def _queries(self) -> list:
        """Every query the cursor was given, in order.

        Returns:
            list: the SQL of each call, in order
        """
        return [call.args[0] for call in self._cursor_mock.execute.call_args_list]
