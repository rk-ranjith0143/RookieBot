import asyncio
import io
import re
from typing import Optional

import discord
from discord import app_commands, ui
from discord.ext import commands

from database import get_guild_settings, update_guild_setting


def extract_ticket_owner_id(topic: Optional[str]) -> Optional[int]:
    """Extract the creator's Discord user ID from a ticket channel topic."""
    if not topic:
        return None
    match = re.search(r"\(ID:\s*(\d+)\)", topic)
    return int(match.group(1)) if match else None


async def generate_ticket_transcript(channel: discord.TextChannel, limit: int = 500) -> str:
    """Build a formatted plain-text transcript of messages inside a ticket channel."""
    lines = [
        f"============================================================",
        f"RookieBot Ticket Transcript: #{channel.name}",
        f"Server: {channel.guild.name} (ID: {channel.guild.id})",
        f"Channel ID: {channel.id}",
        f"Topic: {channel.topic or 'N/A'}",
        f"Exported At: {discord.utils.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')}",
        f"============================================================",
        "",
    ]

    async for msg in channel.history(limit=limit, oldest_first=True):
        timestamp = msg.created_at.strftime("%Y-%m-%d %H:%M:%S")
        author_tag = f"{msg.author} ({msg.author.id})"
        content = msg.content or ""
        if msg.embeds and not content:
            embed_titles = [e.title for e in msg.embeds if e.title]
            content = f"[Embed: {', '.join(embed_titles)}]" if embed_titles else "[Embed]"
        lines.append(f"[{timestamp}] {author_tag}: {content}")
        for att in msg.attachments:
            lines.append(f"    [Attachment: {att.filename} -> {att.url}]")

    return "\n".join(lines)


async def _is_ticket_staff(member: discord.abc.User, guild_id: int) -> bool:
    if not isinstance(member, discord.Member):
        return False
    perms = member.guild_permissions
    if perms.administrator or perms.manage_channels or perms.manage_messages:
        return True
    settings = await get_guild_settings(guild_id)
    support_role_id = settings.get("ticket_support_role_id")
    return bool(support_role_id and any(r.id == support_role_id for r in member.roles))


# Track active closing channels so button clicks and /ticket close cannot double-close during the 5s delay.
_CLOSING_CHANNELS: set[int] = set()


async def _archive_and_close_ticket(
    channel: discord.TextChannel,
    closed_by: discord.abc.User,
    guild: Optional[discord.Guild],
) -> bool:
    """Announce closure, archive .txt transcript to staff/DM, then delete ticket channel."""
    if channel.id in _CLOSING_CHANNELS:
        return False
    _CLOSING_CHANNELS.add(channel.id)
    try:
        closing_embed = discord.Embed(
            title="🔒 Ticket Closed",
            description=(
                f"Ticket closed by {closed_by.mention}.\n"
                "Generating transcript and deleting channel in **5 seconds**..."
            ),
            color=discord.Color.red(),
            timestamp=discord.utils.utcnow(),
        )
        try:
            await channel.send(embed=closing_embed)
        except discord.HTTPException:
            pass

        if guild:
            try:
                transcript_text = await generate_ticket_transcript(channel)
                settings = await get_guild_settings(guild.id)
                dest_channel_id = settings.get("ticket_transcript_channel_id") or settings.get("mod_log_channel_id")
                owner_id = extract_ticket_owner_id(channel.topic)

                transcript_embed = discord.Embed(
                    title="📜 Ticket Transcript",
                    description=f"Transcript saved for **#{channel.name}**.",
                    color=discord.Color.blurple(),
                    timestamp=discord.utils.utcnow(),
                )
                transcript_embed.add_field(name="Closed By", value=closed_by.mention, inline=True)
                if owner_id:
                    transcript_embed.add_field(name="Ticket Owner", value=f"<@{owner_id}>", inline=True)
                transcript_embed.set_footer(text=f"Ticket ID: #{channel.id}")

                if dest_channel_id:
                    dest_channel = guild.get_channel(dest_channel_id)
                    if isinstance(dest_channel, discord.TextChannel):
                        file_buf = io.BytesIO(transcript_text.encode("utf-8"))
                        await dest_channel.send(
                            embed=transcript_embed,
                            file=discord.File(file_buf, filename=f"transcript-{channel.name}.txt"),
                        )

                if owner_id:
                    owner = guild.get_member(owner_id)
                    if owner:
                        try:
                            dm_buf = io.BytesIO(transcript_text.encode("utf-8"))
                            await owner.send(
                                content=f"📜 Here is a copy of your closed ticket transcript from **{guild.name}**:",
                                embed=transcript_embed,
                                file=discord.File(dm_buf, filename=f"transcript-{channel.name}.txt"),
                            )
                        except (discord.Forbidden, discord.HTTPException):
                            pass
            except Exception:
                pass

        await asyncio.sleep(5)
        try:
            await channel.delete(reason=f"Ticket closed by {closed_by}")
        # Catch NotFound before HTTPException (NotFound is a subclass) if deleted concurrently.
        except discord.NotFound:
            pass
        except discord.HTTPException as e:
            try:
                await channel.send(f"⚠️ Failed to delete channel: `{e}`")
            except discord.HTTPException:
                pass
        return True
    finally:
        _CLOSING_CHANNELS.discard(channel.id)


class CloseTicketView(ui.View):
    """Persistent view with buttons to close/archive or claim a ticket channel."""

    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(
        label="Close Ticket",
        emoji="🔒",
        style=discord.ButtonStyle.danger,
        custom_id="ticket_close",
    )
    async def close_ticket(self, interaction: discord.Interaction, button: ui.Button):
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel) or not channel.name.startswith("ticket-"):
            await interaction.response.send_message(
                "❌ This command can only be used inside a ticket channel.",
                ephemeral=True,
            )
            return

        if channel.id in _CLOSING_CHANNELS:
            await interaction.response.send_message("⏳ This ticket is already closing.", ephemeral=True)
            return

        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(view=self)
        await _archive_and_close_ticket(channel, interaction.user, interaction.guild)

    @ui.button(
        label="Claim Ticket",
        emoji="✋",
        style=discord.ButtonStyle.secondary,
        custom_id="ticket_claim",
    )
    async def claim_ticket(self, interaction: discord.Interaction, button: ui.Button):
        channel = interaction.channel
        guild = interaction.guild
        if not guild or not isinstance(channel, discord.TextChannel) or not channel.name.startswith("ticket-"):
            await interaction.response.send_message(
                "❌ This button can only be used inside a ticket channel.",
                ephemeral=True,
            )
            return

        member = interaction.user
        is_staff = await _is_ticket_staff(member, guild.id)

        if not is_staff:
            await interaction.response.send_message(
                "❌ Only staff or support team members can claim a ticket.",
                ephemeral=True,
            )
            return

        button.disabled = True
        button.label = f"Claimed by {member.display_name[:20]}"
        button.style = discord.ButtonStyle.success
        await interaction.response.edit_message(view=self)

        if channel.topic and "Claimed by" not in channel.topic:
            try:
                await channel.edit(topic=f"{channel.topic} | Claimed by {member}")
            except (discord.Forbidden, discord.HTTPException):
                pass

        claim_embed = discord.Embed(
            title="✋ Ticket Claimed",
            description=f"{member.mention} has claimed this ticket and will assist you shortly!",
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        await channel.send(embed=claim_embed)


class TicketLaunchView(ui.View):
    """Persistent view attached to the ticket panel allowing members to create tickets."""

    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(
        label="Open Ticket",
        emoji="📩",
        style=discord.ButtonStyle.primary,
        custom_id="ticket_create",
    )
    async def create_ticket(self, interaction: discord.Interaction, button: ui.Button):
        guild = interaction.guild
        user = interaction.user

        if not guild:
            await interaction.response.send_message("❌ This action can only be performed in a server.", ephemeral=True)
            return

        clean_username = user.name.lower().replace(" ", "-")[:15]
        expected_channel_name = f"ticket-{clean_username}"

        # Prevent duplicate tickets from the same user
        existing = discord.utils.get(guild.text_channels, name=expected_channel_name)
        if existing:
            await interaction.response.send_message(
                f"⚠️ You already have an open ticket in {existing.mention}!",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        settings = await get_guild_settings(guild.id)
        cat_id = settings.get("ticket_category_id")
        category = guild.get_channel(cat_id) if cat_id else None

        # Fallback: find or create a 'Tickets' category
        if not category or not isinstance(category, discord.CategoryChannel):
            category = discord.utils.get(guild.categories, name="Tickets")
            if not category and guild.me.guild_permissions.manage_channels:
                try:
                    category = await guild.create_category("Tickets")
                    await update_guild_setting(guild.id, "ticket_category_id", category.id)
                except discord.HTTPException:
                    category = None

        # Permission overwrites for private ticket channel
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
            guild.me: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                manage_channels=True,
                manage_messages=True,
            ),
        }

        # Grant access to staff/support role if configured
        role_id = settings.get("ticket_support_role_id")
        if role_id:
            support_role = guild.get_role(role_id)
            if support_role:
                overwrites[support_role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    attach_files=True,
                )

        try:
            ticket_channel = await guild.create_text_channel(
                name=expected_channel_name,
                category=category,
                overwrites=overwrites,
                topic=f"Support ticket for {user} (ID: {user.id})",
                reason=f"Ticket opened by {user}",
            )
        except discord.HTTPException as e:
            await interaction.followup.send(
                f"❌ Failed to create ticket channel: `{e}`. Make sure my bot role has `Manage Channels` permission.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="📩 Support Ticket Opened",
            description=(
                f"Welcome {user.mention}!\n\n"
                "Please describe your question or issue in detail. A staff member will be with you shortly.\n\n"
                "When you are finished, click the **Close Ticket** button below."
            ),
            color=discord.Color.blue(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=user.display_avatar.url)
        embed.set_footer(text=f"Ticket ID: #{ticket_channel.id}")

        await ticket_channel.send(
            content=f"{user.mention} Support staff has been notified.",
            embed=embed,
            view=CloseTicketView(),
        )

        await interaction.followup.send(
            f"✅ Ticket created! Head over to {ticket_channel.mention}.",
            ephemeral=True,
        )


class Tickets(commands.Cog):
    """Interactive ticket creation, staff claiming, and automated transcripts."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="ticketsetup", description="Deploy an interactive support ticket panel")
    @app_commands.describe(
        channel="Channel to post the ticket panel in (defaults to current)",
        category="Category channel to organize new tickets under",
        support_role="Staff/Support role that should receive access to all tickets",
        transcript_channel="Channel to save ticket transcripts when closed (defaults to mod logs)",
        title="Title of the ticket embed",
        description="Description explaining how to open a ticket",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.checks.bot_has_permissions(manage_channels=True)
    async def ticketsetup(
        self,
        interaction: discord.Interaction,
        channel: Optional[discord.TextChannel] = None,
        category: Optional[discord.CategoryChannel] = None,
        support_role: Optional[discord.Role] = None,
        transcript_channel: Optional[discord.TextChannel] = None,
        title: str = "Need Help? Open a Support Ticket",
        description: str = "Click the button below to start a private conversation with our support team.",
    ):
        target_channel = channel or interaction.channel
        guild = interaction.guild

        if not guild:
            await interaction.response.send_message("❌ This command must be used in a server.", ephemeral=True)
            return

        # Save settings
        if category:
            await update_guild_setting(guild.id, "ticket_category_id", category.id)
        if support_role:
            await update_guild_setting(guild.id, "ticket_support_role_id", support_role.id)
        if transcript_channel:
            await update_guild_setting(guild.id, "ticket_transcript_channel_id", transcript_channel.id)

        embed = discord.Embed(
            title=f"📩 {title}",
            description=description,
            color=discord.Color.blurple(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(
            name="🔒 Privacy Guaranteed",
            value="Each ticket creates a private text channel accessible only to you and staff members.",
            inline=False,
        )
        embed.set_footer(text=guild.name, icon_url=guild.icon.url if guild.icon else None)

        view = TicketLaunchView()
        await target_channel.send(embed=embed, view=view)
        await interaction.response.send_message(
            f"✅ Ticket panel successfully deployed to {target_channel.mention}!",
            ephemeral=True,
        )

    # -----------------------------------------------------------------------
    # Ticket Management Slash Commands (/ticket add/remove/rename/close)
    # -----------------------------------------------------------------------

    ticket_group = app_commands.Group(
        name="ticket",
        description="Manage an active support ticket channel",
    )

    async def _require_ticket_access(self, interaction: discord.Interaction) -> Optional[discord.TextChannel]:
        channel = interaction.channel
        guild = interaction.guild
        if not guild or not isinstance(channel, discord.TextChannel) or not channel.name.startswith("ticket-"):
            await interaction.response.send_message("❌ This command can only be used inside a `ticket-*` channel.", ephemeral=True)
            return None
        owner_id = extract_ticket_owner_id(channel.topic)
        is_staff = await _is_ticket_staff(interaction.user, guild.id)
        if not is_staff and interaction.user.id != owner_id:
            await interaction.response.send_message("❌ Only staff or the ticket creator can manage this ticket.", ephemeral=True)
            return None
        return channel

    @ticket_group.command(name="add", description="Add a member to the current ticket channel")
    @app_commands.describe(member="Member to grant read/write access to this ticket")
    @app_commands.checks.bot_has_permissions(manage_channels=True)
    async def ticket_add(self, interaction: discord.Interaction, member: discord.Member):
        channel = await self._require_ticket_access(interaction)
        if not channel:
            return
        if not await _is_ticket_staff(interaction.user, interaction.guild.id):
            await interaction.response.send_message("❌ Only staff members can add users to a ticket.", ephemeral=True)
            return
        await channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True)
        await interaction.response.send_message(f"✅ Added {member.mention} to {channel.mention}.")

    @ticket_group.command(name="remove", description="Remove a member from the current ticket channel")
    @app_commands.describe(member="Member to remove from this ticket")
    @app_commands.checks.bot_has_permissions(manage_channels=True)
    async def ticket_remove(self, interaction: discord.Interaction, member: discord.Member):
        channel = await self._require_ticket_access(interaction)
        if not channel:
            return
        if not await _is_ticket_staff(interaction.user, interaction.guild.id):
            await interaction.response.send_message("❌ Only staff members can remove users from a ticket.", ephemeral=True)
            return
        owner_id = extract_ticket_owner_id(channel.topic)
        if member.id == owner_id or member.bot:
            await interaction.response.send_message("❌ Cannot remove the ticket owner or bot from the ticket.", ephemeral=True)
            return
        await channel.set_permissions(member, overwrite=None)
        await interaction.response.send_message(f"🗑️ Removed {member.mention} from {channel.mention}.")

    @ticket_group.command(name="rename", description="Rename the current ticket channel (keeps ticket- prefix)")
    @app_commands.describe(name="Short label for the ticket (e.g. billing-help)")
    @app_commands.checks.bot_has_permissions(manage_channels=True)
    async def ticket_rename(self, interaction: discord.Interaction, name: app_commands.Range[str, 2, 40]):
        channel = await self._require_ticket_access(interaction)
        if not channel:
            return
        if not await _is_ticket_staff(interaction.user, interaction.guild.id):
            await interaction.response.send_message("❌ Only staff members can rename tickets.", ephemeral=True)
            return
        slug = re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-") or "issue"
        new_name = slug if slug.startswith("ticket-") else f"ticket-{slug}"
        await channel.edit(name=new_name[:90], reason=f"Renamed by {interaction.user}")
        await interaction.response.send_message(f"✏️ Renamed ticket channel to **#{new_name[:90]}**.")

    @ticket_group.command(name="close", description="Archive transcript and close this ticket channel")
    async def ticket_close(self, interaction: discord.Interaction):
        channel = await self._require_ticket_access(interaction)
        if not channel:
            return
        if channel.id in _CLOSING_CHANNELS:
            await interaction.response.send_message("⏳ This ticket is already closing.", ephemeral=True)
            return
        await interaction.response.send_message("🔒 Archiving transcript and closing ticket...", ephemeral=True)
        await _archive_and_close_ticket(channel, interaction.user, interaction.guild)


async def setup(bot: commands.Bot):
    bot.add_view(TicketLaunchView())
    bot.add_view(CloseTicketView())
    await bot.add_cog(Tickets(bot))
