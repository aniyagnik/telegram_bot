"""Run once (or on every deploy boot) to create tables if missing.

    python -m scripts.init_db
"""
from dotenv import load_dotenv

load_dotenv()

from src.db.session import init_db

if __name__ == "__main__":
    init_db()
    print("Database initialized.")
