import discord
from discord.ext import tasks
from discord import app_commands
from discord.ui import View, Button, Select
import os
import asyncio
from dotenv import load_dotenv
from datetime import datetime, timedelta, timezone
from admin_approval_view import AdminApprovalView
from flask import Flask, send_from_directory
import threading

# =======================
# Flask keep-alive page setup
# =======================
app = Flask(__name__, static_folder='public')

@app.route('/')
def index():
    return send_from_directory(app.static_folder, 'index.html')

def run_flask():
    app.run(host='0.0.0.0', port=8080)

threading.Thread(target=run_flask, daemon=True).start()

# =======================
# Load environment variables
# =======================
load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")
PAID_CATEGORY_ID = int(os.getenv("PAID_VIP_CATEGORY_ID"))
GUILD_ID = int(os.getenv("GUILD_ID"))

# =======================
# Configure Discord permissions
# =======================
intents = discord.Intents.default()
intents.guilds = True
intents.members = True
intents.message_content = True

class VIPBot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self.channel_creation_times: dict[int, datetime] = {}

    async def setup_hook(self):
        guild = discord.Object(id=GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)

bot = VIPBot()

# =======================
# VIP role data
# =======================
VIP_ROLES = {
    "💎「VIP Member」": (4, 1389481015751344221),
    "👑「Royal VIP」": (5.5, 1389512894856822854),
    "✨「Star VIP」": (7, 1389511929030250628),
    "🦅「Eagle VIP」": (10, 1389514183237697556),
    "🔱「Mythic VIP」": (16, 1389514017562824725)
}

async def send_log(guild: discord.Guild, message: str):
    log_channel = discord.utils.get(guild.text_channels, name="logs")
    if log_channel:
        await log_channel.send(message)

# =======================
# Interactive UI components
# =======================
class VIPSelectView(View):
    def __init__(self):
        super().__init__(timeout=None)
        self.selected_role: str | None = None
        self.add_item(VIPSelect(self))
        self.add_item(PurchaseButton(self))

class VIPSelect(Select):
    def __init__(self, parent_view: 'VIPSelectView'):
        self.parent_view = parent_view
        options = [
            discord.SelectOption(label=role, description=f"Price: {VIP_ROLES[role][0]}M", value=role)
            for role in VIP_ROLES
        ]
        super().__init__(placeholder="Select a role to purchase...", options=options)

    async def callback(self, interaction: discord.Interaction):
        self.parent_view.selected_role = self.values[0]
        await interaction.response.send_message(f"✅ Selected role: **{self.values[0]}**", ephemeral=True)

class PurchaseButton(Button):
    def __init__(self, parent_view: 'VIPSelectView'):
        super().__init__(label="🛒 Continue to Checkout", style=discord.ButtonStyle.green)
        self.parent_view = parent_view

    async def callback(self, interaction: discord.Interaction):
        if not self.parent_view.selected_role:
            await interaction.response.send_message("❌ Please select a role first.", ephemeral=True)
            return
        view = ConfirmPurchaseView(self.parent_view.selected_role)
        await interaction.response.send_message(view=view, ephemeral=True)

class ConfirmPurchaseView(View):
    def __init__(self, role_name: str):
        super().__init__(timeout=None)
        self.role_name = role_name
        confirm_btn = Button(label="✅ Confirm Purchase", style=discord.ButtonStyle.primary, emoji="💳")
        confirm_btn.callback = self.handle_confirmation
        self.add_item(confirm_btn)

    async def handle_confirmation(self, interaction: discord.Interaction):
        guild = interaction.guild
        member = interaction.user

        # Create the request channel under the paid category
        category = guild.get_channel(PAID_CATEGORY_ID)
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(view_channel=True, send_messages=False, read_message_history=True),
        }
        channel = await guild.create_text_channel(name=f"purchase-{member.name}", category=category, overwrites=overwrites)
        bot.channel_creation_times[channel.id] = datetime.now(timezone.utc)

        # Create the approval/rejection view
        view = AdminApprovalView(self.role_name, member.id, channel.id, VIP_ROLES, send_log)

        # ===== Improved, modern embed =====
        price = VIP_ROLES[self.role_name][0]
        embed = discord.Embed(
            title="🛒 New Role Purchase Request",
            description=(
                f"👤 **Member:** {member.mention}\n"
                f"💎 **Requested role:** {self.role_name}\n"
                f"💰 **Price:** `{price}M` credits\n\n"
                "Please use the buttons below to approve or reject this request."
            ),
            color=discord.Color.gold(),
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_author(name=member.display_name, icon_url=member.display_avatar.url)
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.set_footer(text="Request ID • The channel will be deleted automatically after processing")

        await channel.send(embed=embed, view=view)

        await interaction.response.send_message(
            f"📨 A private channel has been created to process your request: {channel.mention}",
            ephemeral=True
        )

# =======================
# VIP shop command
# =======================
@bot.tree.command(name="vipshop", description="Display the paid VIP role shop")
async def vip_shop(interaction: discord.Interaction):
    desc_lines = []
    for name, (price, _) in VIP_ROLES.items():
        emoji = name.split("「")[0]
        desc_lines.append(f"{emoji} **{name}**: `{price}M` credits")
    embed = discord.Embed(
        title="🏆 Paid Role Catalog",
        description="\n".join(desc_lines) + "\n\nChoose a role from the menu, then click 'Continue to Checkout'.",
        color=discord.Color.blurple()
    )
    await interaction.response.send_message(embed=embed, view=VIPSelectView())

# =======================
# Clean up expired channels
# =======================
@tasks.loop(minutes=10)
async def auto_cleanup_channels():
    now = datetime.now(timezone.utc)
    expired = [cid for cid, created in bot.channel_creation_times.items() if (now - created) > timedelta(hours=24)]
    for cid in expired:
        ch = bot.get_channel(cid)
        if ch:
            try:
                await ch.send("⏳ The request has expired. This channel will be deleted.")
                await asyncio.sleep(5)
                await ch.delete(reason="24-hour request timeout")
            except Exception:
                pass
        bot.channel_creation_times.pop(cid, None)

# =======================
# Bot readiness
# =======================
@bot.event
async def on_ready():
    print(f"✅ Bot connected as {bot.user}")
    auto_cleanup_channels.start()

# =======================
# Start the bot
# =======================
if TOKEN:
    bot.run(TOKEN)
else:
    raise RuntimeError("DISCORD_TOKEN is missing from the environment variables")


