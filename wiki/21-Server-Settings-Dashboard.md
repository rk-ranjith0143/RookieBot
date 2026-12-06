# ⚙️ Module 21: All-in-One Server Dashboard & 1-Click Server Builder

Build an entire Discord server from scratch in seconds with `/serversetup`, or inspect and toggle **AutoMod shields** and **Key Channels** in 1 click using `/settings`.

---

## 📑 Commands in This Guide
1. [`/serversetup`](#-serversetup) — 1-click full server builder (roles, categories, channels & wired modules)
2. [`/settings`](#-settings) — Open the interactive all-in-one server configuration dashboard

---

## 🏗️ `/serversetup`

Automatically builds a complete, permission-configured server layout (using **Community**, **Gaming**, or **Support** templates) and wires **RookieBot** into SQLite—without ever deleting existing channels or roles.

### 1. Requirements & Overview
| Property | Value |
| :--- | :--- |
| **Command Syntax** | `/serversetup [template:<community\|gaming\|support>]` |
| **Who Can Use It** | Members with **Administrator** permission |
| **Bot Needs** | **Manage Channels** & **Manage Roles** |
| **Response Visibility** | Ephemeral Preview + Confirmation Buttons |

### 2. What `/serversetup` Builds & Auto-Wires
* **Roles:** `@Moderator`, `@VIP`, `@Verified`, `@Member`
* **Categories & Channels:** `📌 INFORMATION` (`#welcome`, `#rules`, `#announcements`), `💬 COMMUNITY` (`#general`, `#counting`, `#suggestions`, `#starboard`), `🎟️ SUPPORT` (`#verify`, `#open-ticket`), `🔒 STAFF & LOGS` (`#mod-logs`, `#ticket-transcripts`), `🔊 VOICE LOUNGES` (`➕ Join to Create`, voice rooms)
* **Modules Wired Automatically:** All 5 AutoMod shields, Mod Logs, Welcome Cards, Suggestions, Starboard, Counting, 1-Click Verification Button, Auto-Role (`@Member`), Support Tickets + Transcripts, and Temp VC!

---

## ⚙️ `/settings`

### 1. Requirements & Overview
| Property | Value |
| :--- | :--- |
| **Command Syntax** | `/settings` |
| **Who Can Use It** | Members with **Manage Server** permission |
| **Bot Needs** | None beyond standard slash command access |
| **Response Visibility** | Ephemeral Interactive Embed (`👁️ Only you can see this`) |

### 2. What You Can Control Inside `/settings`
1. **🛡️ AutoMod Shields Dropdown**: Flip **Anti-Invite**, **Anti-Spam**, **Mass Mention**, **Word Blacklist**, or **Anti-Raid Guard** On/Off immediately.
2. **📺 Quick Channel Pickers**: Select your **#mod-logs**, **#welcome**, and **#suggestions** text channels from native Discord channel menus.
3. **✨ Enable All AutoMod** & **🔄 Refresh**: Turn on all 5 safety shields in 1 click or reload live stats across Tickets, Applications, Verification, Auto-Roles, Level Roles, Reaction Roles, Starboard, Counting, Birthdays, Temp VCs, Schedules, and Premium status.

### 3. Exact What You See in Discord
```text
🤖 RookieBot  [APP]  👁️ Only you can see this
┌─────────────────────────────────────────────────────────────┐
│ ⚙️ My Community Server — Server Setup Dashboard             │
│ Use the dropdowns below to toggle AutoMod shields or bind   │
│ key channels in 1 click.                                    │
│                                                             │
│ 🛡️ AutoMod Shields          📺 Key Channels                 │
│ • Anti-Invite: 🟢 On        • Mod Logs: #mod-logs           │
│ • Anti-Spam: 🟢 On          • Welcome: #welcome             │
│ • Mass Mention: 🟢 On       • Leave: Not Set                │
│ • Word Blacklist: 🟢 On     • Suggestions: #suggestions     │
│ • Anti-Raid Guard: 🟢 On    • Starboard: #starboard (⭐ 3+)  │
│                             • Counting: #counting (12)      │
│                                                             │
│ 🎭 Roles & Onboarding                                       │
│ • Verification Gate: #verify → @Verified                    │
│ • Auto-Role: Human @Member • Bot @Bots                      │
│                                                             │
│ [ ▼ Toggle an AutoMod shield On/Off...                  ]   │
│ [ ▼ Set Mod-Log Channel...                              ]   │
│ [ ▼ Set Welcome Channel...                              ]   │
│ [ ▼ Set Suggestions Channel...                          ]   │
│ [ ✨ Enable All AutoMod ]  [ 🔄 Refresh ]                   │
└─────────────────────────────────────────────────────────────┘
```
