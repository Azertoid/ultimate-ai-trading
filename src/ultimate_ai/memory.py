
import sqlite3
from pathlib import Path

class Memory:
    def __init__(self, path="trading_ai.db"):
        self.path = Path(path)
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, created_at TEXT DEFAULT CURRENT_TIMESTAMP, note TEXT NOT NULL)")
    def add(self, note):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO notes(note) VALUES (?)", (note,))
    def all(self):
        with sqlite3.connect(self.path) as db:
            return db.execute("SELECT created_at, note FROM notes ORDER BY id").fetchall()
