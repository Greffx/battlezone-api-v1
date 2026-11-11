"""
@module: test_run_migrations
"""

import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

from infrastructure.db.migrations import run_migrations

# `_build_properties` is the private step these tests check on its own, on purpose.
# pylint: disable=protected-access


class TestRunMigrations(TestCase):
    """Test run_migrations helpers"""

    @patch("infrastructure.db.migrations.run_migrations.ApiConfig")
    def test_build_properties_creates_temp_file(self, api_config):
        """The generated liquibase properties file is created in a writable temp directory"""
        api_config.db_password.return_value = "secret"
        api_config.db_host.return_value = "localhost"
        api_config.db_port.return_value = "5432"
        api_config.db_name.return_value = "battlezone"
        api_config.db_user.return_value = "postgres"

        generated_file = run_migrations._build_properties()
        self.addCleanup(lambda: os.path.exists(generated_file) and os.remove(generated_file))

        self.assertTrue(generated_file.startswith(tempfile.gettempdir()))
        self.assertTrue(os.path.isfile(generated_file))

    @patch("infrastructure.db.migrations.run_migrations.ApiConfig")
    def test_build_properties_without_password_raises_system_exit(self, api_config):
        """Missing DB password aborts migration execution"""
        api_config.db_password.return_value = None

        with self.assertRaises(SystemExit):
            run_migrations._build_properties()
