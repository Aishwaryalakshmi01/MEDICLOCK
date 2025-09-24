# daily_reminder.py
from plyer import notification
import datetime
import sqlite3
import os
import time

# Path to your database
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "medi_clock.db")

def get_medicines_and_times():
    """Fetch active medicines + reminder times + expiry dates from DB."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        # Join medicine + reminder_time
        cursor.execute("""
            SELECT m.name, m.dosage, m.expiry, rt.time
            FROM medicine m
            LEFT JOIN reminder_time rt ON m.id = rt.medicine_id
            WHERE m.expiry >= DATE('now')
        """)
        rows = cursor.fetchall()
        conn.close()

        meds = {}
        for name, dosage, expiry, rtime in rows:
            # Format medicine details
            med_text = f"{name}"
            if dosage:
                med_text += f" ({dosage})"
            med_text += f" — Expires: {expiry}"

            # Add to dictionary of time → [medicines]
            if rtime:
                rtime_str = rtime[:5]  # "HH:MM"
                meds.setdefault(rtime_str, []).append(med_text)

        return meds
    except Exception as e:
        return {}

def show_reminder(med_list, now_str):
    """Show system notification with list of medicines."""
    message = "\n".join(med_list[:5])  # show up to 5
    notification.notify(
        title="💊 MediClock Reminder",
        message=f"It's {now_str} — Time to take your medicine!\n\n{message}",
        timeout=20
    )

if __name__ == "__main__":
    print("✅ MediClock auto reminder script started...")

    while True:
        now = datetime.datetime.now()
        now_hhmm = now.strftime("%H:%M")
        now_str = now.strftime("%I:%M %p")

        meds_by_time = get_medicines_and_times()

        if now_hhmm in meds_by_time:
            show_reminder(meds_by_time[now_hhmm], now_str)
            print(f"🔔 Reminder sent at {now_hhmm}")

            # avoid duplicate in same minute
            time.sleep(60)

        time.sleep(20)  # check every 20s
