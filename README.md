# DisVipShopBot

A Discord bot for selling VIP roles through private purchase tickets and seller approval.

## Features

- `/vipshop` displays the configured VIP role catalogue.
- Members select a role and confirm the displayed price before a private ticket is created.
- Only members with the configured Seller role can approve or reject a ticket.
- Ticket actions are recorded in the configured log channel (or a channel named `logs`).
- Pending ticket controls are restored after a bot restart.
- Pending purchase tickets expire after 24 hours; completed tickets are removed automatically.
- A small status page is served by Waitress, with `/health` reporting Discord gateway readiness.

## Requirements

- Python 3.11 or newer.
- A Discord application and bot created in the [Discord Developer Portal](https://discord.com/developers/applications).
- The bot invited to your server with permission to manage roles and channels, view channels, and send messages.
- The bot's highest role must be above every VIP role it assigns.

## Setup

1. Clone the repository and create a virtual environment.
2. Install the project dependencies:

   ```bash
   python -m pip install -r requirements.txt
   ```

   The dependency ranges are maintained in `requirements.txt` and `pyproject.toml`. Resolve dependencies during installation. The previous `uv.lock` pinned vulnerable transitive releases and has intentionally been removed; generate a fresh lockfile in your own environment if you use uv.
3. Copy `.env.example` to `.env` and replace every `YOUR_...` placeholder with the correct values.
4. Start the bot:

   ```bash
   python main.py
   ```

### Environment variables

| Variable | Required | Description |
|---|---|---|
| `DISCORD_TOKEN` | Yes | Bot token from the Developer Portal. Keep it secret. |
| `GUILD_ID` | Yes | ID of the Discord server where the shop command is registered. |
| `PAID_VIP_CATEGORY_ID` | Yes | Category where private purchase tickets are created. |
| `SELLER_ROLE_ID` | Yes | Role allowed to view and process purchase tickets. |
| `LOG_CHANNEL_ID` | No | Audit-log text-channel ID. If omitted, the bot looks for a text channel named `logs`. |
| `PORT` | No | Status-page port; defaults to `8080`. |

Never commit `.env` or paste your bot token into issues, screenshots, or chat messages. If a token is exposed, reset it in the Developer Portal immediately.

## Discord permissions

The bot needs `Manage Roles` and `Manage Channels` at server level. It also needs permission to view and send messages in the ticket category. Put the bot's highest role above all VIP roles. The Seller role should be assigned only to trusted staff; members with this role can view customer purchase tickets and approve or reject them.

The bot does not require the privileged Message Content or Server Members intents. The `/vipshop` command is registered to the configured server.

## Purchase flow

1. A member runs `/vipshop` and selects a VIP role.
2. The bot shows the selected role and price in a private confirmation message.
3. After confirmation, the bot creates a private ticket visible to the requesting member, the Seller role, and the bot.
4. A seller approves or rejects the request. Approval assigns the configured Discord role.
5. The ticket is closed automatically after processing or after 24 hours without a decision.

Prices are displayed in credits (`M`) and are not processed as payments by this bot. Payment verification is handled by the server's staff outside this application.

## Upgrading from an earlier version

- Add `SELLER_ROLE_ID` to your deployment environment before restarting. It must be the ID of a trusted, non-default staff role, and it must not be one of the purchasable VIP roles.
- Existing tickets created by older versions do not contain the new ticket metadata. They cannot be restored automatically by this version; finish them manually or close and recreate them before relying on restart recovery.
- Check the VIP role IDs in `main.py` and replace them if you deploy the bot to a different Discord server.

## Development checks

Run the standard-library tests with:

```bash
python -m unittest discover -s tests -v
```

Run Ruff:

```bash
ruff check .
```

GitHub Actions runs syntax compilation, unit tests, Ruff, and a dependency vulnerability audit on Python 3.11, 3.12, and 3.13 for every push and pull request.

## Important configuration note

The VIP product catalogue (prices and role IDs) is currently defined in `main.py`. Update those values there when changing products. Do not change the `SELLER_ROLE_ID` environment variable to a public or untrusted role.
