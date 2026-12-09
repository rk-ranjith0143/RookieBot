# 🌐 Hosting the RookieBot Web Dashboard on Oracle Cloud (Free HTTPS with DuckDNS)

Your [`docker-compose.yml`](docker-compose.yml) runs **two services** sharing the exact same SQLite database (`./data/bot.db`):
- **`rookie-bot`** — Discord Bot (`bot.py`)
- **`rookie-web`** — Discord OAuth2 Web Dashboard & Landing Page (`web/app.py` on port `8080`)

---

## Step 1: Claim a Free Domain on DuckDNS (For HTTPS)
1. Go to **[duckdns.org](https://www.duckdns.org/)** and sign in.
2. Create a subdomain (e.g. `rookiebot`) and set its IP to your **Oracle Public IP**.
   - Your dashboard URL will be: `https://rookiebot.duckdns.org`

---

## Step 2: Open Ports `80` and `443` on Oracle Cloud
1. **Oracle Cloud Console:**
   - Open your VM → click your **Subnet** → **Default Security List** → **Add Ingress Rules**:
     - Source CIDR: `0.0.0.0/0`, Destination Port Range: **`80`** (HTTP)
     - Source CIDR: `0.0.0.0/0`, Destination Port Range: **`443`** (HTTPS)
2. **Inside Oracle Ubuntu VM (SSH):**
   ```bash
   sudo iptables -I INPUT 5 -m state --state NEW -p tcp --dport 80 -j ACCEPT
   sudo iptables -I INPUT 5 -m state --state NEW -p tcp --dport 443 -j ACCEPT
   sudo netfilter-persistent save
   ```
   *(Putting rules at position `5` places them right above Oracle's default `REJECT` rule. Note: pick a unique DuckDNS subdomain not already claimed by another user.)*

---

## Step 3: Add Discord OAuth2 Redirect & Secret
1. Open the [Discord Developer Portal](https://discord.com/developers/applications) → **RookieBot** → **OAuth2**:
   - Copy **Client Secret** (`Reset Secret` if needed).
   - Under **Redirects**, click **Add Redirect** and enter:
     ```text
     https://rookiebot.duckdns.org/callback
     ```
   - Click **Save Changes**.
2. On your Oracle VM, open `.env` (`nano .env`) and add:
   ```env
   DISCORD_CLIENT_ID=1573972129605492856
   DISCORD_CLIENT_SECRET=your_copied_oauth2_client_secret
   WEB_BASE_URL=https://rookiebot.duckdns.org
   WEB_SESSION_SECRET=put_a_long_random_secret_here
   WEB_PORT=8080
   ```
   *(Generate a random secret on Linux: `openssl rand -hex 32`)*

---

## Step 4: Start the Bot + Dashboard + Free Automatic HTTPS (Caddy)
1. Pull & start both Docker containers:
   ```bash
   git pull origin main
   sudo docker compose up -d --build
   ```
2. Install **Caddy** (automatic Let's Encrypt SSL proxy to `localhost:8080`):
   ```bash
   sudo apt update && sudo apt install -y caddy
   echo -e "rookiebot.duckdns.org {\n    reverse_proxy localhost:8080\n}" | sudo tee /etc/caddy/Caddyfile
   sudo systemctl restart caddy
   ```
3. Visit **`https://rookiebot.duckdns.org`** in your browser!
4. Now on **Top.gg → Edit → Features**, you can set your **Website URL** to `https://rookiebot.duckdns.org` and genuinely enable **Web Interface**!

---

## Step 5: Optional Automated Daily SQLite Backups & Top.gg Vote Webhook

1. **Automated Daily Hot SQLite Backup:**
   `scripts/backup_db.py` uses SQLite's online `.backup()` API (safe while containers are running) and retains the 7 latest snapshots under `./data/backups/`. Add a daily 03:00 AM cron job on your Oracle VM:
   ```bash
   (crontab -l 2>/dev/null; echo "0 3 * * * cd ~/RookieBot && python3 scripts/backup_db.py >> data/backups/cron.log 2>&1") | crontab -
   ```
2. **Top.gg Vote Reward Webhook (`POST /webhooks/topgg`):**
   - Add `TOPGG_WEBHOOK_AUTH=your_long_random_secret` to `.env` and rebuild (`sudo docker compose up -d --build`).
   - On Top.gg → **Edit → Webhooks**, set **Webhook URL** to `https://rookiebot.duckdns.org/webhooks/topgg` and **Authorization** to that same secret so voters can claim **+500 Coins & +150 XP** via `/vote`!
