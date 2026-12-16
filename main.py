"""Discord VIP shop bot with private purchase tickets and seller approval."""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import tasks
from discord.ui import Button, Select, View
from flask import Flask, jsonify, send_from_directory
from waitress import serve

from admin_approval_view import AdminApprovalView
from admin_panel import register_admin_command
from config import Settings, load_settings
from shop_config import ShopConfigStore
from role_expirations import RoleExpirationStore
from ticket_metadata import parse_ticket_metadata, serialize_ticket_metadata

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("disvipshop")
SETTINGS: Settings = load_settings()

# Internal product keys remain stable so existing purchase tickets can be recovered.
DEFAULT_VIP_ROLES: dict[str, tuple[float, int]] = {
    "💎「VIP Member」": (4, 1389481015751344221),
    "👑「Royal VIP」": (5.5, 1389512894856822854),
    "✨「Star VIP」": (7, 1389511929030250628),
    "🦅「Eagle VIP」": (10, 1389514183237697556),
    "🔱「Mythic VIP」": (16, 1389514017562824725),
}

CONFIG_STORE = ShopConfigStore(SETTINGS.data_dir)
SHOP_CONFIG = CONFIG_STORE.load(SETTINGS, DEFAULT_VIP_ROLES)
VIP_ROLES = SHOP_CONFIG.vip_roles
EXPIRATION_STORE = RoleExpirationStore(SETTINGS.data_dir)

for role_name, (price, role_id) in VIP_ROLES.items():
    if price <= 0 or role_id <= 0:
        raise RuntimeError(f"Invalid VIP role configuration for {role_name!r}")

status_ready = threading.Event()
web_app = Flask(__name__)
PUBLIC_DIR = Path(__file__).resolve().parent / "public"


@web_app.get("/")
def status_page():
    return send_from_directory(PUBLIC_DIR, "index.html")


@web_app.get("/health")
def health_check():
    ready = status_ready.is_set()
    return jsonify({"status": "online" if ready else "starting", "discord_connected": ready}), (
        200 if ready else 503
    )


def start_status_server() -> None:
    """Run the status page using a production WSGI server, not Flask's dev server."""
    def run() -> None:
        try:
            serve(web_app, host="0.0.0.0", port=SETTINGS.port, threads=4)
        except OSError:
            logger.exception("The status server could not bind to port %s", SETTINGS.port)

    threading.Thread(target=run, name="status-web-server", daemon=True).start()


intents = discord.Intents.default()


class VIPBot(discord.Client):
    def __init__(self) -> None:
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self._startup_complete = False

    async def setup_hook(self) -> None:
        guild = discord.Object(id=SETTINGS.guild_id)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        # Register the persistent shop selector only when the catalogue has options.
        if VIP_ROLES:
            self.add_view(VIPSelectView())

    async def validate_guild_configuration(self, guild: discord.Guild) -> None:
        if SHOP_CONFIG.paid_category_id is None:
            logger.warning("Ticket category is not configured. A manager can set it with /vipadmin.")
        else:
            category = guild.get_channel(SHOP_CONFIG.paid_category_id)
            if not isinstance(category, discord.CategoryChannel):
                logger.error("Configured ticket category %s does not exist", SHOP_CONFIG.paid_category_id)

        if SHOP_CONFIG.seller_role_id is None:
            logger.warning("Seller role is not configured. A manager can set it with /vipadmin.")
        else:
            seller_role = guild.get_role(SHOP_CONFIG.seller_role_id)
            if seller_role is None or seller_role.is_default():
                logger.error("Configured Seller role %s does not exist or is invalid", SHOP_CONFIG.seller_role_id)
            elif SHOP_CONFIG.seller_role_id in {role_id for _, role_id in VIP_ROLES.values()}:
                logger.error("The Seller role must not be one of the purchasable VIP roles")

        bot_member = guild.me
        if bot_member is None:
            logger.error("The bot's server member could not be loaded")
            return
        missing = [
            name for name in ("manage_channels", "manage_roles")
            if not getattr(bot_member.guild_permissions, name)
        ]
        if missing:
            logger.error("The bot is missing required server permissions: %s", ", ".join(missing))

        for role_name, (_, role_id) in VIP_ROLES.items():
            role = guild.get_role(role_id)
            if role is None:
                logger.error("Configured VIP role %s (%s) does not exist", role_name, role_id)
            elif not role.is_assignable():
                logger.error("VIP role %s cannot be assigned. Move the bot's highest role above it.", role_name)

    async def restore_pending_ticket_views(self, guild: discord.Guild) -> None:
        if SHOP_CONFIG.paid_category_id is None or SHOP_CONFIG.seller_role_id is None:
            return
        category = guild.get_channel(SHOP_CONFIG.paid_category_id)
        if not isinstance(category, discord.CategoryChannel):
            return

        for channel in category.text_channels:
            metadata = parse_ticket_metadata(channel.topic)
            if metadata is None or metadata["role_name"] not in VIP_ROLES:
                continue
            if metadata["status"] != "pending":
                # A restart must not strand channels already approved or rejected.
                asyncio.create_task(
                    delete_ticket_after(channel, 5, "Completed VIP purchase cleanup")
                )
                continue
            message_id = metadata["message_id"]
            if not message_id:
                logger.warning(
                    "Pending ticket %s has no stored approval message ID; "
                    "seller controls cannot be restored",
                    channel.id,
                )
                continue
            ticket_duration_days = (
                metadata["duration_days"]
                if metadata["duration_configured"]
                else SHOP_CONFIG.role_durations_days.get(metadata["role_name"])
            )
            view = AdminApprovalView(
                metadata["role_name"],
                metadata["user_id"],
                channel.id,
                VIP_ROLES,
                send_log,
                int(SHOP_CONFIG.seller_role_id),
                ticket_duration_days,
                EXPIRATION_STORE,
            )
            self.add_view(view, message_id=message_id)

    async def validate_and_restore(self) -> None:
        guild = self.get_guild(SETTINGS.guild_id)
        if guild is None:
            raise RuntimeError("The configured GUILD_ID is not accessible to this bot")
        await self.validate_guild_configuration(guild)
        await self.restore_pending_ticket_views(guild)


bot = VIPBot()
register_admin_command(bot.tree, SETTINGS, SHOP_CONFIG, CONFIG_STORE, EXPIRATION_STORE)


async def send_log(guild: discord.Guild, message: str) -> None:
    channel: discord.abc.Messageable | None = None
    if SHOP_CONFIG.log_channel_id is not None:
        candidate = guild.get_channel(SHOP_CONFIG.log_channel_id)
        if isinstance(candidate, discord.TextChannel):
            channel = candidate
    else:
        channel = discord.utils.get(guild.text_channels, name="logs")

    if channel is None:
        logger.info("VIP shop audit event: %s", message)
        return
    try:
        await channel.send(message, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        # Logging is best-effort and must not break ticket creation.
        logger.exception("Could not send an audit event to the configured log channel")


async def delete_ticket_after(channel: discord.TextChannel, delay: int, reason: str) -> None:
    await asyncio.sleep(delay)
    try:
        await channel.delete(reason=reason)
    except discord.NotFound:
        pass
    except discord.Forbidden:
        logger.exception("Missing permission to delete ticket channel %s", channel.id)
    except discord.HTTPException:
        logger.exception("Failed to delete ticket channel %s", channel.id)


def find_existing_ticket(
    category: discord.CategoryChannel, user_id: int
) -> discord.TextChannel | None:
    for channel in category.text_channels:
        metadata = parse_ticket_metadata(channel.topic)
        if (
            metadata is not None
            and metadata["status"] == "pending"
            and metadata["user_id"] == user_id
        ):
            return channel
    return None


class VIPSelectView(View):
    def __init__(self) -> None:
        super().__init__(timeout=None)
        if VIP_ROLES:
            self.add_item(VIPSelect())


class VIPSelect(Select):
    def __init__(self) -> None:
        options = [
            discord.SelectOption(
                label=role_name.split("「")[-1].removesuffix("」"),
                description=(
                    f"{price:g}M · "
                    f"{'Permanent' if SHOP_CONFIG.role_durations_days.get(role_name) is None else str(SHOP_CONFIG.role_durations_days[role_name]) + ' days'}"
                ),
                value=role_name,
            )
            for role_name, (price, _) in VIP_ROLES.items()
        ]
        super().__init__(
            placeholder="Select a VIP role",
            options=options,
            custom_id="disvip:shop:select-role",
            min_values=1,
            max_values=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        role_name = self.values[0]
        if not isinstance(interaction.user, discord.Member) or interaction.guild is None:
            await interaction.response.send_message(
                "This shop can only be used inside the configured Discord server.", ephemeral=True
            )
            return

        role_data = VIP_ROLES.get(role_name)
        role = interaction.guild.get_role(role_data[1]) if role_data else None
        if role is None:
            await interaction.response.send_message(
                "This role is temporarily unavailable. Please contact an administrator.",
                ephemeral=True,
            )
            return
        if role in interaction.user.roles:
            await interaction.response.send_message(
                "You already have this VIP role.", ephemeral=True
            )
            return
        if not role.is_assignable():
            await interaction.response.send_message(
                "The shop is temporarily unable to grant this role. "
                "Please contact an administrator.",
                ephemeral=True,
            )
            return

        price = role_data[0]
        duration_days = SHOP_CONFIG.role_durations_days.get(role_name)
        duration_label = (
            "Permanent"
            if duration_days is None
            else f"{duration_days} day(s) after approval"
        )
        embed = discord.Embed(
            title="Confirm Your VIP Purchase",
            description=(
                f"**Role:** {role_name.split('「')[-1].removesuffix('」')}\n"
                f"**Price:** `{price:g}M` credits\n\n"
                "Confirm to create a private purchase ticket for the Seller team."
            ),
            color=discord.Color.gold(),
        )
        embed.add_field(name="Role duration", value=duration_label, inline=False)
        await interaction.response.send_message(
            embed=embed,
            view=ConfirmPurchaseView(role_name, interaction.user.id),
            ephemeral=True,
        )


PURCHASE_CREATION_LOCK = asyncio.Lock()


class ConfirmPurchaseView(View):
    def __init__(self, role_name: str, user_id: int) -> None:
        super().__init__(timeout=180)
        self.role_name = role_name
        self.user_id = user_id

    @discord.ui.button(
        label="Confirm Purchase",
        style=discord.ButtonStyle.primary,
        custom_id="disvip:shop:confirm-purchase",
    )
    async def confirm(self, interaction: discord.Interaction, button: Button) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                "This checkout belongs to another member.", ephemeral=True
            )
            return
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "This checkout is only available inside the configured server.", ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        member = interaction.user

        # Serialize ticket creation to prevent double-clicks or parallel checkout sessions
        # from creating multiple pending tickets for the same member.
        async with PURCHASE_CREATION_LOCK:
            await self._create_ticket(interaction, guild, member)

    async def _create_ticket(
        self, interaction: discord.Interaction, guild: discord.Guild, member: discord.Member
    ) -> None:
        category = (
            guild.get_channel(SHOP_CONFIG.paid_category_id)
            if SHOP_CONFIG.paid_category_id is not None else None
        )
        seller_role = (
            guild.get_role(SHOP_CONFIG.seller_role_id)
            if SHOP_CONFIG.seller_role_id is not None else None
        )
        role_data = VIP_ROLES.get(self.role_name)
        vip_role = guild.get_role(role_data[1]) if role_data else None

        if (
            not isinstance(category, discord.CategoryChannel)
            or seller_role is None
            or vip_role is None
        ):
            await interaction.followup.send(
                "The shop is not fully configured. Ask a server manager to run /vipadmin "
                "and choose a ticket category and Seller role. No ticket was created.",
                ephemeral=True,
            )
            return
        if (
            seller_role.is_default()
            or seller_role.managed
            or seller_role.id in {role_id for _, role_id in VIP_ROLES.values()}
        ):
            logger.error("Refusing to create a ticket with an invalid Seller role (%s)", seller_role.id)
            await interaction.followup.send(
                "The Seller role is configured incorrectly. A manager must choose a separate, "
                "trusted staff role in /vipadmin. No ticket was created.",
                ephemeral=True,
            )
            return
        if vip_role in member.roles:
            await interaction.followup.send("You already have this VIP role.", ephemeral=True)
            return
        if not vip_role.is_assignable():
            await interaction.followup.send(
                "The bot cannot assign this VIP role right now. Please contact an administrator.",
                ephemeral=True,
            )
            return

        existing = find_existing_ticket(category, member.id)
        if existing is not None:
            await interaction.followup.send(
                f"You already have a pending purchase ticket: {existing.mention}", ephemeral=True
            )
            return

        bot_member = guild.me
        if bot_member is None:
            await interaction.followup.send(
                "The bot could not verify its server permissions.", ephemeral=True
            )
            return

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
            seller_role: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            ),
            bot_member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
                manage_messages=True,
            ),
        }
        duration_days = SHOP_CONFIG.role_durations_days.get(self.role_name)
        metadata_topic = serialize_ticket_metadata(
            user_id=member.id,
            role_name=self.role_name,
            message_id=None,
            status="pending",
            duration_days=duration_days,
        )

        channel: discord.TextChannel | None = None
        try:
            channel = await guild.create_text_channel(
                name=f"purchase-{member.id}",
                category=category,
                overwrites=overwrites,
                topic=metadata_topic,
                reason=f"VIP purchase request from {member} ({member.id})",
            )
            view = AdminApprovalView(
                self.role_name,
                member.id,
                channel.id,
                VIP_ROLES,
                send_log,
                int(SHOP_CONFIG.seller_role_id),
                duration_days,
                EXPIRATION_STORE,
            )
            price = role_data[0]
            duration_label = (
                "Permanent"
                if duration_days is None
                else f"{duration_days} day(s) after approval"
            )
            embed = discord.Embed(
                title="New VIP Purchase Request",
                description=(
                    f"**Member:** {member.mention}\n"
                    f"**Requested role:** {self.role_name.split('「')[-1].removesuffix('」')}\n"
                    f"**Price:** `{price:g}M` credits\n\n"
                    "The Seller team can approve or reject this request using the buttons below."
                ),
                color=discord.Color.gold(),
                timestamp=datetime.now(timezone.utc),
            )
            embed.add_field(name="Role duration", value=duration_label, inline=True)
            embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
            embed.set_thumbnail(url=member.display_avatar.url)
            embed.set_footer(text="Private purchase ticket · Expires after 24 hours")
            request_message = await channel.send(embed=embed, view=view)
            await channel.edit(
                topic=serialize_ticket_metadata(
                    user_id=member.id,
                    role_name=self.role_name,
                    message_id=request_message.id,
                    status="pending",
                    duration_days=duration_days,
                )
            )
        except discord.Forbidden:
            logger.exception("Discord denied ticket creation for member %s", member.id)
            if channel is not None:
                try:
                    await channel.delete(reason="Incomplete VIP purchase ticket setup")
                except discord.HTTPException:
                    logger.exception("Could not remove incomplete ticket channel %s", channel.id)
            await interaction.followup.send(
                "Discord denied ticket creation. Please contact an administrator to check "
                "the bot's channel permissions.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            logger.exception("Failed to create VIP purchase ticket for member %s", member.id)
            if channel is not None:
                try:
                    await channel.delete(reason="Incomplete VIP purchase ticket setup")
                except discord.HTTPException:
                    logger.exception("Could not remove incomplete ticket channel %s", channel.id)
            await interaction.followup.send(
                "Discord could not create your ticket. Please try again in a moment.",
                ephemeral=True,
            )
            return

        await send_log(
            guild,
            f"New VIP purchase request: {member} ({member.id}) requested "
            f"{self.role_name.split('「')[-1].removesuffix('」')}.",
        )
        await interaction.followup.send(
            f"Your private purchase ticket has been created: {channel.mention}", ephemeral=True
        )
        self.stop()


@bot.tree.command(name="vipshop", description="Browse and purchase VIP roles")
@app_commands.guild_only()
@app_commands.checks.cooldown(1, 5.0, key=lambda interaction: interaction.user.id)
async def vip_shop(interaction: discord.Interaction) -> None:
    if not VIP_ROLES:
        await interaction.response.send_message(
            "The VIP shop is currently unavailable. Please contact a server manager.",
            ephemeral=True,
        )
        return
    description_lines = [
        f"**{role_name.split('「')[-1].removesuffix('」')}** — `{price:g}M` credits — "
        f"{'Permanent' if SHOP_CONFIG.role_durations_days.get(role_name) is None else str(SHOP_CONFIG.role_durations_days[role_name]) + ' days'}"
        for role_name, (price, _) in VIP_ROLES.items()
    ]
    embed = discord.Embed(
        title="VIP Role Shop",
        description=(
            "\n".join(description_lines)
            + "\n\nSelect a role below to review its price and confirm your purchase."
        ),
        color=discord.Color.gold(),
    )
    await interaction.response.send_message(embed=embed, view=VIPSelectView())


@bot.tree.error
async def on_app_command_error(
    interaction: discord.Interaction, error: app_commands.AppCommandError
) -> None:
    if isinstance(error, app_commands.CommandOnCooldown):
        message = f"Please wait {error.retry_after:.1f} seconds before using this command again."
    else:
        logger.error(
            "Application command failed",
            exc_info=(type(error), error, error.__traceback__),
        )
        message = "Something went wrong while processing this command. Please try again later."

    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


@tasks.loop(minutes=10)
async def auto_cleanup_channels() -> None:
    guild = bot.get_guild(SETTINGS.guild_id)
    if guild is None:
        return
    if SHOP_CONFIG.paid_category_id is None:
        return
    category = guild.get_channel(SHOP_CONFIG.paid_category_id)
    if not isinstance(category, discord.CategoryChannel):
        logger.error("Purchase category %s is missing", SHOP_CONFIG.paid_category_id)
        return

    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    for channel in category.text_channels:
        metadata = parse_ticket_metadata(channel.topic)
        if metadata is None or metadata["status"] != "pending":
            continue
        if channel.created_at >= cutoff:
            continue
        try:
            await channel.send("This purchase request has expired and will now be closed.")
        except discord.HTTPException:
            logger.warning("Could not send expiry notice to ticket %s", channel.id)
        await delete_ticket_after(channel, 5, "VIP purchase ticket expired after 24 hours")


@tasks.loop(minutes=1)
async def expire_vip_roles() -> None:
    now = datetime.now(timezone.utc)
    for expiration in EXPIRATION_STORE.due(now):
        if expiration.guild_id != SETTINGS.guild_id:
            logger.error(
                "Ignoring VIP expiry record for unconfigured guild %s",
                expiration.guild_id,
            )
            continue
        guild = bot.get_guild(expiration.guild_id)
        if guild is None:
            continue

        member = guild.get_member(expiration.member_id)
        if member is None:
            try:
                member = await guild.fetch_member(expiration.member_id)
            except discord.NotFound:
                try:
                    EXPIRATION_STORE.clear_expiration(
                        expiration.guild_id, expiration.member_id, expiration.role_id
                    )
                except OSError:
                    logger.exception("Could not clear expiry for departed member %s", expiration.member_id)
                continue
            except discord.HTTPException:
                logger.warning("Could not fetch member %s to expire a VIP role", expiration.member_id)
                continue

        role = guild.get_role(expiration.role_id)
        if role is None or role not in member.roles:
            try:
                EXPIRATION_STORE.clear_expiration(
                    expiration.guild_id, expiration.member_id, expiration.role_id
                )
            except OSError:
                logger.exception("Could not clear stale VIP expiry for member %s", expiration.member_id)
            continue

        if not role.is_assignable():
            logger.error(
                "Cannot expire VIP role %s from member %s because role hierarchy or Manage Roles is invalid",
                role.id,
                member.id,
            )
            continue

        try:
            await member.remove_roles(
                role,
                reason="VIP role duration expired",
            )
        except discord.Forbidden:
            logger.exception(
                "Discord denied expiration of role %s from member %s",
                role.id,
                member.id,
            )
            continue
        except discord.HTTPException:
            logger.exception(
                "Could not expire VIP role %s from member %s",
                role.id,
                member.id,
            )
            continue

        try:
            EXPIRATION_STORE.clear_expiration(
                expiration.guild_id, expiration.member_id, expiration.role_id
            )
        except OSError:
            # The next pass sees that the role is already absent and safely clears the record.
            logger.exception("Role expired, but its expiry record could not be removed")

        await send_log(
            guild,
            f"VIP role {role.name} expired and was removed from {member} ({member.id}).",
        )


@auto_cleanup_channels.before_loop
async def before_auto_cleanup() -> None:
    await bot.wait_until_ready()


@bot.event
async def on_ready() -> None:
    if bot._startup_complete:
        return
    await bot.validate_and_restore()
    bot._startup_complete = True
    status_ready.set()
    if not auto_cleanup_channels.is_running():
        auto_cleanup_channels.start()
    if not expire_vip_roles.is_running():
        expire_vip_roles.start()
    logger.info("Connected as %s (ID: %s)", bot.user, bot.user.id if bot.user else "unknown")


@bot.event
async def on_disconnect() -> None:
    status_ready.clear()
    logger.warning("Disconnected from Discord gateway")


@bot.event
async def on_resumed() -> None:
    status_ready.set()
    logger.info("Discord gateway session resumed")


if __name__ == "__main__":
    start_status_server()
    bot.run(SETTINGS.discord_token)
