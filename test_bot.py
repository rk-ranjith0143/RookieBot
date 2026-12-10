"""Automated Test Suite for RookieBot.

Validates all 31 Cogs, 87 Slash Commands, Database Operations, Web Dashboard,
Auto-Mod Regex, UI Modals/Buttons/Views, Gamification, and Monetization.
"""

import os
import sys
import sqlite3
import datetime
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock

import discord
from discord import app_commands

# Ensure project root is in sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import database
from cogs.embeds import parse_color
from cogs.leveling import render_progress_bar
from cogs.automod import INVITE_REGEX, find_blacklisted_word
from cogs.roles import RoleButton, RoleMenuSelect
from cogs.tickets import (
    TicketLaunchView,
    CloseTicketView,
    extract_ticket_owner_id,
    generate_ticket_transcript,
)
from cogs.suggestions import SuggestionVoteView
from cogs.premium import PremiumUpgradeView
from cogs.verification import VerifyLaunchView
from cogs.reminders import parse_time_string
from cogs.afk import format_duration
from cogs.counting import evaluate_counting_expression
from cogs.birthdays import is_valid_birthday, days_until_birthday
from cogs.applications import ApplicationLaunchView, ApplicationReviewView
from bot import RookieBot


class TestRookieBot(unittest.IsolatedAsyncioTestCase):
    """Full automated test suite for all Rookie bot subsystems."""

    async def asyncSetUp(self):
        # Use an isolated temporary database for tests
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        database.DB_DIR = self.temp_dir.name
        database.DB_PATH = os.path.join(self.temp_dir.name, "test_bot.db")
        database.clear_caches()
        await database.init_db()

        # Initialize mock bot instance
        os.environ["DISCORD_TOKEN"] = "test_token_for_automated_suite"
        self.bot = RookieBot()

        # Load all cogs
        cogs_dir = os.path.join(os.path.dirname(__file__), "cogs")
        for filename in sorted(os.listdir(cogs_dir)):
            if filename.endswith(".py") and not filename.startswith("__"):
                await self.bot.load_extension(f"cogs.{filename[:-3]}")

    async def asyncTearDown(self):
        try:
            sess = getattr(self.bot, "http_session", None)
            if sess and not sess.closed:
                await sess.close()
        except Exception:
            pass
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    # -----------------------------------------------------------------------
    # 1. Cogs & Command Registration Tests
    # -----------------------------------------------------------------------

    def test_all_31_cogs_loaded(self):
        """Verify all 31 Cogs are discovered and successfully loaded."""
        expected_cogs = {
            "AFK",
            "Applications",
            "AutoMod",
            "AutoResponder",
            "AutoRole",
            "Birthdays",
            "Counting",
            "Economy",
            "Embeds",
            "Events",
            "Help",
            "Invites",
            "Leveling",
            "Logging",
            "Moderation",
            "Polls",
            "Premium",
            "Reminders",
            "Roles",
            "Scheduler",
            "ServerStats",
            "Settings",
            "Starboard",
            "Sticky",
            "Suggestions",
            "Tags",
            "TempVC",
            "Tickets",
            "Utility",
            "Verification",
            "Warns",
        }
        loaded_cogs = set(self.bot.cogs.keys())
        self.assertEqual(
            expected_cogs,
            loaded_cogs,
            f"Missing or mismatched cogs: {expected_cogs - loaded_cogs}",
        )

    def test_all_91_slash_commands_registered(self):
        """Verify all 91 application commands are present in the command tree."""
        expected_commands = {
            "8ball",
            "afk",
            "apply",
            "automod",
            "autoresponder",
            "autorole",
            "avatar",
            "balance",
            "ban",
            "birthday",
            "botinfo",
            "botservers",
            "buy",
            "case",
            "clear",
            "clearwarns",
            "coinflip",
            "counting",
            "daily",
            "delwarn",
            "eco",
            "editsnipe",
            "embed",
            "giveaway",
            "hello",
            "help",
            "inventory",
            "invitebonus",
            "inviteleaderboard",
            "invitereset",
            "invites",
            "kick",
            "leaderboard",
            "levelrole",
            "license",
            "lock",
            "modlogs",
            "nick",
            "pay",
            "ping",
            "poll",
            "premium",
            "rank",
            "reactionrole",
            "redeem",
            "reminders",
            "remindme",
            "richest",
            "rob",
            "role",
            "rolemenu",
            "rolepanel",
            "roll",
            "schedule",
            "serverinfo",
            "serversetup",
            "serverstats",
            "setleave",
            "setlogs",
            "setsuggestchannel",
            "settings",
            "setwelcome",
            "shop",
            "slots",
            "slowmode",
            "snipe",
            "starboard",
            "sticky",
            "suggest",
            "suggeststatus",
            "tag",
            "tempban",
            "temprole",
            "tempvc",
            "testwelcome",
            "ticket",
            "ticketsetup",
            "timeout",
            "unban",
            "unlock",
            "untimeout",
            "userinfo",
            "vc",
            "verifyremove",
            "verifysetup",
            "verifystatus",
            "vote",
            "warn",
            "warnings",
            "work",
            "xp",
        }
        registered_commands = {cmd.name for cmd in self.bot.tree.get_commands()}
        self.assertEqual(
            expected_commands,
            registered_commands,
            f"Missing commands: {expected_commands - registered_commands}",
        )

    def test_prefix_commands_registered(self):
        """Verify classic prefix commands (!help, !ping, !sync)."""
        registered = {cmd.name for cmd in self.bot.commands}
        self.assertIn("help", registered)
        self.assertIn("ping", registered)
        self.assertIn("sync", registered)

    # -----------------------------------------------------------------------
    # 2. Database Multi-Tenant Operations Tests
    # -----------------------------------------------------------------------

    async def test_guild_settings_defaults_and_updates(self):
        """Verify guild settings creation, default values, and persistent updates."""
        guild_id = 987654321
        settings = await database.get_guild_settings(guild_id)

        self.assertEqual(settings["guild_id"], guild_id)
        self.assertEqual(settings["is_premium"], 0)
        self.assertEqual(settings["anti_invite"], 1)

        # Update settings
        await database.update_guild_setting(guild_id, "anti_invite", 0)
        await database.update_guild_setting(guild_id, "is_premium", 1)
        await database.update_guild_setting(guild_id, "welcome_message", "Welcome {user}!")
        await database.update_guild_setting(guild_id, "leave_message", "Goodbye {username}!")
        await database.update_guild_setting(guild_id, "suggestion_channel_id", 555666777)

        updated = await database.get_guild_settings(guild_id)
        self.assertEqual(updated["anti_invite"], 0)
        self.assertEqual(updated["is_premium"], 1)
        self.assertEqual(updated["welcome_message"], "Welcome {user}!")
        self.assertEqual(updated["leave_message"], "Goodbye {username}!")
        self.assertEqual(updated["suggestion_channel_id"], 555666777)

        # Premium helper check
        self.assertTrue(await database.is_guild_premium(guild_id))

    async def test_leveling_system_xp_and_leaderboard(self):
        """Verify XP additions, level-up threshold calculation, and leaderboard rank."""
        guild_id = 112233
        user1 = 1001
        user2 = 1002

        # User 1 gains 150 XP (Level 1 -> Level 2 with 50 XP remainder)
        leveled_up, level, xp = await database.add_user_xp(
            guild_id=guild_id,
            user_id=user1,
            amount=150,
            cooldown_seconds=0.0,
        )
        self.assertTrue(leveled_up)
        self.assertEqual(level, 2)
        self.assertEqual(xp, 50)

        # User 2 gains 30 XP (stays Level 1)
        leveled_up2, level2, xp2 = await database.add_user_xp(
            guild_id=guild_id,
            user_id=user2,
            amount=30,
            cooldown_seconds=0.0,
        )
        self.assertFalse(leveled_up2)
        self.assertEqual(level2, 1)
        self.assertEqual(xp2, 30)

        # Verify Rank calculation
        rank1, lvl1, cur_xp1, needed1 = await database.get_user_level_data(guild_id, user1)
        self.assertEqual(rank1, 1)  # User 1 is Rank #1
        self.assertEqual(lvl1, 2)
        self.assertEqual(cur_xp1, 50)
        self.assertEqual(needed1, 200)

        rank2, lvl2, cur_xp2, needed2 = await database.get_user_level_data(guild_id, user2)
        self.assertEqual(rank2, 2)  # User 2 is Rank #2

        # Leaderboard query
        board = await database.get_top_leaderboard(guild_id, limit=5)
        self.assertEqual(len(board), 2)
        self.assertEqual(board[0]["user_id"], user1)
        self.assertEqual(board[1]["user_id"], user2)

    async def test_admin_xp_adjust_set_reset(self):
        """Verify admin XP set, give/deduct adjustment, and reset database helpers."""
        gid, uid = 223344, 9001
        lvl, rem = await database.set_user_xp(gid, uid, 350)  # 100 (Lv1) + 200 (Lv2) + 50 remainder
        self.assertEqual((lvl, rem), (3, 50))

        lvl2, rem2 = await database.adjust_user_xp(gid, uid, -200)  # 150 total -> Lv2, 50 rem
        self.assertEqual((lvl2, rem2), (2, 50))

        self.assertTrue(await database.reset_user_xp(gid, uid))
        self.assertFalse(await database.reset_user_xp(gid, uid))
        rank, cur_lvl, cur_xp, _ = await database.get_user_level_data(gid, uid)
        self.assertEqual((rank, cur_lvl, cur_xp), (1, 1, 0))

    async def test_afk_database_operations(self):
        """Verify setting, retrieving, and clearing user AFK states."""
        guild_id = 778899
        user_id = 445566

        # Initially not AFK
        self.assertIsNone(await database.get_user_afk(guild_id, user_id))

        # Set AFK
        await database.set_user_afk(guild_id, user_id, "Studying for exams")
        afk_info = await database.get_user_afk(guild_id, user_id)
        self.assertIsNotNone(afk_info)
        self.assertEqual(afk_info["reason"], "Studying for exams")

        # Clear AFK
        await database.remove_user_afk(guild_id, user_id)
        self.assertIsNone(await database.get_user_afk(guild_id, user_id))

    async def test_reminders_database_operations(self):
        """Verify adding, querying due, and deleting scheduled reminders."""
        user_id = 1234
        channel_id = 5678
        now = datetime.datetime.now().timestamp()

        # Add reminder due 10 seconds ago (already due)
        await database.add_reminder(user_id, channel_id, "Buy coffee", now - 10)
        # Add reminder due 1 hour in the future
        await database.add_reminder(user_id, channel_id, "Meeting", now + 3600)

        due = await database.get_due_reminders(now)
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["message"], "Buy coffee")

        # Delete reminder
        await database.delete_reminder(due[0]["id"])
        due_after = await database.get_due_reminders(now)
        self.assertEqual(len(due_after), 0)

    async def test_economy_database_operations(self):
        """Verify default balance, daily claims, cooldowns, and balance updates."""
        guild_id = 333444
        user1 = 111
        user2 = 222

        # Check default balance (100 coins)
        bal1 = await database.get_user_balance(guild_id, user1)
        self.assertEqual(bal1, 100)

        # Claim daily bonus (+200 coins -> 300)
        claimed, new_bal, rem = await database.claim_daily(guild_id, user1, reward=200, cooldown_seconds=86400)
        self.assertTrue(claimed)
        self.assertEqual(new_bal, 300)

        # Second immediate claim should fail due to cooldown
        claimed2, bal_cur, rem2 = await database.claim_daily(guild_id, user1, reward=200, cooldown_seconds=86400)
        self.assertFalse(claimed2)
        self.assertEqual(bal_cur, 300)
        self.assertGreater(rem2, 86000)

        # Transfer / update balance: user1 pays user2 50 coins (-50 for user1, +50 for user2)
        await database.update_user_balance(guild_id, user1, -50)
        await database.update_user_balance(guild_id, user2, 50)
        self.assertEqual(await database.get_user_balance(guild_id, user1), 250)
        self.assertEqual(await database.get_user_balance(guild_id, user2), 150)

    async def test_sticky_messages_database_operations(self):
        """Verify configuring, updating, and removing sticky messages."""
        channel_id = 998877

        # Initially no sticky message
        self.assertIsNone(await database.get_sticky_message(channel_id))

        # Set sticky message
        await database.set_sticky_message(channel_id, "Welcome to our rules channel!")
        sticky = await database.get_sticky_message(channel_id)
        self.assertIsNotNone(sticky)
        self.assertEqual(sticky["message_content"], "Welcome to our rules channel!")
        self.assertIsNone(sticky["last_message_id"])

        # Update last message id
        await database.update_sticky_last_id(channel_id, 1234567890)
        sticky_updated = await database.get_sticky_message(channel_id)
        self.assertEqual(sticky_updated["last_message_id"], 1234567890)

        # Delete sticky message
        await database.delete_sticky_message(channel_id)
        self.assertIsNone(await database.get_sticky_message(channel_id))

    async def test_starboard_database_operations(self):
        """Verify starboard settings configuration, message tracking, and star counts."""
        guild_id = 123000
        channel_id = 456000

        # Set starboard settings
        await database.set_starboard_settings(guild_id, channel_id, threshold=3, is_enabled=1)
        settings = await database.get_starboard_settings(guild_id)
        self.assertIsNotNone(settings)
        self.assertEqual(settings["channel_id"], channel_id)
        self.assertEqual(settings["threshold"], 3)
        self.assertEqual(settings["is_enabled"], 1)

        # Save starboard message
        orig_msg_id = 11223344
        sb_msg_id = 99887766
        await database.save_starboard_message(orig_msg_id, sb_msg_id, channel_id, guild_id, 3)

        sb_entry = await database.get_starboard_message(orig_msg_id)
        self.assertIsNotNone(sb_entry)
        self.assertEqual(sb_entry["starboard_message_id"], sb_msg_id)
        self.assertEqual(sb_entry["star_count"], 3)

        # Update star count
        await database.update_starboard_count(orig_msg_id, 5)
        sb_updated = await database.get_starboard_message(orig_msg_id)
        self.assertEqual(sb_updated["star_count"], 5)

        # Disable starboard
        await database.disable_starboard(guild_id)
        self.assertEqual((await database.get_starboard_settings(guild_id))["is_enabled"], 0)

        # Delete starboard message
        await database.delete_starboard_message(orig_msg_id)
        self.assertIsNone(await database.get_starboard_message(orig_msg_id))

    async def test_suggestions_database_operations(self):
        """Verify suggestion creation, up/down voting logic, and status review."""
        guild_id = 101010
        channel_id = 202020
        msg_id = 303030
        author_id = 404040

        # Create suggestion
        sug_id = await database.create_suggestion(
            guild_id=guild_id,
            channel_id=channel_id,
            message_id=msg_id,
            author_id=author_id,
            content="Add a coding showcase channel!",
        )
        self.assertIsInstance(sug_id, int)

        sug = await database.get_suggestion(sug_id)
        self.assertIsNotNone(sug)
        self.assertEqual(sug["status"], "pending")
        self.assertEqual(sug["content"], "Add a coding showcase channel!")

        # Upvote by voter 1
        voter1 = 505050
        _, upvotes, downvotes = await database.vote_suggestion(sug_id, voter1, vote_type=1)
        self.assertEqual(upvotes, 1)
        self.assertEqual(downvotes, 0)

        # Downvote by voter 2
        voter2 = 606060
        _, upvotes, downvotes = await database.vote_suggestion(sug_id, voter2, vote_type=-1)
        self.assertEqual(upvotes, 1)
        self.assertEqual(downvotes, 1)

        # Voter 1 clicks upvote again (toggles vote off)
        _, upvotes, downvotes = await database.vote_suggestion(sug_id, voter1, vote_type=1)
        self.assertEqual(upvotes, 0)
        self.assertEqual(downvotes, 1)

        # Review status: Approved with note
        await database.update_suggestion_status(sug_id, "approved", "Great idea, created #showcase!")
        reviewed = await database.get_suggestion(sug_id)
        self.assertEqual(reviewed["status"], "approved")
        self.assertEqual(reviewed["response"], "Great idea, created #showcase!")

    async def test_tags_database_operations(self):
        """Verify creating tags, searching autocomplete, incrementing uses, and deleting."""
        guild_id = 554433
        author_id = 998811

        # Create tags
        created = await database.create_tag(guild_id, "rules", "Read our rules in #rules-and-info", author_id)
        self.assertTrue(created)
        # Duplicate should fail
        self.assertFalse(await database.create_tag(guild_id, "rules", "Duplicate", author_id))

        await database.create_tag(guild_id, "faq", "Frequently asked questions: https://example.com/faq", author_id)
        await database.create_tag(guild_id, "website", "https://discordbot.example.com", author_id)

        # Get tag and verify usage increments
        tag_info = await database.get_tag(guild_id, "rules", increment_uses=True)
        self.assertIsNotNone(tag_info)
        self.assertEqual(tag_info["content"], "Read our rules in #rules-and-info")
        self.assertEqual(tag_info["uses"], 1)

        # Search autocomplete
        results = await database.search_tags(guild_id, "ru")
        self.assertIn("rules", results)

        # List tags
        all_tags = await database.list_tags(guild_id)
        self.assertEqual(len(all_tags), 3)

        # Delete tag
        self.assertTrue(await database.delete_tag(guild_id, "rules"))
        self.assertFalse(await database.delete_tag(guild_id, "rules"))
        self.assertIsNone(await database.get_tag(guild_id, "rules"))

    async def test_serverstats_database_operations(self):
        """Verify saving, retrieving, and clearing server counter channels."""
        guild_id = 889900

        # Initially empty
        self.assertEqual(len(await database.get_server_stat_channels(guild_id)), 0)

        # Set channels
        await database.set_server_stat_channel(guild_id, "all_members", 111222, "👥 Total: {count}")
        await database.set_server_stat_channel(guild_id, "bots", 333444, "🤖 Bots: {count}")

        stats = await database.get_server_stat_channels(guild_id)
        self.assertEqual(len(stats), 2)

        # Remove channels
        await database.remove_server_stat_channels(guild_id)
        self.assertEqual(len(await database.get_server_stat_channels(guild_id)), 0)

    async def test_premium_key_generation_and_redemption(self):
        """Verify generating a license key and redeeming it for a guild."""
        guild_id = 991199
        user_id = 772277

        # Key generation
        key = await database.create_premium_key(duration_days=30, note="Stripe sub_123")
        self.assertTrue(key.startswith("PREM-"))

        # Initially guild is not premium
        self.assertFalse(await database.is_guild_premium(guild_id))

        # Redeem key
        success, msg, new_exp = await database.redeem_premium_key(key, guild_id, user_id)
        self.assertTrue(success)
        self.assertIsNotNone(new_exp)

        # Guild is now premium
        self.assertTrue(await database.is_guild_premium(guild_id))
        details = await database.get_guild_premium_details(guild_id)
        self.assertTrue(details["is_premium"])
        self.assertFalse(details["is_lifetime"])
        self.assertGreaterEqual(details["days_remaining"], 29)

        # Attempting to redeem the same key again fails
        success2, msg2, _ = await database.redeem_premium_key(key, guild_id, user_id)
        self.assertFalse(success2)
        self.assertIn("already been redeemed", msg2)

    async def test_premium_expiration_auto_downgrade(self):
        """Verify expired subscriptions are automatically downgraded."""
        guild_id = 882288
        past_timestamp = datetime.datetime.now().timestamp() - 3600  # 1 hour in the past

        await database.update_guild_setting(guild_id, "is_premium", 1)
        await database.update_guild_setting(guild_id, "premium_expires_at", str(past_timestamp))

        # is_guild_premium should detect expiration, reset to 0, and return False
        self.assertFalse(await database.is_guild_premium(guild_id))

        details = await database.get_guild_premium_details(guild_id)
        self.assertFalse(details["is_premium"])

    async def test_license_revocation(self):
        """Verify manual revocation of premium tier."""
        guild_id = 556677
        key = await database.create_premium_key(duration_days=-1, note="Lifetime client")
        await database.redeem_premium_key(key, guild_id, 12345)
        self.assertTrue(await database.is_guild_premium(guild_id))

        await database.revoke_guild_premium(guild_id)
        self.assertFalse(await database.is_guild_premium(guild_id))

    async def test_tier_limits_for_tags_and_sticky(self):
        """Verify tag count and sticky count helper queries."""
        guild_id = 445566
        # Add 3 tags
        for i in range(3):
            await database.create_tag(guild_id, f"tag_{i}", f"content_{i}", 123)
        self.assertEqual(await database.get_guild_tag_count(guild_id), 3)

        # Add 1 sticky message
        await database.set_sticky_message(channel_id=98765, content="Pinned", guild_id=guild_id)
        self.assertEqual(await database.get_guild_sticky_count(guild_id), 1)

    async def test_autoroles_database_operations(self):
        """Verify setting, fetching, and removing auto-roles."""
        guild_id = 998811
        # Initially empty
        self.assertIsNone(await database.get_autoroles(guild_id))

        # Set autoroles
        await database.set_autoroles(guild_id, member_role_id=111, bot_role_id=222)
        cfg = await database.get_autoroles(guild_id)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg["member_role_id"], 111)
        self.assertEqual(cfg["bot_role_id"], 222)

        # Remove autoroles
        await database.remove_autoroles(guild_id)
        self.assertIsNone(await database.get_autoroles(guild_id))

    async def test_autoresponder_database_operations(self):
        """Verify adding, querying, and deleting keyword auto-responders."""
        guild_id = 887722
        # Initially empty
        self.assertEqual(len(await database.get_autoresponders(guild_id)), 0)

        # Add auto-responder
        r_id = await database.add_autoresponder(guild_id, trigger="!ip", response="play.server.com", is_exact=1)
        self.assertIsInstance(r_id, int)

        responders = await database.get_autoresponders(guild_id)
        self.assertEqual(len(responders), 1)
        self.assertEqual(responders[0]["trigger_phrase"], "!ip")
        self.assertEqual(responders[0]["response_text"], "play.server.com")

        # Delete auto-responder
        self.assertTrue(await database.delete_autoresponder(guild_id, r_id))
        self.assertEqual(len(await database.get_autoresponders(guild_id)), 0)

    async def test_level_roles_database_operations(self):
        """Verify adding, listing, and removing milestone role rewards."""
        guild_id = 776633
        # Initially empty
        self.assertEqual(len(await database.get_level_roles(guild_id)), 0)

        # Add milestone roles
        await database.add_level_role(guild_id, level=5, role_id=555)
        await database.add_level_role(guild_id, level=10, role_id=1010)

        roles = await database.get_level_roles(guild_id)
        self.assertEqual(len(roles), 2)
        self.assertEqual(roles[0]["level"], 5)
        self.assertEqual(roles[0]["role_id"], 555)

        # Remove level role
        self.assertTrue(await database.remove_level_role(guild_id, level=5))
        self.assertEqual(len(await database.get_level_roles(guild_id)), 1)

    async def test_infractions_database_operations(self):
        """Verify adding, listing, counting, and clearing infractions."""
        guild_id = 992211
        user_id = 334455
        mod_id = 112233

        # Initially 0 warnings
        self.assertEqual(await database.get_user_warning_count(guild_id, user_id), 0)
        self.assertEqual(len(await database.get_user_infractions(guild_id, user_id)), 0)

        # Add warnings
        inf_id1 = await database.add_infraction(guild_id, user_id, mod_id, "warn", "Spamming in #general")
        inf_id2 = await database.add_infraction(guild_id, user_id, mod_id, "warn", "Advertising without permit")
        self.assertIsInstance(inf_id1, int)
        self.assertIsInstance(inf_id2, int)

        # Check count and list
        self.assertEqual(await database.get_user_warning_count(guild_id, user_id), 2)
        infractions = await database.get_user_infractions(guild_id, user_id)
        self.assertEqual(len(infractions), 2)
        self.assertEqual(infractions[0]["reason"], "Spamming in #general")

        # Delete single infraction
        self.assertTrue(await database.delete_infraction(guild_id, inf_id1))
        self.assertEqual(await database.get_user_warning_count(guild_id, user_id), 1)

        # Clear remaining infractions
        cleared_count = await database.clear_user_infractions(guild_id, user_id)
        self.assertEqual(cleared_count, 1)
        self.assertEqual(await database.get_user_warning_count(guild_id, user_id), 0)

    async def test_verification_database_operations(self):
        """Verify setting, fetching, and disabling verification gate settings."""
        guild_id = 883311
        channel_id = 445566
        role_id = 998877

        # Initially None
        self.assertIsNone(await database.get_verification_settings(guild_id))

        # Set settings
        await database.set_verification_settings(guild_id, channel_id, role_id, message_id=123456)
        cfg = await database.get_verification_settings(guild_id)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg["channel_id"], channel_id)
        self.assertEqual(cfg["role_id"], role_id)
        self.assertEqual(cfg["message_id"], 123456)
        self.assertEqual(cfg["is_enabled"], 1)

        # Disable verification
        self.assertTrue(await database.disable_verification(guild_id))
        cfg_disabled = await database.get_verification_settings(guild_id)
        self.assertEqual(cfg_disabled["is_enabled"], 0)

    async def test_temp_vc_database_operations(self):
        """Verify setting, fetching, and managing join-to-create voice channels."""
        guild_id = 998844
        master_id = 556677
        cat_id = 112233
        temp_vc_id = 445566
        owner_id = 778899

        # Initially None
        self.assertIsNone(await database.get_temp_vc_settings(guild_id))

        # Set settings
        await database.set_temp_vc_settings(guild_id, master_id, cat_id)
        cfg = await database.get_temp_vc_settings(guild_id)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg["master_channel_id"], master_id)
        self.assertEqual(cfg["category_id"], cat_id)
        self.assertEqual(cfg["is_enabled"], 1)

        # Track temp channel
        await database.add_temp_channel(temp_vc_id, guild_id, owner_id)
        channel_data = await database.get_temp_channel(temp_vc_id)
        self.assertIsNotNone(channel_data)
        self.assertEqual(channel_data["owner_id"], owner_id)

        # Delete temp channel
        self.assertTrue(await database.delete_temp_channel(temp_vc_id))
        self.assertIsNone(await database.get_temp_channel(temp_vc_id))

        # Disable temp VC
        self.assertTrue(await database.disable_temp_vc(guild_id))
        self.assertEqual((await database.get_temp_vc_settings(guild_id))["is_enabled"], 0)

    async def test_economy_shop_and_inventory_database_operations(self):
        """Verify shop item creation, purchasing, inventory tracking, and work rewards."""
        guild_id = 991122
        user_id = 332211
        role_id = 776655

        # Initial shop is empty
        self.assertEqual(len(await database.get_shop_items(guild_id)), 0)

        # Add shop item
        item_id = await database.add_shop_item(
            guild_id=guild_id,
            item_name="VIP Pass",
            price=50,
            description="Grants VIP role",
            role_id=role_id,
        )
        self.assertIsInstance(item_id, int)

        # Get shop items
        items = await database.get_shop_items(guild_id)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["item_name"], "VIP Pass")
        self.assertEqual(items[0]["price"], 50)

        # Ensure user has balance
        await database.update_user_balance(guild_id, user_id, 100)

        # Buy item
        success, msg, itm = await database.buy_shop_item(guild_id, user_id, item_id)
        self.assertTrue(success)
        self.assertEqual(itm["item_name"], "VIP Pass")

        # Check inventory
        inv = await database.get_user_inventory(guild_id, user_id)
        self.assertEqual(len(inv), 1)
        self.assertEqual(inv[0]["item_name"], "VIP Pass")

        # Attempt to buy without sufficient balance
        await database.update_user_balance(guild_id, user_id, -1000)  # zero/negative out
        fail_success, fail_msg, _ = await database.buy_shop_item(guild_id, user_id, item_id)
        self.assertFalse(fail_success)
        self.assertIn("Insufficient funds", fail_msg)

        # Delete shop item
        self.assertTrue(await database.delete_shop_item(guild_id, item_id))
        self.assertEqual(len(await database.get_shop_items(guild_id)), 0)

        # Test claim_work
        work_user = 443322
        worked, earned, new_bal, rem = await database.claim_work(guild_id, work_user, min_reward=50, max_reward=50)
        self.assertTrue(worked)
        self.assertEqual(earned, 50)
        self.assertEqual(new_bal, 150)  # default 100 + 50
        # Second work within cooldown fails
        worked2, _, _, rem2 = await database.claim_work(guild_id, work_user)
        self.assertFalse(worked2)
        self.assertGreater(rem2, 0)

        # Test richest leaderboard and rob heist
        await database.update_user_balance(guild_id, 556677, 1000)
        top = await database.get_top_balances(guild_id, limit=5)
        self.assertEqual(top[0]["user_id"], 556677)

        allowed, _, _, _, _, _, _ = await database.attempt_rob(guild_id, work_user, 556677)
        self.assertTrue(allowed)
        # Immediate second rob blocked by cooldown
        allowed2, _, _, _, _, rem_rob, reason = await database.attempt_rob(guild_id, work_user, 556677)
        self.assertFalse(allowed2)
        self.assertEqual(reason, "cooldown")
        self.assertGreater(rem_rob, 0)

    async def test_giveaways_database_operations(self):
        """Verify persistent giveaway creation, querying due giveaways, and marking ended."""
        import time as pytime
        guild_id = 33333
        channel_id = 44444
        msg_id = 55555111
        past_ts = pytime.time() - 5.0

        await database.create_giveaway(
            message_id=msg_id,
            guild_id=guild_id,
            channel_id=channel_id,
            host_id=10101,
            prize="Discord Nitro",
            winners_count=2,
            ends_at=past_ts,
        )

        record = await database.get_giveaway(msg_id)
        self.assertIsNotNone(record)
        self.assertEqual(record["prize"], "Discord Nitro")
        self.assertEqual(record["winners_count"], 2)
        self.assertEqual(record["is_ended"], 0)

        active = await database.get_active_giveaways(guild_id)
        self.assertEqual(len(active), 1)

        due = await database.get_due_giveaways(pytime.time())
        self.assertEqual(len(due), 1)

        ended = await database.mark_giveaway_ended(msg_id)
        self.assertTrue(ended)
        self.assertEqual(len(await database.get_active_giveaways(guild_id)), 0)
        self.assertEqual(len(await database.get_due_giveaways(pytime.time())), 0)

    async def test_birthdays_database_operations(self):
        """Verify birthday storage, validation, due queries, and celebration marking."""
        guild_id = 445566
        user_id = 778899

        self.assertTrue(is_valid_birthday(2, 29))
        self.assertFalse(is_valid_birthday(2, 30))
        self.assertEqual(days_until_birthday(11, 25, today=datetime.date(2026, 11, 25)), 0)
        self.assertEqual(days_until_birthday(11, 28, today=datetime.date(2026, 11, 25)), 3)

        await database.set_birthday_settings(guild_id, channel_id=1234, role_id=5678)
        cfg = await database.get_birthday_settings(guild_id)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg["is_enabled"], 1)

        await database.set_user_birthday(guild_id, user_id, month=11, day=25)
        entry = await database.get_user_birthday(guild_id, user_id)
        self.assertEqual(entry["month"], 11)
        self.assertEqual(entry["day"], 25)

        due = await database.get_due_birthdays(11, 25, 2026)
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["user_id"], user_id)

        await database.mark_birthday_celebrated(guild_id, user_id, 2026)
        self.assertEqual(len(await database.get_due_birthdays(11, 25, 2026)), 0)

        self.assertTrue(await database.remove_user_birthday(guild_id, user_id))
        self.assertTrue(await database.disable_birthday_settings(guild_id))

    async def test_invites_database_operations(self):
        """Verify invite tracking, leaver deductions, bonus adjustments, leaderboard, and reset."""
        guild_id = 998877
        inviter_id = 111000

        await database.record_member_invite(guild_id, member_id=222001, inviter_id=inviter_id, invite_code="abc123")
        await database.record_member_invite(guild_id, member_id=222002, inviter_id=inviter_id, invite_code="abc123")
        stats = await database.get_user_invite_stats(guild_id, inviter_id)
        self.assertEqual(stats, {"regular": 2, "leaves": 0, "bonus": 0, "total": 2})

        left_inviter = await database.record_invited_member_leave(guild_id, member_id=222002)
        self.assertEqual(left_inviter, inviter_id)
        stats_after_leave = await database.get_user_invite_stats(guild_id, inviter_id)
        self.assertEqual(stats_after_leave, {"regular": 2, "leaves": 1, "bonus": 0, "total": 1})

        new_total = await database.adjust_bonus_invites(guild_id, inviter_id, 5)
        self.assertEqual(new_total, 6)

        board = await database.get_invite_leaderboard(guild_id, limit=5)
        self.assertEqual(len(board), 1)
        self.assertEqual(board[0]["total"], 6)

        await database.reset_guild_invites(guild_id)
        self.assertEqual(await database.get_user_invite_stats(guild_id, inviter_id), {"regular": 0, "leaves": 0, "bonus": 0, "total": 0})

    async def test_applications_database_operations(self):
        """Verify application form configs, submissions, message linking, and review status."""
        guild_id = 313131
        await database.set_application_config(
            guild_id=guild_id,
            panel_channel_id=101,
            review_channel_id=202,
            accept_role_id=303,
            title="Staff App",
            questions=["Why join?", "Timezone?"],
        )
        cfg = await database.get_application_config(guild_id)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg["questions"], ["Why join?", "Timezone?"])
        self.assertEqual(cfg["is_enabled"], 1)

        app_id = await database.create_application(
            guild_id=guild_id,
            applicant_id=9090,
            answers=[{"question": "Why join?", "answer": "To help!"}],
        )
        await database.set_application_review_message(app_id, 555777)

        by_msg = await database.get_application_by_message(555777)
        self.assertIsNotNone(by_msg)
        self.assertEqual(by_msg["id"], app_id)
        self.assertEqual(by_msg["status"], "pending")

        await database.update_application_status(app_id, "accepted", reviewer_id=4242)
        updated = await database.get_application(app_id)
        self.assertEqual(updated["status"], "accepted")
        self.assertEqual(updated["reviewed_by"], 4242)

        self.assertTrue(await database.disable_application_config(guild_id))

    async def test_timed_actions_database_operations(self):
        """Verify temporary ban and temporary role persistence, querying due, and deletion."""
        import time as pytime
        guild_id = 515151
        user_id = 616161
        past_ts = pytime.time() - 5.0

        tb_id = await database.add_timed_action(
            guild_id=guild_id,
            user_id=user_id,
            action_type="tempban",
            expires_at=past_ts,
            moderator_id=1010,
            reason="7d ban",
        )
        tr_id = await database.add_timed_action(
            guild_id=guild_id,
            user_id=user_id,
            action_type="temprole",
            expires_at=past_ts,
            role_id=777888,
            moderator_id=1010,
            reason="Temp VIP",
        )

        due_bans = await database.get_due_timed_actions(pytime.time(), action_type="tempban")
        self.assertEqual(len(due_bans), 1)
        self.assertEqual(due_bans[0]["id"], tb_id)

        due_roles = await database.get_due_timed_actions(pytime.time(), action_type="temprole")
        self.assertEqual(len(due_roles), 1)
        self.assertEqual(due_roles[0]["role_id"], 777888)

        self.assertTrue(await database.delete_timed_action(tb_id))
        self.assertTrue(await database.delete_timed_action(tr_id))
        self.assertEqual(len(await database.get_due_timed_actions(pytime.time())), 0)

    async def test_reaction_roles_database_operations(self):
        """Verify adding, querying, listing, and removing reaction role bindings."""
        guild_id = 616162
        channel_id = 717172
        message_id = 818182

        await database.add_reaction_role(guild_id, channel_id, message_id, "🎮", 9001)
        binding = await database.get_reaction_role(message_id, "🎮")
        self.assertIsNotNone(binding)
        self.assertEqual(binding["role_id"], 9001)

        all_bindings = await database.get_reaction_roles_by_guild(guild_id)
        self.assertEqual(len(all_bindings), 1)
        self.assertEqual(all_bindings[0]["emoji"], "🎮")

        removed = await database.remove_reaction_role(guild_id, message_id, "🎮")
        self.assertTrue(removed)
        self.assertIsNone(await database.get_reaction_role(message_id, "🎮"))

    async def test_scheduled_messages_database_operations(self):
        """Verify adding, toggling, advancing, querying due, and deleting scheduled announcements."""
        import time as pytime
        guild_id = 717171
        channel_id = 818181
        past_ts = pytime.time() - 5.0

        sched_id = await database.add_scheduled_message(
            guild_id=guild_id,
            channel_id=channel_id,
            author_id=111,
            title="Daily Bump",
            message="Don't forget to bump the server!",
            interval_seconds=3600,
            next_run_at=past_ts,
        )
        due = await database.get_due_scheduled_messages(pytime.time())
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["id"], sched_id)

        await database.advance_scheduled_message(sched_id, pytime.time() + 3600)
        self.assertEqual(len(await database.get_due_scheduled_messages(pytime.time())), 0)

        self.assertTrue(await database.toggle_scheduled_message(guild_id, sched_id, False))
        rows = await database.get_guild_scheduled_messages(guild_id)
        self.assertEqual(rows[0]["is_enabled"], 0)

        self.assertTrue(await database.delete_scheduled_message(guild_id, sched_id))
        self.assertEqual(len(await database.get_guild_scheduled_messages(guild_id)), 0)

    async def test_counting_database_operations(self):
        """Verify counting channel setup, turns, high scores, streak resets, and leaderboard."""
        guild_id = 828282
        await database.set_counting_channel(guild_id, 919191, allow_math=True)
        cfg = await database.get_counting_settings(guild_id)
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg["current_count"], 0)

        high = await database.record_counting_turn(guild_id, 1001, 1)
        self.assertEqual(high, 1)
        high = await database.record_counting_turn(guild_id, 1002, 2)
        self.assertEqual(high, 2)

        lb = await database.get_counting_leaderboard(guild_id)
        self.assertEqual(len(lb), 2)

        await database.reset_counting_streak(guild_id, 1001)
        cfg = await database.get_counting_settings(guild_id)
        self.assertEqual(cfg["current_count"], 0)
        self.assertEqual(cfg["high_score"], 2)
        u1 = await database.get_counting_user_stats(guild_id, 1001)
        self.assertEqual(u1["correct_counts"], 1)
        self.assertEqual(u1["ruined_counts"], 1)
        self.assertTrue(await database.disable_counting_channel(guild_id))

    def test_counting_math_evaluator(self):
        """Verify safe arithmetic evaluation and rejection of non-math/unsafe inputs."""
        self.assertEqual(evaluate_counting_expression("42"), 42)
        self.assertEqual(evaluate_counting_expression("40 + 2"), 42)
        self.assertEqual(evaluate_counting_expression("(10 + 5) * 2"), 30)
        self.assertEqual(evaluate_counting_expression("84 / 2"), 42)
        self.assertIsNone(evaluate_counting_expression("5 / 2"))
        self.assertIsNone(evaluate_counting_expression("2 ** 100"))
        self.assertIsNone(evaluate_counting_expression("hello chat"))
        self.assertIsNone(evaluate_counting_expression("40 + 2", allow_math=False))

    # -----------------------------------------------------------------------
    # 3. Auto-Mod Regular Expression Tests
    # -----------------------------------------------------------------------

    def test_automod_invite_detection(self):
        """Verify regex accurately intercepts Discord invite links."""
        positive_samples = [
            "join https://discord.gg/coolserver",
            "check out discord.gg/test123",
            "http://discord.com/invite/gaming",
            "DISCORD.GG/SHOUTING",
            "discord.me/community",
        ]
        negative_samples = [
            "hello everyone, how are you?",
            "check out my website https://google.com",
            "discord is a great app",
            "github.com/rk-ranjith0143",
        ]

        for text in positive_samples:
            self.assertIsNotNone(
                INVITE_REGEX.search(text),
                f"Invite regex failed to catch: {text}",
            )

        for text in negative_samples:
            self.assertIsNone(
                INVITE_REGEX.search(text),
                f"Invite regex incorrectly flagged: {text}",
            )

    async def test_automod_word_blacklist_and_database(self):
        """Verify blacklisted word storage and smart word-boundary matching."""
        guild_id = 777111
        self.assertTrue(await database.add_bad_word(guild_id, "scamlink", 123))
        self.assertFalse(await database.add_bad_word(guild_id, "scamlink", 123))  # duplicate
        self.assertTrue(await database.add_bad_word(guild_id, "free nitro", 123))

        words = await database.get_bad_words(guild_id)
        self.assertEqual(words, ["free nitro", "scamlink"])

        self.assertEqual(find_blacklisted_word("Click this SCAMLINK now!", words), "scamlink")
        self.assertEqual(find_blacklisted_word("claim your free nitro today", words), "free nitro")
        self.assertIsNone(find_blacklisted_word("myscamlinker is harmless", words))

        self.assertTrue(await database.remove_bad_word(guild_id, "scamlink"))
        self.assertEqual(await database.get_bad_words(guild_id), ["free nitro"])

    async def test_web_dashboard_routes_and_settings_save(self):
        """Verify web landing page, health endpoint, signed OAuth session, and SQLite settings save."""
        import aiohttp.test_utils
        from web.app import RookieWebDashboard, SESSION_COOKIE_NAME, sign_payload, verify_payload, _get_config

        cfg = _get_config()
        token = sign_payload(
            {
                "user": {"id": "111", "username": "Owner"},
                "guilds": [{"id": "445566", "name": "Test Guild", "icon": None}],
                "csrf": "csrf_tok_123",
            },
            cfg["session_secret"],
        )
        decoded = verify_payload(token, cfg["session_secret"])
        self.assertIsNotNone(decoded)
        self.assertIsNone(verify_payload(token + "tamper", cfg["session_secret"]))

        await database.save_bot_telemetry(
            guild_count=12,
            user_count=3450,
            command_count=87,
            started_at=1000.0,
        )
        await database.sync_bot_guilds(
            [{"guild_id": 445566, "name": "Test Guild", "member_count": 420, "owner_id": 111}]
        )

        dash = RookieWebDashboard()
        dash._discord_bot_get = AsyncMock(return_value=[{"id": "990011", "name": "mod-logs", "type": 0, "position": 0}])

        async with aiohttp.test_utils.TestClient(aiohttp.test_utils.TestServer(dash.app)) as client:
            home_resp = await client.get("/")
            self.assertEqual(home_resp.status, 200)
            home_html = await home_resp.text()
            self.assertIn("RookieBot", home_html)
            self.assertIn("Servers Protected", home_html)
            self.assertIn("3,450", home_html)

            health_resp = await client.get("/health")
            self.assertEqual(health_resp.status, 200)
            self.assertEqual((await health_resp.json())["status"], "ok")

            stats_resp = await client.get("/api/stats")
            self.assertEqual(stats_resp.status, 200)
            stats_json = await stats_resp.json()
            self.assertEqual(stats_json["guilds"], 12)
            self.assertEqual(stats_json["users"], 3450)

            pub_lb = await client.get("/leaderboard/445566")
            self.assertEqual(pub_lb.status, 200)
            self.assertIn("Public Leaderboards", await pub_lb.text())

            cmds_resp = await client.get("/commands")
            self.assertEqual(cmds_resp.status, 200)
            cmds_html = await cmds_resp.text()
            self.assertIn("/tempban", cmds_html)
            self.assertIn("/botinfo", cmds_html)

            terms_resp = await client.get("/terms")
            self.assertEqual(terms_resp.status, 200)
            self.assertIn("Terms of Service", await terms_resp.text())

            privacy_resp = await client.get("/privacy")
            self.assertEqual(privacy_resp.status, 200)
            self.assertIn("Privacy Policy", await privacy_resp.text())

            invite_resp = await client.get("/invite", allow_redirects=False)
            self.assertEqual(invite_resp.status, 302)
            self.assertIn("discord.com/oauth2/authorize", invite_resp.headers.get("Location", ""))

            support_resp = await client.get("/support", allow_redirects=False)
            self.assertEqual(support_resp.status, 302)
            self.assertEqual(support_resp.headers.get("Location"), "https://discord.gg/BTsTUhSspt")

            discord_resp = await client.get("/discord", allow_redirects=False)
            self.assertEqual(discord_resp.status, 302)
            self.assertEqual(discord_resp.headers.get("Location"), "https://discord.gg/BTsTUhSspt")

            client.session.cookie_jar.update_cookies({SESSION_COOKIE_NAME: token})
            from unittest.mock import patch

            auth_home = await client.get("/")
            self.assertEqual(auth_home.status, 200)
            self.assertIn('href="/dashboard">⚙️ Open Web Dashboard', await auth_home.text())

            auth_login = await client.get("/login", allow_redirects=False)
            self.assertEqual(auth_login.status, 302)
            self.assertEqual(auth_login.headers.get("Location"), "/dashboard")

            with patch.dict(os.environ, {"BOT_OWNER_ID": "999999"}, clear=False):
                dash_list = await client.get("/dashboard")
                self.assertEqual(dash_list.status, 200)
                self.assertIn("Bot Installed", await dash_list.text())
                admin_denied = await client.get("/admin/servers")
                self.assertEqual(admin_denied.status, 403)

            with patch.dict(os.environ, {"BOT_OWNER_ID": "111"}, clear=False):
                admin_ok = await client.get("/admin/servers?q=445566")
                self.assertEqual(admin_ok.status, 200)
                admin_html = await admin_ok.text()
                self.assertIn("Installed:", admin_html)
                self.assertIn("Test Guild", admin_html)

                admin_miss = await client.get("/admin/servers?q=999888")
                self.assertEqual(admin_miss.status, 200)
                self.assertIn("Not Installed:", await admin_miss.text())

            guild_resp = await client.get("/dashboard/445566?err=%3Cscript%3Ealert(1)%3C/script%3E")
            self.assertEqual(guild_resp.status, 200)
            self.assertEqual(guild_resp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(guild_resp.headers.get("X-Frame-Options"), "DENY")
            guild_html = await guild_resp.text()
            self.assertIn("Test Guild", guild_html)
            self.assertNotIn("<script>alert(1)</script>", guild_html)

            err_resp = await client.get("/dashboard/445566?err=blacklist_limit")
            self.assertEqual(err_resp.status, 200)
            self.assertIn("Blacklist limit reached (100 max).", await err_resp.text())

            post_resp = await client.post(
                "/dashboard/445566",
                data={
                    "csrf": "csrf_tok_123",
                    "anti_spam": "1",
                    "mod_log_channel_id": "990011",
                    "welcome_message": "Welcome aboard!",
                },
                allow_redirects=False,
            )
            self.assertEqual(post_resp.status, 302)

            unicode_post = await client.post(
                "/dashboard/445566",
                data={
                    "csrf": "csrf_tok_123",
                    "anti_spam": "1",
                    "mod_log_channel_id": "²",
                    "welcome_message": "Welcome aboard!",
                },
                allow_redirects=False,
            )
            self.assertEqual(unicode_post.status, 302)
            self.assertIsNone((await database.get_guild_settings(445566))["mod_log_channel_id"])

            # Restore valid mod_log_channel_id for downstream assertions
            await client.post(
                "/dashboard/445566",
                data={
                    "csrf": "csrf_tok_123",
                    "anti_spam": "1",
                    "mod_log_channel_id": "990011",
                    "welcome_message": "Welcome aboard!",
                },
                allow_redirects=False,
            )

            # Blacklisted word add & remove via web form
            w_add = await client.post(
                "/dashboard/445566/words",
                data={"csrf": "csrf_tok_123", "action": "add", "word": "badsite"},
                allow_redirects=False,
            )
            self.assertEqual(w_add.status, 302)
            self.assertIn("badsite", await database.get_bad_words(445566))
            await client.post(
                "/dashboard/445566/words",
                data={"csrf": "csrf_tok_123", "action": "remove", "word": "badsite"},
                allow_redirects=False,
            )
            self.assertNotIn("badsite", await database.get_bad_words(445566))

            # Counting setup & disable via web form
            await client.post(
                "/dashboard/445566/counting",
                data={"csrf": "csrf_tok_123", "action": "set", "channel_id": "990011", "allow_math": "1"},
                allow_redirects=False,
            )
            c_cfg = await database.get_counting_settings(445566)
            self.assertEqual(c_cfg["channel_id"], 990011)
            await client.post(
                "/dashboard/445566/counting",
                data={"csrf": "csrf_tok_123", "action": "disable"},
                allow_redirects=False,
            )
            self.assertIsNone(await database.get_counting_settings(445566))

            # Starboard setup & disable via web form
            await client.post(
                "/dashboard/445566/starboard",
                data={"csrf": "csrf_tok_123", "action": "set", "channel_id": "990011", "threshold": "5"},
                allow_redirects=False,
            )
            sb_cfg = await database.get_starboard_settings(445566)
            self.assertEqual(sb_cfg["threshold"], 5)
            await client.post(
                "/dashboard/445566/starboard",
                data={"csrf": "csrf_tok_123", "action": "disable"},
                allow_redirects=False,
            )
            self.assertEqual((await database.get_starboard_settings(445566))["is_enabled"], 0)

            # Auto-Responder add & delete via web form
            await client.post(
                "/dashboard/445566/autoresponders",
                data={"csrf": "csrf_tok_123", "action": "add", "trigger": "helpdesk", "response": "Visit #support", "is_exact": "1"},
                allow_redirects=False,
            )
            ars = await database.get_autoresponders(445566)
            self.assertEqual(len(ars), 1)
            await client.post(
                "/dashboard/445566/autoresponders",
                data={"csrf": "csrf_tok_123", "action": "delete", "responder_id": str(ars[0]["id"])},
                allow_redirects=False,
            )
            self.assertEqual(len(await database.get_autoresponders(445566)), 0)

            # Schedule create, toggle & delete via web form
            await client.post(
                "/dashboard/445566/schedules",
                data={
                    "csrf": "csrf_tok_123",
                    "action": "add",
                    "channel_id": "990011",
                    "interval": "1h",
                    "title": "Web Notice",
                    "message": "Created from web dashboard",
                },
                allow_redirects=False,
            )
            scheds = await database.get_guild_scheduled_messages(445566)
            self.assertEqual(len(scheds), 1)
            await client.post(
                "/dashboard/445566/schedules",
                data={"csrf": "csrf_tok_123", "action": "delete", "schedule_id": str(scheds[0]["id"])},
                allow_redirects=False,
            )
            self.assertEqual(len(await database.get_guild_scheduled_messages(445566)), 0)

            forbidden_resp = await client.get("/dashboard/999999")
            self.assertEqual(forbidden_resp.status, 403)

        saved = await database.get_guild_settings(445566)
        self.assertEqual(saved["anti_invite"], 0)
        self.assertEqual(saved["anti_spam"], 1)
        self.assertEqual(saved["mod_log_channel_id"], 990011)
        self.assertEqual(saved["welcome_message"], "Welcome aboard!")

    async def test_bot_telemetry_and_connection_cleanup(self):
        """Verify live telemetry persistence and deterministic SQLite connection closure."""
        await database.save_bot_telemetry(
            guild_count=7,
            user_count=1234,
            command_count=82,
            started_at=1700000000.0,
        )
        telemetry = await database.get_bot_telemetry()
        self.assertIsNotNone(telemetry)
        self.assertEqual(telemetry["guild_count"], 7)
        self.assertEqual(telemetry["user_count"], 1234)
        self.assertEqual(telemetry["command_count"], 82)
        self.assertEqual(telemetry["started_at"], 1700000000.0)

        with database._get_connection() as conn:
            self.assertEqual(conn.execute("SELECT 1").fetchone()[0], 1)
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")

    async def test_topgg_stats_sync(self):
        """Verify Top.gg server count sync skips when unconfigured and posts valid stats payload when enabled."""
        import aiohttp.test_utils
        from aiohttp import web
        from unittest.mock import patch

        events_cog = self.bot.get_cog("Events")
        with patch.dict(os.environ, {"TOPGG_TOKEN": ""}, clear=False):
            self.assertIsNone(await events_cog._post_topgg_stats())

        received = []

        async def fake_topgg(request):
            auth = request.headers.get("Authorization", "")
            body = await request.json()
            received.append((auth, body))
            if not auth.startswith("Bearer "):
                return web.Response(status=401)
            return web.json_response({"ok": True})

        app = web.Application()
        app.router.add_post("/api/bots/{bot_id}/stats", fake_topgg)
        async with aiohttp.test_utils.TestServer(app) as srv:
            endpoint = str(srv.make_url("/api/bots/1573972129605492856/stats"))
            with patch.dict(
                os.environ,
                {
                    "TOPGG_TOKEN": "test_topgg_token",
                    "TOPGG_API_URL": endpoint,
                    "DISCORD_CLIENT_ID": "1573972129605492856",
                },
                clear=False,
            ):
                status = await events_cog._post_topgg_stats()
        self.assertEqual(status, 200)
        self.assertEqual(len(received), 2)
        self.assertEqual(received[1][0], "Bearer test_topgg_token")
        self.assertIn("server_count", received[1][1])

    async def test_bot_installed_guilds_sync_and_command(self):
        """Verify bot_guilds SQLite sync/pruning and /botservers owner command."""
        from unittest.mock import patch

        await database.sync_bot_guilds(
            [
                {"guild_id": 1001, "name": "Alpha Guild", "member_count": 250, "owner_id": 111},
                {"guild_id": 1002, "name": "Beta Guild", "member_count": 75, "owner_id": 222},
            ]
        )
        rows = await database.get_bot_guilds()
        self.assertEqual([r["guild_id"] for r in rows], [1001, 1002])

        # Pruning removed guild
        await database.sync_bot_guilds(
            [{"guild_id": 1001, "name": "Alpha Renamed", "member_count": 300, "owner_id": 111}]
        )
        self.assertIsNone(await database.get_bot_guild(1002))
        alpha = await database.get_bot_guild(1001)
        self.assertEqual(alpha["name"], "Alpha Renamed")

        util = self.bot.get_cog("Utility")
        inter = MagicMock(spec=discord.Interaction)
        inter.user = MagicMock(spec=discord.Member)
        inter.user.id = 111
        inter.user.guild_permissions = discord.Permissions.none()
        inter.response = AsyncMock()

        with patch.dict(os.environ, {"BOT_OWNER_ID": "999"}, clear=False):
            await util.botservers.callback(util, inter, search=None)
            self.assertIn("restricted", inter.response.send_message.call_args.args[0])

        inter.response.send_message.reset_mock()
        with patch.dict(os.environ, {"BOT_OWNER_ID": "111"}, clear=False):
            await util.botservers.callback(util, inter, search=None)
            self.assertIs(inter.response.send_message.call_args.kwargs.get("view"), discord.utils.MISSING)
            self.assertIn("Installed Servers", inter.response.send_message.call_args.kwargs["embed"].title)

            await util.botservers.callback(util, inter, search="1001")
            emb = inter.response.send_message.call_args.kwargs["embed"]
            self.assertIn("Alpha Renamed", emb.title)

            await util.botservers.callback(util, inter, search="99999")
            self.assertIn("Not Installed", inter.response.send_message.call_args.args[0])

    async def test_topgg_webhook_and_vote_rewards(self):
        """Verify Top.gg vote webhook authentication, reward claim atomic grant, and button replay guard."""
        import aiohttp.test_utils
        from unittest.mock import patch
        from web.app import RookieWebDashboard
        from cogs.utility import VoteRewardView

        dash = RookieWebDashboard()
        async with aiohttp.test_utils.TestClient(aiohttp.test_utils.TestServer(dash.app)) as client:
            # Unconfigured webhook returns 503
            with patch.dict(os.environ, {"TOPGG_WEBHOOK_AUTH": ""}, clear=False):
                r_unconf = await client.post("/webhooks/topgg", json={"user": "777001", "type": "upvote"})
                self.assertEqual(r_unconf.status, 503)

            with patch.dict(os.environ, {"TOPGG_WEBHOOK_AUTH": "vote_secret_123"}, clear=False):
                r_bad = await client.post("/webhooks/topgg", json={"user": "777001"}, headers={"Authorization": "wrong"})
                self.assertEqual(r_bad.status, 401)

                r_ok = await client.post(
                    "/webhooks/topgg",
                    json={"user": "777001", "type": "upvote", "isWeekend": True},
                    headers={"Authorization": "vote_secret_123"},
                )
                self.assertEqual(r_ok.status, 200)
                self.assertEqual(await database.get_unclaimed_vote_count(777001), 1)

        # Claiming via VoteRewardView grants 2x weekend coins + XP once only
        view = VoteRewardView()
        inter = MagicMock(spec=discord.Interaction)
        inter.guild = MagicMock(spec=discord.Guild)
        inter.guild.id = 888001
        inter.user = MagicMock(spec=discord.Member)
        inter.user.id = 777001
        inter.response = AsyncMock()

        await view.claim_reward.callback(inter)
        self.assertEqual(await database.get_unclaimed_vote_count(777001), 0)
        self.assertEqual(await database.get_user_balance(888001, 777001), 1100)  # 100 start + 1000 weekend bonus
        _, lvl, xp, _ = await database.get_user_level_data(888001, 777001)
        self.assertEqual((lvl, xp), (3, 0))  # 300 weekend XP => Lv 3

        # Second claim is rejected cleanly
        await view.claim_reward.callback(inter)
        self.assertIn("No unclaimed Top.gg vote", inter.response.send_message.call_args.args[0])

    async def test_database_hot_backup_and_ttl_cache(self):
        """Verify online sqlite3 backup pruning and 30s web API TTL caching."""
        from web.app import RookieWebDashboard

        with tempfile.TemporaryDirectory() as bdir:
            p1 = await database.backup_database(backup_dir=bdir, keep=1)
            self.assertTrue(os.path.exists(p1))
            await database.backup_database(backup_dir=bdir, keep=1)
            files = [f for f in os.listdir(bdir) if f.endswith(".db")]
            self.assertEqual(len(files), 1)

        dash = RookieWebDashboard()
        cfg = {"token": "fake_tok"}
        calls = 0

        class _FakeResp:
            status = 200

            async def json(self):
                return {"id": "123", "name": "Cached Guild"}

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class _FakeHttp:
            def get(self, url, headers=None):
                nonlocal calls
                calls += 1
                return _FakeResp()

        dash.http = _FakeHttp()
        r1 = await dash._discord_bot_get("/guilds/123", cfg, ttl=30.0)
        r2 = await dash._discord_bot_get("/guilds/123", cfg, ttl=30.0)
        self.assertEqual(r1["name"], "Cached Guild")
        self.assertEqual(r2["name"], "Cached Guild")
        self.assertEqual(calls, 1)

    # -----------------------------------------------------------------------
    # 4. UI Components, Colors, and Views
    # -----------------------------------------------------------------------

    def test_custom_embed_color_parser(self):
        """Verify parsing of hex strings and named colors."""
        self.assertEqual(parse_color("#FF0000"), discord.Color(0xFF0000))
        self.assertEqual(parse_color("blue"), discord.Color.blue())
        self.assertEqual(parse_color("gold"), discord.Color.gold())
        self.assertEqual(parse_color("invalid_color_fallback"), discord.Color.blurple())

    def test_ascii_progress_bar(self):
        """Verify visual progress bar rendering."""
        bar_50 = render_progress_bar(50, 100, length=10)
        self.assertEqual(bar_50, "[▓▓▓▓▓░░░░░] 50%")

        bar_100 = render_progress_bar(100, 100, length=10)
        self.assertEqual(bar_100, "[▓▓▓▓▓▓▓▓▓▓] 100%")

    def test_persistent_views_custom_ids(self):
        """Ensure persistent views have fixed custom_ids for reboot survival."""
        ticket_view = TicketLaunchView()
        self.assertEqual(ticket_view.children[0].custom_id, "ticket_create")

        close_view = CloseTicketView()
        self.assertEqual(close_view.children[0].custom_id, "ticket_close")
        self.assertEqual(close_view.children[1].custom_id, "ticket_claim")

        role_btn = RoleButton(role_id=12345, label="Member")
        self.assertTrue(role_btn.custom_id.startswith("selfrole:role:12345"))

        role_menu = RoleMenuSelect(
            options=[discord.SelectOption(label="Red", value="111")],
            exclusive=True,
            menu_id="abc123",
        )
        self.assertEqual(role_menu.custom_id, "selfrolemenu:1:abc123")

        sug_view = SuggestionVoteView()
        self.assertEqual(sug_view.children[0].custom_id, "suggestion_btn_upvote")
        self.assertEqual(sug_view.children[1].custom_id, "suggestion_btn_downvote")

        prem_view = PremiumUpgradeView()
        self.assertEqual(prem_view.children[0].custom_id, "premium_btn_redeem")

        verify_view = VerifyLaunchView()
        self.assertEqual(verify_view.children[0].custom_id, "verify_member_btn")

        app_launch = ApplicationLaunchView()
        self.assertEqual(app_launch.children[0].custom_id, "app_launch_btn")

        app_review = ApplicationReviewView()
        self.assertEqual(app_review.children[0].custom_id, "app_btn_accept")
        self.assertEqual(app_review.children[1].custom_id, "app_btn_deny")

    def test_reminder_time_parser(self):
        """Verify time string parsing into seconds."""
        self.assertEqual(parse_time_string("30s"), 30)
        self.assertEqual(parse_time_string("10m"), 600)
        self.assertEqual(parse_time_string("2h"), 7200)
        self.assertEqual(parse_time_string("1d"), 86400)
        self.assertEqual(parse_time_string("invalid"), 0)

    def test_afk_duration_formatter(self):
        """Verify human-readable duration conversion."""
        self.assertIn("second(s)", format_duration(45))
        self.assertIn("minute(s)", format_duration(120))
        self.assertIn("hour(s)", format_duration(7200))

    # -----------------------------------------------------------------------
    # 5. End-to-End Command Callback Runtime Execution Tests
    # -----------------------------------------------------------------------

    async def test_slash_command_runtime_execution(self):
        """Execute command callback functions with simulated Discord interactions."""
        # 1. Setup mock Discord Guild
        guild = MagicMock(spec=discord.Guild)
        guild.id = 123456789
        guild.name = "Test Guild"
        guild.description = "Test Server Description"
        guild.icon = None
        guild.banner = None
        guild.created_at = datetime.datetime.now(datetime.timezone.utc)
        guild.member_count = 25
        guild.members = []
        guild.text_channels = []
        guild.voice_channels = []
        guild.stage_channels = []
        guild.categories = []
        guild.roles = []
        guild.emojis = []
        guild.stickers = []
        guild.premium_tier = 0
        guild.premium_subscription_count = 0
        guild.verification_level = discord.VerificationLevel.low
        guild.owner_id = 999999
        guild.owner = MagicMock(spec=discord.Member)
        guild.owner.mention = "@ServerOwner"
        guild.me = MagicMock(spec=discord.Member)
        guild.me.top_role = MagicMock()
        guild.me.guild_permissions = discord.Permissions.all()

        # 2. Setup mock Discord Member & User
        user = MagicMock(spec=discord.Member)
        user.id = 111111
        user.name = "TestUser"
        user.display_name = "TestUser"
        user.mention = "@TestUser"
        user.display_avatar = MagicMock()
        user.display_avatar.url = "https://example.com/avatar.png"
        user.display_avatar.with_size.return_value.url = "https://example.com/avatar1024.png"
        user.display_avatar.with_format.return_value.url = "https://example.com/avatar.png"
        user.color = discord.Color.blue()
        user.bot = False
        user.created_at = datetime.datetime.now(datetime.timezone.utc)
        user.joined_at = datetime.datetime.now(datetime.timezone.utc)
        user.top_role = MagicMock()
        user.roles = []
        user.guild_permissions = discord.Permissions.all()
        user.guild = guild

        # Target user for economy pay
        target_user = MagicMock(spec=discord.Member)
        target_user.id = 222222
        target_user.bot = False
        target_user.display_name = "Recipient"
        target_user.mention = "@Recipient"

        # 3. Setup mock Messages and Channels
        mock_msg = MagicMock(spec=discord.Message)
        mock_msg.id = 888999
        mock_msg.embeds = [discord.Embed(title="Test", color=0x5865F2)]
        mock_msg.edit = AsyncMock()
        mock_msg.delete = AsyncMock()

        mock_voice = MagicMock(spec=discord.VoiceChannel)
        mock_voice.id = 333444
        mock_voice.name = "👥 Total: 25"
        mock_voice.mention = "#voice"
        mock_voice.edit = AsyncMock()
        mock_voice.delete = AsyncMock()

        mock_category = MagicMock(spec=discord.CategoryChannel)
        mock_category.id = 444555
        mock_category.name = "📊 Server Stats"

        guild.create_voice_channel = AsyncMock(return_value=mock_voice)
        guild.create_category = AsyncMock(return_value=mock_category)

        mock_role = MagicMock(spec=discord.Role)
        mock_role.id = 555444
        mock_role.name = "Member"
        mock_role.mention = "@Member"
        mock_role.__ge__ = MagicMock(return_value=False)
        guild.roles = [mock_role]
        guild.get_role = MagicMock(return_value=mock_role)
        guild.default_role = MagicMock(spec=discord.Role)
        guild.get_member = MagicMock(return_value=guild.me)

        channel = MagicMock(spec=discord.TextChannel)
        channel.id = 222222
        channel.name = "general"
        channel.mention = "#general"
        channel.send = AsyncMock(return_value=mock_msg)
        channel.fetch_message = AsyncMock(return_value=mock_msg)
        channel.purge = AsyncMock(return_value=[mock_msg, mock_msg])
        channel.edit = AsyncMock()
        channel.overwrites_for = MagicMock(return_value=discord.PermissionOverwrite())
        channel.set_permissions = AsyncMock()
        channel.permissions_for = MagicMock(return_value=MagicMock(send_messages=True, embed_links=True))
        guild.get_channel = MagicMock(return_value=channel)

        # 4. Setup mock Interaction
        interaction = MagicMock(spec=discord.Interaction)
        interaction.guild = guild
        interaction.guild_id = guild.id
        interaction.user = user
        interaction.channel = channel
        interaction.channel_id = channel.id
        interaction.response = AsyncMock()
        interaction.followup = AsyncMock()
        interaction.entitlements = []

        # -------------------------------------------------------------
        # Utility Cog Commands
        # -------------------------------------------------------------
        util = self.bot.get_cog("Utility")
        await util.slash_ping.callback(util, interaction)
        await util.botinfo.callback(util, interaction)
        await util.vote.callback(util, interaction)
        await util.hello.callback(util, interaction)
        await util.roll.callback(util, interaction, sides=6)
        await util.eight_ball.callback(util, interaction, question="Will RookieBot scale?")
        await util.serverinfo.callback(util, interaction)
        await util.userinfo.callback(util, interaction, member=None)
        await util.avatar.callback(util, interaction, user=None)

        del_msg = MagicMock(spec=discord.Message)
        del_msg.guild = guild
        del_msg.author = user
        del_msg.channel = channel
        del_msg.content = "Secret deleted text"
        del_msg.attachments = []
        await util.on_message_delete(del_msg)
        await util.snipe.callback(util, interaction, index=1)

        edit_before = MagicMock(spec=discord.Message)
        edit_before.guild = guild
        edit_before.author = user
        edit_before.channel = channel
        edit_before.content = "Old text"
        edit_after = MagicMock(spec=discord.Message)
        edit_after.guild = guild
        edit_after.author = user
        edit_after.channel = channel
        edit_after.content = "New text"
        edit_after.jump_url = "https://discord.com/channels/123/456/789"
        await util.on_message_edit(edit_before, edit_after)
        await util.editsnipe.callback(util, interaction, index=1)

        # -------------------------------------------------------------
        # Premium Cog Commands
        # -------------------------------------------------------------
        prem_cog = self.bot.get_cog("Premium")
        await prem_cog.premium.callback(prem_cog, interaction)
        prem_embed = interaction.response.send_message.call_args.kwargs.get("embed")
        self.assertIsNotNone(prem_embed)
        self.assertTrue(any("$1/mo" in f.name for f in prem_embed.fields))
        await prem_cog.redeem_command.callback(prem_cog, interaction, key="PREM-ABCD-1234-5678")
        await prem_cog.license_generate.callback(prem_cog, interaction, duration_days=30, note="Customer A")
        await prem_cog.license_list.callback(prem_cog, interaction)
        await prem_cog.license_revoke.callback(prem_cog, interaction, guild_id=str(guild.id))

        # -------------------------------------------------------------
        # Leveling Cog Commands
        # -------------------------------------------------------------
        lvl = self.bot.get_cog("Leveling")
        await lvl.leaderboard.callback(lvl, interaction)
        await lvl.rank.callback(lvl, interaction, member=None)
        user.add_roles = AsyncMock()
        user.remove_roles = AsyncMock()
        user.roles = [mock_role]
        await lvl.levelrole_add.callback(lvl, interaction, level=5, role=mock_role)
        await lvl.levelrole_list.callback(lvl, interaction)
        await lvl.xp_give.callback(lvl, interaction, member=user, amount=200)
        await lvl.xp_set.callback(lvl, interaction, member=user, total_xp=500)
        await lvl.xp_reset.callback(lvl, interaction, member=user)
        user.remove_roles.assert_called()
        user.roles = []
        await lvl.levelrole_remove.callback(lvl, interaction, level=5)

        events_cog = self.bot.get_cog("Events")
        await events_cog.testwelcome.callback(events_cog, interaction, kind="welcome")
        await events_cog.testwelcome.callback(events_cog, interaction, kind="leave")

        # Verify Events welcome/leave listeners guard None guild.me & None member_count
        orig_me, orig_cnt = guild.me, guild.member_count
        guild.me, guild.member_count = None, None
        await database.update_guild_setting(guild.id, "welcome_channel_id", channel.id)
        await database.update_guild_setting(guild.id, "leave_channel_id", channel.id)
        await events_cog.on_member_join(user)
        await events_cog.on_member_remove(user)
        guild.me, guild.member_count = orig_me, orig_cnt

        # Voice Activity XP check (requires >=2 active non-deafened humans)
        guild.afk_channel = None
        guild.system_channel = channel
        guild.voice_channels = [mock_voice]
        user.voice = MagicMock(deaf=False, self_deaf=False, afk=False)
        target_user.voice = MagicMock(deaf=False, self_deaf=False, afk=False)
        mock_voice.members = [user, target_user]
        self.bot._connection._guilds[guild.id] = guild
        try:
            await lvl._award_voice_xp_tick()
            _, _, user_xp, _ = await database.get_user_level_data(guild.id, user.id)
            _, _, target_xp, _ = await database.get_user_level_data(guild.id, target_user.id)
            self.assertGreater(user_xp, 0)
            self.assertGreater(target_xp, 0)
        finally:
            self.bot._connection._guilds.pop(guild.id, None)
            guild.voice_channels = []
            user.voice = None

        # -------------------------------------------------------------
        # Embeds Cog Commands
        # -------------------------------------------------------------
        emb = self.bot.get_cog("Embeds")
        await emb.embed.callback(emb, interaction)

        # -------------------------------------------------------------
        # Moderation Cog Commands
        # -------------------------------------------------------------
        mod = self.bot.get_cog("Moderation")
        await mod.clear.callback(mod, interaction, amount=2)
        await mod.timeout.callback(mod, interaction, member=user, duration=5)
        await mod.tempban.callback(mod, interaction, user=user, duration="2h", reason="Cooldown ban")
        await mod.kick.callback(mod, interaction, member=user)
        await mod.slowmode.callback(mod, interaction, seconds=10, channel=channel)
        await mod.lock.callback(mod, interaction, channel=channel, reason="Testing lock")
        await mod.unlock.callback(mod, interaction, channel=channel)

        # -------------------------------------------------------------
        # Polls & Persistent Giveaways Cog Commands
        # -------------------------------------------------------------
        polls = self.bot.get_cog("Polls")
        msg_mock = AsyncMock()
        msg_mock.id = 987654321
        reaction_mock = MagicMock()
        reaction_mock.emoji = "🎉"

        async def mock_react_users():
            yield user

        reaction_mock.users = mock_react_users
        msg_mock.reactions = [reaction_mock]
        channel.fetch_message = AsyncMock(return_value=msg_mock)
        guild.get_channel = MagicMock(return_value=channel)

        interaction.original_response = AsyncMock(return_value=msg_mock)
        await polls.poll.callback(polls, interaction, question="Favorite Language?", option1="Python", option2="Rust")
        await polls.giveaway_start.callback(polls, interaction, prize="VIP Role", duration=30, winners=1)
        await polls.giveaway_list.callback(polls, interaction)
        await polls.giveaway_end.callback(polls, interaction, message_id="987654321")
        await polls.giveaway_reroll.callback(polls, interaction, message_id="987654321", winners=1)

        # -------------------------------------------------------------
        # Logging Cog Commands & Expanded Audit Listeners
        # -------------------------------------------------------------
        logging_cog = self.bot.get_cog("Logging")
        await logging_cog.setlogs.callback(logging_cog, interaction, channel=channel)

        # Verify SQLite WAL mode is active
        with database._get_connection() as conn:
            mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")

        # Verify expanded audit listeners (join, nickname/role update, voice transitions)
        guild.get_channel = MagicMock(return_value=channel)
        channel.permissions_for = MagicMock(return_value=discord.Permissions(send_messages=True))
        user.created_at = discord.utils.utcnow()
        user.bot = False
        user.nick = "OldNick"
        user.roles = [mock_role]

        after_user = MagicMock(spec=discord.Member)
        after_user.id = user.id
        after_user.guild = guild
        after_user.bot = False
        after_user.name = user.name
        after_user.mention = user.mention
        after_user.display_avatar = user.display_avatar
        after_user.nick = "NewNick"
        extra_role = MagicMock(spec=discord.Role)
        extra_role.id = 888777
        extra_role.mention = "@ExtraRole"
        after_user.roles = [mock_role, extra_role]

        await logging_cog.on_member_join(user)
        await logging_cog.on_member_update(user, after_user)

        vc_before = MagicMock(spec=discord.VoiceState)
        vc_before.channel = None
        vc_after = MagicMock(spec=discord.VoiceState)
        vc_after.channel = mock_voice
        await logging_cog.on_voice_state_update(user, vc_before, vc_after)
        await logging_cog.on_voice_state_update(user, vc_after, vc_before)

        # -------------------------------------------------------------
        # Tickets Cog Commands & Transcript / Claim Testing
        # -------------------------------------------------------------
        tix = self.bot.get_cog("Tickets")
        await tix.ticketsetup.callback(tix, interaction, channel=channel, transcript_channel=channel)

        self.assertEqual(extract_ticket_owner_id("Support ticket for User (ID: 123456)"), 123456)
        self.assertIsNone(extract_ticket_owner_id("Random topic"))

        ticket_ch = MagicMock(spec=discord.TextChannel)
        ticket_ch.id = 778899
        ticket_ch.name = "ticket-testuser"
        ticket_ch.guild = guild
        ticket_ch.topic = f"Support ticket for TestUser (ID: {user.id})"
        ticket_ch.send = AsyncMock()
        ticket_ch.edit = AsyncMock()
        ticket_ch.set_permissions = AsyncMock()
        ticket_ch.delete = AsyncMock()

        msg_entry = MagicMock()
        msg_entry.created_at = discord.utils.utcnow()
        msg_entry.author = user
        msg_entry.content = "Hello, I need help with my role."
        msg_entry.embeds = []
        att_mock = MagicMock()
        att_mock.filename = "screenshot.png"
        att_mock.url = "https://example.com/screenshot.png"
        msg_entry.attachments = [att_mock]

        async def mock_history(limit=500, oldest_first=True):
            yield msg_entry

        ticket_ch.history = mock_history
        transcript_text = await generate_ticket_transcript(ticket_ch)
        self.assertIn("ticket-testuser", transcript_text)
        self.assertIn("Hello, I need help with my role.", transcript_text)
        self.assertIn("screenshot.png", transcript_text)

        # Test Claim Ticket button
        ticket_interaction = MagicMock(spec=discord.Interaction)
        ticket_interaction.guild = guild
        ticket_interaction.channel = ticket_ch
        ticket_interaction.user = user
        user.guild_permissions = discord.Permissions(administrator=True)
        ticket_interaction.response = AsyncMock()
        ticket_interaction.response.edit_message = AsyncMock()
        ticket_interaction.response.send_message = AsyncMock()

        await tix.ticket_add.callback(tix, ticket_interaction, member=target_user)
        await tix.ticket_remove.callback(tix, ticket_interaction, member=target_user)
        await tix.ticket_rename.callback(tix, ticket_interaction, name="billing-help")
        ticket_ch.set_permissions.assert_called()
        ticket_ch.edit.assert_called()

        close_view_inst = CloseTicketView()
        await close_view_inst.claim_ticket.callback(ticket_interaction)
        self.assertTrue(close_view_inst.children[1].disabled)
        self.assertIn("Claimed by", close_view_inst.children[1].label)

        # Test Close Ticket button with fast sleep patch
        from unittest.mock import patch
        guild.get_channel = MagicMock(return_value=channel)
        guild.get_member = MagicMock(return_value=user)
        user.send = AsyncMock()
        with patch("cogs.tickets.asyncio.sleep", new=AsyncMock()):
            await close_view_inst.close_ticket.callback(ticket_interaction)
        ticket_ch.delete.assert_called_once()
        self.assertTrue(channel.send.called)

        # Verify NotFound on delete is ignored & concurrent close lock prevents double close
        from cogs.tickets import _CLOSING_CHANNELS, _archive_and_close_ticket
        _CLOSING_CHANNELS.add(ticket_ch.id)
        try:
            self.assertFalse(await _archive_and_close_ticket(ticket_ch, user, guild))
        finally:
            _CLOSING_CHANNELS.discard(ticket_ch.id)

        ticket_ch.delete = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "Unknown Channel"))
        ticket_ch.send.reset_mock()
        with patch("cogs.tickets.asyncio.sleep", new=AsyncMock()):
            self.assertTrue(await _archive_and_close_ticket(ticket_ch, user, guild))
        self.assertEqual(ticket_ch.send.await_count, 1)

        # -------------------------------------------------------------
        # AutoMod Cog Commands & Anti-Raid Join Guard
        # -------------------------------------------------------------
        am = self.bot.get_cog("AutoMod")
        await am.automod_status.callback(am, interaction)
        choice_mock = app_commands.Choice(name="Anti-Invite Links", value="anti_invite")
        await am.automod_toggle.callback(am, interaction, filter_name=choice_mock, enabled=True)
        await am.word_add.callback(am, interaction, word="badword")
        await am.word_list.callback(am, interaction)
        await am.word_remove.callback(am, interaction, word="badword")

        # Simulate rapid join burst triggering Anti-Raid timeout
        guild.me.guild_permissions = discord.Permissions.all()
        guild.me.top_role.__gt__ = MagicMock(return_value=True)
        user.timeout = AsyncMock()
        for _ in range(5):
            await am.on_member_join(user)
        self.assertTrue(user.timeout.called)

        # -------------------------------------------------------------
        # AFK Cog Commands
        # -------------------------------------------------------------
        afk_cog = self.bot.get_cog("AFK")
        await afk_cog.afk.callback(afk_cog, interaction, reason="Lunch break")

        # -------------------------------------------------------------
        # Reminders Cog Commands
        # -------------------------------------------------------------
        rem_cog = self.bot.get_cog("Reminders")
        await rem_cog.remindme.callback(rem_cog, interaction, time="10m", message="Check oven")

        # -------------------------------------------------------------
        # Economy Cog Commands
        # -------------------------------------------------------------
        eco_cog = self.bot.get_cog("Economy")
        await eco_cog.balance.callback(eco_cog, interaction, member=None)
        await eco_cog.daily.callback(eco_cog, interaction)
        coin_choice = app_commands.Choice(name="Heads", value="heads")
        await eco_cog.coinflip.callback(eco_cog, interaction, bet=50, choice=coin_choice)
        await eco_cog.pay.callback(eco_cog, interaction, member=target_user, amount=50)
        await eco_cog.work.callback(eco_cog, interaction)
        await eco_cog.richest.callback(eco_cog, interaction)
        await eco_cog.slots.callback(eco_cog, interaction, bet=20)
        await eco_cog.rob.callback(eco_cog, interaction, member=target_user)
        await eco_cog.eco_give.callback(eco_cog, interaction, member=target_user, amount=100)
        await eco_cog.eco_take.callback(eco_cog, interaction, member=target_user, amount=50)
        await eco_cog.shop_add.callback(eco_cog, interaction, name="VIP Role", price=50, description="VIP perks", role=mock_role)
        await eco_cog.shop_view.callback(eco_cog, interaction)
        await eco_cog.buy.callback(eco_cog, interaction, item_id=1)
        await eco_cog.inventory.callback(eco_cog, interaction, member=None)
        await eco_cog.shop_remove.callback(eco_cog, interaction, item_id=1)

        # -------------------------------------------------------------
        # Events Cog Commands (Welcome & Leave configuration)
        # -------------------------------------------------------------
        events_cog = self.bot.get_cog("Events")
        guild.system_channel = channel
        channel.send.reset_mock()
        await events_cog.on_guild_join(guild)
        channel.send.assert_called()

        await events_cog.setwelcome.callback(events_cog, interaction, channel=channel, custom_message="Welcome {user}!")
        await events_cog.setleave.callback(events_cog, interaction, channel=channel, custom_message="Bye {username}!")
        await events_cog.on_member_join(user)
        await events_cog.on_member_remove(user)

        # Prefix error handler ignores unknown commands silently and formats MissingPermissions
        mock_ctx = MagicMock()
        mock_ctx.send = AsyncMock()
        await self.bot.on_command_error(mock_ctx, discord.ext.commands.CommandNotFound("nope"))
        mock_ctx.send.assert_not_called()
        await self.bot.on_command_error(mock_ctx, discord.ext.commands.MissingPermissions(["administrator"]))
        mock_ctx.send.assert_called_once()

        # Slash TransformerError returns clear channel/role picker guidance
        tf_err = app_commands.TransformerError("counting", discord.AppCommandOptionType.channel, app_commands.transformers.RawChannelTransformer)
        interaction.response.is_done = MagicMock(return_value=False)
        interaction.response.send_message.reset_mock()
        await self.bot.tree.on_error(interaction, tf_err)
        sent_msg = interaction.response.send_message.call_args.args[0]
        self.assertIn("popup menu", sent_msg)

        # -------------------------------------------------------------
        # Sticky Cog Commands
        # -------------------------------------------------------------
        sticky_cog = self.bot.get_cog("Sticky")
        await sticky_cog.sticky_set.callback(sticky_cog, interaction, message="Important notice!")
        await sticky_cog.sticky_remove.callback(sticky_cog, interaction)

        # -------------------------------------------------------------
        # Starboard Cog Commands
        # -------------------------------------------------------------
        sb_cog = self.bot.get_cog("Starboard")
        await sb_cog.setup_starboard.callback(sb_cog, interaction, channel=channel, threshold=3)
        await sb_cog.disable_starboard.callback(sb_cog, interaction)

        # -------------------------------------------------------------
        # Suggestions Cog Commands
        # -------------------------------------------------------------
        sug_cog = self.bot.get_cog("Suggestions")
        await sug_cog.set_suggest_channel.callback(sug_cog, interaction, channel=channel)
        await sug_cog.submit_suggestion.callback(sug_cog, interaction, suggestion="Add more voice channels")

        # -------------------------------------------------------------
        # Tags Cog Commands
        # -------------------------------------------------------------
        tag_cog = self.bot.get_cog("Tags")
        await tag_cog.add_tag.callback(tag_cog, interaction, name="rules", content="Rules here!")
        await tag_cog.get_tag_cmd.callback(tag_cog, interaction, name="rules")
        await tag_cog.list_tags_cmd.callback(tag_cog, interaction)
        await tag_cog.delete_tag_cmd.callback(tag_cog, interaction, name="rules")

        # -------------------------------------------------------------
        # ServerStats Cog Commands
        # -------------------------------------------------------------
        stats_cog = self.bot.get_cog("ServerStats")
        await stats_cog.setup_stats.callback(stats_cog, interaction)
        await stats_cog.refresh_stats.callback(stats_cog, interaction)
        await stats_cog.remove_stats.callback(stats_cog, interaction)

        # -------------------------------------------------------------
        # Help Cog Commands
        # -------------------------------------------------------------
        help_cog = self.bot.get_cog("Help")
        await help_cog.help_command.callback(help_cog, interaction)

        # -------------------------------------------------------------
        # AutoRole Cog Commands
        # -------------------------------------------------------------
        ar_cog = self.bot.get_cog("AutoRole")
        await ar_cog.autorole_set.callback(ar_cog, interaction, member_role=mock_role, bot_role=None)
        await ar_cog.autorole_status.callback(ar_cog, interaction)
        await ar_cog.autorole_remove.callback(ar_cog, interaction)

        # -------------------------------------------------------------
        # AutoResponder Cog Commands
        # -------------------------------------------------------------
        responder_cog = self.bot.get_cog("AutoResponder")
        match_choice = app_commands.Choice(name="Contains", value="contains")
        await responder_cog.ar_add.callback(responder_cog, interaction, trigger="faq", response="Check info", match_type=match_choice)
        await responder_cog.ar_list.callback(responder_cog, interaction)
        await responder_cog.ar_delete.callback(responder_cog, interaction, responder_id=1)

        # -------------------------------------------------------------
        # Warns Cog Commands
        # -------------------------------------------------------------
        warn_cog = self.bot.get_cog("Warns")
        warn_target = MagicMock(spec=discord.Member)
        warn_target.id = 889900
        warn_target.name = "WarnTarget"
        warn_target.display_name = "WarnTarget"
        warn_target.mention = "@WarnTarget"
        warn_target.top_role = MagicMock()
        warn_target.display_avatar.url = "https://example.com/avatar.png"
        warn_target.send = AsyncMock()
        warn_target.timeout = AsyncMock()
        warn_target.kick = AsyncMock()
        warn_target.ban = AsyncMock()

        user.top_role.__le__ = MagicMock(return_value=False)
        guild.me.top_role.__le__ = MagicMock(return_value=False)

        await warn_cog.warn.callback(warn_cog, interaction, member=warn_target, reason="First warning")
        await warn_cog.warnings.callback(warn_cog, interaction, member=warn_target)
        await warn_cog.delwarn.callback(warn_cog, interaction, infraction_id=1)
        await warn_cog.clearwarns.callback(warn_cog, interaction, member=warn_target)

        # -------------------------------------------------------------
        # Verification Cog Commands
        # -------------------------------------------------------------
        verify_cog = self.bot.get_cog("Verification")
        user.add_roles = AsyncMock()
        await verify_cog.verifysetup.callback(verify_cog, interaction, channel=channel, role=mock_role)
        await verify_cog.verifystatus.callback(verify_cog, interaction)
        await verify_cog.verifyremove.callback(verify_cog, interaction)

        # Test verification button click
        verify_btn_view = VerifyLaunchView()
        await verify_btn_view.children[0].callback(interaction)

        # -------------------------------------------------------------
        # TempVC Cog Commands & Voice Listeners
        # -------------------------------------------------------------
        tempvc_cog = self.bot.get_cog("TempVC")
        await tempvc_cog.tempvc_setup.callback(tempvc_cog, interaction, category=mock_category, channel_name="➕ Join to Create")
        await tempvc_cog.tempvc_status.callback(tempvc_cog, interaction)
        await tempvc_cog.tempvc_remove.callback(tempvc_cog, interaction)

        # Mock owner in temporary voice channel
        user.voice = MagicMock()
        user.voice.channel = mock_voice
        mock_voice.overwrites_for = MagicMock(return_value=discord.PermissionOverwrite())
        mock_voice.set_permissions = AsyncMock()
        await database.add_temp_channel(mock_voice.id, guild.id, user.id)

        await tempvc_cog.vc_lock.callback(tempvc_cog, interaction)
        await tempvc_cog.vc_unlock.callback(tempvc_cog, interaction)
        await tempvc_cog.vc_limit.callback(tempvc_cog, interaction, limit=5)
        await tempvc_cog.vc_name.callback(tempvc_cog, interaction, new_name="Chilling Room")

        # Voice state listener testing
        # 1. Join generator
        master_state = MagicMock(spec=discord.VoiceState)
        master_state.channel = mock_voice
        await database.set_temp_vc_settings(guild.id, mock_voice.id, mock_category.id)
        user.move_to = AsyncMock()
        guild.create_voice_channel = AsyncMock(return_value=mock_voice)

        await tempvc_cog.on_voice_state_update(user, MagicMock(channel=None), master_state)

        # 2. Leave temp channel
        leave_state = MagicMock(spec=discord.VoiceState)
        leave_state.channel = None
        mock_voice.members = []
        await tempvc_cog.on_voice_state_update(user, master_state, leave_state)

        # -------------------------------------------------------------
        # Birthdays Cog Commands
        # -------------------------------------------------------------
        bday_cog = self.bot.get_cog("Birthdays")
        month_choice = app_commands.Choice(name="November", value=11)
        await bday_cog.birthday_setup.callback(bday_cog, interaction, channel=channel, role=mock_role)
        await bday_cog.birthday_set.callback(bday_cog, interaction, month=month_choice, day=25)
        await bday_cog.birthday_view.callback(bday_cog, interaction, member=None)
        await bday_cog.birthday_upcoming.callback(bday_cog, interaction)
        await bday_cog.birthday_disable.callback(bday_cog, interaction)
        await bday_cog.birthday_remove.callback(bday_cog, interaction)

        # -------------------------------------------------------------
        # Roles Cog & Dropdown Role Menu Commands
        # -------------------------------------------------------------
        roles_cog = self.bot.get_cog("Roles")
        mock_role.is_default = MagicMock(return_value=False)
        mock_role.managed = False
        mock_role2 = MagicMock(spec=discord.Role)
        mock_role2.id = 555667
        mock_role2.name = "Blue"
        mock_role2.mention = "@Blue"
        mock_role2.is_default = MagicMock(return_value=False)
        mock_role2.managed = False

        await roles_cog.rolepanel.callback(roles_cog, interaction, title="Roles", role1=mock_role)
        await roles_cog.rolemenu.callback(roles_cog, interaction, title="Colors", role1=mock_role, role2=mock_role2, exclusive=True)
        await roles_cog.temprole.callback(roles_cog, interaction, member=user, role=mock_role2, duration="6h", reason="Event prize")

        # Simulate exclusive dropdown selection swapping mock_role -> mock_role2
        user.roles = [mock_role]
        user.remove_roles = AsyncMock()
        guild.get_role = MagicMock(side_effect=lambda rid: mock_role2 if rid == mock_role2.id else mock_role)
        select_item = discord.ui.Select(
            custom_id="selfrolemenu:1:test1",
            options=[
                discord.SelectOption(label="MockRole", value=str(mock_role.id)),
                discord.SelectOption(label="Blue", value=str(mock_role2.id)),
            ],
        )
        select_item._values = [str(mock_role2.id)]
        menu_dyn = RoleMenuSelect(options=list(select_item.options), exclusive=True, menu_id="test1", select_item=select_item)
        await menu_dyn.callback(interaction)
        user.remove_roles.assert_called()
        user.add_roles.assert_called()

        # Classic Emoji Reaction Roles flow
        mock_msg.add_reaction = AsyncMock()
        mock_msg.jump_url = "https://discord.com/channels/12345/67890/999999"
        channel.fetch_message = AsyncMock(return_value=mock_msg)
        await roles_cog.reactionrole_add.callback(
            roles_cog, interaction, message_id=str(mock_msg.id), emoji="🎮", role=mock_role2, channel=channel
        )
        await roles_cog.reactionrole_list.callback(roles_cog, interaction)

        add_payload = MagicMock(spec=discord.RawReactionActionEvent)
        add_payload.guild_id = guild.id
        add_payload.message_id = mock_msg.id
        add_payload.user_id = user.id
        add_payload.emoji = discord.PartialEmoji.from_str("🎮")
        add_payload.member = user
        user.roles = []
        user.add_roles.reset_mock()
        orig_get_guild = self.bot.get_guild
        self.bot.get_guild = MagicMock(return_value=guild)
        try:
            await roles_cog.on_raw_reaction_add(add_payload)
            user.add_roles.assert_called_with(mock_role2, reason="Reaction role added (🎮)")

            rem_payload = MagicMock(spec=discord.RawReactionActionEvent)
            rem_payload.guild_id = guild.id
            rem_payload.message_id = mock_msg.id
            rem_payload.user_id = user.id
            rem_payload.emoji = discord.PartialEmoji.from_str("🎮")
            guild.get_member = MagicMock(return_value=user)
            user.roles = [mock_role2]
            user.remove_roles.reset_mock()
            await roles_cog.on_raw_reaction_remove(rem_payload)
            user.remove_roles.assert_called_with(mock_role2, reason="Reaction role removed (🎮)")
        finally:
            self.bot.get_guild = orig_get_guild

        await roles_cog.reactionrole_remove.callback(
            roles_cog, interaction, message_id=str(mock_msg.id), emoji="🎮"
        )

        # -------------------------------------------------------------
        # Invites Cog Commands & Join/Leave Listeners
        # -------------------------------------------------------------
        inv_cog = self.bot.get_cog("Invites")
        mock_inv = MagicMock(spec=discord.Invite)
        mock_inv.code = "rookie123"
        mock_inv.uses = 1
        mock_inv.inviter = target_user
        guild.invites = AsyncMock(return_value=[mock_inv])
        inv_cog._invite_cache[guild.id] = {"rookie123": 0}

        await inv_cog.on_member_join(user)
        await inv_cog.invites.callback(inv_cog, interaction, member=target_user)
        await inv_cog.inviteleaderboard.callback(inv_cog, interaction)
        await inv_cog.invitebonus.callback(inv_cog, interaction, member=target_user, amount=3)
        await inv_cog.on_member_remove(user)
        await inv_cog.invitereset.callback(inv_cog, interaction)

        # -------------------------------------------------------------
        # Applications Cog Commands & Review Flow
        # -------------------------------------------------------------
        app_cog = self.bot.get_cog("Applications")
        await app_cog.apply_setup.callback(
            app_cog,
            interaction,
            panel_channel=channel,
            review_channel=channel,
            question1="Why do you want to be staff?",
            question2="What is your timezone?",
            accept_role=mock_role,
        )
        await app_cog.apply_status.callback(app_cog, interaction)

        created_app_id = await database.create_application(
            guild.id, user.id, [{"question": "Why?", "answer": "Active daily"}]
        )
        await database.set_application_review_message(created_app_id, mock_msg.id)
        review_interaction = MagicMock(spec=discord.Interaction)
        review_interaction.guild = guild
        review_interaction.user = user
        review_interaction.message = mock_msg
        review_interaction.response = AsyncMock()
        guild.get_member = MagicMock(return_value=user)
        guild.get_role = MagicMock(return_value=mock_role)
        user.send = AsyncMock()

        review_view = ApplicationReviewView()
        await review_view.accept_button.callback(review_interaction)
        reviewed = await database.get_application(created_app_id)
        self.assertEqual(reviewed["status"], "accepted")

        await app_cog.apply_disable.callback(app_cog, interaction)

        # -------------------------------------------------------------
        # Scheduler Cog Commands & Loop Delivery
        # -------------------------------------------------------------
        sched_cog = self.bot.get_cog("Scheduler")
        channel.permissions_for = MagicMock(return_value=discord.Permissions(send_messages=True, embed_links=True))
        await sched_cog.schedule_add.callback(
            sched_cog,
            interaction,
            channel=channel,
            interval="1h",
            message="Join our weekly community call!",
            title="📣 Weekly Call",
            start_delay="5m",
        )
        await sched_cog.schedule_list.callback(sched_cog, interaction)
        guild_schedules = await database.get_guild_scheduled_messages(guild.id)
        self.assertEqual(len(guild_schedules), 1)
        sid = guild_schedules[0]["id"]

        # Simulate due announcement firing inside scheduler_loop
        import time as pytime
        await database.advance_scheduled_message(sid, pytime.time() - 10)
        orig_get_chan = self.bot.get_channel
        self.bot.get_channel = MagicMock(return_value=channel)
        channel.send.reset_mock()
        try:
            await sched_cog.scheduler_loop()
            channel.send.assert_called()
        finally:
            self.bot.get_channel = orig_get_chan

        await sched_cog.schedule_toggle.callback(sched_cog, interaction, schedule_id=sid, enabled=False)
        await sched_cog.schedule_remove.callback(sched_cog, interaction, schedule_id=sid)

        # -------------------------------------------------------------
        # Counting Cog Commands & Message Listeners
        # -------------------------------------------------------------
        count_cog = self.bot.get_cog("Counting")
        await count_cog.counting_setup.callback(count_cog, interaction, channel=channel, allow_math=True)

        msg1 = MagicMock(spec=discord.Message)
        msg1.author = user
        msg1.guild = guild
        msg1.channel = channel
        msg1.content = "1"
        msg1.add_reaction = AsyncMock()
        await count_cog.on_message(msg1)
        msg1.add_reaction.assert_called_with("✅")

        msg2 = MagicMock(spec=discord.Message)
        msg2.author = target_user
        msg2.guild = guild
        msg2.channel = channel
        msg2.content = "1 + 1"
        msg2.add_reaction = AsyncMock()
        await count_cog.on_message(msg2)
        msg2.add_reaction.assert_called_with("🏆")

        # Ruin count by repeating same user twice in a row
        msg3 = MagicMock(spec=discord.Message)
        msg3.author = target_user
        msg3.guild = guild
        msg3.channel = channel
        msg3.content = "3"
        msg3.add_reaction = AsyncMock()
        await count_cog.on_message(msg3)
        msg3.add_reaction.assert_called_with("❌")

        await count_cog.counting_stats.callback(count_cog, interaction, member=None)
        await count_cog.counting_leaderboard.callback(count_cog, interaction)
        await count_cog.counting_disable.callback(count_cog, interaction)

        # -------------------------------------------------------------
        # Settings Dashboard Cog & Interactive Controls
        # -------------------------------------------------------------
        from cogs.settings import SettingsDashboardView, ShieldToggleSelect, QuickChannelSelect
        settings_cog = self.bot.get_cog("Settings")
        await settings_cog.settings.callback(settings_cog, interaction)

        dash_view = SettingsDashboardView(author_id=user.id)
        gs_before = await database.get_guild_settings(guild.id)
        expected_toggled = 0 if gs_before["anti_invite"] else 1
        shield_sel = next(c for c in dash_view.children if isinstance(c, ShieldToggleSelect))
        shield_sel._values = ["anti_invite"]
        await shield_sel.callback(interaction)
        gs_after = await database.get_guild_settings(guild.id)
        self.assertEqual(gs_after["anti_invite"], expected_toggled)

        mod_chan_sel = next(c for c in dash_view.children if isinstance(c, QuickChannelSelect))
        mod_chan_sel._values = [channel]
        await mod_chan_sel.callback(interaction)
        gs_after = await database.get_guild_settings(guild.id)
        self.assertEqual(gs_after["mod_log_channel_id"], channel.id)

        await database.update_guild_setting(guild.id, "anti_invite", 0)
        await dash_view.enable_all_automod.callback(interaction)
        gs_after = await database.get_guild_settings(guild.id)
        self.assertEqual(gs_after["anti_invite"], 1)

        # /serversetup preview + execute_server_setup full scaffolding
        from cogs.settings import ServerSetupConfirmView
        await settings_cog.serversetup.callback(settings_cog, interaction, template="community")

        guild.roles = [guild.default_role]
        guild.text_channels = []
        guild.voice_channels = []
        guild.categories = []
        role_counter = [600000]
        chan_counter = [700000]

        async def _mock_create_role(**kwargs):
            role_counter[0] += 1
            r = MagicMock(spec=discord.Role)
            r.id = role_counter[0]
            r.name = kwargs.get("name", "Role")
            r.mention = f"@{r.name}"
            return r

        async def _mock_create_cat(**kwargs):
            chan_counter[0] += 1
            cat = MagicMock(spec=discord.CategoryChannel)
            cat.id = chan_counter[0]
            cat.name = kwargs.get("name", "Cat")
            return cat

        async def _mock_create_text(**kwargs):
            chan_counter[0] += 1
            ch = MagicMock(spec=discord.TextChannel)
            ch.id = chan_counter[0]
            ch.name = kwargs.get("name", "chan")
            ch.mention = f"#{ch.name}"
            ch.send = AsyncMock(return_value=MagicMock(id=777123))
            return ch

        async def _mock_create_voice(**kwargs):
            chan_counter[0] += 1
            vc = MagicMock(spec=discord.VoiceChannel)
            vc.id = chan_counter[0]
            vc.name = kwargs.get("name", "vc")
            vc.mention = f"#{vc.name}"
            return vc

        guild.create_role = AsyncMock(side_effect=_mock_create_role)
        guild.create_category = AsyncMock(side_effect=_mock_create_cat)
        guild.create_text_channel = AsyncMock(side_effect=_mock_create_text)
        guild.create_voice_channel = AsyncMock(side_effect=_mock_create_voice)
        interaction.edit_original_response = AsyncMock()

        setup_view = ServerSetupConfirmView(author_id=user.id, template="community")
        await setup_view.confirm_build.callback(interaction)

        self.assertIsNotNone(await database.get_verification_settings(guild.id))
        self.assertIsNotNone(await database.get_counting_settings(guild.id))
        self.assertIsNotNone(await database.get_starboard_settings(guild.id))
        self.assertIsNotNone(await database.get_temp_vc_settings(guild.id))
        self.assertIsNotNone(await database.get_autoroles(guild.id))

        # Assert responses were sent without errors across all calls
        self.assertTrue(interaction.response.send_message.called or interaction.channel.send.called)

    async def test_user_profiles_and_discord_entitlements(self):
        """Verify cached leaderboard user profiles, XSS escaping, and Discord Store SKU entitlement sync."""
        import aiohttp.test_utils
        import datetime
        from web.app import RookieWebDashboard

        await database.sync_bot_guilds(
            [{"guild_id": 445566, "name": "Test Guild", "member_count": 420, "owner_id": 111}]
        )
        await database.upsert_user_profiles(
            [
                {
                    "user_id": 31337,
                    "username": "Alice<XSS>",
                    "avatar_url": "https://cdn.discordapp.com/avatars/31337/abc123.png?size=64",
                }
            ]
        )
        pmap = await database.get_user_profiles_map([31337, 99999])
        self.assertIn(31337, pmap)
        self.assertNotIn(99999, pmap)
        self.assertEqual(pmap[31337]["username"], "Alice<XSS>")

        await database.adjust_user_xp(445566, 31337, 250)
        dash = RookieWebDashboard()
        async with aiohttp.test_utils.TestClient(aiohttp.test_utils.TestServer(dash.app)) as client:
            lb_resp = await client.get("/leaderboard/445566")
            self.assertEqual(lb_resp.status, 200)
            lb_html = await lb_resp.text()
            self.assertIn("Alice&lt;XSS&gt;", lb_html)
            self.assertNotIn("Alice<XSS>", lb_html)
            self.assertIn("https://cdn.discordapp.com/avatars/31337/abc123.png?size=64", lb_html)

        prem_cog = self.bot.get_cog("Premium")
        ent = MagicMock(spec=discord.Entitlement)
        ent.guild_id = 445566
        ent.ends_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30)
        ent.is_expired = MagicMock(return_value=False)

        await prem_cog.on_entitlement_create(ent)
        gs_active = await database.get_guild_settings(445566)
        self.assertEqual(gs_active["is_premium"], 1)
        self.assertIsNotNone(gs_active["premium_expires_at"])

        await prem_cog.on_entitlement_delete(ent)
        gs_revoked = await database.get_guild_settings(445566)
        self.assertEqual(gs_revoked["is_premium"], 0)

    async def test_web_autoroles_levelroles_and_modlogs(self):
        """Verify Auto-Roles & Level Roles web forms plus unified /modlogs and /case history."""
        import aiohttp.test_utils
        from web.app import RookieWebDashboard, SESSION_COOKIE_NAME, sign_payload, _get_config

        cfg = _get_config()
        token = sign_payload(
            {
                "user": {"id": "111", "username": "Owner"},
                "guilds": [{"id": "445566", "name": "Test Guild", "icon": None}],
                "csrf": "csrf_tok_456",
            },
            cfg["session_secret"],
        )
        await database.sync_bot_guilds(
            [{"guild_id": 445566, "name": "Test Guild", "member_count": 420, "owner_id": 111}]
        )

        dash = RookieWebDashboard()

        async def _mock_bot_get(path, _cfg, ttl=30.0):
            if path.endswith("/channels"):
                return [{"id": "990011", "name": "mod-logs", "type": 0, "position": 0}]
            if path.endswith("/roles"):
                return [
                    {"id": "445566", "name": "@everyone", "managed": False, "position": 0},
                    {"id": "81001", "name": "Members", "managed": False, "position": 2},
                    {"id": "81002", "name": "Bots", "managed": False, "position": 1},
                    {"id": "81003", "name": "Lv10VIP", "managed": False, "position": 3},
                ]
            return None

        dash._discord_bot_get = _mock_bot_get
        async with aiohttp.test_utils.TestClient(aiohttp.test_utils.TestServer(dash.app)) as client:
            client.session.cookie_jar.update_cookies({SESSION_COOKIE_NAME: token})

            ar_set = await client.post(
                "/dashboard/445566/autoroles",
                data={"csrf": "csrf_tok_456", "action": "set", "member_role_id": "81001", "bot_role_id": "81002"},
                allow_redirects=False,
            )
            self.assertEqual(ar_set.status, 302)
            ar_row = await database.get_autoroles(445566)
            self.assertEqual(ar_row["member_role_id"], 81001)
            self.assertEqual(ar_row["bot_role_id"], 81002)

            lr_add = await client.post(
                "/dashboard/445566/levelroles",
                data={"csrf": "csrf_tok_456", "action": "add", "level": "10", "role_id": "81003"},
                allow_redirects=False,
            )
            self.assertEqual(lr_add.status, 302)
            lr_rows = await database.get_level_roles(445566)
            self.assertTrue(any(r["level"] == 10 and r["role_id"] == 81003 for r in lr_rows))

            dash_page = await client.get("/dashboard/445566")
            self.assertEqual(dash_page.status, 200)
            dash_html = await dash_page.text()
            self.assertIn("Join Auto-Roles", dash_html)
            self.assertIn("@Lv10VIP", dash_html)

            await client.post(
                "/dashboard/445566/levelroles",
                data={"csrf": "csrf_tok_456", "action": "remove", "level": "10"},
                allow_redirects=False,
            )
            self.assertEqual(len(await database.get_level_roles(445566)), 0)

            await client.post(
                "/dashboard/445566/autoroles",
                data={"csrf": "csrf_tok_456", "action": "disable"},
                allow_redirects=False,
            )
            self.assertIsNone(await database.get_autoroles(445566))

        # Unified moderation case logging + /modlogs + /case
        guild = MagicMock(spec=discord.Guild)
        guild.id = 445566
        guild.name = "Test Guild"
        guild.owner_id = 111
        bot_member = MagicMock(spec=discord.Member)
        bot_member.id = 999000
        bot_member.top_role = MagicMock()
        bot_member.top_role.__le__ = MagicMock(return_value=False)
        bot_member.top_role.__ge__ = MagicMock(return_value=False)
        guild.me = bot_member

        mod_user = MagicMock(spec=discord.Member)
        mod_user.id = 111
        mod_user.top_role = MagicMock()
        mod_user.top_role.__le__ = MagicMock(return_value=False)
        mod_user.top_role.__ge__ = MagicMock(return_value=False)
        mod_user.mention = "<@111>"

        target = MagicMock(spec=discord.Member)
        target.id = 222333
        target.name = "TargetUser"
        target.display_name = "TargetUser"
        target.mention = "<@222333>"
        target.display_avatar = MagicMock(url="https://cdn.discordapp.com/embed/avatars/0.png")
        target.top_role = MagicMock()
        target.top_role.__le__ = MagicMock(return_value=False)
        target.top_role.__ge__ = MagicMock(return_value=False)
        target.send = AsyncMock()
        target.timeout = AsyncMock()
        target.kick = AsyncMock()
        guild.get_member = MagicMock(return_value=target)
        guild.ban = AsyncMock()

        inter = MagicMock(spec=discord.Interaction)
        inter.guild = guild
        inter.user = mod_user
        inter.response = AsyncMock()

        mod_cog = self.bot.get_cog("Moderation")
        orig_conn_user = self.bot._connection.user
        self.bot._connection.user = MagicMock(id=999000)
        try:
            await mod_cog.timeout.callback(mod_cog, inter, member=target, duration=5, reason="Spam flood")
            await mod_cog.kick.callback(mod_cog, inter, member=target, reason="Rule breach")
            await mod_cog.ban.callback(mod_cog, inter, user=target, reason="Severe abuse")
        finally:
            self.bot._connection.user = orig_conn_user

        cases = await database.get_guild_infractions(445566, user_id=222333, limit=10)
        actions = [c["action_type"] for c in cases]
        self.assertIn("timeout", actions)
        self.assertIn("kick", actions)
        self.assertIn("ban", actions)
        self.assertEqual(await database.get_user_warning_count(445566, 222333), 0)

        warns_cog = self.bot.get_cog("Warns")
        inter.response.send_message.reset_mock()
        await warns_cog.modlogs.callback(warns_cog, inter, member=target, limit=10)
        modlogs_emb = inter.response.send_message.call_args.kwargs["embed"]
        self.assertIn("Mod Logs", modlogs_emb.title)

        inter.response.send_message.reset_mock()
        await warns_cog.case_lookup.callback(warns_cog, inter, case_id=cases[0]["id"])
        case_emb = inter.response.send_message.call_args.kwargs["embed"]
        self.assertIn(f"Case #{cases[0]['id']}", case_emb.title)

    async def test_auto_create_missing_channels_and_exact_schedules(self):
        """Verify setup commands auto-create missing channels/roles and exact daily clock-time schedules work."""
        import time as pytime
        from time_utils import (
            compute_next_daily_timestamp,
            format_clock_channel_name,
            parse_clock_time,
            parse_timezone,
        )

        # Timezone & daily clock math checks
        canon_ist, _, badge_ist = parse_timezone("IST")
        self.assertEqual((canon_ist, badge_ist), ("Asia/Kolkata", "IST"))
        canon_off, _, _ = parse_timezone("UTC+05:30")
        self.assertEqual(canon_off, "UTC+05:30")
        self.assertEqual(parse_clock_time("09:30 PM"), (21, 30, "21:30"))

        base_ts = 1_700_000_000.0
        next_ts = compute_next_daily_timestamp("09:00", "IST", after_ts=base_ts)
        self.assertGreater(next_ts, base_ts)
        self.assertLessEqual(next_ts - base_ts, 86400.0)
        self.assertIn("IST", format_clock_channel_name("Asia/Kolkata", now=base_ts))

        # Mock guild with zero pre-created text channels or extra roles
        guild = MagicMock(spec=discord.Guild)
        guild.id = 771122
        guild.name = "Fresh Server"
        guild.icon = None
        guild.default_role = MagicMock(spec=discord.Role)
        guild.roles = [guild.default_role]
        guild.text_channels = []
        guild.me = MagicMock(spec=discord.Member)
        guild.me.id = 999000
        guild.me.top_role = MagicMock()
        guild.me.top_role.__ge__ = MagicMock(return_value=False)
        guild.get_member = MagicMock(return_value=guild.me)

        created_chan_names = []
        chan_seq = [880000]

        async def _mock_create_text(name, **kwargs):
            chan_seq[0] += 1
            created_chan_names.append(name)
            ch = MagicMock(spec=discord.TextChannel)
            ch.id = chan_seq[0]
            ch.name = name
            ch.mention = f"#{name}"
            ch.permissions_for = MagicMock(return_value=discord.Permissions(send_messages=True, embed_links=True))
            ch.send = AsyncMock(return_value=MagicMock(id=990000 + chan_seq[0]))
            guild.text_channels.append(ch)
            return ch

        role_seq = [770000]

        async def _mock_create_role(name, **kwargs):
            role_seq[0] += 1
            r = MagicMock(spec=discord.Role)
            r.id = role_seq[0]
            r.name = name
            r.mention = f"@{name}"
            r.__ge__ = MagicMock(return_value=False)
            guild.roles.append(r)
            return r

        guild.create_text_channel = AsyncMock(side_effect=_mock_create_text)
        guild.create_role = AsyncMock(side_effect=_mock_create_role)

        inter = MagicMock(spec=discord.Interaction)
        inter.guild = guild
        inter.user = MagicMock(spec=discord.Member, id=111, display_name="Admin")
        inter.response = AsyncMock()

        # Run setup commands WITHOUT passing any channel/role
        count_cog = self.bot.get_cog("Counting")
        await count_cog.counting_setup.callback(count_cog, inter)
        self.assertIn("counting", created_chan_names)
        self.assertIsNotNone(await database.get_counting_settings(guild.id))

        sb_cog = self.bot.get_cog("Starboard")
        await sb_cog.setup_starboard.callback(sb_cog, inter)
        self.assertIn("starboard", created_chan_names)
        self.assertIsNotNone(await database.get_starboard_settings(guild.id))

        sug_cog = self.bot.get_cog("Suggestions")
        await sug_cog.set_suggest_channel.callback(sug_cog, inter)
        self.assertIn("suggestions", created_chan_names)

        bday_cog = self.bot.get_cog("Birthdays")
        await bday_cog.birthday_setup.callback(bday_cog, inter)
        self.assertIn("birthdays", created_chan_names)

        ver_cog = self.bot.get_cog("Verification")
        await ver_cog.verifysetup.callback(ver_cog, inter)
        self.assertIn("verify", created_chan_names)
        self.assertTrue(any(r.name == "Verified" for r in guild.roles))

        log_cog = self.bot.get_cog("Logging")
        await log_cog.setlogs.callback(log_cog, inter, channel=None, auto_create=True)
        self.assertIn("mod-logs", created_chan_names)

        ev_cog = self.bot.get_cog("Events")
        await ev_cog.setwelcome.callback(ev_cog, inter, channel=None, auto_create=True)
        await ev_cog.setleave.callback(ev_cog, inter, channel=None, auto_create=True)
        self.assertIn("welcome", created_chan_names)
        self.assertIn("goodbye", created_chan_names)

        # Scheduler exact daily clock time with auto-created #announcements
        sched_cog = self.bot.get_cog("Scheduler")
        await sched_cog.schedule_add.callback(
            sched_cog,
            inter,
            message="Good morning team!",
            channel=None,
            time_of_day="09:00",
            timezone="IST",
        )
        self.assertIn("announcements", created_chan_names)
        rows = await database.get_guild_scheduled_messages(guild.id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["daily_time"], "09:00")
        self.assertEqual(rows[0]["timezone"], "Asia/Kolkata")

        # Fire scheduler_loop and verify daily_time reschedules cleanly in future
        ann_ch = guild.text_channels[-1]
        await database.advance_scheduled_message(rows[0]["id"], pytime.time() - 5)
        orig_get_ch = self.bot.get_channel
        self.bot.get_channel = MagicMock(return_value=ann_ch)
        try:
            await sched_cog.scheduler_loop()
            ann_ch.send.assert_called()
        finally:
            self.bot.get_channel = orig_get_ch
        rows_after = await database.get_guild_scheduled_messages(guild.id)
        self.assertGreater(rows_after[0]["next_run_at"], pytime.time() + 60)

    async def test_timed_lock_slowmode_clock_stats_and_web_channel_tools(self):
        """Verify timed lock/slowmode, live clock ServerStats, searchable Web channel tools, and Web daily schedules."""
        import aiohttp.test_utils
        from web.app import RookieWebDashboard, SESSION_COOKIE_NAME, sign_payload, _get_config

        guild = MagicMock(spec=discord.Guild)
        guild.id = 445566
        guild.name = "Test Guild"
        guild.member_count = 50
        guild.members = []
        guild.default_role = MagicMock(spec=discord.Role)
        ch = MagicMock(spec=discord.TextChannel)
        ch.id = 990011
        ch.name = "general"
        ch.mention = "#general"
        ch.overwrites_for = MagicMock(return_value=discord.PermissionOverwrite())
        ch.set_permissions = AsyncMock()
        ch.edit = AsyncMock()
        ch.send = AsyncMock()
        guild.get_channel = MagicMock(return_value=ch)

        inter = MagicMock(spec=discord.Interaction)
        inter.guild = guild
        inter.user = MagicMock(spec=discord.Member, id=111)
        inter.response = AsyncMock()
        inter.followup = AsyncMock()

        mod_cog = self.bot.get_cog("Moderation")
        await mod_cog.lock.callback(mod_cog, inter, channel=ch, reason="Raid guard", duration="10m")
        await mod_cog.slowmode.callback(mod_cog, inter, seconds=15, channel=ch, duration="5m")
        due_unlocks = await database.get_due_timed_actions(10**12, action_type="unlock")
        due_slows = await database.get_due_timed_actions(10**12, action_type="slowmode_reset")
        self.assertEqual(len(due_unlocks), 1)
        self.assertEqual(len(due_slows), 1)

        # Backdate expirations and verify tempban_loop auto-unlocks & resets slowmode
        with database._get_connection() as conn:
            conn.execute("UPDATE timed_actions SET expires_at = 1.0 WHERE guild_id = ?", (guild.id,))
            conn.commit()
        orig_get_guild = self.bot.get_guild
        self.bot.get_guild = MagicMock(return_value=guild)
        ch.set_permissions.reset_mock()
        ch.edit.reset_mock()
        try:
            await mod_cog.tempban_loop()
            ch.set_permissions.assert_called()
            ch.edit.assert_called_with(slowmode_delay=0, reason="Temporary slowmode expired")
        finally:
            self.bot.get_guild = orig_get_guild

        # ServerStats with live timezone clock channel
        stats_cog = self.bot.get_cog("ServerStats")
        stat_vcs = []

        async def _mock_create_cat(**kwargs):
            cat = MagicMock(spec=discord.CategoryChannel)
            cat.id = 6001
            cat.name = kwargs.get("name", "📊 Server Stats")
            return cat

        vc_id_seq = [6100]

        async def _mock_create_vc(**kwargs):
            vc_id_seq[0] += 1
            vc = MagicMock(spec=discord.VoiceChannel)
            vc.id = vc_id_seq[0]
            vc.name = kwargs["name"]
            vc.mention = f"#{vc.name}"
            vc.edit = AsyncMock()
            stat_vcs.append(vc)
            return vc

        guild.create_category = AsyncMock(side_effect=_mock_create_cat)
        guild.create_voice_channel = AsyncMock(side_effect=_mock_create_vc)
        await stats_cog.setup_stats.callback(stats_cog, inter, timezone="IST")
        stats_rows = await database.get_server_stat_channels(guild.id)
        clock_rows = [r for r in stats_rows if r["stat_type"] == "clock"]
        self.assertEqual(len(clock_rows), 1)
        self.assertEqual(clock_rows[0]["format_string"], "Asia/Kolkata")
        self.assertTrue(any("🕒" in vc.name and "IST" in vc.name for vc in stat_vcs))

        # Web dashboard: searchable picker, __create__ auto-creation, daily clock schedule, & channel-timer
        cfg = _get_config()
        token = sign_payload(
            {
                "user": {"id": "111", "username": "Owner"},
                "guilds": [{"id": "445566", "name": "Test Guild", "icon": None}],
                "csrf": "csrf_tok_789",
            },
            cfg["session_secret"],
        )
        await database.sync_bot_guilds(
            [{"guild_id": 445566, "name": "Test Guild", "member_count": 50, "owner_id": 111}]
        )
        dash = RookieWebDashboard()
        created_web_channels = []
        web_ch_seq = [950000]

        async def _mock_bot_get(path, _cfg, ttl=30.0):
            if path.endswith("/channels"):
                return [
                    {"id": "990011", "name": "general", "type": 0, "position": 0, "permission_overwrites": []},
                ]
            if path.endswith("/roles"):
                return [{"id": "445566", "name": "@everyone", "managed": False, "position": 0}]
            return None

        async def _mock_bot_write(method, path, _cfg, payload=None):
            if method == "POST" and path.endswith("/channels"):
                web_ch_seq[0] += 1
                created_web_channels.append((payload.get("name"), bool(payload.get("permission_overwrites"))))
                return {"id": str(web_ch_seq[0]), "name": payload.get("name")}
            return {}

        dash._discord_bot_get = _mock_bot_get
        dash._discord_bot_write = _mock_bot_write
        async with aiohttp.test_utils.TestClient(aiohttp.test_utils.TestServer(dash.app)) as client:
            client.session.cookie_jar.update_cookies({SESSION_COOKIE_NAME: token})
            page = await client.get("/dashboard/445566")
            self.assertEqual(page.status, 200)
            html_txt = await page.text()
            self.assertIn("channelSearch", html_txt)
            self.assertIn("__create__:mod-logs", html_txt)
            self.assertIn("sched_daily_time", html_txt)
            self.assertIn("Timed Channel Lock & Slowmode", html_txt)

            # Submit settings with __create__:mod-logs -> auto-creates private #mod-logs and stores ID
            await client.post(
                "/dashboard/445566",
                data={"csrf": "csrf_tok_789", "mod_log_channel_id": "__create__:mod-logs"},
                allow_redirects=False,
            )
            self.assertIn(("mod-logs", True), created_web_channels)
            self.assertEqual((await database.get_guild_settings(445566))["mod_log_channel_id"], 950001)

            # Quick Create Channel endpoint
            await client.post(
                "/dashboard/445566/channels",
                data={"csrf": "csrf_tok_789", "channel_name": "Community Events", "staff_only": "0"},
                allow_redirects=False,
            )
            self.assertIn(("community-events", False), created_web_channels)

            # Daily clock schedule + __create__:announcements
            await client.post(
                "/dashboard/445566/schedules",
                data={
                    "csrf": "csrf_tok_789",
                    "action": "add",
                    "channel_id": "__create__:announcements",
                    "daily_time": "21:30",
                    "timezone": "Asia/Kolkata",
                    "title": "Nightly Update",
                    "message": "Daily evening reminder!",
                },
                allow_redirects=False,
            )
            self.assertIn(("announcements", False), created_web_channels)
            web_scheds = await database.get_guild_scheduled_messages(445566)
            self.assertTrue(any(s.get("daily_time") == "21:30" and s.get("timezone") == "Asia/Kolkata" for s in web_scheds))

            # Timed channel lock via Web Dashboard
            await client.post(
                "/dashboard/445566/channel-timer",
                data={"csrf": "csrf_tok_789", "channel_id": "990011", "action": "lock", "duration": "20m"},
                allow_redirects=False,
            )
            web_unlocks = await database.get_due_timed_actions(10**12, action_type="unlock")
            self.assertTrue(any(u["user_id"] == 990011 for u in web_unlocks))

    async def test_ignored_channels_daily_streaks_and_giveaway_roles(self):
        """Verify AutoMod/No-XP ignored channels, daily streak coin bonuses, and giveaway role requirement."""
        import time as pytime

        # 1. AutoMod & Leveling Ignored Channels
        guild = MagicMock(spec=discord.Guild)
        guild.id = 665544
        guild.owner_id = 999
        guild.name = "Ignore Test"
        ch = MagicMock(spec=discord.TextChannel)
        ch.id = 334455
        ch.mention = "#bot-spam"
        ch.send = AsyncMock()

        member = MagicMock(spec=discord.Member)
        member.id = 445566
        member.bot = False
        member.guild = guild
        member.mention = "@Member"
        member.display_name = "Member"
        member.display_avatar = MagicMock(url="https://cdn.discordapp.com/embed/avatars/0.png")
        member.guild_permissions = discord.Permissions.none()

        msg = MagicMock(spec=discord.Message)
        msg.guild = guild
        msg.channel = ch
        msg.author = member
        msg.content = "Join https://discord.gg/abc123"
        msg.delete = AsyncMock()

        inter = MagicMock(spec=discord.Interaction)
        inter.guild = guild
        inter.guild_id = guild.id
        inter.user = member
        inter.channel = ch
        inter.response = AsyncMock()

        automod_cog = self.bot.get_cog("AutoMod")
        lvl_cog = self.bot.get_cog("Leveling")

        await automod_cog.automod_ignore.callback(automod_cog, inter, channel=ch, ignored=True)
        await lvl_cog.xp_ignore.callback(lvl_cog, inter, channel=ch, ignored=True)
        self.assertTrue(await database.is_channel_ignored(guild.id, ch.id, "automod"))
        self.assertTrue(await database.is_channel_ignored(guild.id, ch.id, "xp"))

        await automod_cog.on_message(msg)
        msg.delete.assert_not_called()

        await lvl_cog.on_message(msg)
        _, _, xp_ignored, _ = await database.get_user_level_data(guild.id, member.id)
        self.assertEqual(xp_ignored, 0)

        # Restore XP and verify XP now accrues
        await lvl_cog.xp_ignore.callback(lvl_cog, inter, channel=ch, ignored=False)
        await lvl_cog.on_message(msg)
        _, _, xp_earned, _ = await database.get_user_level_data(guild.id, member.id)
        self.assertGreater(xp_earned, 0)

        # 2. Daily Coin Streak Bonus (+25/day up to +150)
        claimed1, bal1, _, streak1, bonus1 = await database.claim_daily_with_streak(guild.id, member.id, reward=200)
        self.assertTrue(claimed1)
        self.assertEqual((streak1, bonus1, bal1), (1, 0, 300))

        # Simulate 25h elapsed (within 48h streak window) -> Day 2 gives +25 bonus
        with database._get_connection() as conn:
            conn.execute(
                "UPDATE user_economy SET last_daily = ? WHERE guild_id = ? AND user_id = ?",
                (pytime.time() - 90000, guild.id, member.id),
            )
            conn.commit()
        claimed2, bal2, _, streak2, bonus2 = await database.claim_daily_with_streak(guild.id, member.id, reward=200)
        self.assertTrue(claimed2)
        self.assertEqual((streak2, bonus2, bal2), (2, 25, 525))

        eco_cog = self.bot.get_cog("Economy")
        inter.response.send_message.reset_mock()
        await eco_cog.daily.callback(eco_cog, inter)
        self.assertIn("Day 2", inter.response.send_message.call_args.args[0])

        # 3. Giveaway Role Requirement filtering
        vip_role = MagicMock(spec=discord.Role)
        vip_role.id = 777111
        vip_role.mention = "@VIP"

        eligible_user = MagicMock(spec=discord.Member)
        eligible_user.id = 10001
        eligible_user.bot = False
        eligible_user.mention = "<@10001>"
        eligible_user.roles = [vip_role]

        ineligible_user = MagicMock(spec=discord.Member)
        ineligible_user.id = 10002
        ineligible_user.bot = False
        ineligible_user.mention = "<@10002>"
        ineligible_user.roles = []

        gw_msg = MagicMock(spec=discord.Message)
        gw_msg.id = 555666777
        gw_msg.edit = AsyncMock()
        react_mock = MagicMock(emoji="🎉")

        async def _gw_users():
            yield ineligible_user
            yield eligible_user

        react_mock.users = _gw_users
        gw_msg.reactions = [react_mock]

        ch.fetch_message = AsyncMock(return_value=gw_msg)
        guild.get_member = MagicMock(side_effect=lambda uid: eligible_user if uid == 10001 else ineligible_user)
        ch.guild = guild
        inter.original_response = AsyncMock(return_value=gw_msg)

        polls_cog = self.bot.get_cog("Polls")
        await polls_cog.giveaway_start.callback(polls_cog, inter, prize="VIP Prize", duration=10, winners=1, required_role=vip_role)
        gw_row = await database.get_giveaway(gw_msg.id)
        self.assertEqual(gw_row["required_role_id"], vip_role.id)

        orig_get_ch = self.bot.get_channel
        self.bot.get_channel = MagicMock(return_value=ch)
        try:
            winners = await polls_cog._finalize_giveaway(gw_row)
            self.assertEqual([w.id for w in winners], [10001])
        finally:
            self.bot.get_channel = orig_get_ch

    async def test_web_modlogs_announce_ignored_and_export_json(self):
        """Verify Web Dashboard Mod Case Ledger, Ignored Channels, Announcement Embed publisher, and Config Export."""
        import aiohttp.test_utils
        from web.app import RookieWebDashboard, SESSION_COOKIE_NAME, sign_payload, _get_config

        cfg = _get_config()
        token = sign_payload(
            {
                "user": {"id": "111", "username": "Owner"},
                "guilds": [{"id": "445566", "name": "Test Guild", "icon": None}],
                "csrf": "csrf_tok_exp",
            },
            cfg["session_secret"],
        )
        await database.sync_bot_guilds(
            [{"guild_id": 445566, "name": "Test Guild", "member_count": 50, "owner_id": 111}]
        )
        await database.add_infraction(445566, 31337, 111, "kick", "Testing case ledger")
        await database.upsert_user_profiles([{"user_id": 31337, "username": "CaseUser", "avatar_url": None}])

        dash = RookieWebDashboard()
        sent_embeds = []

        async def _mock_bot_get(path, _cfg, ttl=30.0):
            if path.endswith("/channels"):
                return [{"id": "990011", "name": "announcements", "type": 0, "position": 0}]
            if path.endswith("/roles"):
                return [{"id": "445566", "name": "@everyone", "managed": False, "position": 0}]
            return None

        async def _mock_bot_write(method, path, _cfg, payload=None):
            if method == "POST" and "/messages" in path:
                sent_embeds.append(payload)
                return {"id": "777888"}
            return {}

        dash._discord_bot_get = _mock_bot_get
        dash._discord_bot_write = _mock_bot_write
        async with aiohttp.test_utils.TestClient(aiohttp.test_utils.TestServer(dash.app)) as client:
            # Unauthorized export redirects to /login
            unauth = await client.get("/dashboard/445566/export.json", allow_redirects=False)
            self.assertEqual(unauth.status, 302)

            client.session.cookie_jar.update_cookies({SESSION_COOKIE_NAME: token})
            await client.post(
                "/dashboard/445566/ignored-channels",
                data={"csrf": "csrf_tok_exp", "action": "add", "channel_id": "990011", "scope": "automod"},
                allow_redirects=False,
            )
            self.assertTrue(await database.is_channel_ignored(445566, 990011, "automod"))

            await client.post(
                "/dashboard/445566/announce",
                data={
                    "csrf": "csrf_tok_exp",
                    "channel_id": "990011",
                    "title": "Big Launch",
                    "message": "Welcome to v2!",
                    "color": "#57F287",
                },
                allow_redirects=False,
            )
            self.assertEqual(len(sent_embeds), 1)
            self.assertEqual(sent_embeds[0]["embeds"][0]["title"], "Big Launch")
            self.assertEqual(sent_embeds[0]["embeds"][0]["color"], 0x57F287)

            dash_resp = await client.get("/dashboard/445566")
            self.assertEqual(dash_resp.status, 200)
            dash_html = await dash_resp.text()
            self.assertIn("Recent Moderation Cases", dash_html)
            self.assertIn("CaseUser", dash_html)
            self.assertIn("Export Config JSON", dash_html)

            exp_resp = await client.get("/dashboard/445566/export.json")
            self.assertEqual(exp_resp.status, 200)
            self.assertIn("rookiebot-445566.json", exp_resp.headers.get("Content-Disposition", ""))
            exp_data = await exp_resp.json()
            self.assertEqual(exp_data["guild_id"], 445566)
            self.assertTrue(any(ic["channel_id"] == 990011 for ic in exp_data["ignored_channels"]))

    async def test_afk_inbox_reminders_manager_and_nick(self):
        """Verify AFK missed-ping inbox, /reminders list+cancel, and /nick moderation command."""
        import time as pytime

        # 1. AFK missed pings inbox
        guild = MagicMock(spec=discord.Guild)
        guild.id = 812345
        guild.owner_id = 999
        ch = MagicMock(spec=discord.TextChannel)
        ch.id = 712345
        ch.send = AsyncMock(return_value=MagicMock(delete=AsyncMock()))

        afk_user = MagicMock(spec=discord.Member)
        afk_user.id = 111000
        afk_user.bot = False
        afk_user.mention = "<@111000>"
        afk_user.display_name = "SleepyUser"
        afk_user.top_role = MagicMock()
        afk_user.top_role.__le__ = MagicMock(return_value=False)
        afk_user.edit = AsyncMock()

        caller = MagicMock(spec=discord.Member)
        caller.id = 222000
        caller.bot = False
        caller.display_name = "CallerUser"
        caller.mention = "<@222000>"
        caller.top_role = MagicMock()
        caller.top_role.__le__ = MagicMock(return_value=False)

        afk_cog = self.bot.get_cog("AFK")
        await database.set_user_afk(guild.id, afk_user.id, "Lunch")

        ping_msg = MagicMock(spec=discord.Message)
        ping_msg.guild = guild
        ping_msg.channel = ch
        ping_msg.author = caller
        ping_msg.content = "Hey @SleepyUser check PR #5"
        ping_msg.jump_url = "https://discord.com/channels/812345/712345/1"
        ping_msg.mentions = [afk_user]
        ping_msg.reply = AsyncMock()
        await afk_cog.on_message(ping_msg)
        ping_msg.reply.assert_called()

        ret_msg = MagicMock(spec=discord.Message)
        ret_msg.guild = guild
        ret_msg.channel = ch
        ret_msg.author = afk_user
        ret_msg.content = "I am back!"
        ret_msg.mentions = []
        await afk_cog.on_message(ret_msg)
        welcome_text = ch.send.call_args.args[0]
        self.assertIn("While you were away", welcome_text)
        self.assertIn("CallerUser", welcome_text)
        self.assertIn("https://discord.com/channels/812345/712345/1", welcome_text)

        # 2. /reminders list & cancel
        rem_cog = self.bot.get_cog("Reminders")
        rid = await database.add_reminder(afk_user.id, ch.id, "Check server stats", pytime.time() + 3600)
        inter = MagicMock(spec=discord.Interaction)
        inter.guild = guild
        inter.user = caller
        inter.response = AsyncMock()

        # Different user cannot cancel someone else's reminder
        await rem_cog.reminders_list.callback(rem_cog, inter, cancel_id=rid)
        self.assertIn("not found", inter.response.send_message.call_args.args[0])

        inter.user = afk_user
        inter.response.send_message.reset_mock()
        await rem_cog.reminders_list.callback(rem_cog, inter, cancel_id=None)
        rem_emb = inter.response.send_message.call_args.kwargs["embed"]
        self.assertIn("Upcoming Reminders", rem_emb.title)

        inter.response.send_message.reset_mock()
        await rem_cog.reminders_list.callback(rem_cog, inter, cancel_id=rid)
        self.assertIn("Cancelled reminder", inter.response.send_message.call_args.args[0])
        self.assertEqual(len(await database.get_user_reminders(afk_user.id)), 0)

        # 3. /nick change & reset
        guild.me = MagicMock(spec=discord.Member)
        guild.me.top_role = MagicMock()
        guild.me.top_role.__le__ = MagicMock(return_value=False)
        mod_cog = self.bot.get_cog("Moderation")
        inter.user = caller
        inter.response.send_message.reset_mock()
        await mod_cog.nick.callback(mod_cog, inter, member=afk_user, nickname="FocusedUser")
        afk_user.edit.assert_called_with(nick="FocusedUser", reason=unittest.mock.ANY)
        await mod_cog.nick.callback(mod_cog, inter, member=afk_user, nickname=None)
        afk_user.edit.assert_called_with(nick=None, reason=unittest.mock.ANY)

    async def test_web_reactionroles_ticket_routing_leaderboard_search_and_import_json(self):
        """Verify Leaderboard ?q= search, Ticket Category/Role routing, Reaction Roles delete, and JSON import restore."""
        import aiohttp.test_utils
        from web.app import RookieWebDashboard, SESSION_COOKIE_NAME, sign_payload, _get_config

        cfg = _get_config()
        token = sign_payload(
            {
                "user": {"id": "111", "username": "Owner"},
                "guilds": [{"id": "445566", "name": "Test Guild", "icon": None}],
                "csrf": "csrf_tok_imp",
            },
            cfg["session_secret"],
        )
        await database.sync_bot_guilds(
            [{"guild_id": 445566, "name": "Test Guild", "member_count": 50, "owner_id": 111}]
        )
        await database.adjust_user_xp(445566, 31337, 400)
        await database.adjust_user_xp(445566, 88899, 100)
        await database.upsert_user_profiles(
            [
                {"user_id": 31337, "username": "AlphaGamer", "avatar_url": None},
                {"user_id": 88899, "username": "BetaBuilder", "avatar_url": None},
            ]
        )
        await database.add_reaction_role(445566, 990011, 555444, "🎮", 81001)

        dash = RookieWebDashboard()

        async def _mock_bot_get(path, _cfg, ttl=30.0):
            if path.endswith("/channels"):
                return [
                    {"id": "440011", "name": "Support Tickets", "type": 4, "position": 0},
                    {"id": "990011", "name": "general", "type": 0, "position": 1},
                ]
            if path.endswith("/roles"):
                return [
                    {"id": "445566", "name": "@everyone", "managed": False, "position": 0},
                    {"id": "81001", "name": "Staff", "managed": False, "position": 2},
                ]
            return None

        dash._discord_bot_get = _mock_bot_get
        async with aiohttp.test_utils.TestClient(aiohttp.test_utils.TestServer(dash.app)) as client:
            # Public leaderboard ?q= search filters cleanly
            lb_search = await client.get("/leaderboard/445566?q=Alpha")
            self.assertEqual(lb_search.status, 200)
            lb_html = await lb_search.text()
            self.assertIn("AlphaGamer", lb_html)
            self.assertNotIn("BetaBuilder", lb_html)

            client.session.cookie_jar.update_cookies({SESSION_COOKIE_NAME: token})
            await client.post(
                "/dashboard/445566",
                data={"csrf": "csrf_tok_imp", "ticket_category_id": "440011", "ticket_support_role_id": "81001"},
                allow_redirects=False,
            )
            gs = await database.get_guild_settings(445566)
            self.assertEqual((gs["ticket_category_id"], gs["ticket_support_role_id"]), (440011, 81001))

            dash_resp = await client.get("/dashboard/445566")
            dash_html = await dash_resp.text()
            self.assertIn("Emoji Reaction Roles", dash_html)
            self.assertIn("Restore Config Backup (JSON)", dash_html)
            self.assertIn("Support Tickets", dash_html)

            # Remove reaction role via Web Dashboard
            await client.post(
                "/dashboard/445566/reactionroles",
                data={"csrf": "csrf_tok_imp", "message_id": "555444", "emoji": "🎮"},
                allow_redirects=False,
            )
            self.assertEqual(len(await database.get_reaction_roles_by_guild(445566)), 0)

            # JSON backup import restores settings & words while NEVER allowing is_premium spoofing
            await database.revoke_guild_premium(445566)
            import json as _json
            backup_json = _json.dumps(
                {
                    "settings": {"is_premium": 1, "anti_invite": 0, "ticket_category_id": 440011},
                    "bad_words": ["scamlink"],
                    "level_roles": [{"level": 5, "role_id": 81001}],
                }
            )
            await client.post(
                "/dashboard/445566/import-json",
                data={"csrf": "csrf_tok_imp", "config_json": backup_json},
                allow_redirects=False,
            )
            restored_gs = await database.get_guild_settings(445566)
            self.assertEqual(restored_gs["is_premium"], 0)
            self.assertEqual(restored_gs["anti_invite"], 0)
            self.assertIn("scamlink", await database.get_bad_words(445566))
            self.assertTrue(any(r["level"] == 5 and r["role_id"] == 81001 for r in await database.get_level_roles(445566)))

    async def test_db_ttl_cache_kv_and_sharded_bot_features(self):
        """Verify TTL config caching + write invalidation, KV tree hash, AutoShardedBot, and AutoMod->Leveling gate."""
        from cogs.automod import SPAM_TRACKER, _record_window_event

        self.assertIsInstance(self.bot, discord.ext.commands.AutoShardedBot)
        self.assertGreater(len(self.bot._compute_command_tree_hash()), 16)

        await database.set_kv("cmd_tree_hash", "abc123")
        self.assertEqual(await database.get_kv("cmd_tree_hash"), "abc123")

        # TTL cache hits and write invalidation
        before_stats = database.get_cache_stats()
        await database.get_guild_settings(778899)
        await database.get_guild_settings(778899)
        after_stats = database.get_cache_stats()
        self.assertGreater(after_stats["hits"], before_stats["hits"])

        await database.update_guild_setting(778899, "anti_invite", 0)
        updated_gs = await database.get_guild_settings(778899)
        self.assertEqual(updated_gs["anti_invite"], 0)

        # Guild-scoped spam tracker separation
        SPAM_TRACKER.clear()
        self.assertEqual(_record_window_event(SPAM_TRACKER, (101, 555), 100.0, 5.0), 1)
        self.assertEqual(_record_window_event(SPAM_TRACKER, (202, 555), 100.0, 5.0), 1)

        # Blocked message by AutoMod short-circuits Leveling XP
        guild = MagicMock(spec=discord.Guild)
        guild.id = 778898
        guild.owner_id = 999
        ch = MagicMock(spec=discord.TextChannel)
        ch.id = 888777
        ch.send = AsyncMock()
        member = MagicMock(spec=discord.Member)
        member.id = 445511
        member.bot = False
        member.guild = guild
        member.mention = "@Spammer"
        member.guild_permissions = discord.Permissions.none()

        msg = MagicMock(spec=discord.Message)
        msg.id = 999888777
        msg.guild = guild
        msg.channel = ch
        msg.author = member
        msg.content = "Check https://discord.gg/spammer"
        msg.delete = AsyncMock()

        automod_cog = self.bot.get_cog("AutoMod")
        lvl_cog = self.bot.get_cog("Leveling")
        await automod_cog.on_message(msg)
        self.assertTrue(self.bot.is_message_blocked(msg.id))
        await lvl_cog.on_message(msg)
        _, _, xp_val, _ = await database.get_user_level_data(guild.id, member.id)
        self.assertEqual(xp_val, 0)

    async def test_web_server_sessions_prometheus_metrics_and_ratelimit(self):
        """Verify server-side SQLite web sessions, Prometheus /metrics endpoint, and IP rate-limit guard."""
        import aiohttp.test_utils
        from unittest.mock import patch
        from web.app import RookieWebDashboard, SESSION_COOKIE_NAME, sign_payload, _get_config

        cfg = _get_config()
        sid = await database.create_web_session(
            {
                "user": {"id": "111", "username": "Owner"},
                "guilds": [{"id": "445566", "name": "Test Guild", "icon": None}],
                "csrf": "csrf_tok_srv",
            },
            ttl_seconds=3600,
        )
        cookie_val = sign_payload({"sid": sid}, cfg["session_secret"])
        await database.save_bot_telemetry(guild_count=15, user_count=1200, command_count=91, started_at=1000.0)
        await database.sync_bot_guilds(
            [{"guild_id": 445566, "name": "Test Guild", "member_count": 50, "owner_id": 111}]
        )

        dash = RookieWebDashboard()
        async with aiohttp.test_utils.TestClient(aiohttp.test_utils.TestServer(dash.app)) as client:
            client.session.cookie_jar.update_cookies({SESSION_COOKIE_NAME: cookie_val})
            dash_resp = await client.get("/dashboard")
            self.assertEqual(dash_resp.status, 200)
            self.assertIn("Test Guild", await dash_resp.text())

            metrics_resp = await client.get("/metrics")
            self.assertEqual(metrics_resp.status, 200)
            metrics_txt = await metrics_resp.text()
            self.assertIn("rookiebot_guilds 15", metrics_txt)
            self.assertIn("rookiebot_db_cache_hits", metrics_txt)
            self.assertIn("rookiebot_http_requests_total", metrics_txt)

            # Logout invalidates server-side session in SQLite
            await client.get("/logout", allow_redirects=False)
            self.assertIsNone(await database.get_web_session(sid))

            # Rate-limit guard triggers 429 when exceeded
            dash._rate_buckets.clear()
            with patch.dict(os.environ, {"WEB_RATE_LIMIT_MAX": "2"}, clear=False):
                self.assertEqual((await client.get("/")).status, 200)
                self.assertEqual((await client.get("/")).status, 200)
                self.assertEqual((await client.get("/")).status, 429)

    async def test_db_versioned_migrations_and_jinja2_autoescape(self):
        """Verify PRAGMA user_version migrations, Jinja2 XSS auto-escaping, and progressive async save."""
        import aiohttp.test_utils
        from web.app import RookieWebDashboard, SESSION_COOKIE_NAME, sign_payload, _get_config

        ver = await database.get_schema_version()
        self.assertEqual(ver, database.SCHEMA_VERSION)
        self.assertGreaterEqual(ver, 2)
        await database.init_db()
        self.assertEqual(await database.get_schema_version(), database.SCHEMA_VERSION)

        gid = 99887766
        await database.set_user_xp(gid, 424242, 120)
        await database.upsert_user_profiles(
            [{"user_id": 424242, "username": "<img src=x onerror=alert(2)>", "avatar_url": ""}]
        )

        cfg = _get_config()
        sid = await database.create_web_session(
            {
                "user": {"id": "777", "username": "<b>Admin</b>"},
                "guilds": [{"id": str(gid), "name": "Sec <script>Guild</script>", "icon": None}],
                "csrf": "csrf_tok_j2",
            },
            ttl_seconds=3600,
        )
        cookie_val = sign_payload({"sid": sid}, cfg["session_secret"])

        dash = RookieWebDashboard()

        async def _fake_bot_get(path, _cfg, ttl=30.0):
            if path == f"/guilds/{gid}":
                return {"id": str(gid), "name": "Bad <script>alert(1)</script> Guild"}
            if path.endswith("/channels"):
                return [{"id": "101", "name": "general", "type": 0, "position": 0}]
            if path.endswith("/roles"):
                return [{"id": "201", "name": "Member", "position": 1, "managed": False}]
            return None

        dash._discord_bot_get = _fake_bot_get

        async with aiohttp.test_utils.TestClient(aiohttp.test_utils.TestServer(dash.app)) as client:
            lb_resp = await client.get(f"/leaderboard/{gid}")
            self.assertEqual(lb_resp.status, 200)
            lb_html = await lb_resp.text()
            self.assertNotIn("<script>alert(1)</script>", lb_html)
            self.assertNotIn("<img src=x onerror=alert(2)>", lb_html)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", lb_html)

            cmd_resp = await client.get("/commands")
            self.assertEqual(cmd_resp.status, 200)
            self.assertIn("RookieBot Command Directory", await cmd_resp.text())

            client.session.cookie_jar.update_cookies({SESSION_COOKIE_NAME: cookie_val})
            guild_resp = await client.get(f"/dashboard/{gid}")
            self.assertEqual(guild_resp.status, 200)
            guild_html = await guild_resp.text()
            self.assertNotIn("<b>Admin</b>", guild_html)
            self.assertNotIn("<script>Guild</script>", guild_html)
            self.assertIn("AutoMod Protection Shields", guild_html)

            # Progressive async form save returns JSON when requested with X-Requested-With: fetch
            save_resp = await client.post(
                f"/dashboard/{gid}",
                data={"csrf": "csrf_tok_j2", "anti_invite": "1"},
                headers={"X-Requested-With": "fetch"},
            )
            self.assertEqual(save_resp.status, 200)
            save_json = await save_resp.json()
            self.assertTrue(save_json.get("ok"))

    async def test_phase4_observability_cooldowns_and_hot_backup(self):
        """Verify JSON logging, alert limiter, hot SQLite backups, slash cooldowns, and /metrics DB gauges."""
        import json
        import logging
        import sqlite3
        import time
        import aiohttp.test_utils
        from observability import ErrorAlertLimiter, JsonLogFormatter, RUNTIME_METRICS
        from scripts.backup_db import create_backup
        from web.app import RookieWebDashboard

        # 1. JSON log formatting + alert rate limiter
        fmt = JsonLogFormatter(service_name="test-svc")
        rec = logging.LogRecord("rookiebot", logging.INFO, __file__, 1, "hello %s", ("world",), None)
        parsed = json.loads(fmt.format(rec))
        self.assertEqual(parsed["service"], "test-svc")
        self.assertEqual(parsed["level"], "INFO")
        self.assertEqual(parsed["msg"], "hello world")

        limiter = ErrorAlertLimiter(cooldown_seconds=60.0)
        self.assertTrue(limiter.should_send("err:a", now=100.0))
        self.assertFalse(limiter.should_send("err:a", now=120.0))
        self.assertTrue(limiter.should_send("err:a", now=170.0))

        # 2. Hot online SQLite backup + retention pruning
        await database.set_user_xp(556677, 101, 250)
        backup_dir = os.path.join(self.temp_dir.name, "backups")
        snap1 = create_backup(backup_dir=backup_dir, keep=2)
        time.sleep(0.01)
        snap2 = create_backup(backup_dir=backup_dir, keep=2)
        time.sleep(0.01)
        snap3 = create_backup(backup_dir=backup_dir, keep=2)
        self.assertTrue(os.path.exists(snap3))
        remaining = sorted(os.listdir(backup_dir))
        self.assertEqual(len(remaining), 2)
        self.assertNotIn(os.path.basename(snap1), remaining)
        self.assertIn(os.path.basename(snap2), remaining)

        conn = sqlite3.connect(snap3)
        try:
            ver = conn.execute("PRAGMA user_version").fetchone()[0]
            self.assertEqual(ver, database.SCHEMA_VERSION)
        finally:
            conn.close()

        # 3. DB file size & /metrics Prometheus DB gauges
        self.assertGreater(database.get_db_file_size(), 0)
        dash = RookieWebDashboard()
        async with aiohttp.test_utils.TestClient(aiohttp.test_utils.TestServer(dash.app)) as client:
            m_resp = await client.get("/metrics")
            self.assertEqual(m_resp.status, 200)
            m_txt = await m_resp.text()
            self.assertIn("rookiebot_db_size_bytes", m_txt)
            self.assertIn(f"rookiebot_schema_version {database.SCHEMA_VERSION}", m_txt)

        # 4. Per-user slash command cooldown checks
        RUNTIME_METRICS.record_command()
        self.assertGreaterEqual(RUNTIME_METRICS.snapshot()["commands_total"], 1)
        for cmd_name in ("coinflip", "slots", "rank", "serverinfo"):
            cmd = self.bot.tree.get_command(cmd_name)
            self.assertIsNotNone(cmd, f"Expected /{cmd_name} in tree")
            self.assertGreaterEqual(len(cmd.checks), 1, f"Expected cooldown check on /{cmd_name}")

        from types import SimpleNamespace
        coinflip_cmd = self.bot.tree.get_command("coinflip")
        inter = SimpleNamespace(
            guild_id=123456,
            user=SimpleNamespace(id=987654),
            created_at=discord.utils.utcnow(),
        )
        self.assertTrue(await coinflip_cmd._check_can_run(inter))
        with self.assertRaises(discord.app_commands.CommandOnCooldown):
            await coinflip_cmd._check_can_run(inter)


# Backward compatibility alias
TestDiscordUtilityBot = TestRookieBot


if __name__ == "__main__":
    unittest.main()
