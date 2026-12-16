import unittest

from config import load_settings


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.env = {
            "DISCORD_TOKEN": "test-token-not-real",
            "GUILD_ID": "123456789012345678",
            "PAID_VIP_CATEGORY_ID": "223456789012345678",
            "SELLER_ROLE_ID": "323456789012345678",
            "PORT": "9000",
        }

    def test_loads_valid_configuration(self):
        settings = load_settings(self.env)
        self.assertEqual(settings.guild_id, 123456789012345678)
        self.assertEqual(settings.paid_category_id, 223456789012345678)
        self.assertEqual(settings.seller_role_id, 323456789012345678)
        self.assertEqual(settings.port, 9000)
        self.assertEqual(settings.data_dir, "data")
        self.assertIsNone(settings.log_channel_id)

    def test_shop_ids_can_be_selected_later_in_discord(self):
        self.env.pop("PAID_VIP_CATEGORY_ID")
        self.env.pop("SELLER_ROLE_ID")
        settings = load_settings(self.env)
        self.assertIsNone(settings.paid_category_id)
        self.assertIsNone(settings.seller_role_id)

    def test_rejects_non_numeric_discord_ids(self):
        self.env["GUILD_ID"] = "not-an-id"
        with self.assertRaisesRegex(RuntimeError, "GUILD_ID"):
            load_settings(self.env)

    def test_rejects_non_ascii_discord_ids(self):
        self.env["GUILD_ID"] = "١٢٣٤٥٦٧٨٩"
        with self.assertRaisesRegex(RuntimeError, "GUILD_ID"):
            load_settings(self.env)

    def test_rejects_invalid_port(self):
        self.env["PORT"] = "70000"
        with self.assertRaisesRegex(RuntimeError, "PORT"):
            load_settings(self.env)

    def test_accepts_optional_log_channel_and_data_directory(self):
        self.env["LOG_CHANNEL_ID"] = "423456789012345678"
        self.env["DATA_DIR"] = "/srv/disvip-data"
        settings = load_settings(self.env)
        self.assertEqual(settings.log_channel_id, 423456789012345678)
        self.assertEqual(settings.data_dir, "/srv/disvip-data")


if __name__ == "__main__":
    unittest.main()
