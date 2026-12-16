import json
import tempfile
import unittest

from config import Settings
from shop_config import ShopConfig, ShopConfigStore


class ShopConfigStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = ShopConfigStore(self.temp_dir.name)
        self.settings = Settings(
            discord_token="not-a-real-token",
            guild_id=123456789012345678,
            paid_category_id=None,
            seller_role_id=None,
            log_channel_id=None,
            port=8080,
            data_dir=self.temp_dir.name,
        )
        self.products = {
            "VIP Member": (4.0, 223456789012345678),
            "Royal VIP": (5.5, 323456789012345678),
        }

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_environment_defaults_load_without_shop_ids(self):
        config = self.store.load(self.settings, self.products)
        self.assertIsNone(config.paid_category_id)
        self.assertIsNone(config.seller_role_id)
        self.assertEqual(config.vip_roles, self.products)
        self.assertEqual(config.role_durations_days, {"VIP Member": None, "Royal VIP": None})

    def test_saved_settings_survive_reload(self):
        config = ShopConfig(
            paid_category_id=423456789012345678,
            seller_role_id=523456789012345678,
            log_channel_id=623456789012345678,
            vip_roles={"VIP Member": (8.5, 223456789012345678), "Royal VIP": (5.5, 323456789012345678)},
            role_durations_days={"VIP Member": 30, "Royal VIP": None},
        )
        self.store.save(config)
        loaded = self.store.load(self.settings, self.products)
        self.assertEqual(loaded.paid_category_id, config.paid_category_id)
        self.assertEqual(loaded.seller_role_id, config.seller_role_id)
        self.assertEqual(loaded.log_channel_id, config.log_channel_id)
        self.assertEqual(loaded.vip_roles, config.vip_roles)
        self.assertEqual(loaded.role_durations_days, config.role_durations_days)

    def test_legacy_products_without_duration_are_permanent(self):
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text(
            json.dumps({
                "vip_roles": {
                    "VIP Member": {"price": 4.0, "role_id": 223456789012345678}
                }
            }),
            encoding="utf-8",
        )
        loaded = self.store.load(self.settings, self.products)
        self.assertIsNone(loaded.role_durations_days["VIP Member"])

    def test_invalid_duration_defaults_to_permanent(self):
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text(
            json.dumps({
                "vip_roles": {
                    "VIP Member": {
                        "price": 4.0,
                        "role_id": 223456789012345678,
                        "duration_days": True,
                    }
                }
            }),
            encoding="utf-8",
        )
        loaded = self.store.load(self.settings, self.products)
        self.assertIsNone(loaded.role_durations_days["VIP Member"])

    def test_invalid_product_values_fall_back_to_defaults(self):
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text(
            json.dumps({"vip_roles": {"VIP Member": {"price": -1, "role_id": True}}}),
            encoding="utf-8",
        )
        loaded = self.store.load(self.settings, self.products)
        self.assertEqual(loaded.vip_roles["VIP Member"], self.products["VIP Member"])

    def test_added_products_survive_reload(self):
        config = self.store.load(self.settings, self.products)
        config.vip_roles["Diamond VIP"] = (12.0, 723456789012345678)
        config.role_durations_days["Diamond VIP"] = 7
        self.store.save(config)
        loaded = self.store.load(self.settings, self.products)
        self.assertEqual(loaded.vip_roles, config.vip_roles)

    def test_removed_products_stay_removed_after_reload(self):
        config = ShopConfig(
            paid_category_id=None,
            seller_role_id=None,
            log_channel_id=None,
            vip_roles={"VIP Member": self.products["VIP Member"]},
        )
        self.store.save(config)
        loaded = self.store.load(self.settings, self.products)
        self.assertEqual(loaded.vip_roles, {"VIP Member": self.products["VIP Member"]})

    def test_empty_catalogue_stays_empty_after_reload(self):
        config = ShopConfig(
            paid_category_id=None,
            seller_role_id=None,
            log_channel_id=None,
            vip_roles={},
        )
        self.store.save(config)
        loaded = self.store.load(self.settings, self.products)
        self.assertEqual(loaded.vip_roles, {})

    def test_malformed_file_fails_closed(self):
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text("{not-json", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "is invalid"):
            self.store.load(self.settings, self.products)

    def test_invalid_duration_fails_closed(self):
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.path.write_text(
            json.dumps({
                "vip_roles": {
                    "VIP Member": {
                        "price": 4.0,
                        "role_id": 223456789012345678,
                        "duration_days": "forever",
                    }
                }
            }),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(RuntimeError, "Invalid duration"):
            self.store.load(self.settings, self.products)


if __name__ == "__main__":
    unittest.main()
