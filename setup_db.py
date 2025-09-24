import sqlite3

conn = sqlite3.connect("mediclock.db")
cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS medicine (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    reminder_time TEXT NOT NULL  -- "HH:MM" format
)
""")

conn.commit()
conn.close()

print("✅ Database initialized.")
