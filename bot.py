import hashlib
import json
import logging
import os
import time
import traceback
from collections import deque
from typing import Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from database import get_kv, init_db, set_kv
from observability import RUNTIME_METRICS, configure_logging, send_error_alert

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")

logger = configure_logging("rookiebot")


class RookieBot(commands.AutoShardedBot):
    """Rookie - All-in-One Discord Utility & Community Bot."""

    def __init__(self):
        self.started_at = time.time()
        self.http_session: Optional[aiohttp.ClientSession] = None
        self._blocked_messages: deque = deque(maxlen=2048)

        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True

        activity = discord.Activity(
            type=discord.ActivityType.watching,
            name="over your server | /premium",
        )

        member_cache_flags = discord.MemberCacheFlags(joined=True, voice=True)

        super().__init__(
            command_prefix="!",
            intents=intents,
            activity=activity,
            help_command=None,
            member_cache_flags=member_cache_flags,
            max_messages=250,
        )
        self.tree.error(self.on_app_command_error)

    def mark_message_blocked(self, message_id: int):
        """Record a message ID intercepted by AutoMod so downstream listeners skip it."""
        self._blocked_messages.append(int(message_id))

    def is_message_blocked(self, message_id: int) -> bool:
        """Check whether a message ID was already flagged/deleted by AutoMod."""
        return int(message_id) in self._blocked_messages

    def _compute_command_tree_hash(self) -> str:
        """Compute deterministic SHA-256 of current app command definitions."""
        payload = [cmd.to_dict(self.tree) for cmd in sorted(self.tree.get_commands(), key=lambda c: c.name)]
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def on_app_command_completion(self, interaction: discord.Interaction, command: app_commands.Command):
        """Track successful slash command completions."""
        RUNTIME_METRICS.record_command()

    async def on_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        """Global slash command error handler with user-friendly guidance."""
        if isinstance(error, app_commands.MissingPermissions):
            perms = ", ".join(f"`{p}`" for p in error.missing_permissions)
            msg = f"❌ You do not have the required permissions to use this command.\n**Missing:** {perms}"
        elif isinstance(error, app_commands.BotMissingPermissions):
            perms = ", ".join(f"`{p}`" for p in error.missing_permissions)
            msg = f"❌ I do not have the required permissions to execute this command.\n**Missing:** {perms}"
        elif isinstance(error, app_commands.CommandOnCooldown):
            msg = f"⏳ Slow down! Please try again in **{error.retry_after:.1f}s**."
        elif isinstance(error, app_commands.TransformerError):
            msg = (
                f"❌ Invalid selection (`{error.value}` could not be matched).\n"
                "Please **click a `#channel`, `@role`, or `@member` from Discord's popup menu** instead of typing plain text."
            )
        elif isinstance(error, app_commands.NoPrivateMessage):
            msg = "❌ This command can only be used inside a Discord server."
        elif isinstance(error, app_commands.CheckFailure):
            msg = "❌ You do not meet the requirements to run this command."
        else:
            RUNTIME_METRICS.record_error()
            cmd_name = interaction.command.qualified_name if interaction.command else "unknown"
            guild_id = interaction.guild_id or 0
            orig = getattr(error, "original", error)
            tb = "".join(traceback.format_exception(type(orig), orig, orig.__traceback__))
            logger.error("Unhandled slash error in /%s (guild=%s): %s\n%s", cmd_name, guild_id, orig, tb)
            if self.http_session and not self.http_session.closed:
                self.loop.create_task(
                    send_error_alert(
                        self.http_session,
                        f"Unhandled Error in /{cmd_name} (Guild {guild_id})",
                        tb,
                        key=f"slash:{cmd_name}:{type(orig).__name__}",
                    )
                )
            msg = f"❌ An unexpected error occurred: `{error}`"

        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except (discord.HTTPException, discord.NotFound):
            pass

    async def setup_hook(self):
        """Asynchronous initialization hook called before the bot connects."""
        # Initialize persistent multi-tenant database & shared HTTP client session
        await init_db()
        if self.http_session is None or self.http_session.closed:
            self.http_session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12))

        cogs_dir = os.path.join(os.path.dirname(__file__), "cogs")
        for filename in sorted(os.listdir(cogs_dir)):
            if filename.endswith(".py") and not filename.startswith("__"):
                extension = f"cogs.{filename[:-3]}"
                try:
                    await self.load_extension(extension)
                    logger.info("Loaded extension: %s", extension)
                except Exception as e:
                    logger.exception("Failed to load extension %s: %s", extension, e)

        current_hash = self._compute_command_tree_hash()
        prev_hash = await get_kv("cmd_tree_hash")
        force_sync = os.getenv("FORCE_COMMAND_SYNC", "").strip() in ("1", "true", "yes")
        if force_sync or current_hash != prev_hash:
            await self.tree.sync()
            await set_kv("cmd_tree_hash", current_hash)
            logger.info("Synced slash command tree (%s)", current_hash[:12])
        else:
            logger.info("Slash command tree unchanged (%s); skipping redundant global sync.", current_hash[:12])

    async def close(self):
        if self.http_session and not self.http_session.closed:
            await self.http_session.close()
        await super().close()

    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError):
        """Handle prefix command errors cleanly without noisy tracebacks on unknown words."""
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.MissingPermissions):
            perms = ", ".join(f"`{p}`" for p in error.missing_permissions)
            await ctx.send(f"❌ You are missing required permissions: {perms}")
            return
        if isinstance(error, commands.BotMissingPermissions):
            perms = ", ".join(f"`{p}`" for p in error.missing_permissions)
            await ctx.send(f"❌ I am missing required permissions: {perms}")
            return
        logger.error("Prefix command error in %s: %s", getattr(ctx.command, "name", "unknown"), error)
        await ctx.send(f"❌ Command error: `{error}`")


# Backward compatibility alias
UtilityBot = RookieBot


def main():
    if not TOKEN:
        raise ValueError("DISCORD_TOKEN environment variable is not set. Please check your .env file.")

    bot = RookieBot()
    bot.run(TOKEN)


if __name__ == "__main__":
    main()
