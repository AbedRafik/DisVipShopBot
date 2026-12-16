# DisVipShopBot

A Discord VIP role shop with private purchase tickets and seller approval. Server managers configure the shop from Discord; they do not need to edit Python files or look up Discord IDs.

## What the bot does

- `/vipshop` lets members browse the available VIP roles and request a purchase.
- `/vipadmin` gives server managers a private control panel for shop settings, product creation/removal, and member role changes.
- Sellers approve or reject private purchase requests. Approval assigns the selected Discord role.
- Each VIP product can have an optional role duration in days. A blank duration means permanent access.
- Pending ticket controls are restored after a bot restart.
- Incomplete requests expire after 24 hours; processed tickets are removed automatically.
- The public status page reports whether the bot is connected to Discord.

## First-time setup

1. Create a Discord application and bot in the [Discord Developer Portal](https://discord.com/developers/applications).
2. Invite the bot to your server with `Manage Roles`, `Manage Channels`, `View Channels`, and `Send Messages` permissions. The bot's highest role must sit above the VIP roles it will grant.
3. Install Python 3.11 or newer, clone this repository, and install the dependencies:

   ```bash
   python -m pip install -r requirements.txt
   ```

4. Copy `.env.example` to `.env`. Fill in only `DISCORD_TOKEN` and `GUILD_ID` to get started. The token must remain private.
5. Run the bot:

   ```bash
   python main.py
   ```

6. In your Discord server, a manager with the **Manage Server** permission runs `/vipadmin` and chooses:
   - the category where private purchase tickets are created
   - the trusted Seller role that can view and process tickets
   - the audit-log channel (optional)
   - the Discord role and price for each VIP product
   - which member receives or loses a configured VIP role

   To add a brand-new server role, create it under **Server Settings → Roles** first and move the bot's highest role above it. Then open `/vipadmin` → **Manage VIP products** → **Add product**, select that role, and enter the product name, price, and optional duration in days. Leave the duration field empty for permanent access. To grant or remove a role from a member, open `/vipadmin` → **Manage member roles**, select the member and product, then choose the action. Removing a member's role asks for confirmation.

   The panel saves changes automatically. No Discord IDs need to be copied by hand.

7. Members can then run `/vipshop` to make a purchase request.

## Admin panel

`/vipadmin` is visible to server managers and responds privately. It lets managers choose channels and roles from Discord's own pickers, add products by selecting a Discord role and entering a name, price, and optional duration in days, remove products with confirmation, edit prices, change the role granted by each product, and edit each product's duration. Leave a duration blank or clear it to make future grants permanent. They can also select a member and grant or remove a configured VIP role from that member. Role removals require a second confirmation and are recorded in the audit log.

To avoid losing access to open requests, the panel blocks changes to the ticket category or Seller role while tickets are pending. It also blocks changing or removing a product while that product has pending requests. Complete or reject those requests first, then make the change. Removing a product removes it from the shop catalogue only; it does not delete the Discord role or strip it from existing members. Granting or removing a member's role changes only that member's Discord role; it does not process a payment or modify purchase records.

Settings are saved to `DATA_DIR/shop_config.json`; scheduled role removals are saved separately in `DATA_DIR/role_expirations.json` (defaults to the `data` folder). A duration begins when the role is actually granted: after seller approval or after a manager grants it manually. The expiry worker checks every minute and retries if Discord temporarily refuses a removal. Changing a product's configured duration affects future grants only; existing members keep their already scheduled expiry. Roles whose configured duration is blank remain permanent and are not scheduled for removal.\n\nOn a VPS, keep the entire `DATA_DIR` folder between deployments. On Docker or a hosting platform with an ephemeral filesystem, mount a persistent volume and set `DATA_DIR` to that mount path. Back up both JSON files regularly. The bot now refuses to start if either file is malformed, rather than silently losing expiration schedules and turning temporary roles into permanent ones. Repair or restore the affected file before restarting.

## Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `DISCORD_TOKEN` | Yes | Discord bot token |
| `GUILD_ID` | Yes | Server where slash commands are registered |
| `PAID_VIP_CATEGORY_ID` | No | Optional initial ticket category; can be set with `/vipadmin` |
| `SELLER_ROLE_ID` | No | Optional initial Seller role; can be set with `/vipadmin` |
| `LOG_CHANNEL_ID` | No | Optional initial audit-log channel; can be set with `/vipadmin` |
| `DATA_DIR` | No | Persistent settings directory; defaults to `data` |
| `PORT` | No | Status page port; defaults to `8080` |

Never commit `.env` or paste the bot token into issues, screenshots, or chat messages. If a token is exposed, reset it in the Developer Portal immediately.

## Permissions and payment handling

The bot needs the `Manage Roles` and `Manage Channels` permissions. Its highest role must be above all VIP roles. The Seller role should be restricted to trusted staff because members with this role can read purchase requests and approve or reject them. Server administrators can already see private channels through Discord's administrator permission.

The bot does not process payments. Prices are displayed in credits (`M`). The optional product duration is a whole number of days from the moment the Discord role is granted; the permitted range is 1–36,500 days. Leave it blank for permanent access. Sellers must verify payment outside this bot before approving a request. Do not treat an approval as proof of payment unless your staff has checked it.

## Updating an existing installation

- Upgrade the dependencies with `python -m pip install -r requirements.txt`.
- Add `DATA_DIR` if your host uses a persistent volume.
- Existing tickets created before ticket metadata was introduced cannot be restored automatically. Complete them manually or close and recreate them.
- Review the VIP product role IDs and optional duration settings in `/vipadmin` before opening the shop to members, especially when deploying to a different server.
- The first release with durations treats existing products without a saved `duration_days` field as permanent. Existing manually assigned roles are not retroactively scheduled; use `/vipadmin` → **Manage member roles** to re-grant and schedule a role when needed.

## Development checks

```bash
python -m compileall -q .
python -m unittest discover -s tests -v
ruff check .
```

GitHub Actions runs syntax compilation, unit tests, Ruff, and `pip-audit` across Python 3.11, 3.12, and 3.13 on every push and pull request.

## Design credit

The visual and interaction polish follows the principles of [unslop by Damir Sokolovsky](https://github.com/heydamir/unslop), licensed under CC BY 4.0.
