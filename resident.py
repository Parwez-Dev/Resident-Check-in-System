import json
from datetime import datetime, timedelta


class WelfareSystem:
    def __init__(self, config_path="config.json"):
        with open(config_path, "r") as f:
            cfg = json.load(f)
        self.grace_periods = cfg["grace_periods_minutes"]
        self.risk_weights = cfg["risk_weights"]
        self.cooldown = timedelta(hours=cfg["followup_cooldown_hours"])
        self.residents = {}

    def _mask_id(self, res_id):
        if len(res_id) <= 2:
            return "***" + res_id
        return f"{res_id[:2]}***{res_id[-2:]}"

    def add_resident(self, res_id, expected_time, risk="LOW", contact_info="N/A"):
        risk = risk.upper()
        self.residents[res_id] = {
            "expected": expected_time,
            "risk": risk,
            "contact_info": contact_info,
            "status": "PENDING",
            "checked_in_at": None,
            "last_attempted_at": None,
        }

    def check_in(self, res_id, event_time):
        if res_id not in self.residents:
            return f"Ignored: Unknown resident {self._mask_id(res_id)}"

        r = self.residents[res_id]
        if r["checked_in_at"]:
            return f"Ignored: Duplicate check-in for {self._mask_id(res_id)}"

        r["checked_in_at"] = event_time
        if not r["expected"]:
            r["status"] = "CHECKED_IN_UNSCHEDULED"
        else:
            grace = timedelta(minutes=self.grace_periods[r["risk"]])
            r["status"] = "LATE" if event_time > r["expected"] + grace else "ON_TIME"

        return f"{self._mask_id(res_id)}: {r['status']}"

    def log_followup_attempt(self, res_id, attempt_time):
        if res_id in self.residents and not self.residents[res_id]["checked_in_at"]:
            self.residents[res_id]["status"] = "FOLLOWUP_ATTEMPTED"
            self.residents[res_id]["last_attempted_at"] = attempt_time

    def get_followup_list(self, now):
        flagged = []

        for res_id, r in self.residents.items():
            if not r["expected"] or r["checked_in_at"]:
                continue

            grace = timedelta(minutes=self.grace_periods[r["risk"]])
            if now <= r["expected"] + grace:
                continue

            mins_overdue = int((now - r["expected"]).total_seconds() // 60)
            weight = self.risk_weights[r["risk"]]

            # Check if resident was recently contacted and is still within cooldown
            if r["status"] == "FOLLOWUP_ATTEMPTED" and r["last_attempted_at"]:
                time_since_attempt = now - r["last_attempted_at"]
                if time_since_attempt < self.cooldown:
                    # Drop priority during cooldown (multiply score by 0.1)
                    score = round(((weight * 10) + mins_overdue) * 0.1, 1)
                    formula = f"(({weight} * 10) + {mins_overdue}) * 0.1 [Cooldown]"
                    status = "FOLLOWUP_ATTEMPTED"
                else:
                    # Re-escalate to full priority after cooldown expires
                    score = (weight * 10) + mins_overdue
                    formula = f"({weight} * 10) + {mins_overdue} [Re-escalated]"
                    status = "MISSED (UNRESOLVED)"
            else:
                r["status"] = "MISSED"
                score = (weight * 10) + mins_overdue
                formula = f"({weight} * 10) + {mins_overdue}"
                status = "MISSED"

            flagged.append({
                "masked_id": self._mask_id(res_id),
                "risk": r["risk"],
                "status": status,
                "mins_overdue": mins_overdue,
                "priority_score": score,
                "score_formula": formula,
            })

        return sorted(flagged, key=lambda x: x["priority_score"], reverse=True)


# --- Test Run ---
if __name__ == "__main__":
    sys = WelfareSystem("config.json")
    t0 = datetime(2026, 12, 8, 9, 0)

    sys.add_resident("R-10042", t0, "HIGH", contact_info="555-0199 / Apt 4B")
    sys.add_resident("R-10088", t0, "HIGH", contact_info="555-0144 / Apt 2A")
    sys.add_resident("R-10015", t0, "LOW", contact_info="555-0122 / Apt 1C")

    # 09:30 AM -> Both HIGH risk residents exceed 10-min grace; LOW risk (60-min grace) does not
    t_930 = datetime(2026, 12, 8, 9, 30)
    sys.log_followup_attempt("R-10042", t_930)  # Staff calls R-10042 at 09:30

    print("--- At 10:15 AM (R-10042 is in 2-hour cooldown; R-10015 just passed 60m grace) ---")
    for item in sys.get_followup_list(datetime(2026, 12, 8, 10, 15)):
        print(item)

    print("\n--- At 11:45 AM (2+ hours passed -> R-10042 re-escalates) ---")
    for item in sys.get_followup_list(datetime(2026, 12, 8, 11, 45)):
        print(item)
