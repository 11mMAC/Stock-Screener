# GPT Screener

The browser screener is served by `server.py`.

## Live backend development service

The backend uses a 20-symbol development set. Run `python3 backend.py` to
store snapshots in SQLite and expose `/api/health` and `/api/snapshot` on port
8000. It refreshes at 9:30 AM and 4:00 PM Eastern on weekdays.
