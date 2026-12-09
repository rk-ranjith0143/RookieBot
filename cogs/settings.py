import asyncio
from typing import Any, Dict, List, Optional

import discord
from discord import app_commands, ui
from discord.ext import commands

import database
from cogs.tickets import TicketLaunchView
from cogs.verification import VerifyLaunchView


_AUTOMOD_SHIELD_LABELS = {
    "anti_invite": "Anti-Invite Links",
    "anti_spam": "Anti-Spam / Flood",
    "anti_mass_mention": "Anti-Mass Mention",
    "anti_word_filter": "Word Blacklist Filter",
    "anti_raid": "Auto Anti-Raid Guard",
}


def _status_badge(enabled: bool) -> str:
    return "🟢 On" if enabled else "🔴 Off"


def _channel_badge(channel_id: Optional[int]) -> str:
    return f"<#{channel_id}>" if channel_id else "`Not Set`"


async def build_settings_dashboard_embed(guild: discord.Guild) -> discord.Embed:
    """Build the unified Server Configuration & Status Dashboard embed from SQLite."""
    (
        gs,
        autoroles,
        starboard,
        verification,
        temp_vc,
        birthdays,
        apps,
        counting,
        bad_words,
        level_roles,
        reaction_roles,
        schedules,
    ) = await asyncio.gather(
        database.get_guild_settings(guild.id),
        database.get_autoroles(guild.id),
        database.get_starboard_settings(guild.id),
        database.get_verification_settings(guild.id),
        database.get_temp_vc_settings(guild.id),
        database.get_birthday_settings(guild.id),
        database.get_application_config(guild.id),
        database.get_counting_settings(guild.id),
        database.get_bad_words(guild.id),
        database.get_level_roles(guild.id),
        database.get_reaction_roles_by_guild(guild.id),
        database.get_guild_scheduled_messages(guild.id),
    )

    shields_text = "\n".join(
        [
            f"• **Anti-Invite:** {_status_badge(bool(gs.get('anti_invite', 1)))}",
            f"• **Anti-Spam:** {_status_badge(bool(gs.get('anti_spam', 1)))}",
            f"• **Mass Mention:** {_status_badge(bool(gs.get('anti_mass_mention', 1)))}",
            f"• **Word Blacklist:** {_status_badge(bool(gs.get('anti_word_filter', 1)))} ({len(bad_words)} words)",
            f"• **Anti-Raid Guard:** {_status_badge(bool(gs.get('anti_raid', 1)))}",
        ]
    )

    starboard_txt = (
        f"<#{starboard['channel_id']}> (⭐ {starboard['threshold']}+)"
        if starboard and starboard.get("is_enabled")
        else "`Disabled`"
    )
    counting_txt = (
        f"<#{counting['channel_id']}> (Streak: **{counting['current_count']}**)"
        if counting
        else "`Disabled`"
    )

    channels_text = "\n".join(
        [
            f"• **Mod Logs:** {_channel_badge(gs.get('mod_log_channel_id'))}",
            f"• **Welcome:** {_channel_badge(gs.get('welcome_channel_id'))}",
            f"• **Leave:** {_channel_badge(gs.get('leave_channel_id'))}",
            f"• **Suggestions:** {_channel_badge(gs.get('suggestion_channel_id'))}",
            f"• **Starboard:** {starboard_txt}",
            f"• **Counting:** {counting_txt}",
        ]
    )

    verify_txt = (
        f"<#{verification['channel_id']}> → <@&{verification['role_id']}>"
        if verification and verification.get("is_enabled")
        else "`Disabled`"
    )
    auto_human = f"<@&{autoroles['member_role_id']}>" if autoroles and autoroles.get("member_role_id") else "`None`"
    auto_bot = f"<@&{autoroles['bot_role_id']}>" if autoroles and autoroles.get("bot_role_id") else "`None`"

    roles_text = "\n".join(
        [
            f"• **Verification Gate:** {verify_txt}",
            f"• **Auto-Role:** Human {auto_human} • Bot {auto_bot}",
            f"• **Level Rewards:** **{len(level_roles)}** milestone(s)",
            f"• **Reaction Roles:** **{len(reaction_roles)}** binding(s)",
        ]
    )

    tickets_txt = "🟢 Configured" if gs.get("ticket_category_id") else "`Not Set`"
    apps_txt = "🟢 Enabled" if apps and apps.get("is_enabled") else "`Disabled`"
    tempvc_txt = f"<#{temp_vc['master_channel_id']}>" if temp_vc and temp_vc.get("is_enabled") else "`Disabled`"
    bday_txt = f"<#{birthdays['channel_id']}>" if birthdays and birthdays.get("is_enabled") else "`Disabled`"
    prem_txt = "💎 **Premium Active**" if gs.get("is_premium") else "🆓 Free Tier"

    modules_text = "\n".join(
        [
            f"• **Support Tickets:** {tickets_txt}",
            f"• **Staff Applications:** {apps_txt}",
            f"• **Temp Voice Channels:** {tempvc_txt}",
            f"• **Birthday Celebrations:** {bday_txt}",
            f"• **Scheduled Announcements:** **{len(schedules)}** active/paused",
            f"• **Subscription:** {prem_txt}",
        ]
    )

    embed = discord.Embed(
        title=f"⚙️ {guild.name} — Server Setup Dashboard",
        description="Use the dropdowns below to toggle AutoMod shields or bind key channels in 1 click.",
        color=0x5865F2,
        timestamp=discord.utils.utcnow(),
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.add_field(name="🛡️ AutoMod Shields", value=shields_text, inline=True)
    embed.add_field(name="📺 Key Channels", value=channels_text, inline=True)
    embed.add_field(name="🎭 Roles & Onboarding", value=roles_text, inline=False)
    embed.add_field(name="🧩 Server Modules & Plan", value=modules_text, inline=False)
    embed.set_footer(text="RookieBot All-in-One Control Panel • Changes save immediately to SQLite")
    return embed


class ShieldToggleSelect(ui.Select):
    """Dropdown allowing admins to toggle any AutoMod shield directly from /settings."""

    def __init__(self):
        options = [
            discord.SelectOption(label=label, value=key, emoji="🛡️")
            for key, label in _AUTOMOD_SHIELD_LABELS.items()
        ]
        super().__init__(
            placeholder="Toggle an AutoMod shield On/Off...",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        key = self.values[0]
        gs = await database.get_guild_settings(interaction.guild.id)
        new_val = 0 if gs.get(key, 1) else 1
        await database.update_guild_setting(interaction.guild.id, key, new_val)
        embed = await build_settings_dashboard_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self.view)


class QuickChannelSelect(ui.ChannelSelect):
    """Channel picker that binds a specific guild_settings channel column in 1 click."""

    def __init__(self, setting_key: str, placeholder: str, row: int):
        self.setting_key = setting_key
        super().__init__(
            placeholder=placeholder,
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=1,
            row=row,
        )

    async def callback(self, interaction: discord.Interaction):
        chosen = self.values[0]
        await database.update_guild_setting(interaction.guild.id, self.setting_key, chosen.id)
        embed = await build_settings_dashboard_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self.view)


class SettingsDashboardView(ui.View):
    """Interactive control panel view for /settings."""

    def __init__(self, author_id: int):
        super().__init__(timeout=300)
        self.author_id = author_id
        self.add_item(ShieldToggleSelect())
        self.add_item(QuickChannelSelect("mod_log_channel_id", "Set Mod-Log Channel...", row=1))
        self.add_item(QuickChannelSelect("welcome_channel_id", "Set Welcome Channel...", row=2))
        self.add_item(QuickChannelSelect("suggestion_channel_id", "Set Suggestions Channel...", row=3))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        perms = getattr(interaction.user, "guild_permissions", None)
        if interaction.user.id != self.author_id and not (perms and (perms.administrator or perms.manage_guild)):
            await interaction.response.send_message(
                "❌ Only administrators with `Manage Server` permission can use this dashboard.",
                ephemeral=True,
            )
            return False
        return True

    @ui.button(label="Enable All AutoMod", style=discord.ButtonStyle.success, emoji="✨", row=4)
    async def enable_all_automod(self, interaction: discord.Interaction, button: ui.Button):
        for key in _AUTOMOD_SHIELD_LABELS:
            await database.update_guild_setting(interaction.guild.id, key, 1)
        embed = await build_settings_dashboard_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self)

    @ui.button(label="Refresh", style=discord.ButtonStyle.secondary, emoji="🔄", row=4)
    async def refresh_dashboard(self, interaction: discord.Interaction, button: ui.Button):
        embed = await build_settings_dashboard_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self)


class Settings(commands.Cog):
    """All-in-one interactive server configuration dashboard and full server builder."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="settings", description="Open the interactive all-in-one server setup dashboard")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    async def settings(self, interaction: discord.Interaction):
        embed = await build_settings_dashboard_embed(interaction.guild)
        view = SettingsDashboardView(author_id=interaction.user.id)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @app_commands.command(
        name="serversetup",
        description="1-click server builder: creates roles, channels & auto-wires RookieBot modules",
    )
    @app_commands.guild_only()
    @app_commands.describe(template="Server layout preset to build")
    @app_commands.choices(
        template=[
            app_commands.Choice(name="Community Server (All-in-One)", value="community"),
            app_commands.Choice(name="Gaming & Hangout", value="gaming"),
            app_commands.Choice(name="Support / Product Hub", value="support"),
        ]
    )
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.checks.bot_has_permissions(manage_channels=True, manage_roles=True)
    async def serversetup(self, interaction: discord.Interaction, template: str = "community"):
        preset = SETUP_TEMPLATES.get(template, SETUP_TEMPLATES["community"])
        embed = discord.Embed(
            title=f"🏗️ Server Builder Preview — {preset['label']}",
            description=(
                "Clicking **Build Server Now** will safely create any missing roles, categories, and channels below "
                "*(existing channels/roles with the same name are reused and never deleted)*, then automatically wire RookieBot:\n\n"
                "**🎭 Roles:** `Moderator`, `VIP`, `Verified`, `Member`\n"
                "**📌 Categories & Channels:**\n"
                f"• `{preset['info_cat']}`: `welcome`, `rules`, `announcements`\n"
                f"• `{preset['comm_cat']}`: {', '.join(f'`{c}`' for c in preset['comm_channels'])}\n"
                "• `🎟️ SUPPORT`: `verify`, `open-ticket`\n"
                "• `🔒 STAFF & LOGS`: `mod-logs`, `ticket-transcripts` *(private to staff)*\n"
                f"• `🔊 VOICE LOUNGES`: `➕ Join to Create`, {', '.join(f'`{v}`' for v in preset['voice_channels'])}\n\n"
                "**⚙️ Modules Auto-Wired:**\n"
                "All 5 AutoMod shields, Mod Logs, Welcome Cards, Suggestions, Starboard, Counting, "
                "1-Click Verification, Auto-Role (`@Member`), Support Tickets + Transcripts, and Temp VC!"
            ),
            color=0x5865F2,
            timestamp=discord.utils.utcnow(),
        )
        view = ServerSetupConfirmView(author_id=interaction.user.id, template=template)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


SETUP_TEMPLATES: Dict[str, Dict[str, Any]] = {
    "community": {
        "label": "Community Server",
        "info_cat": "📌 INFORMATION",
        "comm_cat": "💬 COMMUNITY",
        "comm_channels": ["general", "counting", "suggestions", "starboard"],
        "voice_channels": ["🎧 General Voice", "🎵 Chill Lounge"],
    },
    "gaming": {
        "label": "Gaming & Hangout",
        "info_cat": "📌 INFORMATION",
        "comm_cat": "🎮 GAMING & CHAT",
        "comm_channels": ["general", "looking-for-group", "clips-and-media", "counting", "suggestions", "starboard"],
        "voice_channels": ["🎮 Squad 1", "🎮 Squad 2"],
    },
    "support": {
        "label": "Support / Product Hub",
        "info_cat": "📌 START HERE",
        "comm_cat": "💬 COMMUNITY & FEEDBACK",
        "comm_channels": ["general", "faq-and-guides", "suggestions", "counting", "starboard"],
        "voice_channels": ["💬 Help Lounge"],
    },
}


async def _get_or_create_role(
    guild: discord.Guild,
    name: str,
    color: discord.Color,
    permissions: Optional[discord.Permissions] = None,
    hoist: bool = False,
) -> Optional[discord.Role]:
    existing = discord.utils.get(guild.roles, name=name)
    if existing:
        return existing
    try:
        return await guild.create_role(
            name=name,
            color=color,
            permissions=permissions or discord.Permissions.none(),
            hoist=hoist,
            reason="RookieBot /serversetup builder",
        )
    except (discord.Forbidden, discord.HTTPException):
        return None


async def _get_or_create_category(
    guild: discord.Guild,
    name: str,
    overwrites: Optional[Dict[Any, discord.PermissionOverwrite]] = None,
) -> Optional[discord.CategoryChannel]:
    existing = discord.utils.get(guild.categories, name=name)
    if existing:
        return existing
    try:
        return await guild.create_category(
            name=name,
            overwrites=overwrites or {},
            reason="RookieBot /serversetup builder",
        )
    except (discord.Forbidden, discord.HTTPException):
        return None


async def _get_or_create_text_channel(
    guild: discord.Guild,
    name: str,
    category: Optional[discord.CategoryChannel],
    overwrites: Optional[Dict[Any, discord.PermissionOverwrite]] = None,
):
    existing = discord.utils.get(guild.text_channels, name=name)
    if existing:
        return existing, False
    try:
        created = await guild.create_text_channel(
            name=name,
            category=category,
            overwrites=overwrites or {},
            reason="RookieBot /serversetup builder",
        )
        return created, True
    except (discord.Forbidden, discord.HTTPException):
        return None, False


async def ensure_text_channel(
    guild: discord.Guild,
    channel: Optional[discord.TextChannel],
    default_name: str,
    staff_only: bool = False,
):
    """Return provided channel, reuse an existing matching channel, or create one automatically."""
    if channel is not None:
        return channel, False
    overwrites = None
    if staff_only:
        overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False)}
        if guild.me:
            overwrites[guild.me] = discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True)
    return await _get_or_create_text_channel(guild, default_name, None, overwrites=overwrites)


async def ensure_role(
    guild: discord.Guild,
    role: Optional[discord.Role],
    default_name: str,
    color: Optional[discord.Color] = None,
) -> Optional[discord.Role]:
    """Return provided role, reuse an existing matching role, or create one automatically."""
    if role is not None:
        return role
    return await _get_or_create_role(guild, default_name, color or discord.Color.green())


async def _get_or_create_voice_channel(
    guild: discord.Guild,
    name: str,
    category: Optional[discord.CategoryChannel],
):
    existing = discord.utils.get(guild.voice_channels, name=name)
    if existing:
        return existing
    try:
        return await guild.create_voice_channel(
            name=name,
            category=category,
            reason="RookieBot /serversetup builder",
        )
    except (discord.Forbidden, discord.HTTPException):
        return None


async def execute_server_setup(guild: discord.Guild, template: str = "community") -> Dict[str, Any]:
    """Create missing roles, categories, channels, and wire RookieBot SQLite modules."""
    preset = SETUP_TEMPLATES.get(template, SETUP_TEMPLATES["community"])
    mod_perms = discord.Permissions(
        kick_members=True,
        moderate_members=True,
        manage_messages=True,
        view_audit_log=True,
    )
    mod_role = await _get_or_create_role(guild, "Moderator", discord.Color.blue(), permissions=mod_perms, hoist=True)
    await _get_or_create_role(guild, "VIP", discord.Color.gold(), hoist=True)
    verified_role = await _get_or_create_role(guild, "Verified", discord.Color.green())
    member_role = await _get_or_create_role(guild, "Member", discord.Color.blurple())

    read_only_overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False, add_reactions=True),
    }
    if guild.me:
        read_only_overwrites[guild.me] = discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True)
    if mod_role:
        read_only_overwrites[mod_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)

    staff_overwrites: Dict[Any, discord.PermissionOverwrite] = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
    }
    if guild.me:
        staff_overwrites[guild.me] = discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True)
    if mod_role:
        staff_overwrites[mod_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)

    info_cat = await _get_or_create_category(guild, preset["info_cat"])
    comm_cat = await _get_or_create_category(guild, preset["comm_cat"])
    support_cat = await _get_or_create_category(guild, "🎟️ SUPPORT")
    staff_cat = await _get_or_create_category(guild, "🔒 STAFF & LOGS", overwrites=staff_overwrites)
    voice_cat = await _get_or_create_category(guild, "🔊 VOICE LOUNGES")

    created_channels: List[str] = []

    welcome_ch, w_new = await _get_or_create_text_channel(guild, "welcome", info_cat, read_only_overwrites)
    rules_ch, r_new = await _get_or_create_text_channel(guild, "rules", info_cat, read_only_overwrites)
    ann_ch, a_new = await _get_or_create_text_channel(guild, "announcements", info_cat, read_only_overwrites)
    for ch, is_new in ((welcome_ch, w_new), (rules_ch, r_new), (ann_ch, a_new)):
        if ch and is_new:
            created_channels.append(ch.mention)

    if rules_ch and r_new:
        rules_embed = discord.Embed(
            title=f"📜 {guild.name} Server Rules",
            description=(
                "1. Be respectful and kind to everyone.\n"
                "2. No spam, self-promotion, or unsolicited invite links.\n"
                "3. Keep discussions in their proper channels.\n"
                "4. Follow Discord Terms of Service and Community Guidelines."
            ),
            color=0x5865F2,
        )
        try:
            await rules_ch.send(embed=rules_embed)
        except (discord.Forbidden, discord.HTTPException):
            pass

    comm_map: Dict[str, Any] = {}
    for ch_name in preset["comm_channels"]:
        ow = read_only_overwrites if ch_name == "starboard" else None
        ch, is_new = await _get_or_create_text_channel(guild, ch_name, comm_cat, ow)
        if ch:
            comm_map[ch_name] = ch
            if is_new:
                created_channels.append(ch.mention)

    verify_ch, v_new = await _get_or_create_text_channel(guild, "verify", support_cat, read_only_overwrites)
    ticket_ch, t_new = await _get_or_create_text_channel(guild, "open-ticket", support_cat, read_only_overwrites)
    modlog_ch, ml_new = await _get_or_create_text_channel(guild, "mod-logs", staff_cat, staff_overwrites)
    transcript_ch, tr_new = await _get_or_create_text_channel(guild, "ticket-transcripts", staff_cat, staff_overwrites)
    for ch, is_new in ((verify_ch, v_new), (ticket_ch, t_new), (modlog_ch, ml_new), (transcript_ch, tr_new)):
        if ch and is_new:
            created_channels.append(ch.mention)

    master_vc = await _get_or_create_voice_channel(guild, "➕ Join to Create", voice_cat)
    for vc_name in preset["voice_channels"]:
        await _get_or_create_voice_channel(guild, vc_name, voice_cat)

    # Wire RookieBot SQLite modules cleanly
    for shield in _AUTOMOD_SHIELD_LABELS:
        await database.update_guild_setting(guild.id, shield, 1)
    if welcome_ch:
        await database.update_guild_setting(guild.id, "welcome_channel_id", welcome_ch.id)
    if modlog_ch:
        await database.update_guild_setting(guild.id, "mod_log_channel_id", modlog_ch.id)
    if "suggestions" in comm_map:
        await database.update_guild_setting(guild.id, "suggestion_channel_id", comm_map["suggestions"].id)
    if "starboard" in comm_map:
        await database.set_starboard_settings(guild.id, comm_map["starboard"].id, threshold=3)
    if "counting" in comm_map:
        await database.set_counting_channel(guild.id, comm_map["counting"].id, allow_math=True)
    if member_role:
        await database.set_autoroles(guild.id, member_role_id=member_role.id)

    if verify_ch and verified_role:
        sent_v_id = None
        if v_new:
            v_embed = discord.Embed(
                title="✅ Server Verification",
                description="Click the **✅ Verify** button below to verify your account and access the community!",
                color=discord.Color.green(),
            )
            try:
                sent_v = await verify_ch.send(embed=v_embed, view=VerifyLaunchView())
                sent_v_id = getattr(sent_v, "id", None)
            except (discord.Forbidden, discord.HTTPException):
                pass
        await database.set_verification_settings(
            guild.id,
            verify_ch.id,
            verified_role.id,
            message_id=sent_v_id,
        )

    if ticket_ch and support_cat:
        await database.update_guild_setting(guild.id, "ticket_category_id", support_cat.id)
        if mod_role:
            await database.update_guild_setting(guild.id, "ticket_support_role_id", mod_role.id)
        if transcript_ch:
            await database.update_guild_setting(guild.id, "ticket_transcript_channel_id", transcript_ch.id)
        if t_new:
            t_embed = discord.Embed(
                title="📩 Support Tickets",
                description="Need help from staff? Click **📩 Open Ticket** below to open a private support channel.",
                color=0x5865F2,
            )
            try:
                await ticket_ch.send(embed=t_embed, view=TicketLaunchView())
            except (discord.Forbidden, discord.HTTPException):
                pass

    if master_vc and voice_cat:
        await database.set_temp_vc_settings(guild.id, master_vc.id, voice_cat.id)

    return {
        "preset": preset["label"],
        "created_channels": created_channels,
        "welcome_ch": welcome_ch,
        "modlog_ch": modlog_ch,
        "verify_ch": verify_ch,
        "ticket_ch": ticket_ch,
        "counting_ch": comm_map.get("counting"),
        "starboard_ch": comm_map.get("starboard"),
        "suggestions_ch": comm_map.get("suggestions"),
        "master_vc": master_vc,
        "mod_role": mod_role,
        "verified_role": verified_role,
        "member_role": member_role,
    }


class ServerSetupConfirmView(ui.View):
    """Confirmation buttons before running full /serversetup scaffolding."""

    def __init__(self, author_id: int, template: str):
        super().__init__(timeout=120)
        self.author_id = author_id
        self.template = template

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id and not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("❌ Only the administrator who ran `/serversetup` can confirm.", ephemeral=True)
            return False
        return True

    @ui.button(label="Build Server Now", style=discord.ButtonStyle.success, emoji="🚀")
    async def confirm_build(self, interaction: discord.Interaction, button: ui.Button):
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content="⏳ Building server roles, channels, and RookieBot modules...", embed=None, view=self)

        result = await execute_server_setup(interaction.guild, template=self.template)
        done_embed = discord.Embed(
            title=f"✅ Server Setup Complete — {result['preset']}",
            description=(
                f"All roles, channels, and **RookieBot** systems are now live!\n\n"
                f"**📺 Key Channels Wired:**\n"
                f"• Welcome: {result['welcome_ch'].mention if result['welcome_ch'] else '`Skipped`'}\n"
                f"• Mod Logs: {result['modlog_ch'].mention if result['modlog_ch'] else '`Skipped`'}\n"
                f"• Verify Gate: {result['verify_ch'].mention if result['verify_ch'] else '`Skipped`'}\n"
                f"• Support Tickets: {result['ticket_ch'].mention if result['ticket_ch'] else '`Skipped`'}\n"
                f"• Suggestions / Starboard / Counting: "
                f"{result['suggestions_ch'].mention if result['suggestions_ch'] else '-'} / "
                f"{result['starboard_ch'].mention if result['starboard_ch'] else '-'} / "
                f"{result['counting_ch'].mention if result['counting_ch'] else '-'}\n"
                f"• Temp VC Generator: {result['master_vc'].mention if result['master_vc'] else '`Skipped`'}\n\n"
                f"**📌 One Last Step:** Drag RookieBot's role above `@Member` & `@Verified` in **Server Settings → Roles**."
            ),
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        await interaction.edit_original_response(content=None, embed=done_embed, view=self)

    @ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="❌")
    async def cancel_build(self, interaction: discord.Interaction, button: ui.Button):
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content="ℹ️ Server setup cancelled — no changes were made.", embed=None, view=self)


async def setup(bot: commands.Bot):
    await bot.add_cog(Settings(bot))
