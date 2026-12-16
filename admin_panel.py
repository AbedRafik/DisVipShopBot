"""Discord-native administration panel for non-technical server managers."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Callable

import discord
from discord import app_commands
from discord.ui import Button, ChannelSelect, Modal, RoleSelect, Select, TextInput, UserSelect, View

from config import Settings
from shop_config import ShopConfig, ShopConfigStore
from role_expirations import RoleExpirationStore
from ticket_metadata import parse_ticket_metadata

logger = logging.getLogger(__name__)


def product_label(name: str) -> str:
    """Keep stable internal keys while presenting undecorated product names."""
    return name.split("「")[-1].removesuffix("」")


def format_role_duration(days: int | None) -> str:
    return "Permanent" if days is None else f"{days} day(s)"


def parse_optional_duration_days(raw_value: str) -> int | None:
    value = raw_value.strip()
    if not value:
        return None
    if not value.isascii() or not value.isdigit():
        raise ValueError("Enter a whole number of days, or leave the field blank for permanent access.")
    days = int(value)
    if not 1 <= days <= 36500:
        raise ValueError("Duration must be between 1 and 36,500 days, or blank for permanent access.")
    return days


def pending_ticket_count(guild: discord.Guild, config: ShopConfig) -> int:
    if config.paid_category_id is None:
        return 0
    category = guild.get_channel(config.paid_category_id)
    if not isinstance(category, discord.CategoryChannel):
        return 0
    return sum(
        1
        for channel in category.text_channels
        if (metadata := parse_ticket_metadata(channel.topic)) is not None
        and metadata["status"] == "pending"
    )


def build_admin_embed(
    guild: discord.Guild, config: ShopConfig, note: str | None = None
) -> discord.Embed:
    category = guild.get_channel(config.paid_category_id) if config.paid_category_id else None
    seller = guild.get_role(config.seller_role_id) if config.seller_role_id else None
    log_channel = guild.get_channel(config.log_channel_id) if config.log_channel_id else None
    if log_channel is None and config.log_channel_id is None:
        log_channel = discord.utils.get(guild.text_channels, name="logs")

    embed = discord.Embed(
        title="Shop administration",
        description=(
            "Configure the shop below. Changes are saved automatically and take effect "
            "for new purchase requests."
        ),
        color=discord.Color.from_rgb(30, 32, 35),
    )
    embed.add_field(
        name="Ticket category",
        value=category.mention if isinstance(category, discord.CategoryChannel) else "Not configured",
        inline=True,
    )
    embed.add_field(
        name="Seller role",
        value=seller.mention if seller is not None else "Not configured",
        inline=True,
    )
    embed.add_field(
        name="Audit log",
        value=log_channel.mention if isinstance(log_channel, discord.TextChannel) else "Not configured",
        inline=True,
    )
    product_lines = []
    for name, (price, role_id) in config.vip_roles.items():
        role = guild.get_role(role_id)
        role_label = role.mention if role is not None else f"Missing role ({role_id})"
        duration = format_role_duration(config.role_durations_days.get(name))
        product_lines.append(
            f"**{discord.utils.escape_markdown(product_label(name))}** · "
            f"`{price:g}M` · {role_label} · {duration}"
        )
    product_text = "\n".join(product_lines) or "No products configured"
    if len(product_text) > 1024:
        visible_lines: list[str] = []
        for line in product_lines:
            remaining = len(product_lines) - len(visible_lines) - 1
            suffix = f"\n… and {remaining} more" if remaining > 0 else ""
            if len("\n".join([*visible_lines, line])) + len(suffix) > 1024:
                break
            visible_lines.append(line)
        omitted = len(product_lines) - len(visible_lines)
        product_text = "\n".join(visible_lines)
        if omitted:
            suffix = f"\n… and {omitted} more product(s). Use Manage VIP products to view all."
            product_text = product_text[: 1024 - len(suffix)] + suffix
    embed.add_field(name="VIP products", value=product_text, inline=False)
    count = pending_ticket_count(guild, config)
    embed.add_field(name="Pending requests", value=str(count), inline=True)
    embed.set_footer(text="Only server managers can use this private panel")
    if note:
        embed.description = f"{note}\n\n{embed.description}"
    return embed


def build_product_embed(
    guild: discord.Guild, config: ShopConfig, product_name: str, note: str | None = None
) -> discord.Embed:
    price, role_id = config.vip_roles[product_name]
    role = guild.get_role(role_id)
    embed = discord.Embed(
        title=product_label(product_name),
        description="Change the listed price or select the Discord role granted after approval.",
        color=discord.Color.from_rgb(30, 32, 35),
    )
    embed.add_field(name="Price", value=f"`{price:g}M` credits", inline=True)
    embed.add_field(
        name="Role duration",
        value=format_role_duration(config.role_durations_days.get(product_name)),
        inline=True,
    )
    embed.add_field(
        name="Granted role",
        value=role.mention if role else f"Missing role ({role_id})",
        inline=True,
    )
    if role is not None and not role.is_assignable():
        embed.add_field(
            name="Role hierarchy",
            value="The bot cannot grant this role yet. Move the bot's highest role above it.",
            inline=False,
        )
    if note:
        embed.description = f"{note}\n\n{embed.description}"
    return embed


class ManagedView(View):
    def __init__(self, owner_id: int, timeout: float = 600) -> None:
        super().__init__(timeout=timeout)
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "This administration panel belongs to another manager.", ephemeral=True
            )
            return False
        if not isinstance(interaction.user, discord.Member) or not (
            interaction.user.guild_permissions.manage_guild
            or interaction.user.guild_permissions.administrator
        ):
            await interaction.response.send_message(
                "You need the Manage Server permission to use this panel.", ephemeral=True
            )
            return False
        return True


class AdminDashboardView(ManagedView):
    def __init__(
        self,
        owner_id: int,
        settings: Settings,
        config: ShopConfig,
        store: ShopConfigStore,
        expiration_store: RoleExpirationStore,
    ) -> None:
        super().__init__(owner_id)
        self.settings = settings
        self.config = config
        self.store = store
        self.expiration_store = expiration_store
        self.add_item(TicketCategorySelect(self))
        self.add_item(SellerRoleSelect(self))
        self.add_item(AuditChannelSelect(self))
        self.add_item(ManageProductsButton(self))
        self.add_item(ClearAuditChannelButton(self))
        self.add_item(RefreshDashboardButton(self))
        self.add_item(ManageMemberRolesButton(self))

    async def save_and_refresh(
        self,
        interaction: discord.Interaction,
        note: str,
        rollback: Callable[[], None] | None = None,
    ) -> None:
        try:
            self.store.save(self.config)
        except OSError:
            if rollback is not None:
                rollback()
            logger.exception("Could not save shop settings")
            await interaction.response.send_message(
                "The change could not be saved. Check that the bot's data folder is writable "
                "and persistent on the hosting platform.",
                ephemeral=True,
            )
            return
        if interaction.guild is None:
            await interaction.response.send_message("Server not found.", ephemeral=True)
            return
        await interaction.response.edit_message(
            embed=build_admin_embed(interaction.guild, self.config, note), view=self
        )


class TicketCategorySelect(ChannelSelect):
    def __init__(self, panel: AdminDashboardView) -> None:
        self.panel = panel
        super().__init__(
            channel_types=[discord.ChannelType.category],
            placeholder="Choose the ticket category",
            min_values=1,
            row=0,
            max_values=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return
        selected = self.values[0]
        if not isinstance(selected, discord.CategoryChannel):
            await interaction.response.send_message("Choose a category channel.", ephemeral=True)
            return
        current_id = self.panel.config.paid_category_id
        if current_id != selected.id and pending_ticket_count(interaction.guild, self.panel.config):
            await interaction.response.send_message(
                "Finish or reject the pending purchase requests before changing the ticket category.",
                ephemeral=True,
            )
            return
        old_id = self.panel.config.paid_category_id
        self.panel.config.paid_category_id = selected.id
        await self.panel.save_and_refresh(
            interaction,
            f"Ticket category set to {selected.mention}.",
            lambda: setattr(self.panel.config, "paid_category_id", old_id),
        )


class SellerRoleSelect(RoleSelect):
    def __init__(self, panel: AdminDashboardView) -> None:
        self.panel = panel
        super().__init__(
            placeholder="Choose the trusted Seller role",
            min_values=1,
            row=1,
            max_values=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return
        role = self.values[0]
        product_role_ids = {role_id for _, role_id in self.panel.config.vip_roles.values()}
        if role.is_default() or role.managed or role.id in product_role_ids:
            await interaction.response.send_message(
                "Choose a staff role that is not @everyone or a purchasable VIP role.",
                ephemeral=True,
            )
            return
        if role.id != self.panel.config.seller_role_id and pending_ticket_count(
            interaction.guild, self.panel.config
        ):
            await interaction.response.send_message(
                "Finish or reject pending requests before changing the Seller role. "
                "This prevents existing tickets from being hidden from the new team.",
                ephemeral=True,
            )
            return
        old_id = self.panel.config.seller_role_id
        self.panel.config.seller_role_id = role.id
        await self.panel.save_and_refresh(
            interaction,
            f"Seller role set to {role.mention}.",
            lambda: setattr(self.panel.config, "seller_role_id", old_id),
        )


class AuditChannelSelect(ChannelSelect):
    def __init__(self, panel: AdminDashboardView) -> None:
        self.panel = panel
        super().__init__(
            channel_types=[discord.ChannelType.text],
            placeholder="Choose the audit-log channel",
            min_values=1,
            row=2,
            max_values=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        selected = self.values[0]
        old_id = self.panel.config.log_channel_id
        self.panel.config.log_channel_id = selected.id
        await self.panel.save_and_refresh(
            interaction,
            f"Audit messages will be sent to {selected.mention}.",
            lambda: setattr(self.panel.config, "log_channel_id", old_id),
        )


class ManageProductsButton(Button):
    def __init__(self, panel: AdminDashboardView) -> None:
        super().__init__(
            label="Manage VIP products",
            style=discord.ButtonStyle.primary,
            custom_id="disvip:admin:manage-products",
            row=3,
        )
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        view = ProductPickerView(
            self.panel.owner_id,
            self.panel.settings,
            self.panel.config,
            self.panel.store,
        )
        await interaction.response.send_message(
            "Choose the product you want to edit.", view=view, ephemeral=True
        )


class ClearAuditChannelButton(Button):
    def __init__(self, panel: AdminDashboardView) -> None:
        super().__init__(
            label="Use #logs by name",
            style=discord.ButtonStyle.secondary,
            custom_id="disvip:admin:clear-log-channel",
            row=3,
        )
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        old_id = self.panel.config.log_channel_id
        self.panel.config.log_channel_id = None
        await self.panel.save_and_refresh(
            interaction,
            "The bot will use a text channel named #logs when available.",
            lambda: setattr(self.panel.config, "log_channel_id", old_id),
        )


class RefreshDashboardButton(Button):
    def __init__(self, panel: AdminDashboardView) -> None:
        super().__init__(
            label="Refresh",
            style=discord.ButtonStyle.secondary,
            custom_id="disvip:admin:refresh",
            row=3,
        )
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return
        await interaction.response.edit_message(
            embed=build_admin_embed(interaction.guild, self.panel.config), view=self.panel
        )


class ProductPickerView(ManagedView):
    def __init__(
        self,
        owner_id: int,
        settings: Settings,
        config: ShopConfig,
        store: ShopConfigStore,
    ) -> None:
        super().__init__(owner_id, timeout=600)
        self.settings = settings
        self.config = config
        self.store = store
        options = [
            discord.SelectOption(
                label=product_label(name)[:100],
                description=f"{price:g}M · {format_role_duration(config.role_durations_days.get(name))}",
                value=name,
            )
            for name, (price, _) in config.vip_roles.items()
        ][:25]
        if options:
            self.add_item(ProductSelect(self, options))
        self.add_item(AddProductButton(self))
        if options:
            self.add_item(RemoveProductButton(self))


class ProductSelect(Select):
    def __init__(self, panel: ProductPickerView, options: list[discord.SelectOption]) -> None:
        self.panel = panel
        super().__init__(
            placeholder="Select a VIP product",
            options=options,
            min_values=1,
            max_values=1,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        product_name = self.values[0]
        view = ProductEditorView(
            self.panel.owner_id,
            self.panel.settings,
            self.panel.config,
            self.panel.store,
            product_name,
        )
        if interaction.guild is None:
            return
        await interaction.response.send_message(
            embed=build_product_embed(interaction.guild, self.panel.config, product_name),
            view=view,
            ephemeral=True,
        )


class ProductEditorView(ManagedView):
    def __init__(
        self,
        owner_id: int,
        settings: Settings,
        config: ShopConfig,
        store: ShopConfigStore,
        product_name: str,
    ) -> None:
        super().__init__(owner_id, timeout=600)
        self.settings = settings
        self.config = config
        self.store = store
        self.product_name = product_name
        self.add_item(ProductRoleSelect(self))
        self.add_item(EditProductPriceButton(self))
        self.add_item(RefreshProductButton(self))
        self.add_item(EditProductDurationButton(self))


class ProductRoleSelect(RoleSelect):
    def __init__(self, editor: ProductEditorView) -> None:
        self.editor = editor
        super().__init__(
            placeholder="Choose the Discord role granted for this product",
            row=0,
            min_values=1,
            max_values=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return
        new_role = self.values[0]
        if (
            new_role.is_default()
            or new_role.managed
            or new_role.id == self.editor.config.seller_role_id
        ):
            await interaction.response.send_message(
                "Choose a normal Discord role that is not @everyone, a managed role, or the Seller role.",
                ephemeral=True,
            )
            return
        for other_name, (_, other_role_id) in self.editor.config.vip_roles.items():
            if other_name != self.editor.product_name and other_role_id == new_role.id:
                await interaction.response.send_message(
                    "That role is already assigned to another VIP product.", ephemeral=True
                )
                return
        if pending_ticket_count(interaction.guild, self.editor.config):
            category = interaction.guild.get_channel(self.editor.config.paid_category_id) if self.editor.config.paid_category_id else None
            pending_for_product = False
            if isinstance(category, discord.CategoryChannel):
                pending_for_product = any(
                    (metadata := parse_ticket_metadata(channel.topic)) is not None
                    and metadata["status"] == "pending"
                    and metadata["role_name"] == self.editor.product_name
                    for channel in category.text_channels
                )
            if pending_for_product:
                await interaction.response.send_message(
                    "This product has pending requests. Finish them before changing its role.",
                    ephemeral=True,
                )
                return
        current_price, old_role_id = self.editor.config.vip_roles[self.editor.product_name]
        self.editor.config.vip_roles[self.editor.product_name] = (current_price, new_role.id)
        try:
            self.editor.store.save(self.editor.config)
        except OSError:
            self.editor.config.vip_roles[self.editor.product_name] = (current_price, old_role_id)
            logger.exception("Could not save the selected product role")
            await interaction.response.send_message(
                "The change could not be saved. Check the bot's persistent data folder.",
                ephemeral=True,
            )
            return
        note = f"Role updated to {new_role.mention}."
        if not new_role.is_assignable():
            note += " Move the bot's highest role above it before purchases can be fulfilled."
        await interaction.response.edit_message(
            embed=build_product_embed(
                interaction.guild, self.editor.config, self.editor.product_name, note
            ),
            view=self.editor,
        )


class EditProductPriceButton(Button):
    def __init__(self, editor: ProductEditorView) -> None:
        super().__init__(
            label="Edit price",
            style=discord.ButtonStyle.primary,
            custom_id="disvip:admin:edit-price",
            row=1,
        )
        self.editor = editor

    async def callback(self, interaction: discord.Interaction) -> None:
        price, _ = self.editor.config.vip_roles[self.editor.product_name]
        await interaction.response.send_modal(
            ProductPriceModal(
                self.editor.owner_id,
                self.editor.config,
                self.editor.store,
                self.editor.product_name,
                price,
            )
        )


class EditProductDurationButton(Button):
    def __init__(self, editor: ProductEditorView) -> None:
        super().__init__(
            label="Edit role duration",
            style=discord.ButtonStyle.secondary,
            custom_id="disvip:admin:edit-duration",
            row=2,
        )
        self.editor = editor

    async def callback(self, interaction: discord.Interaction) -> None:
        current = self.editor.config.role_durations_days.get(self.editor.product_name)
        await interaction.response.send_modal(
            ProductDurationModal(
                self.editor.owner_id,
                self.editor.config,
                self.editor.store,
                self.editor.product_name,
                current,
            )
        )


class ProductDurationModal(Modal, title="Set VIP role duration"):
    def __init__(
        self,
        owner_id: int,
        config: ShopConfig,
        store: ShopConfigStore,
        product_name: str,
        current_duration_days: int | None,
    ) -> None:
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.config = config
        self.store = store
        self.product_name = product_name
        self.duration_input = TextInput(
            label="Duration in days",
            placeholder="Leave blank for permanent access",
            default=str(current_duration_days) if current_duration_days is not None else "",
            min_length=0,
            max_length=5,
            required=False,
        )
        self.add_item(self.duration_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "This form belongs to another manager.", ephemeral=True
            )
            return
        if (
            interaction.guild is None
            or not isinstance(interaction.user, discord.Member)
            or not (
                interaction.user.guild_permissions.manage_guild
                or interaction.user.guild_permissions.administrator
            )
        ):
            await interaction.response.send_message(
                "You need the Manage Server permission to change VIP role duration.",
                ephemeral=True,
            )
            return
        if self.product_name not in self.config.vip_roles:
            await interaction.response.send_message(
                "This product no longer exists.", ephemeral=True
            )
            return
        pending = pending_product_count(interaction.guild, self.config, self.product_name)
        if pending:
            await interaction.response.send_message(
                "This product has pending purchase requests. Complete or reject them before changing its duration.",
                ephemeral=True,
            )
            return
        try:
            duration_days = parse_optional_duration_days(str(self.duration_input.value))
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return

        old_duration = self.config.role_durations_days.get(self.product_name)
        self.config.role_durations_days[self.product_name] = duration_days
        try:
            self.store.save(self.config)
        except OSError:
            self.config.role_durations_days[self.product_name] = old_duration
            logger.exception("Could not save VIP product duration")
            await interaction.response.send_message(
                "The duration could not be saved. Check the bot's persistent data folder.",
                ephemeral=True,
            )
            return

        duration_label = format_role_duration(duration_days)
        await send_admin_audit(
            interaction.guild,
            self.config,
            f"VIP role duration for {product_label(self.product_name)} changed to "
            f"{duration_label} by {interaction.user}. Existing member expirations are unchanged.",
        )
        await interaction.response.send_message(
            f"Role duration for **{product_label(self.product_name)}** is now **{duration_label}**. "
            "This applies to future role grants only; existing expirations are unchanged.",
            ephemeral=True,
        )


class RefreshProductButton(Button):
    def __init__(self, editor: ProductEditorView) -> None:
        super().__init__(
            label="Refresh",
            style=discord.ButtonStyle.secondary,
            custom_id="disvip:admin:refresh-product",
            row=1,
        )
        self.editor = editor

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            return
        await interaction.response.edit_message(
            embed=build_product_embed(
                interaction.guild, self.editor.config, self.editor.product_name
            ),
            view=self.editor,
        )


class ProductPriceModal(Modal, title="Edit VIP product price"):
    def __init__(
        self,
        owner_id: int,
        config: ShopConfig,
        store: ShopConfigStore,
        product_name: str,
        current_price: float,
    ) -> None:
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.config = config
        self.store = store
        self.product_name = product_name
        self.price_input = TextInput(
            label="Price in M credits",
            placeholder="For example: 5.5",
            default=f"{current_price:g}",
            min_length=1,
            max_length=16,
            required=True,
        )
        self.add_item(self.price_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This form belongs to another manager.", ephemeral=True)
            return
        if (
            interaction.guild is None
            or not isinstance(interaction.user, discord.Member)
            or not (
                interaction.user.guild_permissions.manage_guild
                or interaction.user.guild_permissions.administrator
            )
        ):
            await interaction.response.send_message(
                "You need the Manage Server permission to change shop prices.",
                ephemeral=True,
            )
            return
        raw_price = str(self.price_input.value).strip().replace(",", ".")
        try:
            amount = Decimal(raw_price)
        except InvalidOperation:
            await interaction.response.send_message(
                "Enter a valid number, such as 4 or 5.5.", ephemeral=True
            )
            return
        if not amount.is_finite() or amount <= 0 or amount > Decimal("1000000"):
            await interaction.response.send_message(
                "The price must be greater than zero and no more than 1,000,000M.",
                ephemeral=True,
            )
            return
        old_price, role_id = self.config.vip_roles[self.product_name]
        self.config.vip_roles[self.product_name] = (float(amount), role_id)
        try:
            self.store.save(self.config)
        except OSError:
            self.config.vip_roles[self.product_name] = (old_price, role_id)
            logger.exception("Could not save the VIP product price")
            await interaction.response.send_message(
                "The price could not be saved. Check the bot's persistent data folder.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            f"Price updated for **{self.product_name}** to `{float(amount):g}M` credits.",
            ephemeral=True,
        )



async def send_admin_audit(guild: discord.Guild, config: ShopConfig, message: str) -> None:
    channel = guild.get_channel(config.log_channel_id) if config.log_channel_id else None
    if channel is None and config.log_channel_id is None:
        channel = discord.utils.get(guild.text_channels, name="logs")
    if not isinstance(channel, discord.TextChannel):
        logger.info("VIP shop administrator action: %s", message)
        return
    try:
        await channel.send(message, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        logger.exception("Could not write an administrator action to the audit channel")


def build_member_role_embed(
    guild: discord.Guild, config: ShopConfig, member_id: int | None,
    product_name: str | None, note: str | None = None,
) -> discord.Embed:
    member = guild.get_member(member_id) if member_id else None
    product = config.vip_roles.get(product_name) if product_name else None
    role = guild.get_role(product[1]) if product else None
    embed = discord.Embed(
        title="Member VIP roles",
        description="Select a member and a VIP product, then choose whether to grant or remove its role.",
        color=discord.Color.from_rgb(30, 32, 35),
    )
    embed.add_field(name="Member", value=member.mention if member else "Not selected", inline=True)
    embed.add_field(
        name="VIP product",
        value=product_label(product_name) if product_name else "Not selected",
        inline=True,
    )
    embed.add_field(name="Discord role", value=role.mention if role else "Select a product", inline=False)
    if product_name:
        embed.add_field(
            name="Configured duration",
            value=format_role_duration(config.role_durations_days.get(product_name)),
            inline=True,
        )
    if member and role:
        embed.add_field(
            name="Current assignment",
            value="Assigned" if role in member.roles else "Not assigned",
            inline=True,
        )
    if note:
        embed.description = f"{note}\\n\\n{embed.description}"
    return embed


class ManageMemberRolesButton(Button):
    def __init__(self, panel: AdminDashboardView) -> None:
        super().__init__(
            label="Manage member roles",
            style=discord.ButtonStyle.secondary,
            custom_id="disvip:admin:manage-member-roles",
            row=4,
        )
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.panel.config.vip_roles:
            await interaction.response.send_message(
                "Add a VIP product first, then member role management will be available.",
                ephemeral=True,
            )
            return
        view = MemberRoleAdminView(
            self.panel.owner_id, self.panel.config, self.panel.expiration_store
        )
        await interaction.response.send_message(
            embed=build_member_role_embed(interaction.guild, self.panel.config, None, None),
            view=view,
            ephemeral=True,
        )


class MemberRoleAdminView(ManagedView):
    def __init__(
        self, owner_id: int, config: ShopConfig, expiration_store: RoleExpirationStore
    ) -> None:
        super().__init__(owner_id)
        self.config = config
        self.expiration_store = expiration_store
        self.member_id: int | None = None
        self.product_name: str | None = None
        self.add_item(MemberRoleUserSelect(self))
        self.add_item(MemberRoleProductSelect(self))
        self.add_item(GrantMemberVipRoleButton(self))
        self.add_item(RemoveMemberVipRoleButton(self))


class MemberRoleUserSelect(UserSelect):
    def __init__(self, panel: MemberRoleAdminView) -> None:
        self.panel = panel
        super().__init__(placeholder="Choose a member", min_values=1, max_values=1, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        selected = self.values[0]
        if not isinstance(selected, discord.User) or selected.bot or interaction.guild is None:
            await interaction.response.send_message(
                "Choose a human member of this server.", ephemeral=True
            )
            return
        member = interaction.guild.get_member(selected.id)
        if member is None:
            try:
                member = await interaction.guild.fetch_member(selected.id)
            except discord.NotFound:
                await interaction.response.send_message(
                    "That user is no longer a member of this server.", ephemeral=True
                )
                return
            except discord.HTTPException:
                await interaction.response.send_message(
                    "Discord could not load that member. Please try again.", ephemeral=True
                )
                return
        self.panel.member_id = member.id
        await interaction.response.edit_message(
            embed=build_member_role_embed(
                interaction.guild, self.panel.config,
                self.panel.member_id, self.panel.product_name,
            ),
            view=self.panel,
        )


class MemberRoleProductSelect(Select):
    def __init__(self, panel: MemberRoleAdminView) -> None:
        self.panel = panel
        options = [
            discord.SelectOption(
                label=product_label(name)[:100],
                description=f"{price:g}M · {format_role_duration(panel.config.role_durations_days.get(name))}",
                value=name,
            )
            for name, (price, _) in panel.config.vip_roles.items()
        ][:25]
        super().__init__(
            placeholder="Choose a VIP product",
            options=options,
            min_values=1,
            max_values=1,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        self.panel.product_name = self.values[0]
        await interaction.response.edit_message(
            embed=build_member_role_embed(
                interaction.guild, self.panel.config,
                self.panel.member_id, self.panel.product_name,
            ),
            view=self.panel,
        )


async def resolve_member_and_vip_role(
    guild: discord.Guild, config: ShopConfig, member_id: int,
    product_name: str, expected_role_id: int | None = None,
) -> tuple[discord.Member | None, discord.Role | None, str | None]:
    member = guild.get_member(member_id)
    if member is None:
        try:
            member = await guild.fetch_member(member_id)
        except discord.NotFound:
            return None, None, "That member is no longer in this server."
        except discord.HTTPException:
            logger.exception("Could not fetch member %s for a VIP role change", member_id)
            return None, None, "Discord could not load that member. Please try again."
    product = config.vip_roles.get(product_name)
    if product is None:
        return member, None, "This VIP product no longer exists in the shop."
    if expected_role_id is not None and product[1] != expected_role_id:
        return member, None, "The product's role changed. Reopen the member role panel."
    role = guild.get_role(product[1])
    if role is None:
        return member, None, "The Discord role for this product no longer exists."
    if role.is_default() or role.managed or role.id == config.seller_role_id:
        return member, None, "This product points to a role that cannot be managed as VIP."
    if not role.is_assignable():
        return member, None, (
            "The bot cannot manage this role. Give it Manage Roles permission and move "
            "its highest role above the VIP role."
        )
    return member, role, None


class GrantMemberVipRoleButton(Button):
    def __init__(self, panel: MemberRoleAdminView) -> None:
        super().__init__(
            label="Grant VIP role",
            style=discord.ButtonStyle.primary,
            custom_id="disvip:admin:grant-member-role",
            row=2,
        )
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.panel.member_id is None or self.panel.product_name is None:
            await interaction.response.send_message(
                "Select both a member and a VIP product first.", ephemeral=True
            )
            return
        member, role, error = await resolve_member_and_vip_role(
            interaction.guild, self.panel.config,
            self.panel.member_id, self.panel.product_name,
        )
        if error or member is None or role is None:
            await interaction.response.send_message(error or "Member or role not found.", ephemeral=True)
            return
        was_already_assigned = role in member.roles
        duration_days = self.panel.config.role_durations_days.get(self.panel.product_name)
        previous_expiration = self.panel.expiration_store.get(
            interaction.guild.id, member.id, role.id
        )
        try:
            if duration_days is None:
                self.panel.expiration_store.clear_expiration(
                    interaction.guild.id, member.id, role.id
                )
            else:
                expires_at = datetime.now(timezone.utc) + timedelta(days=duration_days)
                self.panel.expiration_store.set_expiration(
                    interaction.guild.id, member.id, role.id, expires_at
                )
        except (OSError, ValueError):
            logger.exception("Could not save VIP role expiry for member %s", member.id)
            await interaction.response.send_message(
                "The role could not be safely scheduled. No role change was made. "
                "Check the bot's persistent data folder and try again.",
                ephemeral=True,
            )
            return

        if not was_already_assigned:
            try:
                await member.add_roles(
                    role, reason=f"VIP role granted through /vipadmin by {interaction.user}"
                )
            except discord.Forbidden:
                try:
                    if previous_expiration is None:
                        self.panel.expiration_store.clear_expiration(
                            interaction.guild.id, member.id, role.id
                        )
                    else:
                        self.panel.expiration_store.set_expiration(
                            interaction.guild.id,
                            member.id,
                            role.id,
                            previous_expiration.expires_at,
                        )
                except (OSError, ValueError):
                    logger.critical(
                        "Could not restore previous VIP role expiry after Discord denied grant",
                        exc_info=True,
                    )
                await interaction.response.send_message(
                    "Discord denied this role change. Check the bot's Manage Roles permission and role hierarchy.",
                    ephemeral=True,
                )
                return
            except discord.HTTPException:
                # The API result can be uncertain; keep the expiration record fail-safe.
                logger.exception("Role grant result is uncertain for member %s", member.id)
                await interaction.response.send_message(
                    "Discord could not confirm the role change. Please retry. "
                    "Any temporary grant is already scheduled for expiry.",
                    ephemeral=True,
                )
                return

        duration_label = format_role_duration(duration_days)
        await send_admin_audit(
            interaction.guild, self.panel.config,
            f"VIP role {product_label(self.panel.product_name)} granted to {member} ({member.id}) "
            f"by {interaction.user}; duration: {duration_label}.",
        )
        state_note = (
            f"{role.mention} is assigned to {member.mention}; duration: {duration_label}."
            if not was_already_assigned
            else f"{member.mention} already had {role.mention}; its duration is now {duration_label}."
        )
        await interaction.response.edit_message(
            embed=build_member_role_embed(
                interaction.guild, self.panel.config,
                self.panel.member_id, self.panel.product_name,
                state_note,
            ),
            view=self.panel,
        )


class RemoveMemberVipRoleButton(Button):
    def __init__(self, panel: MemberRoleAdminView) -> None:
        super().__init__(
            label="Remove VIP role",
            style=discord.ButtonStyle.danger,
            custom_id="disvip:admin:remove-member-role",
            row=2,
        )
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.panel.member_id is None or self.panel.product_name is None:
            await interaction.response.send_message(
                "Select both a member and a VIP product first.", ephemeral=True
            )
            return
        member, role, error = await resolve_member_and_vip_role(
            interaction.guild, self.panel.config,
            self.panel.member_id, self.panel.product_name,
        )
        if error or member is None or role is None:
            await interaction.response.send_message(error or "Member or role not found.", ephemeral=True)
            return
        if role not in member.roles:
            await interaction.response.send_message(
                f"{member.mention} does not have {role.mention}.", ephemeral=True
            )
            return
        view = ConfirmMemberVipRoleRemovalView(
            self.panel.owner_id, self.panel.config, self.panel.expiration_store,
            member.id, self.panel.product_name, role.id,
        )
        await interaction.response.send_message(
            f"Remove {role.mention} from {member.mention}? This does not refund a purchase or alter old tickets.",
            view=view,
            ephemeral=True,
        )


class ConfirmMemberVipRoleRemovalView(ManagedView):
    def __init__(
        self, owner_id: int, config: ShopConfig, expiration_store: RoleExpirationStore,
        member_id: int, product_name: str, role_id: int,
    ) -> None:
        super().__init__(owner_id, timeout=180)
        self.config = config
        self.expiration_store = expiration_store
        self.member_id = member_id
        self.product_name = product_name
        self.role_id = role_id

    @discord.ui.button(
        label="Confirm removal",
        style=discord.ButtonStyle.danger,
        custom_id="disvip:admin:confirm-member-role-removal",
        row=0,
    )
    async def confirm(self, interaction: discord.Interaction, button: Button) -> None:
        member, role, error = await resolve_member_and_vip_role(
            interaction.guild, self.config, self.member_id,
            self.product_name, self.role_id,
        )
        if error or member is None or role is None:
            await interaction.response.send_message(error or "Member or role not found.", ephemeral=True)
            return
        if role not in member.roles:
            await interaction.response.edit_message(
                content=f"{member.mention} no longer has {role.mention}.", view=None
            )
            return
        try:
            await member.remove_roles(
                role, reason=f"VIP role removed through /vipadmin by {interaction.user}"
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "Discord denied this role change. Check the bot's Manage Roles permission and role hierarchy.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            logger.exception("Could not remove VIP role %s from member %s", role.id, member.id)
            await interaction.response.send_message("Discord could not remove the role. Try again.", ephemeral=True)
            return
        try:
            self.expiration_store.clear_expiration(
                interaction.guild.id, member.id, role.id
            )
        except OSError:
            # The expiry worker will see the role is already absent and clean up its record.
            logger.exception("Could not clear expiry record after manual role removal")
        await send_admin_audit(
            interaction.guild, self.config,
            f"VIP role {product_label(self.product_name)} removed from {member} ({member.id}) by {interaction.user}.",
        )
        await interaction.response.edit_message(
            content=f"Removed {role.mention} from {member.mention}.", view=None
        )

    @discord.ui.button(
        label="Cancel",
        style=discord.ButtonStyle.secondary,
        custom_id="disvip:admin:cancel-member-role-removal",
        row=0,
    )
    async def cancel(self, interaction: discord.Interaction, button: Button) -> None:
        await interaction.response.edit_message(content="Role removal cancelled.", view=None)



def pending_product_count(guild: discord.Guild, config: ShopConfig, product_name: str) -> int:
    if config.paid_category_id is None:
        return 0
    category = guild.get_channel(config.paid_category_id)
    if not isinstance(category, discord.CategoryChannel):
        return 0
    return sum(
        1 for channel in category.text_channels
        if (metadata := parse_ticket_metadata(channel.topic)) is not None
        and metadata["status"] == "pending"
        and metadata["role_name"] == product_name
    )


class AddProductButton(Button):
    def __init__(self, panel: ProductPickerView) -> None:
        super().__init__(
            label="Add product",
            style=discord.ButtonStyle.primary,
            custom_id="disvip:admin:add-product",
            row=1,
        )
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if len(self.panel.config.vip_roles) >= 25:
            await interaction.response.send_message(
                "Discord shop menus support up to 25 VIP products. Remove one before adding another.",
                ephemeral=True,
            )
            return
        view = AddProductRolePickerView(
            self.panel.owner_id, self.panel.config, self.panel.store
        )
        await interaction.response.send_message(
            "First choose the Discord role this new VIP product will grant.",
            view=view,
            ephemeral=True,
        )


class AddProductRolePickerView(ManagedView):
    def __init__(self, owner_id: int, config: ShopConfig, store: ShopConfigStore) -> None:
        super().__init__(owner_id)
        self.config = config
        self.store = store
        self.add_item(AddProductRoleSelect(self))


class AddProductRoleSelect(RoleSelect):
    def __init__(self, panel: AddProductRolePickerView) -> None:
        self.panel = panel
        super().__init__(
            placeholder="Choose a role for the new VIP product",
            min_values=1,
            max_values=1,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        role = self.values[0]
        if (
            role.is_default()
            or role.managed
            or role.id == self.panel.config.seller_role_id
            or role.id in {role_id for _, role_id in self.panel.config.vip_roles.values()}
        ):
            await interaction.response.send_message(
                "Choose a normal, unused server role that is not the Seller role.",
                ephemeral=True,
            )
            return
        if not role.is_assignable():
            await interaction.response.send_message(
                "The bot cannot grant this role. Move its highest role above it first.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            CreateProductModal(
                self.panel.owner_id, self.panel.config,
                self.panel.store, role.id,
            )
        )


class CreateProductModal(Modal, title="Add VIP product"):
    def __init__(
        self, owner_id: int, config: ShopConfig, store: ShopConfigStore, role_id: int
    ) -> None:
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.config = config
        self.store = store
        self.role_id = role_id
        self.name_input = TextInput(
            label="Product name",
            placeholder="For example: Diamond VIP",
            min_length=2,
            max_length=80,
            required=True,
        )
        self.price_input = TextInput(
            label="Price in M credits",
            placeholder="For example: 5.5",
            min_length=1,
            max_length=16,
            required=True,
        )
        self.duration_input = TextInput(
            label="Role duration in days (optional)",
            placeholder="Leave blank for permanent access",
            min_length=0,
            max_length=5,
            required=False,
        )
        self.add_item(self.name_input)
        self.add_item(self.price_input)
        self.add_item(self.duration_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "This form belongs to another manager.", ephemeral=True
            )
            return
        if (
            interaction.guild is None
            or not isinstance(interaction.user, discord.Member)
            or not (
                interaction.user.guild_permissions.manage_guild
                or interaction.user.guild_permissions.administrator
            )
        ):
            await interaction.response.send_message(
                "You need the Manage Server permission to add a VIP product.",
                ephemeral=True,
            )
            return

        name = discord.utils.escape_mentions(str(self.name_input.value).strip())
        if len(self.config.vip_roles) >= 25:
            await interaction.response.send_message(
                "The shop already has 25 products.", ephemeral=True
            )
            return
        if len(name) < 2:
            await interaction.response.send_message(
                "Enter a product name with at least two characters.", ephemeral=True
            )
            return
        if any(
            product_label(existing).casefold() == name.casefold()
            for existing in self.config.vip_roles
        ):
            await interaction.response.send_message(
                "A VIP product already uses that name.", ephemeral=True
            )
            return
        if self.role_id == self.config.seller_role_id or self.role_id in {
            role_id for _, role_id in self.config.vip_roles.values()
        }:
            await interaction.response.send_message(
                "That role is already used by the Seller team or another product.",
                ephemeral=True,
            )
            return
        role = interaction.guild.get_role(self.role_id)
        if role is None or role.is_default() or role.managed or not role.is_assignable():
            await interaction.response.send_message(
                "The selected role is no longer available or cannot be granted.",
                ephemeral=True,
            )
            return

        raw_price = str(self.price_input.value).strip().replace(",", ".")
        try:
            amount = Decimal(raw_price)
        except InvalidOperation:
            await interaction.response.send_message(
                "Enter a valid number, such as 4 or 5.5.", ephemeral=True
            )
            return
        if not amount.is_finite() or amount <= 0 or amount > Decimal("1000000"):
            await interaction.response.send_message(
                "The price must be greater than zero and no more than 1,000,000M.",
                ephemeral=True,
            )
            return
        try:
            duration_days = parse_optional_duration_days(str(self.duration_input.value))
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return

        self.config.vip_roles[name] = (float(amount), role.id)
        self.config.role_durations_days[name] = duration_days
        try:
            self.store.save(self.config)
        except OSError:
            self.config.vip_roles.pop(name, None)
            self.config.role_durations_days.pop(name, None)
            logger.exception("Could not save the new VIP product")
            await interaction.response.send_message(
                "The product could not be saved. Check the bot's persistent data folder.",
                ephemeral=True,
            )
            return

        await send_admin_audit(
            interaction.guild,
            self.config,
            f"VIP product {product_label(name)} ({float(amount):g}M, "
            f"{format_role_duration(duration_days)}) linked to role {role.name} "
            f"by {interaction.user}.",
        )
        await interaction.response.send_message(
            f"Added {product_label(name)} at {float(amount):g}M credits, linked to {role.mention}. "
            f"Role duration: {format_role_duration(duration_days)}.",
            ephemeral=True,
        )


class RemoveProductButton(Button):
    def __init__(self, panel: ProductPickerView) -> None:
        super().__init__(
            label="Remove product",
            style=discord.ButtonStyle.danger,
            custom_id="disvip:admin:remove-product",
            row=1,
        )
        self.panel = panel

    async def callback(self, interaction: discord.Interaction) -> None:
        if not self.panel.config.vip_roles:
            await interaction.response.send_message(
                "There are no products left in the shop catalogue.",
                ephemeral=True,
            )
            return
        view = ProductRemovalPickerView(
            self.panel.owner_id, self.panel.config, self.panel.store
        )
        await interaction.response.send_message(
            "Choose the product to remove from the shop.",
            view=view,
            ephemeral=True,
        )


class ProductRemovalPickerView(ManagedView):
    def __init__(self, owner_id: int, config: ShopConfig, store: ShopConfigStore) -> None:
        super().__init__(owner_id)
        self.config = config
        self.store = store
        options = [
            discord.SelectOption(
                label=product_label(name)[:100],
                description=f"{price:g}M · {format_role_duration(config.role_durations_days.get(name))}",
                value=name,
            )
            for name, (price, _) in config.vip_roles.items()
        ][:25]
        self.add_item(ProductRemovalSelect(self, options))


class ProductRemovalSelect(Select):
    def __init__(
        self, panel: ProductRemovalPickerView,
        options: list[discord.SelectOption],
    ) -> None:
        self.panel = panel
        super().__init__(
            placeholder="Select a product to remove",
            options=options,
            min_values=1,
            max_values=1,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        product_name = self.values[0]
        pending = pending_product_count(interaction.guild, self.panel.config, product_name)
        if pending:
            await interaction.response.send_message(
                f"This product has {pending} pending purchase request(s). Complete them first.",
                ephemeral=True,
            )
            return
        view = ConfirmProductRemovalView(
            self.panel.owner_id, self.panel.config,
            self.panel.store, product_name,
        )
        await interaction.response.send_message(
            f"Remove {product_label(product_name)} from the shop? "
            "This does not delete the Discord role or remove it from members who already have it.",
            view=view,
            ephemeral=True,
        )


class ConfirmProductRemovalView(ManagedView):
    def __init__(
        self, owner_id: int, config: ShopConfig,
        store: ShopConfigStore, product_name: str,
    ) -> None:
        super().__init__(owner_id, timeout=180)
        self.config = config
        self.store = store
        self.product_name = product_name

    @discord.ui.button(
        label="Confirm removal",
        style=discord.ButtonStyle.danger,
        custom_id="disvip:admin:confirm-product-removal",
        row=0,
    )
    async def confirm(self, interaction: discord.Interaction, button: Button) -> None:
        if self.product_name not in self.config.vip_roles:
            await interaction.response.edit_message(
                content="This product was already removed.", view=None
            )
            return
        if pending_product_count(interaction.guild, self.config, self.product_name):
            await interaction.response.send_message(
                "This product now has pending purchase requests. Complete them before removing it.",
                ephemeral=True,
            )
            return
        removed = self.config.vip_roles.pop(self.product_name)
        removed_duration = self.config.role_durations_days.pop(self.product_name, None)
        try:
            self.store.save(self.config)
        except OSError:
            self.config.vip_roles[self.product_name] = removed
            self.config.role_durations_days[self.product_name] = removed_duration
            logger.exception("Could not save VIP product removal")
            await interaction.response.send_message(
                "The product could not be removed. Check the bot's persistent data folder.",
                ephemeral=True,
            )
            return
        await send_admin_audit(
            interaction.guild,
            self.config,
            f"VIP product {product_label(self.product_name)} removed from the shop by {interaction.user}.",
        )
        await interaction.response.edit_message(
            content=f"Removed {product_label(self.product_name)} from the shop. The Discord role itself was not deleted.",
            view=None,
        )

    @discord.ui.button(
        label="Cancel",
        style=discord.ButtonStyle.secondary,
        custom_id="disvip:admin:cancel-product-removal",
        row=0,
    )
    async def cancel(self, interaction: discord.Interaction, button: Button) -> None:
        await interaction.response.edit_message(
            content="Product removal cancelled.", view=None
        )


def register_admin_command(
    tree: app_commands.CommandTree,
    settings: Settings,
    config: ShopConfig,
    store: ShopConfigStore,
    expiration_store: RoleExpirationStore,
) -> None:
    @tree.command(name="vipadmin", description="Manage VIP products and member roles (server managers only)")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_guild=True)
    async def vip_admin(interaction: discord.Interaction) -> None:
        guild = interaction.guild
        user = interaction.user
        if guild is None or guild.id != settings.guild_id:
            await interaction.response.send_message(
                "This control panel is only available in the configured server.", ephemeral=True
            )
            return
        if not isinstance(user, discord.Member) or not (
            user.guild_permissions.manage_guild or user.guild_permissions.administrator
        ):
            await interaction.response.send_message(
                "You need the Manage Server permission to open this panel.", ephemeral=True
            )
            return
        view = AdminDashboardView(user.id, settings, config, store, expiration_store)
        await interaction.response.send_message(
            embed=build_admin_embed(guild, config), view=view, ephemeral=True
        )
