import importlib
import importlib.util
import os
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("discord"), "discord.py is installed in CI")
class DiscordViewSmokeTests(unittest.TestCase):
    def test_application_imports_and_persistent_views_are_valid(self):
        fake_env = {
            "DISCORD_TOKEN": "test-token-not-real",
            "GUILD_ID": "123456789012345678",
            "PAID_VIP_CATEGORY_ID": "223456789012345678",
            "SELLER_ROLE_ID": "323456789012345678",
        }
        with patch.dict(os.environ, fake_env, clear=False):
            main = importlib.import_module("main")
            from admin_approval_view import AdminApprovalView

            shop_view = main.VIPSelectView()
            self.assertTrue(shop_view.is_persistent())
            self.assertEqual(len(shop_view.children), 1)

            ticket_view = AdminApprovalView(
                role_name=next(iter(main.VIP_ROLES)),
                user_id=123456789012345678,
                channel_id=423456789012345678,
                vip_roles=main.VIP_ROLES,
                send_log=main.send_log,
                seller_role_id=323456789012345678,
                duration_days=30,
                expiration_store=main.EXPIRATION_STORE,
            )
            self.assertTrue(ticket_view.is_persistent())
            custom_ids = [item.custom_id for item in ticket_view.children]
            self.assertEqual(
                custom_ids,
                ["disvip:ticket:approve", "disvip:ticket:reject"],
            )

            from admin_panel import AdminDashboardView
            admin_view = AdminDashboardView(
                owner_id=123456789012345678,
                settings=main.SETTINGS,
                config=main.SHOP_CONFIG,
                store=main.CONFIG_STORE,
                expiration_store=main.EXPIRATION_STORE,
            )
            self.assertEqual(len(admin_view.children), 7)
            self.assertEqual(
                [item.row for item in admin_view.children],
                [0, 1, 2, 3, 3, 3, 4],
            )

            from admin_panel import (
                AddProductRolePickerView,
                ConfirmMemberVipRoleRemovalView,
                ConfirmProductRemovalView,
                MemberRoleAdminView,
                ProductPickerView,
            )
            product_view = ProductPickerView(
                123456789012345678, main.SETTINGS, main.SHOP_CONFIG, main.CONFIG_STORE
            )
            self.assertEqual(len(product_view.children), 3)
            self.assertEqual([item.row for item in product_view.children], [0, 1, 1])

            member_view = MemberRoleAdminView(
                123456789012345678, main.SHOP_CONFIG, main.EXPIRATION_STORE
            )
            self.assertEqual(len(member_view.children), 4)
            self.assertEqual([item.row for item in member_view.children], [0, 1, 2, 2])

            from admin_panel import ProductEditorView, ProductDurationModal
            product_name = next(iter(main.SHOP_CONFIG.vip_roles))
            editor = ProductEditorView(
                123456789012345678, main.SETTINGS, main.SHOP_CONFIG,
                main.CONFIG_STORE, product_name,
            )
            self.assertEqual([item.row for item in editor.children], [0, 1, 1, 2])
            duration_modal = ProductDurationModal(
                123456789012345678, main.SHOP_CONFIG, main.CONFIG_STORE,
                product_name, None,
            )
            self.assertFalse(duration_modal.duration_input.required)

            role_picker = AddProductRolePickerView(
                123456789012345678, main.SHOP_CONFIG, main.CONFIG_STORE
            )
            self.assertEqual(len(role_picker.children), 1)
            self.assertEqual(role_picker.children[0].row, 0)

            remove_product = ConfirmProductRemovalView(
                123456789012345678,
                main.SHOP_CONFIG,
                main.CONFIG_STORE,
                next(iter(main.SHOP_CONFIG.vip_roles)),
            )
            remove_member_role = ConfirmMemberVipRoleRemovalView(
                123456789012345678,
                main.SHOP_CONFIG,
                main.EXPIRATION_STORE,
                123456789012345678,
                next(iter(main.SHOP_CONFIG.vip_roles)),
                next(iter(main.SHOP_CONFIG.vip_roles.values()))[1],
            )
            self.assertEqual(len(remove_product.children), 2)
            self.assertEqual(len(remove_member_role.children), 2)
            self.assertIn("vipadmin", [command.name for command in main.bot.tree.get_commands()])


if __name__ == "__main__":
    unittest.main()
