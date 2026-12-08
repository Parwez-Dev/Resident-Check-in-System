
import sqlite3
import json
from datetime import datetime, date, timedelta

DB = "elderly_checkin_v2.db"
CONFIG_FILE = "config.json"

RISK_RANK = {"LOW": 1, "MEDIUM": 2, "HIGH": 3}


# ==================================================
# 1. LOAD AND VALIDATE CONFIGURATION
# ==================================================

def load_config():
    try:
        with open(CONFIG_FILE, "r") as f:
            cfg = json.load(f)

        for risk in RISK_RANK:
            value = cfg["grace_periods"][risk]
            if not isinstance(value, int) or value < 0:
                raise ValueError("Invalid grace period")

        if cfg["reappear_after_hours"] <= 0:
            raise ValueError("Invalid reappearance interval")

        return cfg

    except (FileNotFoundError, json.JSONDecodeError,
            KeyError, TypeError, ValueError) as e:
        raise SystemExit(f"Configuration error: {e}")


CONFIG = load_config()
GRACE = CONFIG["grace_periods"]
REAPPEAR_HOURS = CONFIG["reappear_after_hours"]
WEIGHTS = CONFIG["priority_weights"]
THRESHOLDS = CONFIG["priority_thresholds"]


# ==================================================
# 2. DATABASE CONNECTION
# ==================================================

def connect_db():
    conn = sqlite3.connect(DB)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def initialize_database():
    with connect_db() as conn:

        conn.execute("""
            CREATE TABLE IF NOT EXISTS residents (
                resident_id TEXT PRIMARY KEY,
                expected_time TEXT,
                contact_status TEXT NOT NULL,
                risk_category TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS checkins (
                event_id TEXT PRIMARY KEY,
                resident_id TEXT NOT NULL,
                scheduled_date TEXT NOT NULL,
                event_time TEXT NOT NULL,
                received_at TEXT NOT NULL,
                event_status TEXT NOT NULL,
                UNIQUE(resident_id, scheduled_date),
                FOREIGN KEY(resident_id)
                    REFERENCES residents(resident_id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS followups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                resident_id TEXT NOT NULL,
                scheduled_date TEXT NOT NULL,
                attempted_at TEXT NOT NULL,
                status TEXT NOT NULL,
                FOREIGN KEY(resident_id)
                    REFERENCES residents(resident_id)
            )
        """)


# ==================================================
# 3. MASK RESIDENT ID
# ==================================================

def mask_id(resident_id):
    return "R-***" + resident_id[-2:] if len(resident_id) >= 2 else "R-***"


# ==================================================
# 4. REGISTER RESIDENT
# ==================================================

def register_resident():

    resident_id = input("Resident ID: ").strip()

    expected = input(
        "Expected time (HH:MM, blank if missing): "
    ).strip()

    contact = input(
        "Contact status (Active/Inactive): "
    ).strip().upper()

    risk = input(
        "Risk category (Low/Medium/High): "
    ).strip().upper()

    if not resident_id:
        print("Resident ID is required.")
        return

    if contact not in ("ACTIVE", "INACTIVE"):
        print("Invalid contact status.")
        return

    if risk not in RISK_RANK:
        print("Invalid risk category.")
        return

    if expected:
        try:
            datetime.strptime(expected, "%H:%M")
        except ValueError:
            print("Invalid time. Use HH:MM.")
            return
    else:
        expected = None

    try:
        with connect_db() as conn:
            conn.execute("""
                INSERT INTO residents
                VALUES (?, ?, ?, ?)
            """, (resident_id, expected, contact, risk))

        print("Resident registered successfully.")

    except sqlite3.IntegrityError:
        print("Resident ID already exists.")


# ==================================================
# 5. RECORD CHECK-IN EVENT
# ==================================================

def record_checkin():

    event_id = input("Unique Event ID: ").strip()
    resident_id = input("Resident ID: ").strip()

    scheduled_input = input(
        "Scheduled date (YYYY-MM-DD): "
    ).strip()

    event_input = input(
        "Actual event time (YYYY-MM-DD HH:MM): "
    ).strip()

    if not event_id or not resident_id:
        print("Event ID and Resident ID are required.")
        return

    try:
        scheduled_date = date.fromisoformat(scheduled_input)

        event_time = datetime.strptime(
            event_input, "%Y-%m-%d %H:%M"
        )

    except ValueError:
        print("Invalid date or time.")
        return

    now = datetime.now()

    if event_time > now:
        print("Event time cannot be in the future.")
        return

    try:
        with connect_db() as conn:

            resident = conn.execute("""
                SELECT expected_time, risk_category
                FROM residents
                WHERE resident_id = ?
            """, (resident_id,)).fetchone()

            if resident is None:
                print("Unknown resident.")
                return

            expected, risk = resident

            if not expected:
                print("Scheduled time is missing.")
                return

            scheduled_datetime = datetime.combine(
                scheduled_date,
                datetime.strptime(expected, "%H:%M").time()
            )

            deadline = scheduled_datetime + timedelta(
                minutes=GRACE[risk]
            )

            status = (
                "ON TIME"
                if event_time <= deadline
                else "LATE"
            )

            conn.execute("""
                INSERT INTO checkins
                (event_id, resident_id, scheduled_date,
                 event_time, received_at, event_status)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                event_id,
                resident_id,
                scheduled_date.isoformat(),
                event_time.isoformat(),
                now.isoformat(),
                status
            ))

        print("Check-in recorded:", status)

    except sqlite3.IntegrityError:
        print("Duplicate event ID or check-in already recorded.")


# ==================================================
# 6. CALCULATE PRIORITY SCORE
# ==================================================

def calculate_priority(elapsed, risk, attempted):

    elapsed_points = (
        elapsed * WEIGHTS["elapsed_minutes"]
    )

    risk_points = (
        RISK_RANK[risk] * WEIGHTS["risk"]
    )

    penalty = (
        WEIGHTS["followup_attempted_penalty"]
        if attempted else 0
    )

    score = max(
        0,
        elapsed_points + risk_points - penalty
    )

    if score >= THRESHOLDS["urgent"]:
        priority = "URGENT"

    elif score >= THRESHOLDS["high"]:
        priority = "HIGH"

    else:
        priority = "NORMAL"

    return round(score, 2), priority


# ==================================================
# 7. RECORD FOLLOW-UP ATTEMPT
# ==================================================

def record_followup():

    resident_id = input("Resident ID: ").strip()
    today = date.today()

    now = datetime.now()

    with connect_db() as conn:

        resident = conn.execute("""
            SELECT expected_time, contact_status, risk_category
            FROM residents
            WHERE resident_id = ?
        """, (resident_id,)).fetchone()

        if resident is None:
            print("Unknown resident.")
            return

        expected, contact, risk = resident

        if not expected:
            print("Scheduled time is missing.")
            return

        if contact != "ACTIVE":
            print("Resident is inactive.")
            return

        scheduled = datetime.combine(
            today,
            datetime.strptime(expected, "%H:%M").time()
        )

        deadline = scheduled + timedelta(
            minutes=GRACE[risk]
        )

        if now <= deadline:
            print("Follow-up is not due yet.")
            return

        completed = conn.execute("""
            SELECT 1 FROM checkins
            WHERE resident_id = ?
            AND scheduled_date = ?
        """, (resident_id, today.isoformat())).fetchone()

        if completed:
            print("Resident has already checked in.")
            return

        last_attempt = conn.execute("""
            SELECT attempted_at
            FROM followups
            WHERE resident_id = ?
            AND scheduled_date = ?
            ORDER BY attempted_at DESC
            LIMIT 1
        """, (resident_id, today.isoformat())).fetchone()

        if last_attempt:
            last_time = datetime.fromisoformat(last_attempt[0])

            if now < last_time + timedelta(hours=REAPPEAR_HOURS):
                print("Follow-up cooldown is still active.")
                return

        conn.execute("""
            INSERT INTO followups
            (resident_id, scheduled_date, attempted_at, status)
            VALUES (?, ?, ?, ?)
        """, (
            resident_id,
            today.isoformat(),
            now.isoformat(),
            "ATTEMPTED"
        ))

    print("Follow-up attempt recorded.")
    print("Masked ID:", mask_id(resident_id))
    print("Status: ATTEMPTED")


# ==================================================
# 8. GENERATE FOLLOW-UP REPORT
# ==================================================

def generate_followup():

    now = datetime.now()
    today = now.date().isoformat()

    followups = []
    review_queue = []

    with connect_db() as conn:

        residents = conn.execute("""
            SELECT resident_id, expected_time,
                   contact_status, risk_category
            FROM residents
        """).fetchall()

        for resident_id, expected, contact, risk in residents:

            # Missing schedule
            if not expected:
                review_queue.append(mask_id(resident_id))
                continue

            if contact != "ACTIVE":
                continue

            scheduled = datetime.combine(
                now.date(),
                datetime.strptime(expected, "%H:%M").time()
            )

            deadline = scheduled + timedelta(
                minutes=GRACE[risk]
            )

            if now <= deadline:
                continue

            # Check for check-in on today's schedule
            completed = conn.execute("""
                SELECT event_id
                FROM checkins
                WHERE resident_id = ?
                AND scheduled_date = ?
            """, (resident_id, today)).fetchone()

            if completed:
                continue

            # Find latest follow-up attempt
            attempt = conn.execute("""
                SELECT attempted_at
                FROM followups
                WHERE resident_id = ?
                AND scheduled_date = ?
                ORDER BY attempted_at DESC
                LIMIT 1
            """, (resident_id, today)).fetchone()

            attempted = False

            if attempt:

                attempted_at = datetime.fromisoformat(
                    attempt[0]
                )

                reappear_at = attempted_at + timedelta(
                    hours=REAPPEAR_HOURS
                )

                # Suppress during cooldown
                if now < reappear_at:
                    continue

                attempted = True

            elapsed = (
                now - deadline
            ).total_seconds() / 60

            score, priority = calculate_priority(
                elapsed, risk, attempted
            )

            followups.append({
                "id": mask_id(resident_id),
                "elapsed": round(elapsed, 1),
                "risk": risk,
                "score": score,
                "priority": priority,
                "status": (
                    "ATTEMPTED - UNRESOLVED"
                    if attempted else "PENDING"
                )
            })

    # Highest score first
    followups.sort(
        key=lambda x: x["score"],
        reverse=True
    )

    # Display report
    print("\n" + "=" * 85)
    print("         ELDERLY WELFARE FOLLOW-UP REPORT")
    print("=" * 85)

    print("Report date:", today)
    print("Report time:", now.strftime("%H:%M:%S"))

    print("\nPRIORITY SCORE FORMULA:")
    print("Score = (Elapsed Minutes * Elapsed Weight)")
    print("      + (Risk Rank * Risk Weight)")
    print("      - Follow-up Attempt Penalty")

    print("\nCONFIGURATION:")
    print("Grace periods:", GRACE)
    print("Reappearance interval:", REAPPEAR_HOURS, "hours")
    print("Weights:", WEIGHTS)

    print("\nFOLLOW-UP LIST")
    print("-" * 85)

    print(
        f"{'Resident ID':<13}"
        f"{'Elapsed':<10}"
        f"{'Risk':<10}"
        f"{'Score':<10}"
        f"{'Priority':<12}"
        f"{'Status'}"
    )

    print("-" * 85)

    if not followups:
        print("No pending follow-ups.")

    for item in followups:

        print(
            f"{item['id']:<13}"
            f"{item['elapsed']:<10}"
            f"{item['risk']:<10}"
            f"{item['score']:<10}"
            f"{item['priority']:<12}"
            f"{item['status']}"
        )

    print("\nSTAFF REVIEW QUEUE")
    print("-" * 40)

    if review_queue:
        for item in review_queue:
            print(item, "- Missing scheduled time")
    else:
        print("No missing schedules.")

    print("\nPrivacy: Resident contact details are not displayed.")
    print("=" * 85)


# ==================================================
# 9. VIEW CHECK-IN HISTORY
# ==================================================

def view_history():

    with connect_db() as conn:

        records = conn.execute("""
            SELECT resident_id, scheduled_date,
                   event_time, event_status
            FROM checkins
            ORDER BY event_time DESC
        """).fetchall()

    print("\n========== CHECK-IN HISTORY ==========")

    if not records:
        print("No records found.")

    for resident_id, scheduled_date, event_time, status in records:

        print(
            mask_id(resident_id),
            "| Scheduled:", scheduled_date,
            "| Event:", event_time,
            "| Status:", status
        )


# ==================================================
# 10. MAIN MENU
# ==================================================

def main():

    initialize_database()

    while True:

        print("\n======================================")
        print("     ELDERLY CHECK-IN SYSTEM")
        print("======================================")

        print("1. Register Resident")
        print("2. Record Check-in")
        print("3. Generate Follow-up List")
        print("4. Record Follow-up Attempt")
        print("5. View Check-in History")
        print("6. Exit")

        choice = input("\nEnter your choice: ").strip()

        if choice == "1":
            register_resident()

        elif choice == "2":
            record_checkin()

        elif choice == "3":
            generate_followup()

        elif choice == "4":
            record_followup()

        elif choice == "5":
            view_history()

        elif choice == "6":
            print("System closed.")
            break

        else:
            print("Invalid choice. Try again.")


# ==================================================
# PROGRAM START
# ==================================================

if __name__ == "__main__":
    main()
