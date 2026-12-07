import os
import time
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from database import init_db

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")


class RookieBot(commands.Bot):
    """Rookie - All-in-One Discord Utility & Community Bot."""

    def __init__(self):
        self.started_at = time.time()
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True

        activity = discord.Activity(
            type=discord.ActivityType.watching,
            name="over your server | /premium",
        )

        super().__init__(
            command_prefix="!",
            intents=intents,
            activity=activity,
            help_command=None,
        )
        self.tree.error(self.on_app_command_error)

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
        # Initialize persistent multi-tenant database
        await init_db()

        cogs_dir = os.path.join(os.path.dirname(__file__), "cogs")
        for filename in sorted(os.listdir(cogs_dir)):
            if filename.endswith(".py") and not filename.startswith("__"):
                extension = f"cogs.{filename[:-3]}"
                try:
                    await self.load_extension(extension)
                    print(f"Loaded extension: {extension}")
                except Exception as e:
                    print(f"Failed to load extension {extension}: {e}")

        await self.tree.sync()
        print("Rookie slash commands synced successfully!")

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
