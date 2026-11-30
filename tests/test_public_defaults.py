"""Public build: a fresh install has no workplace defaults (empty Jira address, no project rules)."""
import unittest

from tests import helpers

from preflight import config


class PublicDefaults(unittest.TestCase):
    def setUp(self):
        helpers.reset()

    def test_fresh_install_has_no_company_defaults(self):
        j = config.load()["jira"]
        self.assertEqual((j["base_url"], j["auth"], j["email"]), ("", "server", ""))
        self.assertEqual(config.load()["task_project_rules"], [])
