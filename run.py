#!/usr/bin/env python3
"""Run both the web server and the Telegram bot in one process (one terminal)."""
import os
import sys
import threading

# Project root
os.chdir(os.path.dirname(os.path.abspath(__file__)))

# So the bot talks to the same process's server when PORT is set (e.g. Railway/Render)
if os.environ.get("PORT") and not os.environ.get("SMART_HEALTH_API_BASE"):
    os.environ["SMART_HEALTH_API_BASE"] = f"http://127.0.0.1:{os.environ['PORT']}"

def run_server():
    from server import main as server_main
    server_main()

def run_bot():
    from telegram_bot import main as bot_main
    bot_main()

if __name__ == "__main__":
    server_thread = threading.Thread(target=run_server, daemon=True)
    server_thread.start()
    print("Web server starting in background (http://127.0.0.1:8080 by default).")
    print("Telegram bot starting in foreground. Press Ctrl+C to stop both.\n")
    try:
        run_bot()
    except KeyboardInterrupt:
        pass
    sys.exit(0)
