"""Keyring migration to service "harmony": valid old keys are copied, broken ones are not, nothing is deleted."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
try:
    import keyring
    from keyring.backend import KeyringBackend
except ImportError:  # keyring is a runtime dependency of the window build only
    keyring = None

from harmony import ai_provider  # noqa: E402


if keyring is not None:
    class Memory(KeyringBackend):
        priority = 1

        def __init__(self):
            super().__init__()
            self.store = {}

        def get_password(self, service, user):
            return self.store.get((service, user))

        def set_password(self, service, user, value):
            self.store[(service, user)] = value

        def delete_password(self, service, user):
            del self.store[(service, user)]


@unittest.skipIf(keyring is None, "keyring not installed")
class Migration(unittest.TestCase):
    def setUp(self):
        self.prev = keyring.get_keyring()
        self.mem = Memory()
        keyring.set_keyring(self.mem)

    def tearDown(self):
        keyring.set_keyring(self.prev)

    def test_valid_old_key_copied_not_deleted(self):
        self.mem.store[("steppeshield-harmony", "firms_map_key")] = "abc123"
        self.assertEqual(ai_provider.get_secret("firms_map_key"), "abc123")
        self.assertEqual(self.mem.store[("harmony", "firms_map_key")], "abc123")
        self.assertIn(("steppeshield-harmony", "firms_map_key"), self.mem.store)

    def test_new_service_wins(self):
        self.mem.store[("harmony", "openai_api_key")] = "new"
        self.mem.store[("steppeshield-harmony", "openai_api_key")] = "old"
        self.assertEqual(ai_provider.get_key(), "new")

    def test_broken_paste_not_migrated(self):
        self.mem.store[("steppeshield-harmony", "earthdata_token")] = "\x16"
        self.assertIsNone(ai_provider.get_secret("earthdata_token"))
        self.assertNotIn(("harmony", "earthdata_token"), self.mem.store)


@unittest.skipIf(keyring is None, "keyring not installed")
class Commands(unittest.TestCase):
    def setUp(self):
        self.prev = keyring.get_keyring()
        self.mem = Memory()
        keyring.set_keyring(self.mem)

    def tearDown(self):
        keyring.set_keyring(self.prev)

    def test_delete_removes_old_copy_too(self):
        from harmony import keys
        self.mem.store[("steppeshield-harmony", "firms_map_key")] = "abc"
        self.assertEqual(ai_provider.get_secret("firms_map_key"), "abc")      # migrated
        keys.main("delete", "firms")
        self.assertIsNone(ai_provider.get_secret("firms_map_key"))           # not resurrected from the old service

    def test_set_refuses_control_characters(self):
        from unittest import mock
        from harmony import keys
        with mock.patch("getpass.getpass", return_value="\x16"), self.assertRaises(SystemExit):
            keys.main("set", "earthdata")
        self.assertEqual(self.mem.store, {})


if __name__ == "__main__":
    unittest.main()
