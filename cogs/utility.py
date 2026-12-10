from collections import deque
import math
import os
import platform
import random
import time
from typing import Dict, List, Optional

import discord
from discord import app_commands, ui
from discord.ext import commands

import database


def _get_default_bot_urls() -> Dict[str, str]:
    client_id = os.getenv("DISCORD_CLIENT_ID", "1573972129605492856").strip() or "1573972129605492856"
    return {
        "client_id": client_id,
        "invite": f"https://discord.com/oauth2/authorize?client_id={client_id}&permissions=1391856053494&scope=bot%20applications.commands",
        "web": os.getenv("WEB_BASE_URL", "").strip(),
        "wiki": "https://github.com/rk-ranjith0143/RookieBot/wiki",
        "support": os.getenv("SUPPORT_SERVER_URL", "https://discord.gg/BTsTUhSspt").strip(),
        "topgg_vote": os.getenv("TOPGG_VOTE_URL", "").strip() or f"https://top.gg/bot/{client_id}/vote",
        "dbl_vote": os.getenv("DBL_VOTE_URL", "").strip() or f"https://discordbotlist.com/bots/{client_id}/upvote",
        "app_dir": os.getenv("APP_DIRECTORY_URL", "").strip() or f"https://discord.com/application-directory/{client_id}",
    }


class VoteRewardView(ui.View):
    """Persistent vote directory links paired with a 1-click Top.gg vote reward claim button."""

    def __init__(self, urls: Optional[Dict[str, str]] = None):
        super().__init__(timeout=None)
        u = urls or _get_default_bot_urls()
        self.add_item(ui.Button(label="Top.gg", style=discord.ButtonStyle.link, url=u["topgg_vote"], emoji="🏆", row=0))
        self.add_item(ui.Button(label="DiscordBotList", style=discord.ButtonStyle.link, url=u["dbl_vote"], emoji="🗳️", row=0))
        self.add_item(ui.Button(label="App Directory", style=discord.ButtonStyle.link, url=u["app_dir"], emoji="⭐", row=0))
        if u["support"].startswith("http"):
            self.add_item(ui.Button(label="Support Server", style=discord.ButtonStyle.link, url=u["support"], emoji="💬", row=0))
        self.add_item(ui.Button(label="Invite Bot", style=discord.ButtonStyle.link, url=u["invite"], emoji="➕", row=0))

    @ui.button(
        label="Claim Vote Reward (+500 Coins & +150 XP)",
        emoji="🎁",
        style=discord.ButtonStyle.success,
        custom_id="vote_claim_reward",
        row=1,
    )
    async def claim_reward(self, interaction: discord.Interaction, button: ui.Button):
        if not interaction.guild:
            await interaction.response.send_message("❌ Run `/vote` inside a server to claim your coins & XP there!", ephemeral=True)
            return
        reward = await database.claim_user_vote_reward(interaction.guild.id, interaction.user.id)
        if not reward:
            await interaction.response.send_message(
                "🗳️ No unclaimed Top.gg vote found in the last 24 hours! Vote using **Top.gg** above and click **Claim** again.",
                ephemeral=True,
            )
            return
        weekend_tag = " (**2× Weekend Bonus!**)" if reward["is_weekend"] else ""
        embed = discord.Embed(
            title="🎁 Vote Reward Claimed!",
            description=(
                f"Thanks for supporting **RookieBot**{weekend_tag}!\n\n"
                f"• 🪙 **Coins Added:** `+{reward['coins_granted']:,}` *(Balance: `{reward['new_balance']:,}`)*\n"
                f"• ✨ **XP Added:** `+{reward['xp_granted']:,}` *(Level `{reward['new_level']}`)*"
            ),
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


class BotServersPaginationView(ui.View):
    """Interactive Prev/Next pager for viewing all servers RookieBot is installed in."""

    def __init__(self, author_id: int, entries: List[Dict], query_label: str = ""):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.entries = entries
        self.query_label = query_label
        self.page = 0
        self.per_page = 10
        self.total_pages = max(1, (len(entries) + self.per_page - 1) // self.per_page)
        self._sync_buttons()

    def _sync_buttons(self):
        self.prev_btn.disabled = self.page <= 0
        self.next_btn.disabled = self.page >= self.total_pages - 1

    def build_embed(self) -> discord.Embed:
        start = self.page * self.per_page
        chunk = self.entries[start:start + self.per_page]
        total_members = sum(e.get("member_count", 0) for e in self.entries)
        title = "🖥️ RookieBot — Installed Servers"
        if self.query_label:
            title += f" (Filter: {self.query_label[:30]})"
        lines = []
        for idx, item in enumerate(chunk, start=start + 1):
            prem = " ⭐" if item.get("is_premium") else ""
            owner_txt = f"<@{item['owner_id']}>" if item.get("owner_id") else "Unknown"
            lines.append(
                f"**{idx}. {item['name']}**{prem}\n"
                f"ID: `{item['guild_id']}` • 👥 `{item.get('member_count', 0):,}` • Owner: {owner_txt}"
            )
        embed = discord.Embed(
            title=title,
            description="\n\n".join(lines) if lines else "No matching installed servers found.",
            color=0x5865F2,
            timestamp=discord.utils.utcnow(),
        )
        embed.set_footer(
            text=f"Page {self.page + 1}/{self.total_pages} • {len(self.entries)} server(s) • {total_members:,} total members"
        )
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("❌ Only the user who ran `/botservers` can paginate.", ephemeral=True)
            return False
        return True

    @ui.button(label="◀️ Previous", style=discord.ButtonStyle.secondary)
    async def prev_btn(self, interaction: discord.Interaction, button: ui.Button):
        if self.page > 0:
            self.page -= 1
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @ui.button(label="Next ▶️", style=discord.ButtonStyle.secondary)
    async def next_btn(self, interaction: discord.Interaction, button: ui.Button):
        if self.page < self.total_pages - 1:
            self.page += 1
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)


class Utility(commands.Cog):
    """General utility and informational commands."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._deleted_cache: Dict[int, deque] = {}
        self._edited_cache: Dict[int, deque] = {}

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        if not message.guild or message.author.bot:
            return
        if not message.content and not message.attachments:
            return

        bucket = self._deleted_cache.setdefault(message.channel.id, deque(maxlen=10))
        bucket.appendleft(
            {
                "author_name": str(message.author),
                "author_avatar": message.author.display_avatar.url,
                "content": message.content or "*[No text content]*",
                "attachments": [att.url for att in message.attachments[:3]],
                "timestamp": discord.utils.utcnow(),
            }
        )

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if not before.guild or before.author.bot:
            return
        if before.content == after.content:
            return
        if not before.content and not after.content:
            return

        bucket = self._edited_cache.setdefault(before.channel.id, deque(maxlen=10))
        bucket.appendleft(
            {
                "author_name": str(before.author),
                "author_avatar": before.author.display_avatar.url,
                "before": before.content or "*[Empty]*",
                "after": after.content or "*[Empty]*",
                "jump_url": after.jump_url,
                "timestamp": discord.utils.utcnow(),
            }
        )

    @commands.command(name="ping")
    async def ping(self, ctx: commands.Context):
        """Check bot response latency."""
        latency_ms = round(self.bot.latency * 1000)
        await ctx.send(f"🏓 Pong! Latency: **{latency_ms}ms**")

    @commands.command(name="sync")
    @commands.has_permissions(administrator=True)
    async def sync(self, ctx: commands.Context):
        """Instantly sync all slash commands directly to this server."""
        if not ctx.guild:
            await ctx.send("❌ This command can only be used in a server.")
            return

        status_msg = await ctx.send("🔄 Syncing slash commands directly to this server...")
        try:
            self.bot.tree.copy_global_to(guild=ctx.guild)
            synced = await self.bot.tree.sync(guild=ctx.guild)
            await status_msg.edit(
                content=(
                    f"✅ Successfully synced **{len(synced)}** slash command(s) to **{ctx.guild.name}**!\n"
                    "*(Tip: If they don't appear in your `/` menu immediately, press **Ctrl + R** to reload Discord!)*"
                )
            )
        except Exception as e:
            await status_msg.edit(content=f"❌ Failed to sync slash commands: `{e}`")

    @app_commands.command(name="hello", description="Get a friendly greeting from Rookie")
    async def hello(self, interaction: discord.Interaction):
        """Friendly greeting command."""
        await interaction.response.send_message(
            f"Hey {interaction.user.mention}! I'm **Rookie**, your all-in-one server utility and community assistant. Type `/` to see my commands! 👋"
        )

    @app_commands.command(name="roll", description="Roll a dice (default is 6 sides)")
    @app_commands.checks.cooldown(1, 2.0, key=lambda i: (i.guild_id or 0, i.user.id))
    @app_commands.describe(sides="Number of sides on the dice (e.g., 6, 20, 100)")
    async def roll(self, interaction: discord.Interaction, sides: int = 6):
        """Roll a dice with specified number of sides."""
        if sides < 2:
            await interaction.response.send_message("❌ Please pick at least 2 sides!", ephemeral=True)
            return
        result = random.randint(1, sides)
        await interaction.response.send_message(f"🎲 You rolled a **{result}** (1–{sides})")

    @app_commands.command(name="8ball", description="Ask the Magic 8-Ball a yes/no question")
    @app_commands.checks.cooldown(1, 2.0, key=lambda i: (i.guild_id or 0, i.user.id))
    @app_commands.describe(question="What do you want to ask the Magic 8-Ball?")
    async def eight_ball(self, interaction: discord.Interaction, question: str):
        """Classic Magic 8-Ball utility."""
        responses = [
            "It is certain. ✨",
            "Without a doubt! ✅",
            "Yes, definitely! 💯",
            "You may rely on it. 👍",
            "Most likely. 🎯",
            "Outlook good! 🌟",
            "Reply hazy, try again. 🌫️",
            "Ask again later. ⏳",
            "Better not tell you now... 🤫",
            "Cannot predict now. 🔮",
            "Don't count on it. ❌",
            "My sources say no. 📉",
            "Outlook not so good. 😬",
            "Very doubtful. 🚫",
        ]
        answer = random.choice(responses)
        embed = discord.Embed(
            title="🎱 Magic 8-Ball",
            color=discord.Color.purple(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Question", value=question.strip()[:256], inline=False)
        embed.add_field(name="Answer", value=f"**{answer}**", inline=False)
        embed.set_footer(text=f"Asked by {interaction.user.display_name}")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="serverinfo", description="Display detailed information and statistics about this server")
    @app_commands.checks.cooldown(1, 5.0, key=lambda i: (i.guild_id or 0, i.user.id))
    async def serverinfo(self, interaction: discord.Interaction):
        """Detailed server overview."""
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("❌ This command can only be used inside a server.", ephemeral=True)
            return

        humans = sum(1 for m in guild.members if not m.bot)
        bots = sum(1 for m in guild.members if m.bot)

        text_count = len(guild.text_channels)
        voice_count = len(guild.voice_channels)
        stage_count = len(guild.stage_channels)
        category_count = len(guild.categories)

        verification_level = str(guild.verification_level).title()

        embed = discord.Embed(
            title=f"🏰 {guild.name}",
            description=guild.description or "No server description set.",
            color=discord.Color.blurple(),
            timestamp=discord.utils.utcnow(),
        )
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
        if guild.banner:
            embed.set_image(url=guild.banner.url)

        embed.add_field(name="👑 Server Owner", value=f"{guild.owner.mention if guild.owner else 'Unknown'}", inline=True)
        embed.add_field(name="🆔 Server ID", value=f"`{guild.id}`", inline=True)
        embed.add_field(
            name="📅 Created On",
            value=f"<t:{int(guild.created_at.timestamp())}:D>\n(<t:{int(guild.created_at.timestamp())}:R>)",
            inline=True,
        )

        member_desc = f"**Total:** {guild.member_count}\n👤 **Humans:** {humans} | 🤖 **Bots:** {bots}"
        embed.add_field(name="👥 Members", value=member_desc, inline=True)

        channel_desc = f"💬 **Text:** {text_count} | 🔊 **Voice:** {voice_count}\n🎙️ **Stage:** {stage_count} | 📁 **Categories:** {category_count}"
        embed.add_field(name="📺 Channels", value=channel_desc, inline=True)

        boost_tier = f"Level {guild.premium_tier}" if guild.premium_tier > 0 else "None"
        boost_desc = f"**Tier:** {boost_tier}\n**Boosts:** {guild.premium_subscription_count}"
        embed.add_field(name="🚀 Boost Status", value=boost_desc, inline=True)

        embed.add_field(name="🛡️ Roles", value=f"{len(guild.roles)} roles", inline=True)
        embed.add_field(name="😀 Emojis / Stickers", value=f"{len(guild.emojis)} emojis | {len(guild.stickers)} stickers", inline=True)
        embed.add_field(name="🔒 Verification", value=verification_level, inline=True)

        embed.set_footer(text=f"Requested by {interaction.user.display_name}", icon_url=interaction.user.display_avatar.url)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="userinfo", description="Display detailed information about a member or yourself")
    @app_commands.checks.cooldown(1, 5.0, key=lambda i: (i.guild_id or 0, i.user.id))
    @app_commands.describe(member="The member to inspect (defaults to you)")
    async def userinfo(self, interaction: discord.Interaction, member: Optional[discord.Member] = None):
        """User profile inspection."""
        target = member or interaction.user
        guild = interaction.guild

        if guild and not isinstance(target, discord.Member):
            resolved = guild.get_member(target.id)
            if resolved:
                target = resolved

        embed = discord.Embed(
            title=f"👤 {target.display_name}'s Profile",
            color=target.color if hasattr(target, "color") and target.color != discord.Color.default() else discord.Color.blue(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=target.display_avatar.url)

        embed.add_field(name="Username", value=f"{target} (`{target.id}`)", inline=True)
        embed.add_field(name="Bot Account?", value="🤖 Yes" if target.bot else "👤 No", inline=True)
        embed.add_field(name="Top Role", value=target.top_role.mention if hasattr(target, "top_role") else "None", inline=True)

        embed.add_field(
            name="Created Account",
            value=f"<t:{int(target.created_at.timestamp())}:D>\n(<t:{int(target.created_at.timestamp())}:R>)",
            inline=True,
        )
        if hasattr(target, "joined_at") and target.joined_at:
            embed.add_field(
                name="Joined Server",
                value=f"<t:{int(target.joined_at.timestamp())}:D>\n(<t:{int(target.joined_at.timestamp())}:R>)",
                inline=True,
            )

        if hasattr(target, "roles"):
            roles = [r.mention for r in reversed(target.roles) if r.name != "@everyone"]
            if roles:
                roles_str = ", ".join(roles[:15])
                if len(roles) > 15:
                    roles_str += f" ...and {len(roles) - 15} more"
            else:
                roles_str = "No custom roles"
            embed.add_field(name=f"Roles ({len(roles)})", value=roles_str, inline=False)

        if hasattr(target, "guild_permissions"):
            key_perms = []
            gp = target.guild_permissions
            if gp.administrator:
                key_perms.append("Administrator")
            if gp.manage_guild:
                key_perms.append("Manage Server")
            if gp.manage_channels:
                key_perms.append("Manage Channels")
            if gp.manage_roles:
                key_perms.append("Manage Roles")
            if gp.ban_members:
                key_perms.append("Ban Members")
            if gp.kick_members:
                key_perms.append("Kick Members")
            if gp.moderate_members:
                key_perms.append("Timeout Members")
            if gp.manage_messages:
                key_perms.append("Manage Messages")
            if gp.mention_everyone:
                key_perms.append("Mention @everyone")

            if key_perms:
                embed.add_field(name="Key Permissions", value=", ".join(key_perms), inline=False)

        embed.set_footer(text=f"Requested by {interaction.user.display_name}", icon_url=interaction.user.display_avatar.url)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="avatar", description="View and download a user's avatar in high resolution")
    @app_commands.checks.cooldown(1, 5.0, key=lambda i: (i.guild_id or 0, i.user.id))
    @app_commands.describe(user="The user whose avatar you want to view (defaults to you)")
    async def avatar(self, interaction: discord.Interaction, user: Optional[discord.User] = None):
        """Display avatar preview and direct download links."""
        target = user or interaction.user
        avatar_url = target.display_avatar.with_size(1024).url

        embed = discord.Embed(
            title=f"🖼️ {target.display_name}'s Avatar",
            color=discord.Color.blue(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_image(url=avatar_url)

        png_url = target.display_avatar.with_format("png").url
        jpg_url = target.display_avatar.with_format("jpg").url
        webp_url = target.display_avatar.with_format("webp").url

        embed.description = f"**Download:** [PNG]({png_url}) | [JPG]({jpg_url}) | [WEBP]({webp_url})"
        embed.set_footer(text=f"Requested by {interaction.user.display_name}", icon_url=interaction.user.display_avatar.url)

        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="snipe", description="View the most recently deleted message in this channel")
    @app_commands.checks.cooldown(1, 3.0, key=lambda i: (i.guild_id or 0, i.user.id))
    @app_commands.guild_only()
    @app_commands.describe(index="Which recent deleted message to view (1 = most recent, up to 10)")
    async def snipe(self, interaction: discord.Interaction, index: int = 1):
        """Show cached recently deleted message in the current channel."""
        bucket = self._deleted_cache.get(interaction.channel.id)
        if not bucket:
            await interaction.response.send_message("ℹ️ Nothing recently deleted in this channel to snipe.", ephemeral=True)
            return
        if index < 1 or index > len(bucket):
            await interaction.response.send_message(
                f"❌ Please pick an index between `1` and `{len(bucket)}`.",
                ephemeral=True,
            )
            return

        entry = bucket[index - 1]
        embed = discord.Embed(
            description=entry["content"][:4000],
            color=discord.Color.red(),
            timestamp=entry["timestamp"],
        )
        embed.set_author(name=entry["author_name"], icon_url=entry["author_avatar"])
        if entry["attachments"]:
            embed.add_field(
                name="Attachments",
                value="\n".join(entry["attachments"]),
                inline=False,
            )
        embed.set_footer(text=f"Sniped {index}/{len(bucket)} • Deleted")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="editsnipe", description="View the most recently edited message (before & after) in this channel")
    @app_commands.checks.cooldown(1, 3.0, key=lambda i: (i.guild_id or 0, i.user.id))
    @app_commands.guild_only()
    @app_commands.describe(index="Which recent edited message to view (1 = most recent, up to 10)")
    async def editsnipe(self, interaction: discord.Interaction, index: int = 1):
        """Show cached recently edited message before/after diff in the current channel."""
        bucket = self._edited_cache.get(interaction.channel.id)
        if not bucket:
            await interaction.response.send_message("ℹ️ Nothing recently edited in this channel to snipe.", ephemeral=True)
            return
        if index < 1 or index > len(bucket):
            await interaction.response.send_message(
                f"❌ Please pick an index between `1` and `{len(bucket)}`.",
                ephemeral=True,
            )
            return

        entry = bucket[index - 1]
        embed = discord.Embed(
            description=f"[Jump to Message]({entry['jump_url']})",
            color=discord.Color.orange(),
            timestamp=entry["timestamp"],
        )
        embed.set_author(name=entry["author_name"], icon_url=entry["author_avatar"])
        embed.add_field(name="Before", value=entry["before"][:1024], inline=False)
        embed.add_field(name="After", value=entry["after"][:1024], inline=False)
        embed.set_footer(text=f"Edit Snipe {index}/{len(bucket)} • Edited")
        await interaction.response.send_message(embed=embed)

    def _format_uptime(self) -> str:
        started_at = getattr(self.bot, "started_at", None)
        if not started_at:
            return "Online"
        elapsed = max(0, int(time.time() - started_at))
        days, rem = divmod(elapsed, 86400)
        hours, rem = divmod(rem, 3600)
        minutes, seconds = divmod(rem, 60)
        if days:
            return f"{days}d {hours}h {minutes}m"
        if hours:
            return f"{hours}h {minutes}m {seconds}s"
        if minutes:
            return f"{minutes}m {seconds}s"
        return f"{seconds}s"

    def _get_latency_ms(self) -> int:
        raw_latency = getattr(self.bot, "latency", 0.0)
        if isinstance(raw_latency, (int, float)) and math.isfinite(raw_latency):
            return max(0, round(raw_latency * 1000))
        return 0

    @app_commands.command(name="ping", description="Check RookieBot's live Discord WebSocket latency and uptime")
    @app_commands.checks.cooldown(1, 3.0, key=lambda i: (i.guild_id or 0, i.user.id))
    async def slash_ping(self, interaction: discord.Interaction):
        """Slash command latency and uptime check."""
        latency_ms = self._get_latency_ms()
        color = discord.Color.green() if latency_ms < 120 else (discord.Color.gold() if latency_ms < 250 else discord.Color.red())
        embed = discord.Embed(
            title="🏓 Pong!",
            description=f"**WebSocket Latency:** `{latency_ms}ms`\n**Uptime:** `{self._format_uptime()}`",
            color=color,
            timestamp=discord.utils.utcnow(),
        )
        await interaction.response.send_message(embed=embed)

    def _get_bot_urls(self) -> Dict[str, str]:
        return _get_default_bot_urls()

    @app_commands.command(name="botinfo", description="View RookieBot's live statistics, uptime, and quick links")
    @app_commands.checks.cooldown(1, 5.0, key=lambda i: (i.guild_id or 0, i.user.id))
    async def botinfo(self, interaction: discord.Interaction):
        """Display live bot telemetry and Invite/Dashboard/Wiki/Support link buttons."""
        latency_ms = self._get_latency_ms()
        guild_count = len(self.bot.guilds)
        member_total = sum((g.member_count or 0) for g in self.bot.guilds)
        cog_count = len(self.bot.cogs)
        cmd_count = len(self.bot.tree.get_commands())

        embed = discord.Embed(
            title="🤖 RookieBot — System Status & Info",
            description="All-in-one Discord Moderation, Tickets, Staff Apps, Roles, Leveling, Economy & Web Dashboard.",
            color=0x5865F2,
            timestamp=discord.utils.utcnow(),
        )
        if self.bot.user and self.bot.user.display_avatar:
            embed.set_thumbnail(url=self.bot.user.display_avatar.url)
        embed.add_field(name="🌐 Servers", value=f"**{guild_count:,}**", inline=True)
        embed.add_field(name="👥 Members", value=f"**{member_total:,}**", inline=True)
        embed.add_field(name="⚡ Latency", value=f"`{latency_ms}ms`", inline=True)
        embed.add_field(name="🧩 Modules / Commands", value=f"**{cog_count}** Cogs • **{cmd_count}** `/` Commands", inline=True)
        embed.add_field(name="⏱️ Uptime", value=f"`{self._format_uptime()}`", inline=True)
        embed.add_field(name="🐍 Runtime", value=f"Python `{platform.python_version()}` • discord.py `{discord.__version__}`", inline=True)

        urls = self._get_bot_urls()
        view = ui.View()
        view.add_item(ui.Button(label="Invite Bot", style=discord.ButtonStyle.link, url=urls["invite"], emoji="➕"))
        if urls["web"].startswith("http"):
            view.add_item(ui.Button(label="Web Dashboard", style=discord.ButtonStyle.link, url=urls["web"], emoji="🌐"))
        view.add_item(ui.Button(label="Command Wiki", style=discord.ButtonStyle.link, url=urls["wiki"], emoji="📚"))
        if urls["support"].startswith("http"):
            view.add_item(ui.Button(label="Support Server", style=discord.ButtonStyle.link, url=urls["support"], emoji="💬"))
        await interaction.response.send_message(embed=embed, view=view)

    @app_commands.command(name="vote", description="Support RookieBot by voting on Top.gg, DiscordBotList & Discord App Directory")
    async def vote(self, interaction: discord.Interaction):
        """Display direct voting and support links with a persistent reward claim button."""
        urls = self._get_bot_urls()
        guild_count = len(self.bot.guilds)
        unclaimed = await database.get_unclaimed_vote_count(interaction.user.id)
        claim_note = (
            f"\n\n🎁 **You have `{unclaimed}` unclaimed vote reward(s) ready!** Click **Claim Vote Reward** below."
            if unclaimed > 0
            else "\n\n🎁 After voting on Top.gg, click **Claim Vote Reward** below for **+500 Coins & +150 XP** *(2× on weekends)*!"
        )
        embed = discord.Embed(
            title="🗳️ Vote & Support RookieBot!",
            description=(
                f"Enjoying **RookieBot** across **{guild_count:,}** server(s)? "
                "Upvoting helps new communities discover the bot and supports ongoing free hosting!\n\n"
                "• 🏆 **[Vote on Top.gg]({topgg})**\n"
                "• 🗳️ **[Vote on DiscordBotList]({dbl})**\n"
                "• ⭐ **[View on Discord App Directory]({appdir})**\n"
                "• 💬 **[Join Support Server]({support})**"
                "{claim_note}"
            ).format(
                topgg=urls["topgg_vote"],
                dbl=urls["dbl_vote"],
                appdir=urls["app_dir"],
                support=urls["support"] or urls["wiki"],
                claim_note=claim_note,
            ),
            color=discord.Color.gold(),
            timestamp=discord.utils.utcnow(),
        )
        if self.bot.user and self.bot.user.display_avatar:
            embed.set_thumbnail(url=self.bot.user.display_avatar.url)
        embed.set_footer(text="Thank you for supporting RookieBot!")

        await interaction.response.send_message(embed=embed, view=VoteRewardView(urls=urls))

    async def _is_bot_owner(self, interaction: discord.Interaction) -> bool:
        """Restrict global server inspection to the Bot Owner / Developer Team."""
        owner_id_env = os.getenv("BOT_OWNER_ID", "").strip()
        if owner_id_env and str(interaction.user.id) == owner_id_env:
            return True
        if self.bot.owner_id and interaction.user.id == self.bot.owner_id:
            return True
        if self.bot.owner_ids and interaction.user.id in self.bot.owner_ids:
            return True
        if self.bot.user is not None:
            try:
                if await self.bot.is_owner(interaction.user):
                    return True
            except Exception:
                pass
            return False
        return bool(getattr(interaction.user, "guild_permissions", None) and interaction.user.guild_permissions.administrator)

    @app_commands.command(name="botservers", description="Check servers where RookieBot is installed (Bot Owner only)")
    @app_commands.describe(search="Optional Server ID or name filter to check")
    async def botservers(self, interaction: discord.Interaction, search: Optional[str] = None):
        """List all installed servers or check whether RookieBot is active in a specific Server ID."""
        if not await self._is_bot_owner(interaction):
            await interaction.response.send_message("❌ This command is restricted to the Bot Owner.", ephemeral=True)
            return

        db_rows = await database.get_bot_guilds()
        prem_map = {int(r["guild_id"]): bool(r.get("is_premium")) for r in db_rows}

        if self.bot.guilds:
            entries = sorted(
                [
                    {
                        "guild_id": g.id,
                        "name": g.name,
                        "member_count": g.member_count if g.member_count is not None else len(g.members),
                        "owner_id": g.owner_id or 0,
                        "is_premium": prem_map.get(g.id, False),
                    }
                    for g in self.bot.guilds
                ],
                key=lambda x: (-x["member_count"], x["name"].lower()),
            )
        else:
            entries = [
                {
                    "guild_id": int(r["guild_id"]),
                    "name": r["name"],
                    "member_count": int(r.get("member_count") or 0),
                    "owner_id": int(r.get("owner_id") or 0),
                    "is_premium": bool(r.get("is_premium")),
                }
                for r in db_rows
            ]

        query = (search or "").strip()
        if query:
            if query.isascii() and query.isdigit():
                target_id = int(query)
                match = next((e for e in entries if e["guild_id"] == target_id), None)
                if not match:
                    await interaction.response.send_message(
                        f"❌ **Not Installed:** RookieBot is not currently in server ID `{target_id}`.",
                        ephemeral=True,
                    )
                    return
                embed = discord.Embed(
                    title=f"✅ Bot Installed — {match['name']}",
                    color=discord.Color.green(),
                    timestamp=discord.utils.utcnow(),
                )
                embed.add_field(name="🆔 Server ID", value=f"`{match['guild_id']}`", inline=True)
                embed.add_field(name="👥 Members", value=f"**{match['member_count']:,}**", inline=True)
                embed.add_field(name="👑 Owner", value=f"<@{match['owner_id']}>" if match["owner_id"] else "Unknown", inline=True)
                embed.add_field(name="💎 Plan", value="⭐ Premium" if match["is_premium"] else "🆓 Free Tier", inline=True)
                await interaction.response.send_message(embed=embed, ephemeral=True)
                return

            q_lower = query.lower()
            entries = [e for e in entries if q_lower in e["name"].lower()]

        pager = BotServersPaginationView(author_id=interaction.user.id, entries=entries, query_label=query)
        view = pager if pager.total_pages > 1 else discord.utils.MISSING
        await interaction.response.send_message(embed=pager.build_embed(), view=view, ephemeral=True)


async def setup(bot: commands.Bot):
    bot.add_view(VoteRewardView())
    await bot.add_cog(Utility(bot))
