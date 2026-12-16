import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from role_expirations import RoleExpirationStore


class RoleExpirationStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = RoleExpirationStore(self.temp_dir.name)
        self.now = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_expiration_survives_reload(self):
        expiry = self.now + timedelta(days=30)
        self.store.set_expiration(1, 2, 3, expiry)

        reloaded = RoleExpirationStore(self.temp_dir.name)
        record = reloaded.get(1, 2, 3)
        self.assertIsNotNone(record)
        self.assertEqual(record.expires_at, expiry)
        self.assertEqual(len(reloaded), 1)

    def test_due_returns_only_expired_records_in_time_order(self):
        self.store.set_expiration(1, 2, 3, self.now + timedelta(days=2))
        self.store.set_expiration(1, 4, 5, self.now - timedelta(seconds=1))
        self.store.set_expiration(1, 6, 7, self.now + timedelta(days=1))

        due = self.store.due(self.now)
        self.assertEqual([(item.member_id, item.role_id) for item in due], [(4, 5)])

    def test_setting_same_member_role_replaces_expiry(self):
        first = self.now + timedelta(days=7)
        second = self.now + timedelta(days=30)
        self.store.set_expiration(1, 2, 3, first)
        self.store.set_expiration(1, 2, 3, second)

        self.assertEqual(len(self.store), 1)
        self.assertEqual(self.store.get(1, 2, 3).expires_at, second)

    def test_clear_expiration_removes_record(self):
        self.store.set_expiration(1, 2, 3, self.now + timedelta(days=1))
        self.assertTrue(self.store.clear_expiration(1, 2, 3))
        self.assertFalse(self.store.clear_expiration(1, 2, 3))
        self.assertEqual(len(self.store), 0)
        self.assertEqual(len(RoleExpirationStore(self.temp_dir.name)), 0)

    def test_rejects_naive_datetime_and_invalid_ids(self):
        with self.assertRaises(ValueError):
            self.store.set_expiration(1, 2, 3, datetime(2026, 12, 17))
        with self.assertRaises(ValueError):
            self.store.set_expiration(True, 2, 3, self.now)
        with self.assertRaises(ValueError):
            self.store.set_expiration(1, 0, 3, self.now)

    def test_rejects_naive_now_for_due_query(self):
        with self.assertRaises(ValueError):
            self.store.due(datetime(2026, 12, 16, 10, 0))

    def test_malformed_records_fail_closed(self):
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text(
            '{"version": 1, "expirations": ['
            '{"guild_id": true, "member_id": 2, "role_id": 3, "expires_at": "2026-12-17T00:00:00+00:00"},'
            '{"guild_id": 1, "member_id": 2, "role_id": 3, "expires_at": "not-a-date"},'
            '{"guild_id": 1, "member_id": 2, "role_id": 4, "expires_at": "2026-12-17T00:00:00"}'
            ']}',
            encoding="utf-8",
        )
        with self.assertRaisesRegex(RuntimeError, "malformed record"):
            RoleExpirationStore(self.temp_dir.name)


if __name__ == "__main__":
    unittest.main()
