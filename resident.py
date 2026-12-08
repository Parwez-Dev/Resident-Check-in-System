from datetime import datetime, timedelta

RISK_RANK = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}
residents = {}


def add_resident(res_id, expected_time, risk="LOW"):
    residents[res_id] = {
        "expected": expected_time,
        "risk": risk,
        "status": "PENDING",
        "checked_in_at": None,
    }


def check_in(res_id, event_time):
    if res_id not in residents:
        return f"Ignored: Unknown resident {res_id}"
    r = residents[res_id]
    if r["checked_in_at"]:
        return f"Ignored: Duplicate check-in for {res_id}"

    r["checked_in_at"] = event_time
    if not r["expected"]:
        r["status"] = "CHECKED_IN_UNSCHEDULED"
    elif event_time > r["expected"] + timedelta(minutes=15):
        r["status"] = "LATE"
    else:
        r["status"] = "ON_TIME"
    return f"{res_id}: {r['status']}"


def get_followup_list(now):
    flagged = []
    for res_id, r in residents.items():
        if r["expected"] and not r["checked_in_at"] and now > r["expected"] + timedelta(minutes=15):
            r["status"] = "MISSED"
            mins_late = int((now - r["expected"]).total_seconds() // 60)
            flagged.append({"id": res_id, "risk": r["risk"], "mins_overdue": mins_late})

    return sorted(flagged, key=lambda x: (RISK_RANK[x["risk"]], x["mins_overdue"]), reverse=True)


t0 = datetime(2026, 12, 8, 9, 0)
add_resident("R1", t0, "HIGH")
add_resident("R2", t0 - timedelta(minutes=30), "MEDIUM")
add_resident("R3", t0, "LOW")
add_resident("R4", None, "HIGH")

now = datetime(2026, 12, 8, 9, 45)
print(check_in("R3", datetime(2026, 12, 8, 9, 10)))
print(check_in("R3", datetime(2026, 12, 8, 9, 12)))
print(check_in("R9", now))

print("Follow-up List:", get_followup_list(now))

