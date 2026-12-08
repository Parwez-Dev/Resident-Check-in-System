
import sqlite3
from datetime import datetime, timedelta
import math
import json
from pathlib import Path

DB_NAME = "elderly_welfare.db"
CONFIG_NAME = Path(__file__).with_name("config.json")


def load_config():
    with CONFIG_NAME.open(encoding="utf-8") as config_file:
        config = json.load(config_file)

    if not isinstance(config, dict):
        raise ValueError("config.json must contain a JSON object.")

    grace_periods = config.get("grace_period_minutes")
    if not isinstance(grace_periods, dict):
        raise ValueError("config.json must define grace_period_minutes.")

    for risk in ("HIGH", "MEDIUM", "LOW"):
        minutes = grace_periods.get(risk)
        if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes < 0:
            raise ValueError(
                f"grace_period_minutes.{risk} must be a non-negative integer."
            )

    follow_up_hours = config.get("follow_up_reappear_hours")
    if (
        isinstance(follow_up_hours, bool)
        or not isinstance(follow_up_hours, (int, float))
        or not math.isfinite(follow_up_hours)
        or follow_up_hours <= 0
    ):
        raise ValueError(
            "follow_up_reappear_hours must be a positive number."
        )

    return config


def mask_resident_id(resident_id):
    resident_id = str(resident_id)
    if resident_id.startswith("R-"):
        return f"R-***{resident_id[-2:]}"
    if len(resident_id) > 4:
        return f"{resident_id[:2]}***{resident_id[-2:]}"
    return "***"

# ---------------- DATABASE CONNECTION ----------------

def connect_db():
    return sqlite3.connect(DB_NAME)


def create_tables():
    con = connect_db()
    cur = con.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS residents (
            resident_id TEXT PRIMARY KEY,
            expected_time TEXT,
            risk_category TEXT NOT NULL,
            contact_status TEXT DEFAULT 'PENDING',
            follow_up_attempted_at TEXT
        )
    """)

    cur.execute("PRAGMA table_info(residents)")
    resident_columns = {row[1] for row in cur.fetchall()}
    if "follow_up_attempted_at" not in resident_columns:
        cur.execute(
            "ALTER TABLE residents ADD COLUMN follow_up_attempted_at TEXT"
        )

    cur.execute("""
        CREATE TABLE IF NOT EXISTS checkin_events (
            event_id TEXT PRIMARY KEY,
            resident_id TEXT NOT NULL,
            event_time TEXT NOT NULL,
            received_time TEXT NOT NULL,
            status TEXT NOT NULL,
            FOREIGN KEY (resident_id)
                REFERENCES residents(resident_id)
        )
    """)

    con.commit()
    con.close()


# ---------------- REGISTER RESIDENT ----------------

def register_resident():
    resident_id = input("Enter Resident ID: ").strip().upper()

    if not resident_id:
        print("Resident ID cannot be empty.")
        return

    risk = input("Enter Risk Category (HIGH/MEDIUM/LOW): ").strip().upper()

    if risk not in ["HIGH", "MEDIUM", "LOW"]:
        print("Invalid risk category.")
        return

    schedule = input(
        "Enter expected check-in time (YYYY-MM-DD HH:MM)\n"
        "Leave blank if not scheduled: "
    ).strip()

    if schedule:
        try:
            datetime.strptime(schedule, "%Y-%m-%d %H:%M")
        except ValueError:
            print("Invalid date/time format.")
            return
    else:
        schedule = None

    con = connect_db()
    cur = con.cursor()

    try:
        cur.execute("""
            INSERT INTO residents
            (resident_id, expected_time, risk_category)
            VALUES (?, ?, ?)
        """, (resident_id, schedule, risk))

        con.commit()
        print("Resident registered successfully!")

    except sqlite3.IntegrityError:
        print("Resident ID already exists.")

    finally:
        con.close()


# ---------------- VIEW RESIDENTS ----------------

def view_residents():
    con = connect_db()
    cur = con.cursor()

    cur.execute("""
        SELECT resident_id, expected_time,
               risk_category, contact_status
        FROM residents
        ORDER BY resident_id
    """)

    rows = cur.fetchall()

    print("\n--------------- RESIDENT RECORDS ---------------")

    if not rows:
        print("No resident records found.")

    for row in rows:
        print(
            f"ID: {mask_resident_id(row[0])} | "
            f"Schedule: {row[1] or 'NOT SET'} | "
            f"Risk: {row[2]} | Contact: {row[3]}"
        )

    con.close()


# ---------------- RECORD CHECK-IN ----------------

def record_checkin():
    resident_id = input("Enter Resident ID: ").strip().upper()

    con = connect_db()
    cur = con.cursor()

    cur.execute(
        "SELECT expected_time, risk_category FROM residents WHERE resident_id=?",
        (resident_id,)
    )

    resident = cur.fetchone()

    if resident is None:
        print("ERROR: Unknown resident.")
        con.close()
        return

    event_id = input("Enter unique Event ID: ").strip()

    if not event_id:
        print("Event ID cannot be empty.")
        con.close()
        return

    # Check duplicate event ID
    cur.execute(
        "SELECT event_id FROM checkin_events WHERE event_id=?",
        (event_id,)
    )

    if cur.fetchone():
        print("ERROR: Duplicate event ID.")
        con.close()
        return

    # Event timestamp supports delayed event arrival
    event_input = input(
        "Enter actual check-in time (YYYY-MM-DD HH:MM)\n"
        "Press Enter for current time: "
    ).strip()

    if event_input:
        try:
            event_time = datetime.strptime(
                event_input, "%Y-%m-%d %H:%M"
            )
        except ValueError:
            print("Invalid event time.")
            con.close()
            return
    else:
        event_time = datetime.now()

    received_time = datetime.now()

    # Reject events that are implausibly in the future
    if event_time > received_time + timedelta(minutes=5):
        print("ERROR: Event time cannot be in the future.")
        con.close()
        return

    # Prevent duplicate check-ins within 2 minutes
    cur.execute("""
        SELECT event_time FROM checkin_events
        WHERE resident_id=?
        ORDER BY event_time DESC
    """, (resident_id,))

    previous_events = cur.fetchall()

    for previous in previous_events:
        previous_time = datetime.strptime(
            previous[0], "%Y-%m-%d %H:%M:%S"
        )

        if abs((event_time - previous_time).total_seconds()) < 120:
            print("ERROR: Duplicate check-in within 2 minutes.")
            con.close()
            return

    expected = resident[0]

    if expected is None:
        status = "RECORDED - NO SCHEDULE"
    else:
        scheduled_time = datetime.strptime(
            expected, "%Y-%m-%d %H:%M"
        )

        grace_minutes = load_config()["grace_period_minutes"][
            resident[1]
        ]
        if event_time <= scheduled_time + timedelta(minutes=grace_minutes):
            status = "ON TIME"
        else:
            status = "LATE"

    cur.execute("""
        INSERT INTO checkin_events
        (event_id, resident_id, event_time,
         received_time, status)
        VALUES (?, ?, ?, ?, ?)
    """, (
        event_id,
        resident_id,
        event_time.strftime("%Y-%m-%d %H:%M:%S"),
        received_time.strftime("%Y-%m-%d %H:%M:%S"),
        status
    ))

    cur.execute("""
        UPDATE residents
        SET contact_status='RESOLVED', follow_up_attempted_at=NULL
        WHERE resident_id=?
    """, (resident_id,))

    con.commit()

    print("\nCheck-in recorded successfully!")
    print("Check-in status:", status)

    if event_time < received_time - timedelta(minutes=5):
        print("Note: This event arrived late. Actual event time was used.")

    con.close()


# ---------------- DETECT MISSED CHECK-INS ----------------

def get_missed_checkins():
    config = load_config()
    con = connect_db()
    cur = con.cursor()

    now = datetime.now()

    cur.execute("""
        SELECT resident_id, expected_time, risk_category, contact_status,
               follow_up_attempted_at
        FROM residents
        WHERE expected_time IS NOT NULL
          AND COALESCE(contact_status, 'PENDING') != 'RESOLVED'
    """)

    residents = cur.fetchall()
    missed = []

    for resident_id, expected, risk, contact, attempted_at in residents:

        scheduled = datetime.strptime(
            expected, "%Y-%m-%d %H:%M"
        )

        deadline = scheduled + timedelta(
            minutes=config["grace_period_minutes"][risk]
        )

        # Ignore schedules that have not passed the grace period
        if now <= deadline:
            continue

        # Find an event recorded within the check-in window
        cur.execute("""
            SELECT event_time
            FROM checkin_events
            WHERE resident_id=?
              AND event_time BETWEEN ? AND ?
            ORDER BY event_time ASC
            LIMIT 1
        """, (
            resident_id,
            scheduled.strftime("%Y-%m-%d %H:%M:%S"),
            deadline.strftime("%Y-%m-%d %H:%M:%S")
        ))

        event = cur.fetchone()

        if event is None:
            elapsed = int((now - deadline).total_seconds() // 60)

            if contact == "FOLLOW-UP ATTEMPTED" and attempted_at:
                attempted_time = datetime.strptime(
                    attempted_at, "%Y-%m-%d %H:%M:%S"
                )
                if now < attempted_time + timedelta(
                    hours=config["follow_up_reappear_hours"]
                ):
                    continue

            missed.append({
                "id": mask_resident_id(resident_id),
                "risk": risk,
                "elapsed": elapsed
            })

    con.close()
    return missed


def check_missed():
    missed = get_missed_checkins()

    print("\n--------------- MISSED CHECK-INS ---------------")

    if not missed:
        print("No missed check-ins found.")
        return

    for item in missed:
        print(
            f"Resident: {item['id']} | "
            f"Risk: {item['risk']} | "
            f"Overdue: {item['elapsed']} minutes"
        )


# ---------------- PRIORITY CALCULATION ----------------

def calculate_priority(risk, elapsed):
    weights = {
        "HIGH": 3,
        "MEDIUM": 2,
        "LOW": 1
    }

    score = weights[risk] * (1 + elapsed // 30)

    if risk == "HIGH" or elapsed >= 120:
        return score, "URGENT"

    elif score >= 4 or elapsed >= 60:
        return score, "HIGH"

    else:
        return score, "MEDIUM"


# ---------------- FOLLOW-UP LIST ----------------

def generate_followup():
    missed = get_missed_checkins()

    print("\n========== PRIORITY FOLLOW-UP LIST ==========")
    print(
        "Score formula: risk_weight × "
        "(1 + floor(overdue_minutes / 30)); "
        "weights: HIGH=3, MEDIUM=2, LOW=1."
    )

    if not missed:
        print("No follow-up required.")
        return

    followups = []

    for item in missed:
        score, priority = calculate_priority(
            item["risk"], item["elapsed"]
        )

        followups.append({
            **item,
            "score": score,
            "priority": priority
        })

    priority_order = {
        "URGENT": 1,
        "HIGH": 2,
        "MEDIUM": 3
    }

    followups.sort(
        key=lambda x: (
            priority_order[x["priority"]],
            -x["score"],
            -x["elapsed"]
        )
    )

    print(
        f"{'ID':<12} {'RISK':<10} {'OVERDUE':<12} "
        f"{'SCORE (FORMULA)':<30} {'PRIORITY':<10}"
    )

    print("-" * 80)

    for item in followups:
        weight = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}[item["risk"]]
        formula = (
            f"{weight} x (1 + floor({item['elapsed']} / 30)) "
            f"= {item['score']}"
        )
        print(
            f"{item['id']:<12} "
            f"{item['risk']:<10} "
            f"{item['elapsed']} min{'':<6} "
            f"{formula:<30} "
            f"{item['priority']:<10}"
        )

    print("\nFollow-up list generated successfully.")


# ---------------- UPDATE CONTACT STATUS ----------------

def update_contact_status():
    resident_id = input("Enter Resident ID: ").strip().upper()

    status = input(
        "Enter contact status "
        "(PENDING/FOLLOW-UP ATTEMPTED/RESOLVED): "
    ).strip().upper()

    if status == "CONTACTED":
        status = "FOLLOW-UP ATTEMPTED"

    if status not in ["PENDING", "FOLLOW-UP ATTEMPTED", "RESOLVED"]:
        print("Invalid contact status.")
        return

    con = connect_db()
    cur = con.cursor()

    if status == "FOLLOW-UP ATTEMPTED":
        cur.execute("""
            UPDATE residents
            SET contact_status=?, follow_up_attempted_at=?
            WHERE resident_id=?
        """, (
            status,
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            resident_id
        ))
    else:
        cur.execute("""
            UPDATE residents
            SET contact_status=?, follow_up_attempted_at=NULL
            WHERE resident_id=?
        """, (status, resident_id))

    if cur.rowcount == 0:
        print("Unknown resident.")
    else:
        print("Contact status updated successfully.")

    con.commit()
    con.close()


# ---------------- CHECK-IN HISTORY ----------------

def view_history():
    con = connect_db()
    cur = con.cursor()

    cur.execute("""
        SELECT event_id, resident_id, event_time, status
        FROM checkin_events
        ORDER BY event_time DESC
    """)

    rows = cur.fetchall()

    print("\n--------------- CHECK-IN HISTORY ---------------")

    if not rows:
        print("No check-in events found.")

    for row in rows:
        print(
            f"Event: {mask_resident_id(row[0])} | "
            f"Resident: {mask_resident_id(row[1])} | "
            f"Time: {row[2]} | Status: {row[3]}"
        )

    con.close()


# ---------------- MAIN MENU ----------------

def main():
    create_tables()

    while True:
        print("\n==============================================")
        print("   ELDERLY WELFARE MONITORING SYSTEM")
        print("==============================================")

        print("1. Register Resident")
        print("2. View Residents")
        print("3. Record Check-in Event")
        print("4. Check Missed Check-ins")
        print("5. Generate Priority Follow-up List")
        print("6. Update Contact Status")
        print("7. View Check-in History")
        print("8. Exit")

        choice = input("\nEnter your choice: ").strip()

        if choice == "1":
            register_resident()

        elif choice == "2":
            view_residents()

        elif choice == "3":
            record_checkin()

        elif choice == "4":
            check_missed()

        elif choice == "5":
            generate_followup()

        elif choice == "6":
            update_contact_status()

        elif choice == "7":
            view_history()

        elif choice == "8":
            print("Thank you for using the system!")
            break

        else:
            print("Invalid choice. Please try again.")


if __name__ == "__main__":
    main()
