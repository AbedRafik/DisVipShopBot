import discord
from discord.ui import View, Button
import asyncio
from datetime import datetime

class AdminApprovalView(View):
    def __init__(self, role_name, user_id, channel_id, VIP_ROLES, send_log):
        super().__init__(timeout=None)
        self.role_name = role_name
        self.user_id = user_id
        self.channel_id = channel_id
        self.VIP_ROLES = VIP_ROLES
        self.send_log = send_log

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        seller_role_id = 123456789012345678  # ← Set the seller role ID here
        seller_role = interaction.guild.get_role(seller_role_id)
        if seller_role not in interaction.user.roles:
            await interaction.response.send_message("❌ This button is only available to members with the Seller role.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="✅ Approve Sale", style=discord.ButtonStyle.green, emoji="💰")
    async def approve(self, interaction: discord.Interaction, button: Button):
        guild = interaction.guild
        member = guild.get_member(self.user_id)
        _, role_id = self.VIP_ROLES.get(self.role_name, (None, None))
        role = guild.get_role(role_id) if role_id else None

        if not member:
            await interaction.response.send_message("❌ The user could not be found in the server (they may have left).", ephemeral=True)
            return

        if not role:
            await interaction.response.send_message("❌ The role could not be found. Make sure the role ID is correct and the role exists.", ephemeral=True)
            return

        await member.add_roles(role)

        embed = discord.Embed(
            title="🎉 Congratulations!",
            description=(
                f"👤 **Member:** {member.mention}\n"
                f"🏅 **Role:** {role.name}\n"
                "\n✅ Your purchase has been completed successfully.\n"
                "Thank you for your support! 💖"
            ),
            color=discord.Color.green(),
            timestamp=datetime.utcnow()
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.set_footer(text="Approved by the administration")

        await interaction.channel.send(embed=embed)
        await self.send_log(guild, f"✅ Role {role.name} was sold to {member.name}")
        await interaction.response.defer()
        await asyncio.sleep(5)
        channel = guild.get_channel(self.channel_id)
        if channel:
            await channel.delete()

    @discord.ui.button(label="❌ Reject Request", style=discord.ButtonStyle.red, emoji="🚫")
    async def reject(self, interaction: discord.Interaction, button: Button):
        guild = interaction.guild
        member = guild.get_member(self.user_id)

        embed = discord.Embed(
            title="📋 Request Rejected",
            description=(
                f"❌ Your request to purchase the **{self.role_name}** role has been rejected.\n"
                "This channel will be deleted automatically in 30 seconds."
            ),
            color=discord.Color.red(),
            timestamp=datetime.utcnow()
        )

        if member:
            embed.set_footer(text=f"Member: {member.display_name}", icon_url=member.display_avatar.url)

        await interaction.channel.send(embed=embed)
        await self.send_log(guild, f"❌ The request for {self.role_name} from user ID {self.user_id} was rejected")
        await interaction.response.defer()
        await asyncio.sleep(30)
        channel = guild.get_channel(self.channel_id)
        if channel:
            await channel.delete()

    async def send_request_message(self, channel, member):
        color = discord.Color.gold() if "VIP" in self.role_name else discord.Color.blue()
        overwrite = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        await channel.set_permissions(member, overwrite=overwrite)

        embed = discord.Embed(
            title="📬 New Role Purchase Request",
            description=(
                f"👤 **Member:** {member.mention}\n"
                f"🔖 **Requested role:** {self.role_name}\n\n"
                "Please use the buttons below to approve or reject this request."
            ),
            color=color,
            timestamp=datetime.utcnow()
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.set_footer(text="Request date • This channel will be deleted automatically after processing")

        await channel.send(embed=embed, view=self)



