import datetime
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

import database
from cogs.reminders import parse_time_string


class Moderation(commands.Cog):
    """Server moderation and administrative enforcement commands."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def cog_unload(self):
        if self.tempban_loop.is_running():
            self.tempban_loop.cancel()

    @commands.Cog.listener()
    async def on_ready(self):
        if not self.tempban_loop.is_running():
            self.tempban_loop.start()

    @tasks.loop(seconds=30.0)
    async def tempban_loop(self):
        """Poll SQLite for expired temporary bans, timed channel locks, and temporary slowmodes."""
        now = time.time()
        due_bans = await database.get_due_timed_actions(now, action_type="tempban")
        for item in due_bans:
            guild = self.bot.get_guild(item["guild_id"])
            await database.delete_timed_action(item["id"])
            if not guild:
                continue
            try:
                await guild.unban(discord.Object(id=item["user_id"]), reason="Temporary ban expired automatically")
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass

        due_unlocks = await database.get_due_timed_actions(now, action_type="unlock")
        for item in due_unlocks:
            guild = self.bot.get_guild(item["guild_id"])
            await database.delete_timed_action(item["id"])
            ch = guild.get_channel(item["user_id"]) if guild else None
            if not isinstance(ch, discord.TextChannel):
                continue
            try:
                overwrites = ch.overwrites_for(guild.default_role)
                overwrites.send_messages = None
                await ch.set_permissions(guild.default_role, overwrite=overwrites, reason="Timed channel lock expired")
                embed = discord.Embed(
                    title="🔓 Channel Automatically Unlocked",
                    description="The scheduled lock duration has expired. Members can send messages again.",
                    color=discord.Color.green(),
                    timestamp=discord.utils.utcnow(),
                )
                await ch.send(embed=embed)
            except (discord.Forbidden, discord.HTTPException):
                pass

        due_slowmodes = await database.get_due_timed_actions(now, action_type="slowmode_reset")
        for item in due_slowmodes:
            guild = self.bot.get_guild(item["guild_id"])
            await database.delete_timed_action(item["id"])
            ch = guild.get_channel(item["user_id"]) if guild else None
            if isinstance(ch, discord.TextChannel):
                try:
                    await ch.edit(slowmode_delay=0, reason="Temporary slowmode expired")
                except (discord.Forbidden, discord.HTTPException):
                    pass

    @tempban_loop.before_loop
    async def before_tempban_loop(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="kick", description="Kick a member from the server")
    @app_commands.describe(
        member="The member to kick",
        reason="Reason for kicking the member",
    )
    @app_commands.checks.has_permissions(kick_members=True)
    @app_commands.checks.bot_has_permissions(kick_members=True)
    async def kick(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: Optional[str] = "No reason provided",
    ):
        guild = interaction.guild

        if member.id == interaction.user.id:
            await interaction.response.send_message("❌ You cannot kick yourself!", ephemeral=True)
            return
        if member.id == self.bot.user.id:
            await interaction.response.send_message("❌ I cannot kick myself!", ephemeral=True)
            return
        if member.id == guild.owner_id:
            await interaction.response.send_message("❌ You cannot kick the server owner!", ephemeral=True)
            return
        if interaction.user.id != guild.owner_id and interaction.user.top_role <= member.top_role:
            await interaction.response.send_message(
                "❌ You cannot kick someone with a role equal to or higher than yours!",
                ephemeral=True,
            )
            return
        if guild.me.top_role <= member.top_role:
            await interaction.response.send_message(
                "❌ I cannot kick someone with a role equal to or higher than my highest role!",
                ephemeral=True,
            )
            return

        try:
            await member.send(f"⚠️ You were kicked from **{guild.name}**.\n**Reason:** {reason}")
        except (discord.Forbidden, discord.HTTPException):
            pass

        audit_reason = f"Kicked by {interaction.user} (ID: {interaction.user.id}): {reason}"
        await member.kick(reason=audit_reason)
        case_id = await database.add_infraction(
            guild_id=guild.id,
            user_id=member.id,
            moderator_id=interaction.user.id,
            action_type="kick",
            reason=reason or "No reason provided",
        )

        embed = discord.Embed(
            title="👢 Member Kicked",
            color=discord.Color.orange(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Member", value=f"{member.mention} (`{member}`)", inline=False)
        embed.add_field(name="Moderator", value=interaction.user.mention, inline=True)
        embed.add_field(name="Case ID", value=f"`#{case_id}`", inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.set_thumbnail(url=member.display_avatar.url)

        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="ban", description="Ban a user from the server with optional message deletion")
    @app_commands.describe(
        user="The user or member to ban",
        delete_message_days="Days of message history to delete (0 to 7 days)",
        reason="Reason for banning the user",
    )
    @app_commands.choices(
        delete_message_days=[
            app_commands.Choice(name="Don't delete any messages", value=0),
            app_commands.Choice(name="Previous 24 Hours (1 day)", value=1),
            app_commands.Choice(name="Previous 7 Days", value=7),
        ]
    )
    @app_commands.checks.has_permissions(ban_members=True)
    @app_commands.checks.bot_has_permissions(ban_members=True)
    async def ban(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        delete_message_days: Optional[app_commands.Choice[int]] = None,
        reason: Optional[str] = "No reason provided",
    ):
        guild = interaction.guild
        delete_days = delete_message_days.value if delete_message_days else 0

        if user.id == interaction.user.id:
            await interaction.response.send_message("❌ You cannot ban yourself!", ephemeral=True)
            return
        if user.id == self.bot.user.id:
            await interaction.response.send_message("❌ I cannot ban myself!", ephemeral=True)
            return
        if user.id == guild.owner_id:
            await interaction.response.send_message("❌ You cannot ban the server owner!", ephemeral=True)
            return

        member = guild.get_member(user.id)
        if member:
            if interaction.user.id != guild.owner_id and interaction.user.top_role <= member.top_role:
                await interaction.response.send_message(
                    "❌ You cannot ban someone with a role equal to or higher than yours!",
                    ephemeral=True,
                )
                return
            if guild.me.top_role <= member.top_role:
                await interaction.response.send_message(
                    "❌ I cannot ban someone with a role equal to or higher than my highest role!",
                    ephemeral=True,
                )
                return

            try:
                await member.send(f"🔨 You were banned from **{guild.name}**.\n**Reason:** {reason}")
            except (discord.Forbidden, discord.HTTPException):
                pass

        audit_reason = f"Banned by {interaction.user} (ID: {interaction.user.id}): {reason}"
        await guild.ban(user, reason=audit_reason, delete_message_days=delete_days)
        case_id = await database.add_infraction(
            guild_id=guild.id,
            user_id=user.id,
            moderator_id=interaction.user.id,
            action_type="ban",
            reason=reason or "No reason provided",
        )

        embed = discord.Embed(
            title="🔨 Member Banned",
            color=discord.Color.dark_red(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="User", value=f"{user.mention} (`{user}` - `{user.id}`)", inline=False)
        embed.add_field(name="Moderator", value=interaction.user.mention, inline=True)
        embed.add_field(name="Case ID", value=f"`#{case_id}`", inline=True)
        embed.add_field(name="Deleted Messages", value=f"{delete_days} day(s)", inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.set_thumbnail(url=user.display_avatar.url)

        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="tempban", description="Temporarily ban a user for a specified duration (e.g. 10m, 2h, 7d)")
    @app_commands.describe(
        user="The user or member to temporarily ban",
        duration="Ban duration (e.g. 30m, 2h, 7d, 30d)",
        reason="Reason for the temporary ban",
    )
    @app_commands.checks.has_permissions(ban_members=True)
    @app_commands.checks.bot_has_permissions(ban_members=True)
    async def tempban(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        duration: str,
        reason: Optional[str] = "No reason provided",
    ):
        guild = interaction.guild
        duration_sec = parse_time_string(duration)
        if duration_sec <= 0 or duration_sec > 86400 * 365:
            await interaction.response.send_message(
                "❌ Invalid duration! Use a number followed by `s`, `m`, `h`, or `d` (max `365d`, e.g., `2h`, `7d`).",
                ephemeral=True,
            )
            return

        if user.id == interaction.user.id:
            await interaction.response.send_message("❌ You cannot ban yourself!", ephemeral=True)
            return
        if self.bot.user and user.id == self.bot.user.id:
            await interaction.response.send_message("❌ I cannot ban myself!", ephemeral=True)
            return
        if user.id == guild.owner_id:
            await interaction.response.send_message("❌ You cannot ban the server owner!", ephemeral=True)
            return

        member = guild.get_member(user.id)
        if member:
            if interaction.user.id != guild.owner_id and interaction.user.top_role <= member.top_role:
                await interaction.response.send_message(
                    "❌ You cannot ban someone with a role equal to or higher than yours!",
                    ephemeral=True,
                )
                return
            if guild.me.top_role <= member.top_role:
                await interaction.response.send_message(
                    "❌ I cannot ban someone with a role equal to or higher than my highest role!",
                    ephemeral=True,
                )
                return

            try:
                await member.send(
                    f"⏳ You were temporarily banned from **{guild.name}** for **{duration}**.\n**Reason:** {reason}"
                )
            except (discord.Forbidden, discord.HTTPException):
                pass

        expires_at = time.time() + duration_sec
        audit_reason = f"Temp-banned by {interaction.user} (ID: {interaction.user.id}) for {duration}: {reason}"
        await guild.ban(user, reason=audit_reason)
        await database.add_timed_action(
            guild_id=guild.id,
            user_id=user.id,
            action_type="tempban",
            expires_at=expires_at,
            moderator_id=interaction.user.id,
            reason=reason or "No reason provided",
        )
        case_id = await database.add_infraction(
            guild_id=guild.id,
            user_id=user.id,
            moderator_id=interaction.user.id,
            action_type="tempban",
            reason=f"[{duration}] {reason or 'No reason provided'}",
        )

        embed = discord.Embed(
            title="⏳ Member Temporarily Banned",
            color=discord.Color.dark_red(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="User", value=f"{user.mention} (`{user}` - `{user.id}`)", inline=False)
        embed.add_field(name="Duration", value=f"`{duration}`", inline=True)
        embed.add_field(name="Unbans", value=f"<t:{int(expires_at)}:R> (<t:{int(expires_at)}:f>)", inline=True)
        embed.add_field(name="Moderator", value=interaction.user.mention, inline=True)
        embed.add_field(name="Case ID", value=f"`#{case_id}`", inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.set_thumbnail(url=user.display_avatar.url)

        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="unban", description="Unban a user from the server using their User ID")
    @app_commands.describe(
        user_id="The 17-20 digit Discord User ID to unban",
        reason="Reason for unbanning",
    )
    @app_commands.checks.has_permissions(ban_members=True)
    @app_commands.checks.bot_has_permissions(ban_members=True)
    async def unban(
        self,
        interaction: discord.Interaction,
        user_id: str,
        reason: Optional[str] = "Unbanned by moderator",
    ):
        guild = interaction.guild

        try:
            uid = int(user_id.strip())
        except ValueError:
            await interaction.response.send_message(
                "❌ Invalid User ID. Please provide a numeric Discord User ID (e.g., `123456789012345678`).",
                ephemeral=True,
            )
            return

        try:
            ban_entry = await guild.fetch_ban(discord.Object(id=uid))
        except discord.NotFound:
            await interaction.response.send_message(
                f"❌ No ban found for User ID `{uid}` in this server.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as e:
            await interaction.response.send_message(
                f"❌ Failed to fetch ban information: `{e}`",
                ephemeral=True,
            )
            return

        banned_user = ban_entry.user
        audit_reason = f"Unbanned by {interaction.user} (ID: {interaction.user.id}): {reason}"
        await guild.unban(banned_user, reason=audit_reason)
        await database.add_infraction(
            guild_id=guild.id,
            user_id=banned_user.id,
            moderator_id=interaction.user.id,
            action_type="unban",
            reason=reason or "Unbanned by moderator",
        )

        embed = discord.Embed(
            title="🕊️ User Unbanned",
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="User", value=f"{banned_user.mention} (`{banned_user}` - `{banned_user.id}`)", inline=False)
        embed.add_field(name="Moderator", value=interaction.user.mention, inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.set_thumbnail(url=banned_user.display_avatar.url)

        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="timeout", description="Timeout (mute) a member for a specified duration")
    @app_commands.describe(
        member="The member to timeout",
        duration="Duration in minutes (1 - 40320 minutes / up to 28 days)",
        reason="Reason for the timeout",
    )
    @app_commands.checks.has_permissions(moderate_members=True)
    @app_commands.checks.bot_has_permissions(moderate_members=True)
    async def timeout(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        duration: int,
        reason: Optional[str] = "No reason provided",
    ):
        guild = interaction.guild

        if duration < 1 or duration > 40320:
            await interaction.response.send_message(
                "❌ Duration must be between 1 minute and 40,320 minutes (28 days).",
                ephemeral=True,
            )
            return

        if member.id == interaction.user.id:
            await interaction.response.send_message("❌ You cannot timeout yourself!", ephemeral=True)
            return
        if member.id == self.bot.user.id:
            await interaction.response.send_message("❌ I cannot timeout myself!", ephemeral=True)
            return
        if member.id == guild.owner_id:
            await interaction.response.send_message("❌ You cannot timeout the server owner!", ephemeral=True)
            return
        if interaction.user.id != guild.owner_id and interaction.user.top_role <= member.top_role:
            await interaction.response.send_message(
                "❌ You cannot timeout someone with a role equal to or higher than yours!",
                ephemeral=True,
            )
            return
        if guild.me.top_role <= member.top_role:
            await interaction.response.send_message(
                "❌ I cannot timeout someone with a role equal to or higher than my highest role!",
                ephemeral=True,
            )
            return

        delta = datetime.timedelta(minutes=duration)
        audit_reason = f"Timed out by {interaction.user} (ID: {interaction.user.id}) for {duration}m: {reason}"
        await member.timeout(delta, reason=audit_reason)
        case_id = await database.add_infraction(
            guild_id=guild.id,
            user_id=member.id,
            moderator_id=interaction.user.id,
            action_type="timeout",
            reason=f"[{duration}m] {reason or 'No reason provided'}",
        )

        if duration >= 1440:
            duration_str = f"{duration // 1440} day(s) {((duration % 1440) // 60)} hour(s)"
        elif duration >= 60:
            duration_str = f"{duration // 60} hour(s) {duration % 60} minute(s)"
        else:
            duration_str = f"{duration} minute(s)"

        try:
            await member.send(
                f"⏳ You have been timed out in **{guild.name}** for **{duration_str}**.\n**Reason:** {reason}"
            )
        except (discord.Forbidden, discord.HTTPException):
            pass

        embed = discord.Embed(
            title="⏳ Member Timed Out",
            color=discord.Color.red(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Member", value=f"{member.mention} (`{member}`)", inline=False)
        embed.add_field(name="Duration", value=duration_str, inline=True)
        embed.add_field(name="Moderator", value=interaction.user.mention, inline=True)
        embed.add_field(name="Case ID", value=f"`#{case_id}`", inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.set_thumbnail(url=member.display_avatar.url)

        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="untimeout", description="Remove timeout from a member")
    @app_commands.describe(
        member="The member to remove timeout from",
        reason="Reason for removing timeout",
    )
    @app_commands.checks.has_permissions(moderate_members=True)
    @app_commands.checks.bot_has_permissions(moderate_members=True)
    async def untimeout(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: Optional[str] = "Timeout removed by moderator",
    ):
        guild = interaction.guild

        if not member.is_timed_out():
            await interaction.response.send_message(
                f"❌ {member.mention} is not currently timed out.",
                ephemeral=True,
            )
            return

        if interaction.user.id != guild.owner_id and interaction.user.top_role <= member.top_role:
            await interaction.response.send_message(
                "❌ You cannot modify timeout for someone with a role equal to or higher than yours!",
                ephemeral=True,
            )
            return
        if guild.me.top_role <= member.top_role:
            await interaction.response.send_message(
                "❌ I cannot modify timeout for someone with a role equal to or higher than my highest role!",
                ephemeral=True,
            )
            return

        audit_reason = f"Untimed out by {interaction.user} (ID: {interaction.user.id}): {reason}"
        await member.timeout(None, reason=audit_reason)

        embed = discord.Embed(
            title="🔊 Timeout Removed",
            description=f"Timeout removed for {member.mention} (`{member}`).",
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Moderator", value=interaction.user.mention, inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.set_thumbnail(url=member.display_avatar.url)

        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="clear", description="Bulk delete messages from this channel (purge)")
    @app_commands.describe(
        amount="Number of messages to delete (1 - 100)",
        member="Optionally delete messages from only this member",
    )
    @app_commands.checks.has_permissions(manage_messages=True)
    @app_commands.checks.bot_has_permissions(manage_messages=True)
    async def clear(
        self,
        interaction: discord.Interaction,
        amount: int,
        member: Optional[discord.Member] = None,
    ):
        if amount < 1 or amount > 100:
            await interaction.response.send_message(
                "❌ Please specify an amount between 1 and 100.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        check = (lambda m: m.author.id == member.id) if member else None

        try:
            deleted = await interaction.channel.purge(limit=amount, check=check)
            filter_text = f" from {member.mention}" if member else ""
            await interaction.followup.send(
                f"🧹 Successfully cleared **{len(deleted)}** message(s){filter_text}!",
                ephemeral=True,
            )
        except discord.HTTPException as e:
            await interaction.followup.send(
                f"❌ Failed to delete messages: `{e}` (Discord does not permit bulk deleting messages older than 14 days).",
                ephemeral=True,
            )

    @app_commands.command(name="slowmode", description="Set the slowmode rate limit for a text channel")
    @app_commands.describe(
        seconds="Slowmode delay in seconds (0 to disable, up to 21600 / 6 hours)",
        channel="Channel to modify (defaults to current channel)",
        duration="Optional auto-reset duration (e.g. 10m, 1h) after which slowmode returns to 0s",
    )
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.checks.bot_has_permissions(manage_channels=True)
    async def slowmode(
        self,
        interaction: discord.Interaction,
        seconds: app_commands.Range[int, 0, 21600],
        channel: Optional[discord.TextChannel] = None,
        duration: Optional[str] = None,
    ):
        target_channel = channel or interaction.channel
        if not isinstance(target_channel, discord.TextChannel):
            await interaction.response.send_message("❌ Slowmode can only be applied to text channels.", ephemeral=True)
            return

        reset_note = ""
        if duration and seconds > 0:
            dur_sec = parse_time_string(duration)
            if dur_sec < 30 or dur_sec > 86400 * 7:
                await interaction.response.send_message("❌ `duration` must be between `30s` and `7d` (e.g. `10m`, `1h`).", ephemeral=True)
                return
            expires_at = time.time() + dur_sec
            await database.add_timed_action(
                guild_id=interaction.guild.id,
                user_id=target_channel.id,
                action_type="slowmode_reset",
                expires_at=expires_at,
                moderator_id=interaction.user.id,
                reason=f"Auto-reset {seconds}s slowmode",
            )
            reset_note = f" (auto-resets <t:{int(expires_at)}:R>)"

        await target_channel.edit(slowmode_delay=seconds)
        if seconds == 0:
            await interaction.response.send_message(f"✅ Slowmode disabled for {target_channel.mention}.")
        else:
            await interaction.response.send_message(f"⏱️ Slowmode set to **{seconds}s** for {target_channel.mention}{reset_note}.")

    @app_commands.command(name="lock", description="Lock a channel to prevent regular members from sending messages")
    @app_commands.describe(
        channel="Channel to lock (defaults to current channel)",
        reason="Reason for locking the channel",
        duration="Optional auto-unlock timer (e.g. 15m, 2h, 1d)",
    )
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.checks.bot_has_permissions(manage_channels=True)
    async def lock(
        self,
        interaction: discord.Interaction,
        channel: Optional[discord.TextChannel] = None,
        reason: Optional[str] = "No reason provided",
        duration: Optional[str] = None,
    ):
        target_channel = channel or interaction.channel
        if not isinstance(target_channel, discord.TextChannel):
            await interaction.response.send_message("❌ This command must be used in a text channel.", ephemeral=True)
            return

        timer_line = ""
        expires_at = None
        if duration:
            dur_sec = parse_time_string(duration)
            if dur_sec < 30 or dur_sec > 86400 * 30:
                await interaction.response.send_message("❌ `duration` must be between `30s` and `30d` (e.g. `15m`, `2h`, `1d`).", ephemeral=True)
                return
            expires_at = time.time() + dur_sec

        guild = interaction.guild
        overwrites = target_channel.overwrites_for(guild.default_role)
        overwrites.send_messages = False
        await target_channel.set_permissions(guild.default_role, overwrite=overwrites, reason=f"Channel locked by {interaction.user}: {reason}")

        if expires_at is not None:
            await database.add_timed_action(
                guild_id=guild.id,
                user_id=target_channel.id,
                action_type="unlock",
                expires_at=expires_at,
                moderator_id=interaction.user.id,
                reason=reason or "Timed channel lock",
            )
            timer_line = f"\n**Auto-Unlock:** <t:{int(expires_at)}:R>"

        embed = discord.Embed(
            title="🔒 Channel Locked",
            description=f"This channel has been locked by staff.\n**Reason:** {reason}{timer_line}",
            color=discord.Color.red(),
            timestamp=discord.utils.utcnow(),
        )
        await target_channel.send(embed=embed)
        await interaction.response.send_message(
            f"🔒 {target_channel.mention} has been locked" + (f" (unlocks <t:{int(expires_at)}:R>)." if expires_at else "."),
            ephemeral=True,
        )

    @app_commands.command(name="unlock", description="Unlock a previously locked channel")
    @app_commands.describe(channel="Channel to unlock (defaults to current channel)")
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.checks.bot_has_permissions(manage_channels=True)
    async def unlock(
        self,
        interaction: discord.Interaction,
        channel: Optional[discord.TextChannel] = None,
    ):
        target_channel = channel or interaction.channel
        if not isinstance(target_channel, discord.TextChannel):
            await interaction.response.send_message("❌ This command must be used in a text channel.", ephemeral=True)
            return

        guild = interaction.guild
        overwrites = target_channel.overwrites_for(guild.default_role)
        overwrites.send_messages = None
        await target_channel.set_permissions(guild.default_role, overwrite=overwrites, reason=f"Channel unlocked by {interaction.user}")

        embed = discord.Embed(
            title="🔓 Channel Unlocked",
            description="This channel has been unlocked. Members can now send messages.",
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        await target_channel.send(embed=embed)
        await interaction.response.send_message(f"🔓 {target_channel.mention} has been unlocked.", ephemeral=True)

    @app_commands.command(name="nick", description="Change or reset a member's server nickname")
    @app_commands.describe(
        member="The member whose nickname you want to change",
        nickname="New nickname (leave empty to reset to their Discord username)",
    )
    @app_commands.checks.has_permissions(manage_nicknames=True)
    @app_commands.checks.bot_has_permissions(manage_nicknames=True)
    async def nick(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        nickname: Optional[str] = None,
    ):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("❌ This command must be used in a server.", ephemeral=True)
            return
        if member.id == guild.owner_id:
            await interaction.response.send_message("❌ I cannot change the server owner's nickname.", ephemeral=True)
            return
        if interaction.user.id != guild.owner_id and member.id != interaction.user.id and interaction.user.top_role <= member.top_role:
            await interaction.response.send_message("❌ You cannot change the nickname of someone with a role equal to or higher than yours!", ephemeral=True)
            return
        if guild.me.top_role <= member.top_role:
            await interaction.response.send_message("❌ I cannot change that member's nickname due to role hierarchy.", ephemeral=True)
            return

        clean_nick = nickname.strip()[:32] if nickname and nickname.strip() else None
        await member.edit(nick=clean_nick, reason=f"Nickname updated by {interaction.user} (ID: {interaction.user.id})")
        if clean_nick:
            await interaction.response.send_message(f"✏️ Changed {member.mention}'s nickname to **{clean_nick}**.", ephemeral=True)
        else:
            await interaction.response.send_message(f"🔄 Reset {member.mention}'s nickname to default.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Moderation(bot))
