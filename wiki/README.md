# 📚 RookieBot Official Community Wiki

Welcome to the official **RookieBot** documentation! Every single command, button, modal form, and automatic background system is explained here using **exact Discord step-by-step instructions** and **exact on-screen previews**—no videos needed.

---

## 👋 Quick Start for Beginners in Discord

1. **How to run Slash Commands (`/`)**:
   * Click the chat bar in any server channel and type **`/`**.
   * Start typing a command name (like `/rank` or `/kick`). Discord pops up a list—click the command you want.
   * Press **`Tab`** to move between options, then press **`Enter`** to send!
2. **What does `👁️ Only you can see this` mean?**
   * Some responses are **Ephemeral** (private). Only you see them inside the channel so chat doesn't get cluttered.
3. **Why does RookieBot say *"role equal to or higher than my highest role"*?**
   * Go to **Server Settings → Roles** and drag **RookieBot** above all member, color, VIP, and verified roles you want it to manage.
4. **Commands don't appear when typing `/`?**
   * Have a server Administrator type **`!sync`** in chat, then press **`Ctrl + R`** in Discord to refresh.

---

## 🗂️ Complete Wiki Index (All 21 Modules)

### 🛡️ Section I: Security, Moderation & Verification
| Guide | What's Inside | Commands Covered |
| :--- | :--- | :--- |
| **[01. Core Moderation Suite](01-Moderation-Suite.md)** | Kicking, banning, tempbans, timeouts, nicknames, purging, slowmode & channel locking | `/kick`, `/ban`, `/tempban`, `/unban`, `/timeout`, `/untimeout`, `/clear`, `/slowmode`, `/lock`, `/unlock`, `/nick` |
| **[02. Warnings & Infractions](02-Warnings-and-Infractions.md)** | Formal warnings with automatic **3 → 5 → 7** escalation & unified mod case history | `/warn`, `/warnings`, `/modlogs`, `/case`, `/delwarn`, `/clearwarns` |
| **[03. AutoMod Protection](03-AutoMod-Protection.md)** | Anti-invite, custom word blacklist, mass-mention, anti-flood, anti-raid & ignored channels | `/automod status`, `/automod toggle`, `/automod ignore`, `/automod word add`, `/automod word remove`, `/automod word list` |
| **[04. Verification Gate](04-Verification-Gate.md)** | 1-click green `✅ Verify` gate for new server members | `/verifysetup`, `/verifystatus`, `/verifyremove` |

### 📩 Section II: Support, Roles, Logs & Server Stats
| Guide | What's Inside | Commands Covered |
| :--- | :--- | :--- |
| **[05. Support Tickets](05-Support-Tickets.md)** | Private support ticket channels with `📩 Open Ticket`, `✋ Claim Ticket`, `/ticket` controls & transcripts | `/ticketsetup`, `/ticket add`, `/ticket remove`, `/ticket rename`, `/ticket close` |
| **[18. Staff Applications](18-Staff-Applications.md)** | Custom 5-question modal forms & `✅ Accept` / `❌ Deny` review cards | `/apply setup`, `/apply status`, `/apply disable` |
| **[06. Roles & Auto-Roles](06-Roles-and-AutoRoles.md)** | Button panels, dropdown menus, emoji reaction roles, manual toggling, temp roles & auto join roles | `/rolepanel`, `/rolemenu`, `/reactionrole add`, `/reactionrole remove`, `/reactionrole list`, `/role`, `/temprole`, `/autorole set`, `/autorole status`, `/autorole remove` |
| **[07. Welcome, Leave & Audit Logs](07-Welcome-Leave-and-Audit-Logs.md)** | Join/leave cards with placeholders, `/testwelcome` preview & 10 automatic audit log events | `/setwelcome`, `/setleave`, `/testwelcome`, `/setlogs` |
| **[08. Server Stats Counters](08-Server-Stats-Counters.md)** | Live locked voice channels displaying Total, Humans & Bots | `/serverstats setup`, `/serverstats refresh`, `/serverstats remove` |

### 📈 Section III: Leveling & Virtual Economy
| Guide | What's Inside | Commands Covered |
| :--- | :--- | :--- |
| **[09. Leveling, Chat & Voice XP](09-Leveling-and-XP.md)** | Chat XP (15–25 XP/min), Voice XP (10–20/min), rank progress cards, `/xp` admin controls & milestone roles | `/rank`, `/leaderboard`, `/levelrole add`, `/levelrole list`, `/levelrole remove`, `/xp give`, `/xp set`, `/xp reset`, `/xp ignore` |
| **[10. Virtual Economy & Shop](10-Economy-and-Shop.md)** | Wallets, richest leaderboard, daily coins, jobs, slots, rob, shop & admin eco | `/balance`, `/richest`, `/daily`, `/work`, `/pay`, `/coinflip`, `/slots`, `/rob`, `/eco give`, `/eco take`, `/shop view`, `/shop add`, `/shop remove`, `/buy`, `/inventory` |

### 💬 Section IV: Voice, Community & Automation
| Guide | What's Inside | Commands Covered |
| :--- | :--- | :--- |
| **[11. Temporary Voice Channels](11-Temporary-Voice-Channels.md)** | Join-to-Create voice rooms & owner controls | `/tempvc setup`, `/tempvc status`, `/tempvc remove`, `/vc lock`, `/vc unlock`, `/vc limit`, `/vc name` |
| **[12. Suggestions, Starboard, Polls & Giveaways](12-Suggestions-Starboard-Polls-Giveaways.md)** | Upvote/downvote suggestions, ⭐ starboard, polls & restart-safe giveaways | `/setsuggestchannel`, `/suggest`, `/suggeststatus`, `/starboard setup`, `/starboard disable`, `/poll`, `/giveaway start`, `/giveaway list`, `/giveaway end`, `/giveaway reroll` |
| **[13. Tags, Auto-Responder & Sticky](13-Tags-AutoResponder-and-Sticky.md)** | Autocomplete FAQ tags, keyword auto-replies & bottom-pinned notices | `/tag add`, `/tag get`, `/tag list`, `/tag delete`, `/autoresponder add`, `/autoresponder list`, `/autoresponder delete`, `/sticky set`, `/sticky remove` |
| **[16. Birthdays & Celebrations](16-Birthdays-and-Celebrations.md)** | Member birthday calendar, countdowns & automated daily celebrations | `/birthday set`, `/birthday view`, `/birthday upcoming`, `/birthday remove`, `/birthday setup`, `/birthday disable` |
| **[17. Invites & Referrals](17-Invites-and-Referrals.md)** | Real-time invite link tracking, leaver deductions & referral contests | `/invites`, `/inviteleaderboard`, `/invitebonus`, `/invitereset` |
| **[19. Scheduled Announcements](19-Scheduled-Announcements.md)** | Restart-safe recurring channel announcements & pause/resume controls | `/schedule add`, `/schedule list`, `/schedule toggle`, `/schedule remove` |
| **[20. Counting Minigame](20-Counting-Minigame.md)** | Collaborative number streaks, safe math expressions & leaderboards | `/counting setup`, `/counting stats`, `/counting leaderboard`, `/counting disable` |

### 🧰 Section V: Utilities, Diagnostics & Monetization
| Guide | What's Inside | Commands Covered |
| :--- | :--- | :--- |
| **[14. Utilities, AFK, Reminders & Embeds](14-Utilities-AFK-Reminders-and-Embeds.md)** | Help directory, AFK missed-ping inbox, reminders, modal embeds, snipes, 8-ball, voting & prefix cmds | `/help`, `/afk`, `/remindme`, `/reminders`, `/embed`, `/serverinfo`, `/userinfo`, `/avatar`, `/roll`, `/8ball`, `/hello`, `/snipe`, `/editsnipe`, `/ping`, `/botinfo`, `/vote`, `/botservers`, `!help`, `!ping`, `!sync` |
| **[15. Premium & Licensing](15-Premium-and-Licensing.md)** | Subscription tiers, redeeming keys & admin license management | `/premium`, `/redeem`, `/license generate`, `/license list`, `/license revoke` |
| **[21. Server Settings & Builder](21-Server-Settings-Dashboard.md)** | 1-click full server builder & interactive AutoMod/channel setup dashboard | `/serversetup`, `/settings` |
