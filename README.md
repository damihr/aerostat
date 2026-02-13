# Smart Health Alerts

Smart Health Alerts is a lightweight web platform for personal air-quality risk monitoring in Almaty.

The app uses real PM2.5 data from OpenAQ, computes AQI, shows nearby monitoring points on an interactive map, and generates a 24-hour AQI forecast for the nearest monitor.  
Users can create a profile (group + sensitivity) to receive personalized health recommendations and alerts via browser Push or Telegram.

## Key Features

- Real-time PM2.5 data from OpenAQ
- AQI conversion and risk-level classification
- 24-hour nearest-monitor AQI forecast with trend visualization
- Interactive city map (OpenStreetMap + Leaflet)
- Personalized alert logic by user group and sensitivity
- Browser Push and Telegram notifications
- Local user registration/login and profile editing
- Simulation mode fallback when real-time data is unavailable

## Tech Stack

- Frontend: Vanilla JavaScript, HTML, CSS, Leaflet
- Backend: Python (`http.server`-based API), OpenAQ API integration
- Storage: SQLite database in `data/smart_health.db` (shared by web and Telegram bot); optional JSONL log in `data/`

## Quick Start

1. Clone the repository
2. Create `.env` in the project folder and set:
   - `OPENAQ_API_KEY=...`
   - For Telegram bot: `TELEGRAM_BOT_TOKEN=...`, `TELEGRAM_BOT_USERNAME=YourBotName` (without @), optional `TELEGRAM_CHAT_ID=...` for legacy single-chat alerts
   - Optional: `SMART_HEALTH_API_BASE=http://127.0.0.1:8080` for the bot to fetch air-quality; `SMART_HEALTH_WEB_URL=https://your-domain.com` so the bot can send a map link (opens site with user’s lat/lon)
   - Optional (chatbot): `OPENAI_API_KEY=...` and `CHAT_MODEL=gpt-4o-mini` for the «💬 Чат» assistant
3. Run the web server:
   ```bash
   python server.py
   ```
4. Or run **both** in one process (website + Telegram bot):
   ```bash
   python run.py
   ```

## Deployment (always-on website + Telegram)

**Why not Vercel?** The Telegram bot must run **24/7** (long-polling). Vercel only runs serverless functions per request with short time limits, so the bot cannot run there. You need a platform that keeps one process running.

**Recommended: Railway or Render** — one service runs both the web server and the bot; SQLite in `data/` persists on the container/volume.

### Deploy on Railway

1. Sign up at [railway.app](https://railway.app) and create a new project.
2. Connect your repo (GitHub/GitLab) or deploy from CLI.
3. Railway will use the **Procfile** (`web: python run.py`). Set **root directory** to the project folder if needed.
4. Add **variables** (Settings → Variables):
   - `OPENAQ_API_KEY`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_BOT_USERNAME` (no @)
   - Optionally: `SMART_HEALTH_WEB_URL` (your Railway app URL, e.g. `https://your-app.up.railway.app`), `OPENAI_API_KEY`, `CHAT_MODEL`
5. The app listens on `PORT` (Railway sets it). No need to set `SMART_HEALTH_PORT` or `SMART_HEALTH_API_BASE` — the bot will use the same process.
6. (Optional) Add a **volume** mounted at `data` so `data/smart_health.db` persists across deploys.

### Deploy on Render

1. Create a **Web Service** at [render.com](https://render.com), connect the repo.
2. **Build**: leave default or set build command empty if you only need `requirements.txt`.
3. **Start**: `python run.py`
4. Add **Environment** variables (same as above). Render sets `PORT` automatically.
5. On the **free** plan the service may **sleep** after inactivity (website and bot stop). Use a **paid** plan for 24/7 website + Telegram.

### After deploy

- Open the assigned URL (e.g. `https://your-app.up.railway.app`). The site and API work there.
- Set `SMART_HEALTH_WEB_URL` to that URL so the Telegram bot can send “open map” links with the user’s location.

## How to Find Telegram `chat_id`

To enable Telegram alerts, you need your bot token and a target `chat_id`.

resend any message from the bot and use **@Getmyid_bot** to get your TELEGRAM_CHAT_ID

### 1. Create a bot and get token
1. Open Telegram and search for **@BotFather**
2. Run `/newbot`
3. Follow steps and copy the bot token
4. Put it in `.env`:
   ```env
   TELEGRAM_BOT_TOKEN=your_bot_token

