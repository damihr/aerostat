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
- Storage: local JSON/JSONL files in `data/`

## Quick Start

1. Clone the repository
2. Create `.env` in `smart_health_alerts/` and set:
   - `OPENAQ_API_KEY=...`
   - Optional Telegram variables if enabled
3. Run:
   ```bash
   python server.py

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

