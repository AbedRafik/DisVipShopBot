"""Persistent seller controls for VIP purchase tickets."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

import discord
from discord.ui import Button, View

from role_expirations import RoleExpirationStore
from ticket_metadata import parse_ticket_metadata, serialize_ticket_metadata

logger = logging.getLogger(__name__)
LogSender = Callable[[discord.Guild, str], Awaitable[None]]


class AdminApprovalView(View):
    """A per-ticket persistent view whose buttons are restricted to sellers."""

    def __init__(
        self,
        role_name: str,
        user_id: int,
        channel_id: int,
        vip_roles: dict[str, tuple[float, int]],
        send_log: LogSender,
        seller_role_id: int,
        duration_days: int | None,
        expiration_store: RoleExpirationStore,
    ) -> None:
        super().__init__(timeout=None)
        self.role_name = role_name
        self.user_id = int(user_id)
        self.channel_id = int(channel_id)
        self.vip_roles = vip_roles
        self.send_log = send_log
        self.seller_role_id = int(seller_role_id)
        self.duration_days = duration_days
        self.expiration_store = expiration_store
        self._action_lock = asyncio.Lock()
        self._processed = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        guild = interaction.guild
        user = interaction.user
        if guild is None or not isinstance(user, discord.Member):
            await interaction.response.send_message(
                "This action is only available inside the configured server.", ephemeral=True
            )
            return False
        if interaction.channel_id != self.channel_id:
            await interaction.response.send_message(
                "This control does not belong to the current purchase ticket.", ephemeral=True
            )
            return False

        channel = interaction.channel
        metadata = parse_ticket_metadata(
            channel.topic if isinstance(channel, discord.TextChannel) else None
        )
        if (
            metadata is None
            or metadata["status"] != "pending"
            or metadata["user_id"] != self.user_id
            or metadata["role_name"] != self.role_name
        ):
            await interaction.response.send_message(
                "This purchase request is no longer pending or its ticket data is invalid.",
                ephemeral=True,
            )
            return False

        seller_role = guild.get_role(self.seller_role_id)
        if (
            seller_role is None
            or seller_role.is_default()
            or seller_role.managed
            or self.seller_role_id in {role_id for _, role_id in self.vip_roles.values()}
        ):
            await interaction.response.send_message(
                "The configured Seller role is missing or invalid. Please contact an administrator.",
                ephemeral=True,
            )
            return False
        if seller_role not in user.roles:
            await interaction.response.send_message(
                "You need the Seller role to process purchase requests.", ephemeral=True
            )
            return False
        return True

    async def _get_member(self, guild: discord.Guild) -> discord.Member | None:
        member = guild.get_member(self.user_id)
        if member is not None:
            return member
        try:
            return await guild.fetch_member(self.user_id)
        except discord.NotFound:
            return None
        except discord.HTTPException:
            logger.exception("Could not fetch ticket member %s", self.user_id)
            raise

    async def _mark_processed(
        self, interaction: discord.Interaction, status: str, reason: str
    ) -> None:
        self._processed = True
        for child in self.children:
            if isinstance(child, Button):
                child.disabled = True

        channel = interaction.guild.get_channel(self.channel_id) if interaction.guild else None
        if isinstance(channel, discord.TextChannel):
            current = parse_ticket_metadata(channel.topic)
            if current is not None:
                channel_topic = serialize_ticket_metadata(
                    user_id=current["user_id"],
                    role_name=current["role_name"],
                    message_id=current["message_id"],
                    status=status,
                    duration_days=current.get("duration_days"),
                )
                try:
                    await channel.edit(topic=channel_topic, reason=reason)
                except discord.HTTPException:
                    logger.exception("Could not update ticket status for channel %s", channel.id)

        if interaction.message is not None:
            try:
                await interaction.message.edit(view=self)
            except discord.HTTPException:
                logger.exception("Could not disable processed ticket controls")

    async def _delete_after(self, channel: discord.TextChannel, delay: int, reason: str) -> None:
        await asyncio.sleep(delay)
        try:
            await channel.delete(reason=reason)
        except discord.NotFound:
            pass
        except discord.Forbidden:
            logger.exception("Missing permission to delete ticket channel %s", channel.id)
        except discord.HTTPException:
            logger.exception("Failed to delete ticket channel %s", channel.id)

    async def _send_log_safely(self, guild: discord.Guild, message: str) -> None:
        try:
            await self.send_log(guild, message)
        except discord.HTTPException:
            # Logging must never undo a successful role assignment or ticket decision.
            logger.exception("Failed to write a VIP shop audit log")

    @discord.ui.button(
        label="Approve sale",
        style=discord.ButtonStyle.green,
        custom_id="disvip:ticket:approve",
    )
    async def approve(self, interaction: discord.Interaction, button: Button) -> None:
        async with self._action_lock:
            if self._processed:
                await interaction.response.send_message(
                    "This request has already been processed.", ephemeral=True
                )
                return
            await interaction.response.defer(ephemeral=True, thinking=True)

            guild = interaction.guild
            if guild is None:
                await interaction.followup.send(
                    "The server could not be identified.", ephemeral=True
                )
                return

            role_data = self.vip_roles.get(self.role_name)
            role = guild.get_role(role_data[1]) if role_data else None
            if role is None:
                await interaction.followup.send(
                    "The configured VIP role could not be found. No changes were made.",
                    ephemeral=True,
                )
                return
            if not role.is_assignable():
                await interaction.followup.send(
                    "The bot cannot assign this role. Move its highest role above the VIP "
                    "role and check the Manage Roles permission.",
                    ephemeral=True,
                )
                return

            try:
                member = await self._get_member(guild)
                if member is None:
                    await interaction.followup.send(
                        "The customer is no longer a member of this server. "
                        "The request was not approved.",
                        ephemeral=True,
                    )
                    return
            except discord.HTTPException:
                logger.exception("Could not load member %s for ticket approval", self.user_id)
                await interaction.followup.send(
                    "Discord could not load the customer. The request remains pending; please retry.",
                    ephemeral=True,
                )
                return

            was_already_assigned = role in member.roles
            duration_days = self.duration_days
            previous_expiration = self.expiration_store.get(guild.id, member.id, role.id)
            try:
                if duration_days is None:
                    self.expiration_store.clear_expiration(guild.id, member.id, role.id)
                else:
                    expires_at = datetime.now(timezone.utc) + timedelta(days=duration_days)
                    self.expiration_store.set_expiration(
                        guild.id, member.id, role.id, expires_at
                    )
            except (OSError, ValueError):
                logger.exception(
                    "Could not persist VIP role expiry for member %s", member.id
                )
                await interaction.followup.send(
                    "The role could not be safely scheduled. The sale remains pending. "
                    "Check the bot's persistent data folder and retry.",
                    ephemeral=True,
                )
                return

            if not was_already_assigned:
                try:
                    await member.add_roles(
                        role, reason=f"VIP shop purchase approved by {interaction.user}"
                    )
                except discord.Forbidden:
                    try:
                        if previous_expiration is None:
                            self.expiration_store.clear_expiration(guild.id, member.id, role.id)
                        else:
                            self.expiration_store.set_expiration(
                                guild.id,
                                member.id,
                                role.id,
                                previous_expiration.expires_at,
                            )
                    except (OSError, ValueError):
                        logger.critical(
                            "Could not restore the previous expiry after Discord denied role assignment",
                            exc_info=True,
                        )
                    await interaction.followup.send(
                        "Discord denied the role assignment. Check the bot's Manage Roles "
                        "permission and role hierarchy.",
                        ephemeral=True,
                    )
                    return
                except discord.HTTPException:
                    # The request outcome may be ambiguous. Keep the requested expiry:
                    # the scheduler removes the role if Discord did grant it, or drops
                    # the record when it confirms the member does not have the role.
                    logger.exception("Role assignment result is uncertain for member %s", member.id)
                    await interaction.followup.send(
                        "Discord could not confirm the role change. The request remains pending; "
                        "please retry. Any temporary grant is already scheduled for expiry.",
                        ephemeral=True,
                    )
                    return

            duration_label = "Permanent" if duration_days is None else f"{duration_days} day(s)"
            embed = discord.Embed(
                title="Purchase approved",
                description=(
                    f"**Member:** <@{member.id}>\\n"
                    f"**Role:** {discord.utils.escape_markdown(self.role_name.split('「')[-1].removesuffix('」'))}\\n"
                    f"**Duration:** {duration_label}\\n\\n"
                    "Your purchase has been completed successfully."
                ),
                color=discord.Color.green(),
                timestamp=datetime.now(timezone.utc),
            )
            embed.set_thumbnail(url=member.display_avatar.url)
            embed.set_footer(text=f"Approved by {interaction.user.display_name}")

            channel = interaction.channel
            if not isinstance(channel, discord.TextChannel) or channel.id != self.channel_id:
                channel = guild.get_channel(self.channel_id)
            if not isinstance(channel, discord.TextChannel):
                await self._send_log_safely(
                    guild,
                    f"VIP role {self.role_name.split('「')[-1].removesuffix('」')} was assigned to {member} ({member.id}), "
                    "but its purchase ticket channel could not be found.",
                )
                await interaction.followup.send(
                    "The role was assigned, but the ticket channel is no longer available.",
                    ephemeral=True,
                )
                return

            try:
                await channel.send(
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions(
                        users=[member], roles=False, everyone=False
                    ),
                )
            except discord.HTTPException:
                logger.exception(
                    "Could not send purchase confirmation to channel %s", channel.id
                )
            await self._mark_processed(interaction, "approved", "VIP purchase approved")
            await self._send_log_safely(
                guild,
                f"VIP role {self.role_name.split('「')[-1].removesuffix('」')} approved for {member} ({member.id}) "
                f"by {interaction.user}; duration: {duration_label}.",
            )
            asyncio.create_task(self._delete_after(channel, 10, "Approved VIP purchase"))
            await interaction.followup.send("The purchase has been approved.", ephemeral=True)

    @discord.ui.button(
        label="Reject request",
        style=discord.ButtonStyle.red,
        custom_id="disvip:ticket:reject",
    )
    async def reject(self, interaction: discord.Interaction, button: Button) -> None:
        async with self._action_lock:
            if self._processed:
                await interaction.response.send_message(
                    "This request has already been processed.", ephemeral=True
                )
                return
            await interaction.response.defer(ephemeral=True, thinking=True)

            guild = interaction.guild
            channel = guild.get_channel(self.channel_id) if guild else None
            if guild is None or not isinstance(channel, discord.TextChannel):
                await interaction.followup.send(
                    "The request channel could not be found.", ephemeral=True
                )
                return

            try:
                member = await self._get_member(guild)
            except discord.HTTPException:
                member = None
            member_label = member.display_name if member else f"User ID {self.user_id}"
            embed = discord.Embed(
                title="Request rejected",
                description=(
                    f"The request to purchase **{self.role_name.split('「')[-1].removesuffix('」')}** has been rejected.\n"
                    "This channel will be deleted automatically in 10 seconds."
                ),
                color=discord.Color.red(),
                timestamp=datetime.now(timezone.utc),
            )
            if member is not None:
                embed.set_footer(text=f"Member: {member_label}", icon_url=member.display_avatar.url)

            try:
                await channel.send(embed=embed)
            except discord.HTTPException:
                logger.exception("Could not send rejection notice to channel %s", channel.id)
            await self._mark_processed(interaction, "rejected", "VIP purchase rejected")
            await self._send_log_safely(
                guild,
                f"VIP role request {self.role_name.split('「')[-1].removesuffix('」')} from {member_label} "
                f"({self.user_id}) was rejected by {interaction.user}.",
            )
            asyncio.create_task(self._delete_after(channel, 10, "Rejected VIP purchase"))
            await interaction.followup.send(
                "The purchase request has been rejected.", ephemeral=True
            )
