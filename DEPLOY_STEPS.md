# Deploy AEROSTAT — step by step (right now)

Do these in order. Use **Railway** so the website and Telegram bot run 24/7 together.

---

## 1. Push your code to GitHub

Open a terminal and run (repo: **https://github.com/damihr/aerostat**):

```bash
cd /Users/damir/informatica/AEROSTAT
git init
git remote add origin https://github.com/damihr/aerostat.git
git add .
git commit -m "Smart Health Alerts: website + Telegram bot"
git branch -M main
git push -u origin main
```

If you already have a git repo here and a different remote, run instead:

```bash
cd /Users/damir/informatica/AEROSTAT
git remote set-url origin https://github.com/damihr/aerostat.git
git add .
git commit -m "Smart Health Alerts: website + Telegram bot" || true
git push -u origin main
```

---

## 2. Create a Railway account and project

1. Go to **https://railway.app**
2. Sign up (e.g. with GitHub).
3. Click **“New Project”**.
4. Choose **“Deploy from GitHub repo”**.
5. Select your AEROSTAT repo and the branch (e.g. `main`).
6. Your repo **is** the AEROSTAT project, so leave **Root Directory** empty.

---

## 3. Add environment variables

1. In the project, click your **service** (the one that was created).
2. Open the **Variables** tab.
3. Click **“Add variable”** or **“Raw Editor”** and add (use your real values):

| Name | Value |
|------|--------|
| `OPENAQ_API_KEY` | your OpenAQ key (from .env) |
| `TELEGRAM_BOT_TOKEN` | your bot token (from .env) |
| `TELEGRAM_BOT_USERNAME` | your bot username **without** @ (e.g. `AerostatHackathon_bot`) |

Optional (recommended after you have the URL):

| Name | Value |
|------|--------|
| `SMART_HEALTH_WEB_URL` | your app URL — set this **after** step 4 (e.g. `https://your-app.up.railway.app`) |
| `OPENAI_API_KEY` | if you use the chatbot |
| `CHAT_MODEL` | e.g. `gpt-4o-mini` (optional) |

4. Save. Railway will redeploy if it was already deploying.

---

## 4. Get your public URL

1. In the same service, open the **Settings** tab.
2. Under **Networking** / **Public Networking**, click **“Generate domain”** (or **“Add domain”**).
3. Copy the URL (e.g. `https://something.up.railway.app`).
4. Open it in a browser — you should see the Smart Health Alerts site.
5. Go back to **Variables** and set **`SMART_HEALTH_WEB_URL`** to that URL (with `https://`, no trailing slash). Save again so the bot can send correct map links.

---

## 5. (Optional) Keep the database across deploys

1. In the project, click **“New”** → **“Volume”**.
2. Create a volume and attach it to your service.
3. Set **Mount path** to: **`/app/data`** (or the path where your app runs; Railway often uses `/app`).  
   If your app root is `/app`, then the folder `data` next to `run.py` becomes `/app/data` — so mount the volume at **`data`** if Railway interprets it relative to app root, or **`/app/data`** if it’s absolute.
4. Redeploy so the SQLite file (`data/smart_health.db`) is stored on the volume.

*(If you skip this, the DB is recreated on each new deploy.)*

---

## 6. Check that the bot works

1. In Telegram, open your bot.
2. Send **/start** or tap **“💬 Чат”** (if chatbot is set) or send **location**.
3. If the bot replies, it’s running. The website and bot both use the same process on Railway.

---

## Summary

| Step | What you did |
|------|----------------|
| 1 | Pushed code to GitHub |
| 2 | Created Railway project from that repo |
| 3 | Set `OPENAQ_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME` (and optional vars) |
| 4 | Generated a domain and set `SMART_HEALTH_WEB_URL` to it |
| 5 | (Optional) Added a volume for `data` |
| 6 | Tested the site and the bot in Telegram |

If something fails: check the **Deployments** tab for build/run logs, and the **Variables** tab to ensure names and values match (no extra spaces, no @ in the bot username).
