import asyncio
import logging
import time
from typing import Optional

logger = logging.getLogger("rookiebot.scheduler")

import discord
from discord import app_commands
from discord.ext import commands, tasks

import database
from cogs.reminders import parse_time_string
from time_utils import compute_next_daily_timestamp, parse_clock_time, parse_timezone


def format_interval_human(seconds: int) -> str:
    """Convert an interval in seconds into a readable unit string."""
    if seconds % 86400 == 0:
        return f"{seconds // 86400}d"
    if seconds % 3600 == 0:
        return f"{seconds // 3600}h"
    if seconds % 60 == 0:
        return f"{seconds // 60}m"
    return f"{seconds}s"


def format_schedule_cadence(row: dict) -> str:
    """Describe either a daily clock-time schedule or a repeating interval schedule."""
    if row.get("daily_time"):
        tz = row.get("timezone") or "UTC"
        return f"Daily at {row['daily_time']} ({tz})"
    return f"Every {format_interval_human(int(row['interval_seconds']))}"


class Scheduler(commands.Cog):
    """Recurring scheduled server announcements stored in SQLite."""

    schedule_group = app_commands.Group(
        name="schedule",
        description="Manage recurring scheduled channel announcements",
        guild_only=True,
    )

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def cog_unload(self):
        if self.scheduler_loop.is_running():
            self.scheduler_loop.cancel()

    @commands.Cog.listener()
    async def on_ready(self):
        if not self.scheduler_loop.is_running():
            self.scheduler_loop.start()

    async def _dispatch_schedule(self, item: dict, now: float, sem: asyncio.Semaphore):
        """Advance next_run_at and send one due scheduled announcement under bounded concurrency."""
        async with sem:
            interval = max(60, int(item["interval_seconds"]))
            if item.get("daily_time"):
                tz_name = item.get("timezone") or "UTC"
                try:
                    next_run = compute_next_daily_timestamp(item["daily_time"], tz_name, after_ts=now + 60.0)
                except ValueError:
                    next_run = now + 86400
            else:
                next_run = item["next_run_at"] + interval
                if next_run <= now:
                    next_run = now + interval
            await database.advance_scheduled_message(item["id"], next_run)

            channel = self.bot.get_channel(item["channel_id"])
            if not channel:
                try:
                    channel = await self.bot.fetch_channel(item["channel_id"])
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    return

            if not channel:
                return

            embed = discord.Embed(
                title=item.get("title") or "📢 Scheduled Announcement",
                description=item["message"],
                color=discord.Color.blue(),
                timestamp=discord.utils.utcnow(),
            )
            embed.set_footer(text=f"Schedule #{item['id']} • {format_schedule_cadence(item)}")
            try:
                await channel.send(embed=embed)
            except (discord.Forbidden, discord.HTTPException) as exc:
                logger.warning("Failed to send schedule #%s: %s", item.get("id"), exc)

    @tasks.loop(seconds=30.0)
    async def scheduler_loop(self):
        """Poll SQLite for due recurring announcements and dispatch them concurrently."""
        now = time.time()
        due_items = await database.get_due_scheduled_messages(now)
        if not due_items:
            return
        sem = asyncio.Semaphore(5)
        await asyncio.gather(*(self._dispatch_schedule(item, now, sem) for item in due_items))

    @scheduler_loop.before_loop
    async def before_scheduler_loop(self):
        await self.bot.wait_until_ready()

    @schedule_group.command(name="add", description="Create a recurring or daily clock-time scheduled announcement")
    @app_commands.describe(
        message="Announcement text content",
        channel="Target text channel (leave empty to auto-create #announcements)",
        interval="Repeat interval (e.g. 30m, 6h, 1d — omit if using time_of_day)",
        time_of_day="Exact daily clock time (e.g. 09:00, 21:30, or 09:00 PM)",
        timezone="Timezone for time_of_day (e.g. UTC, IST, EST, Asia/Kolkata, UTC+05:30)",
        title="Optional embed title (defaults to 📢 Scheduled Announcement)",
        start_delay="Optional delay before the first interval post (e.g. 5m, 1h)",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def schedule_add(
        self,
        interaction: discord.Interaction,
        message: str,
        channel: Optional[discord.TextChannel] = None,
        interval: Optional[str] = None,
        time_of_day: Optional[str] = None,
        timezone: Optional[str] = "UTC",
        title: Optional[str] = "📢 Scheduled Announcement",
        start_delay: Optional[str] = None,
    ):
        from cogs.settings import ensure_text_channel

        target_channel, was_created = await ensure_text_channel(interaction.guild, channel, "announcements")
        if not target_channel:
            await interaction.response.send_message(
                "❌ Missing `Manage Channels` permission to auto-create `#announcements`. Please pick an existing channel.",
                ephemeral=True,
            )
            return

        daily_time_norm: Optional[str] = None
        tz_canonical = "UTC"
        if time_of_day:
            try:
                _, _, daily_time_norm = parse_clock_time(time_of_day)
                tz_canonical, _, _ = parse_timezone(timezone)
                next_run_at = compute_next_daily_timestamp(daily_time_norm, tz_canonical)
                interval_sec = 86400
            except ValueError as exc:
                await interaction.response.send_message(f"❌ {exc}", ephemeral=True)
                return
        elif interval:
            interval_sec = parse_time_string(interval)
            if interval_sec < 60 or interval_sec > 86400 * 30:
                await interaction.response.send_message(
                    "❌ Invalid interval! Please use a duration between `1m` and `30d` (e.g., `30m`, `6h`, `1d`, `7d`).",
                    ephemeral=True,
                )
                return
            if start_delay:
                delay_sec = parse_time_string(start_delay)
                if delay_sec < 10 or delay_sec > 86400 * 30:
                    await interaction.response.send_message(
                        "❌ Invalid `start_delay`! Use a duration between `10s` and `30d` (e.g., `5m`, `1h`).",
                        ephemeral=True,
                    )
                    return
            else:
                delay_sec = interval_sec
            next_run_at = time.time() + delay_sec
        else:
            await interaction.response.send_message(
                "❌ Provide either an `interval` (e.g. `6h`, `1d`) **or** a daily `time_of_day` (e.g. `09:00`).",
                ephemeral=True,
            )
            return

        perms = target_channel.permissions_for(interaction.guild.me)
        if not perms.send_messages or not perms.embed_links:
            await interaction.response.send_message(
                f"❌ I need `Send Messages` and `Embed Links` permissions in {target_channel.mention}!",
                ephemeral=True,
            )
            return

        clean_title = (title or "📢 Scheduled Announcement").strip()[:200]
        clean_msg = message.strip()[:2000]

        schedule_id = await database.add_scheduled_message(
            guild_id=interaction.guild.id,
            channel_id=target_channel.id,
            author_id=interaction.user.id,
            title=clean_title,
            message=clean_msg,
            interval_seconds=interval_sec,
            next_run_at=next_run_at,
            daily_time=daily_time_norm,
            timezone=tz_canonical,
        )

        cadence_label = f"Daily at `{daily_time_norm}` (`{tz_canonical}`)" if daily_time_norm else f"`{format_interval_human(interval_sec)}`"
        created_note = " *(auto-created)*" if was_created else ""
        embed = discord.Embed(
            title="🗓️ Scheduled Announcement Created",
            description=f"Schedule **#{schedule_id}** will post automatically in {target_channel.mention}{created_note}.",
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Schedule Cadence", value=cadence_label, inline=True)
        embed.add_field(name="First Post", value=f"<t:{int(next_run_at)}:R>", inline=True)
        embed.add_field(name="Title", value=clean_title, inline=False)
        embed.add_field(name="Preview", value=clean_msg[:300], inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @schedule_group.command(name="list", description="View all recurring scheduled announcements in this server")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def schedule_list(self, interaction: discord.Interaction):
        rows = await database.get_guild_scheduled_messages(interaction.guild.id)
        if not rows:
            await interaction.response.send_message("ℹ️ No scheduled announcements are configured in this server.", ephemeral=True)
            return

        embed = discord.Embed(
            title="🗓️ Recurring Scheduled Announcements",
            color=discord.Color.blue(),
            timestamp=discord.utils.utcnow(),
        )
        for row in rows[:15]:
            status_icon = "🟢 Active" if row["is_enabled"] else "⏸️ Paused"
            cadence_str = format_schedule_cadence(row)
            preview = row["message"][:100] + ("..." if len(row["message"]) > 100 else "")
            embed.add_field(
                name=f"#{row['id']} • {row['title'][:60]} ({status_icon})",
                value=(
                    f"Channel: <#{row['channel_id']}> • `{cadence_str}` • Next: <t:{int(row['next_run_at'])}:R>\n"
                    f"> {preview}"
                ),
                inline=False,
            )
        if len(rows) > 15:
            embed.set_footer(text=f"Showing 15 of {len(rows)} scheduled announcements")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @schedule_group.command(name="toggle", description="Pause or resume a recurring scheduled announcement")
    @app_commands.describe(
        schedule_id="ID number of the scheduled announcement (from /schedule list)",
        enabled="True to resume, False to pause",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def schedule_toggle(self, interaction: discord.Interaction, schedule_id: int, enabled: bool):
        updated = await database.toggle_scheduled_message(interaction.guild.id, schedule_id, enabled)
        if not updated:
            await interaction.response.send_message(f"❌ Schedule `#{schedule_id}` was not found in this server.", ephemeral=True)
            return
        state_text = "🟢 Resumed" if enabled else "⏸️ Paused"
        await interaction.response.send_message(f"{state_text} scheduled announcement **#{schedule_id}**.", ephemeral=True)

    @schedule_group.command(name="remove", description="Delete a recurring scheduled announcement by its ID")
    @app_commands.describe(schedule_id="ID number of the scheduled announcement to delete")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def schedule_remove(self, interaction: discord.Interaction, schedule_id: int):
        removed = await database.delete_scheduled_message(interaction.guild.id, schedule_id)
        if not removed:
            await interaction.response.send_message(f"❌ Schedule `#{schedule_id}` was not found in this server.", ephemeral=True)
            return
        await interaction.response.send_message(f"🗑️ Deleted scheduled announcement **#{schedule_id}**.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Scheduler(bot))
