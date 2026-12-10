import logging
import os
from typing import Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from database import get_guild_settings, save_bot_telemetry, sync_bot_guilds, update_guild_setting, upsert_user_profiles

logger = logging.getLogger("rookiebot.events")


class Events(commands.Cog):
    """Global event listeners, onboarding cards, customizable welcome & leave cards."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def cog_unload(self):
        if self.telemetry_loop.is_running():
            self.telemetry_loop.cancel()
        if self.topgg_sync_loop.is_running():
            self.topgg_sync_loop.cancel()

    async def _sync_telemetry(self):
        """Publish live bot guild/user/command counts and installed guild roster to shared SQLite."""
        guild_count = len(self.bot.guilds)
        user_count = sum((g.member_count or 0) for g in self.bot.guilds)
        cmd_count = len(self.bot.tree.get_commands())
        started_at = getattr(self.bot, "started_at", 0.0)
        guild_rows = []
        profiles = []
        for g in self.bot.guilds:
            guild_rows.append(
                {
                    "guild_id": g.id,
                    "name": g.name,
                    "member_count": g.member_count if g.member_count is not None else len(g.members),
                    "owner_id": g.owner_id or 0,
                    "icon_hash": g.icon.key if g.icon else None,
                    "joined_at": g.me.joined_at.timestamp() if (g.me and g.me.joined_at) else 0.0,
                }
            )
            if len(profiles) < 2000:
                for m in g.members:
                    if not m.bot and m.display_name:
                        profiles.append(
                            {
                                "user_id": m.id,
                                "username": m.display_name,
                                "avatar_url": m.display_avatar.url if m.display_avatar else None,
                            }
                        )
                    if len(profiles) >= 2000:
                        break
        try:
            await save_bot_telemetry(guild_count, user_count, cmd_count, started_at)
            await sync_bot_guilds(guild_rows)
            if profiles:
                await upsert_user_profiles(profiles)
        except Exception as exc:
            logger.warning("Telemetry sync failed: %s", exc)

    async def _post_topgg_stats(self) -> Optional[int]:
        """Push live server count to Top.gg when TOPGG_TOKEN is configured."""
        token = os.getenv("TOPGG_TOKEN", "").strip()
        if not token:
            return None
        bot_id = str(self.bot.user.id) if self.bot.user else os.getenv("DISCORD_CLIENT_ID", "").strip()
        if not bot_id:
            return None

        url = os.getenv("TOPGG_API_URL", f"https://top.gg/api/bots/{bot_id}/stats").strip()
        payload = {"server_count": len(self.bot.guilds)}
        headers = {"Authorization": token, "Content-Type": "application/json"}
        shared_session = getattr(self.bot, "http_session", None)
        own_session = shared_session is None or shared_session.closed
        session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) if own_session else shared_session
        try:
            async with session.post(url, json=payload, headers=headers) as resp:
                # Support both Top.gg legacy tokens (raw header) and v1 tokens (Bearer prefix).
                if resp.status == 401 and not token.lower().startswith("bearer "):
                    headers["Authorization"] = f"Bearer {token}"
                    async with session.post(url, json=payload, headers=headers) as retry_resp:
                        return retry_resp.status
                return resp.status
        except Exception as exc:
            logger.warning("Top.gg stats sync failed: %s", exc)
            return None
        finally:
            if own_session and not session.closed:
                await session.close()

    @tasks.loop(minutes=5.0)
    async def telemetry_loop(self):
        await self._sync_telemetry()

    @telemetry_loop.before_loop
    async def before_telemetry_loop(self):
        await self.bot.wait_until_ready()

    @tasks.loop(minutes=30.0)
    async def topgg_sync_loop(self):
        status = await self._post_topgg_stats()
        if status and status >= 400:
            print(f"Top.gg stats sync returned HTTP {status}")

    @topgg_sync_loop.before_loop
    async def before_topgg_sync_loop(self):
        await self.bot.wait_until_ready()

    async def _update_presence(self):
        """Update bot status to show live server count and help entry point."""
        guild_count = len(self.bot.guilds)
        server_word = "server" if guild_count == 1 else "servers"
        activity = discord.Activity(
            type=discord.ActivityType.watching,
            name=f"/help • {guild_count} {server_word}",
        )
        try:
            await self.bot.change_presence(activity=activity)
        except Exception:
            pass

    @commands.Cog.listener()
    async def on_ready(self):
        """Fires when bot is connected and ready."""
        print(f"Logged in as {self.bot.user} (ID: {self.bot.user.id})")
        await self._update_presence()
        await self._sync_telemetry()
        if not self.telemetry_loop.is_running():
            self.telemetry_loop.start()
        if os.getenv("TOPGG_TOKEN", "").strip() and not self.topgg_sync_loop.is_running():
            self.topgg_sync_loop.start()
        print(f"RookieBot is ready across {len(self.bot.guilds)} server(s)!")

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        """Update live server count and send a clean quick-start guide on server join."""
        await self._update_presence()
        await self._sync_telemetry()

        target = guild.system_channel
        if not target or not guild.me or not target.permissions_for(guild.me).send_messages:
            target = next(
                (
                    ch
                    for ch in guild.text_channels
                    if guild.me and ch.permissions_for(guild.me).send_messages and ch.permissions_for(guild.me).embed_links
                ),
                None,
            )
        if not target:
            return

        web_url = os.getenv("WEB_BASE_URL", "").strip()
        web_line = f"\n🌐 **Web Dashboard:** {web_url}" if web_url else ""
        embed = discord.Embed(
            title="🚀 Thanks for adding RookieBot!",
            description=(
                "Configure everything in under 1 minute using `/settings` (or in your browser).\n\n"
                "**⚡ Quick Start:**\n"
                "• `/settings` — Toggle AutoMod shields & bind Mod-Logs, Welcome & Suggestions channels\n"
                "• `/help` *(or `!help`)* — Browse all **79 slash commands**\n"
                "• `/ticketsetup`, `/verifysetup`, `/counting setup` — Launch community panels\n\n"
                "**📌 Important Role Tip:** Drag the **RookieBot** role above your member/VIP roles in "
                "**Server Settings → Roles** so self-roles & moderation work smoothly."
                f"{web_line}\n📚 **Wiki:** https://github.com/rk-ranjith0143/RookieBot/wiki"
            ),
            color=0x5865F2,
            timestamp=discord.utils.utcnow(),
        )
        try:
            await target.send(embed=embed)
        except (discord.Forbidden, discord.HTTPException):
            pass

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        """Keep live server count accurate when leaving a server."""
        await self._update_presence()
        await self._sync_telemetry()

    @app_commands.command(name="setwelcome", description="Configure automated welcome greetings and custom channel")
    @app_commands.describe(
        channel="Text channel for welcome cards (leave blank to disable, or set auto_create=True)",
        custom_message="Custom template (use {user}, {username}, {server}, {count})",
        auto_create="Auto-create #welcome if no channel is selected",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def setwelcome(
        self,
        interaction: discord.Interaction,
        channel: Optional[discord.TextChannel] = None,
        custom_message: Optional[str] = None,
        auto_create: bool = False,
    ):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("❌ This command must be used in a server.", ephemeral=True)
            return

        was_created = False
        if channel is None and auto_create:
            from cogs.settings import ensure_text_channel
            channel, was_created = await ensure_text_channel(guild, None, "welcome")
            if not channel:
                await interaction.response.send_message("❌ Missing `Manage Channels` permission to auto-create `#welcome`.", ephemeral=True)
                return

        channel_id = channel.id if channel else None
        await update_guild_setting(guild.id, "welcome_channel_id", channel_id)
        if custom_message is not None:
            await update_guild_setting(guild.id, "welcome_message", custom_message.strip())

        if channel:
            msg_preview = custom_message or "Default Embed Welcome Card"
            created_note = " *(auto-created)*" if was_created else ""
            embed = discord.Embed(
                title="👋 Welcome System Configured",
                description=(
                    f"New member greetings will be sent to {channel.mention}{created_note}.\n\n"
                    f"**Template:** `{msg_preview}`"
                ),
                color=discord.Color.green(),
                timestamp=discord.utils.utcnow(),
            )
            embed.set_footer(text="Tags supported: {user}, {username}, {server}, {count}")
            await interaction.response.send_message(embed=embed)
        else:
            await interaction.response.send_message("🛑 Welcome greetings have been **disabled**.", ephemeral=True)

    @app_commands.command(name="setleave", description="Configure automated departure/goodbye messages")
    @app_commands.describe(
        channel="Text channel for leave cards (leave blank to disable, or set auto_create=True)",
        custom_message="Custom template (use {username}, {server}, {count})",
        auto_create="Auto-create #goodbye if no channel is selected",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def setleave(
        self,
        interaction: discord.Interaction,
        channel: Optional[discord.TextChannel] = None,
        custom_message: Optional[str] = None,
        auto_create: bool = False,
    ):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("❌ This command must be used in a server.", ephemeral=True)
            return

        was_created = False
        if channel is None and auto_create:
            from cogs.settings import ensure_text_channel
            channel, was_created = await ensure_text_channel(guild, None, "goodbye")
            if not channel:
                await interaction.response.send_message("❌ Missing `Manage Channels` permission to auto-create `#goodbye`.", ephemeral=True)
                return

        channel_id = channel.id if channel else None
        await update_guild_setting(guild.id, "leave_channel_id", channel_id)
        if custom_message is not None:
            await update_guild_setting(guild.id, "leave_message", custom_message.strip())

        if channel:
            msg_preview = custom_message or "Default Goodbye Embed"
            created_note = " *(auto-created)*" if was_created else ""
            embed = discord.Embed(
                title="👋 Leave Messages Configured",
                description=(
                    f"Departure notices will be sent to {channel.mention}{created_note}.\n\n"
                    f"**Template:** `{msg_preview}`"
                ),
                color=discord.Color.orange(),
                timestamp=discord.utils.utcnow(),
            )
            embed.set_footer(text="Tags supported: {username}, {server}, {count}")
            await interaction.response.send_message(embed=embed)
        else:
            await interaction.response.send_message("🛑 Leave notices have been **disabled**.", ephemeral=True)

    def _build_welcome_message(self, member: discord.Member, guild: discord.Guild, custom_tpl: Optional[str]):
        member_count = guild.member_count if guild.member_count is not None else len(guild.members)
        if custom_tpl:
            rendered = (
                custom_tpl.replace("{user}", member.mention)
                .replace("{username}", member.name)
                .replace("{server}", guild.name)
                .replace("{count}", str(member_count))
            )
            return rendered, None

        embed = discord.Embed(
            title=f"👋 Welcome to {guild.name}!",
            description=(
                f"Hey {member.mention}, welcome to the server! 🎉\n"
                "We're glad to have you here. Please make sure to check the rules and enjoy your stay!"
            ),
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.add_field(
            name="Account Created",
            value=f"<t:{int(member.created_at.timestamp())}:R>",
            inline=True,
        )
        embed.add_field(
            name="Member Count",
            value=f"#{member_count}",
            inline=True,
        )
        embed.set_footer(text=f"User ID: {member.id}")
        return f"Welcome {member.mention}!", embed

    def _build_leave_message(self, member: discord.Member, guild: discord.Guild, custom_tpl: Optional[str]):
        member_count = guild.member_count if guild.member_count is not None else len(guild.members)
        if custom_tpl:
            rendered = (
                custom_tpl.replace("{username}", member.name)
                .replace("{server}", guild.name)
                .replace("{count}", str(member_count))
            )
            return rendered, None

        embed = discord.Embed(
            title="👋 Goodbye!",
            description=f"**{member}** has left the server. We now have **{member_count}** members.",
            color=discord.Color.dark_grey(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        return None, embed

    @app_commands.command(name="testwelcome", description="Preview your server's configured welcome or leave message")
    @app_commands.describe(kind="Which greeting card/message to preview")
    @app_commands.choices(
        kind=[
            app_commands.Choice(name="Welcome Greeting", value="welcome"),
            app_commands.Choice(name="Leave Notice", value="leave"),
        ]
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def testwelcome(self, interaction: discord.Interaction, kind: str = "welcome"):
        """Send an ephemeral live preview of the welcome or leave greeting."""
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("❌ This command must be used in a server.", ephemeral=True)
            return
        settings = await get_guild_settings(guild.id)
        if kind == "leave":
            cid = settings.get("leave_channel_id")
            text, embed = self._build_leave_message(interaction.user, guild, settings.get("leave_message"))
            label = f"Target channel: <#{cid}>" if cid else "⚠️ No leave channel set yet (`/setleave`)"
        else:
            cid = settings.get("welcome_channel_id")
            text, embed = self._build_welcome_message(interaction.user, guild, settings.get("welcome_message"))
            label = f"Target channel: <#{cid}>" if cid else "⚠️ No welcome channel set yet (`/setwelcome`)"
        prefix = f"🧪 **{kind.title()} Preview** ({label})\n"
        content = f"{prefix}{text}" if text else prefix
        await interaction.response.send_message(content=content, embed=embed, ephemeral=True)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        """Greet new members automatically when they join the server."""
        guild = member.guild
        if not member.bot:
            try:
                await upsert_user_profiles(
                    [
                        {
                            "user_id": member.id,
                            "username": member.display_name,
                            "avatar_url": member.display_avatar.url if member.display_avatar else None,
                        }
                    ]
                )
            except Exception:
                pass
        settings = await get_guild_settings(guild.id)

        custom_cid = settings.get("welcome_channel_id")
        if not custom_cid:
            return

        target_channel = guild.get_channel(custom_cid)
        if not target_channel or not guild.me or not target_channel.permissions_for(guild.me).send_messages:
            return

        content, embed = self._build_welcome_message(member, guild, settings.get("welcome_message"))
        try:
            await target_channel.send(content=content, embed=embed)
        except discord.HTTPException as e:
            print(f"Failed to send welcome message in {guild.name}: {e}")

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        """Send farewell notices when a member leaves."""
        guild = member.guild
        settings = await get_guild_settings(guild.id)

        leave_cid = settings.get("leave_channel_id")
        if not leave_cid:
            return

        target_channel = guild.get_channel(leave_cid)
        if not target_channel or not guild.me or not target_channel.permissions_for(guild.me).send_messages:
            return

        content, embed = self._build_leave_message(member, guild, settings.get("leave_message"))
        try:
            await target_channel.send(content=content, embed=embed)
        except discord.HTTPException:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(Events(bot))
