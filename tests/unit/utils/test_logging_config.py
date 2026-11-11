"""
@module: test_logging_config
"""

import importlib
import logging
from unittest import TestCase

from uvicorn.logging import AccessFormatter

from logging_config import AccessLogQueryFilter


class TestAccessLogQueryFilter(TestCase):
    """Real Uvicorn records must retain useful context without bearer credentials."""

    def setUp(self):
        importlib.import_module("main")

    def test_app_installs_filter_before_access_records_are_emitted(self):
        """The normal main:app entrypoint protects all access-log handlers."""
        self.assertTrue(any(
            isinstance(item, AccessLogQueryFilter)
            for item in logging.getLogger("uvicorn.access").filters
        ))

    def test_callbacks_and_old_signup_queries_never_log_canary_credentials(self):
        """Raw, repeated and encoded parameters are all removed before formatting."""
        targets = (
            "/auth/google/callback?code=code-canary&state=state-canary",
            "/auth/discord/callback?state=state-canary&code=code-canary&code=other",
            "/auth/social/signup?ticket=ticket-canary",
            "/prefix/auth/google/callback?%63ode=code-canary&state=state-canary",
        )
        logger = logging.getLogger("uvicorn.access")
        formatter = AccessFormatter("%(request_line)s %(status_code)s", use_colors=False)

        for target in targets:
            with self.subTest(target=target), self.assertLogs(logger, logging.INFO) as logs:
                logger.info('%s - "%s %s HTTP/%s" %d',
                            "127.0.0.1:1234", "GET", target, "1.1", 302)
            line = formatter.format(logs.records[0])
            path = target.split("?", 1)[0]
            self.assertEqual(line, f"GET {path} HTTP/1.1 302 Found")
            for credential in ("code-canary", "state-canary", "ticket-canary"):
                self.assertNotIn(credential, line)
                self.assertNotIn(credential, repr(logs.records[0].args))

    def test_request_without_query_keeps_its_path_and_status(self):
        """Safe records still show the method, path, protocol and status."""
        record = logging.LogRecord(
            "uvicorn.access", logging.INFO, __file__, 0,
            '%s - "%s %s HTTP/%s" %d', ("local", "POST", "/auth/social/signup", "1.1", 201),
            None,
        )

        self.assertTrue(AccessLogQueryFilter().filter(record))
        self.assertEqual(record.getMessage(), 'local - "POST /auth/social/signup HTTP/1.1" 201')

    def test_non_access_diagnostic_is_not_broken(self):
        """A diagnostic with a different argument shape still formats correctly."""
        record = logging.LogRecord(
            "uvicorn.access", logging.WARNING, __file__, 0, "Diagnostic: %s", ("safe",), None
        )

        self.assertTrue(AccessLogQueryFilter().filter(record))
        self.assertEqual(record.getMessage(), "Diagnostic: safe")
