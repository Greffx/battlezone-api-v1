"""
@module: test_sql_db_utils
"""

import contextvars
import inspect
import threading
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import MagicMock, patch

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI
from fastapi.testclient import TestClient

from main import app
from utils.sql_db_utils import DbUtils, _shared, _SharedConnection, request_connection

OPEN = "utils.sql_db_utils.psycopg2.connect"


def _fresh_connection(*_, **__) -> MagicMock:
    """A connection of its own each time, as the driver gives."""
    return MagicMock()


class TestSharedConnection(TestCase):
    """One connection for everything built inside a scope, given back at its end"""

    def test_outside_a_scope_every_call_connects_on_its_own(self):
        """Jobs, scripts and the tests keep the behaviour they had"""
        with patch(OPEN, side_effect=_fresh_connection) as connect:
            first = DbUtils.connect()
            second = DbUtils.connect()

        self.assertIsNot(first, second)
        self.assertEqual(connect.call_count, 2)

    def test_inside_a_scope_every_call_gets_the_same_connection_opened_once(self):
        """Twenty repositories, one connection; and none at all until one is asked for"""
        with patch(OPEN, side_effect=_fresh_connection) as connect:
            with DbUtils.shared():
                connect.assert_not_called()
                connections = [DbUtils.connect() for _ in range(20)]

        self.assertEqual(connect.call_count, 1)
        self.assertEqual(len({id(connection) for connection in connections}), 1)

    def test_the_connection_is_closed_at_the_end_of_the_scope(self):
        """Given back, and only then"""
        with patch(OPEN, side_effect=_fresh_connection):
            with DbUtils.shared():
                connection = DbUtils.connect()
                connection.close.assert_not_called()

        connection.close.assert_called_once()

    def test_the_connection_is_closed_when_the_request_fails(self):
        """An error inside the scope still gives it back, and the error goes on"""
        with patch(OPEN, side_effect=_fresh_connection):
            with self.assertRaises(RuntimeError):
                with DbUtils.shared():
                    connection = DbUtils.connect()
                    raise RuntimeError("boom")

        connection.close.assert_called_once()

    def test_a_scope_that_never_asked_for_a_connection_opens_none(self):
        """A route that touches no database costs nothing"""
        with patch(OPEN, side_effect=_fresh_connection) as connect:
            with DbUtils.shared():
                pass

        connect.assert_not_called()

    def test_after_the_scope_a_late_caller_connects_alone(self):
        """A task that outlives the scope does not receive the closed connection"""
        with patch(OPEN, side_effect=_fresh_connection):
            with DbUtils.shared():
                inside = DbUtils.connect()

            late = DbUtils.connect()

        self.assertIsNot(late, inside)
        late.close.assert_not_called()

    def test_a_scope_that_ended_hands_out_nothing_even_to_a_context_that_outlived_it(self):
        """A background task keeps the context it was created in: the scope in it is closed,
        so it connects on its own instead of receiving the closed connection"""
        with patch(OPEN, side_effect=_fresh_connection) as connect:
            with DbUtils.shared():
                inside = DbUtils.connect()
                outlived = contextvars.copy_context()

            late = outlived.run(DbUtils.connect)

        self.assertIsNot(late, inside)
        self.assertEqual(connect.call_count, 2)
        inside.close.assert_called_once()
        late.close.assert_not_called()

    def test_a_closed_scope_answers_none_and_opens_nothing(self):
        """The flag is set by close and read by get"""
        with patch(OPEN, side_effect=_fresh_connection) as connect:
            scope = _SharedConnection()
            scope.get()
            scope.close()

            self.assertIsNone(scope.get())

        self.assertEqual(connect.call_count, 1)

    def test_closing_a_scope_commits_nothing(self):
        """What a failed request left in the transaction is thrown away by the close, never saved"""
        with patch(OPEN, side_effect=_fresh_connection):
            with self.assertRaises(RuntimeError):
                with DbUtils.shared():
                    connection = DbUtils.connect()
                    raise RuntimeError("boom")

        connection.commit.assert_not_called()
        connection.close.assert_called_once()

    def test_two_scopes_do_not_share(self):
        """Another request has its own connection"""
        with patch(OPEN, side_effect=_fresh_connection):
            with DbUtils.shared():
                first = DbUtils.connect()
            with DbUtils.shared():
                second = DbUtils.connect()

        self.assertIsNot(first, second)

    def test_a_scope_inside_a_scope_uses_the_same_connection_and_does_not_close_it(self):
        """The webhook opens its own scope inside the one of the request: one connection,
        still open when the inner block ends, closed once by the outer one"""
        with patch(OPEN, side_effect=_fresh_connection) as connect:
            with DbUtils.shared():
                outer = DbUtils.connect()

                with DbUtils.shared():
                    inner = DbUtils.connect()

                outer.close.assert_not_called()
                after = DbUtils.connect()

        self.assertIs(inner, outer)
        self.assertIs(after, outer)
        self.assertEqual(connect.call_count, 1)
        outer.close.assert_called_once()

    def test_an_inner_scope_that_fails_leaves_the_outer_connection_open(self):
        """The error goes on, the connection is the request's to return"""
        with patch(OPEN, side_effect=_fresh_connection):
            with DbUtils.shared():
                with self.assertRaises(RuntimeError):
                    with DbUtils.shared():
                        connection = DbUtils.connect()
                        raise RuntimeError("boom")

                connection.close.assert_not_called()

        connection.close.assert_called_once()

    def test_threads_of_the_same_scope_share_it_and_a_thread_outside_does_not(self):
        """The context travels with the work of the request, not with the whole process"""
        seen = {}

        def ask(name):
            seen[name] = DbUtils.connect()

        with patch(OPEN, side_effect=_fresh_connection):
            with DbUtils.shared():
                mine = DbUtils.connect()
                outside = threading.Thread(daemon=True, target=ask, args=("outside",))
                outside.start()
                outside.join(timeout=20)
                self.assertFalse(outside.is_alive())

        self.assertIsNot(seen["outside"], mine)


class TestRequestConnection(IsolatedAsyncioTestCase):
    """The dependency of the routes"""

    async def test_the_dependency_gives_the_connection_back_after_the_request(self):
        """Opened lazily inside, closed on exit"""
        generator = request_connection()

        with patch(OPEN, side_effect=_fresh_connection):
            await anext(generator)
            connection = DbUtils.connect()
            connection.close.assert_not_called()

            with self.assertRaises(StopAsyncIteration):
                await anext(generator)

        connection.close.assert_called_once()


    async def test_a_request_that_inherits_the_scope_of_the_one_before_opens_its_own(self):
        """The next request of a keep-alive connection starts inside the context of the previous"""
        inherited = _SharedConnection()
        reset = _shared.set(inherited)
        generator = request_connection()

        try:
            with patch(OPEN, side_effect=_fresh_connection):
                await anext(generator)
                mine = DbUtils.connect()
                inherited.close()

                mine.close.assert_not_called()

                with self.assertRaises(StopAsyncIteration):
                    await anext(generator)

            self.assertIs(_shared.get(), inherited)
            mine.close.assert_called_once()
        finally:
            _shared.reset(reset)


class TestRoutesShareTheConnection(TestCase):
    """Which routes build everything on the one connection of the request"""

    def test_the_app_carries_the_dependency(self):
        """One place, for every route of the app, public or not"""
        self.assertEqual([d.dependency for d in app.router.dependencies], [request_connection])

    def test_a_guard_of_a_router_runs_inside_the_scope_of_the_app(self):
        """The dependency of the app comes before the ones of the router, so the guard
        that reads the user shares the connection of the request"""
        app_like = FastAPI(dependencies=[Depends(request_connection)])
        guard_saw = []
        router = APIRouter()

        def guard():
            guard_saw.append(DbUtils.connect())

        @router.get("/x", dependencies=[Depends(guard)])
        def route():
            guard_saw.append(DbUtils.connect())

            return {}

        app_like.include_router(router)

        with patch(OPEN, side_effect=_fresh_connection) as connect:
            response = TestClient(app_like).get("/x")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(connect.call_count, 1)
        self.assertIs(guard_saw[0], guard_saw[1])

    def test_the_dependency_is_async_so_the_scope_reaches_the_sync_routes(self):
        """A sync dependency would run on a thread with a copy of the context, and the scope
        it opened would die with the copy"""
        self.assertTrue(inspect.isasyncgenfunction(request_connection))

    def test_one_connection_serves_the_route_and_the_task_after_the_response(self):
        """A real app: the dependency, a sync route and a background task all get the same
        connection, and it is closed once the task is done, not before"""
        seen = []
        api = FastAPI()

        def task():
            seen.append(("task", DbUtils.connect()))

        @api.get("/x", dependencies=[Depends(request_connection)])
        def route(tasks: BackgroundTasks):
            seen.append(("route", DbUtils.connect()))
            tasks.add_task(task)

            return {}

        with patch(OPEN, side_effect=_fresh_connection) as connect:
            response = TestClient(api).get("/x")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(connect.call_count, 1)
        self.assertIs(seen[0][1], seen[1][1])
        seen[0][1].close.assert_called_once()

    def test_the_connection_goes_back_when_the_route_raises(self):
        """An unhandled error is still a connection returned"""
        api = FastAPI()
        taken = []

        @api.get("/boom", dependencies=[Depends(request_connection)])
        def boom():
            taken.append(DbUtils.connect())
            raise RuntimeError("boom")

        with patch(OPEN, side_effect=_fresh_connection):
            response = TestClient(api, raise_server_exceptions=False).get("/boom")

        self.assertEqual(response.status_code, 500)
        taken[0].close.assert_called_once()
