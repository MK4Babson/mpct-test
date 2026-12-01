"""
Build the program-management layer for the West Texas program (fictional).

  cost_budget.csv      budget lines per building: construction packages, owner costs, contingency
  owner_costs.csv      owner-side costs (design and BIM, owner's rep, utility fees, permits): budget, committed, spent
  trends.csv           potential changes not yet change orders (early warnings), with probability
  contingency_log.csv  every draw on contingency, with reason and approval
  risks.csv            risk register seed: owner, likelihood, impact in dollars and days, response, due date
  handovers.csv        handovers between prime contractors, tied to the schedule tasks on both sides
  safety.csv           monthly hours worked, recordable and lost-time incidents, near misses, by building and contractor
  inspections.csv      monthly quality inspections and first-time pass, open non-conformance reports
  punch_list.csv       punch-list items by trade, priority and age
  commissioning.csv    commissioning tests by system and level (L1-L5), planned vs complete
Run: python src/build_pm.py
"""
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW, SCM = ROOT / "data" / "raw", ROOT / "data" / "scm"
DATA_DATE = pd.Timestamp("2026-08-31")
rng = np.random.default_rng(31)


def main():
    proj = pd.read_csv(RAW / "projects.csv")
    pc = pd.read_csv(RAW / "project_controls.csv").set_index("project_id")
    po = pd.read_csv(RAW / "purchase_orders.csv")
    pol = pd.read_csv(RAW / "po_lines.csv").merge(po[["po_id", "project_id", "prime_id"]], on="po_id")
    co = pd.read_csv(RAW / "change_orders.csv")
    win = pd.read_csv(SCM / "baseline_windows.csv", parse_dates=["bl_start", "bl_finish"]).set_index(["project_id", "task_id"])
    names = dict(zip(proj.project_id, proj.short_name))
    pname = {"PRM-C": "Civil", "PRM-E": "Electrical", "PRM-M": "Mechanical"}

    # ---------------- budget lines, owner costs, contingency ----------------
    bud, own, log = [], [], []
    for p in proj.project_id:
        B = float(pc.approved_budget[p])
        for prime in ("PRM-C", "PRM-M", "PRM-E"):
            orig = pol[(pol.project_id == p) & (pol.prime_id == prime) & (pol.line_source == "CONTRACT")].scheduled_value.sum()
            bud.append({"project_id": p, "cost_code": f"{p}-{pname[prime][:4].upper()}", "description": f"{pname[prime]} prime contract",
                        "category": "Construction", "prime_id": prime, "original_budget": round(orig, 2)})
        owner_lines = [("Design, BIM and VDC", 0.012), ("Owner's representative (ORPM)", 0.008), ("Utility interconnection fees", 0.006),
                       ("Permits and inspections", 0.002), ("Testing and commissioning agent", 0.003)]
        for desc, share in owner_lines:
            b = round(B * share, 2)
            done = min(1.0, max(0.2, (DATA_DATE - pd.Timestamp(pc.planned_start[p])).days / max(1, (pd.Timestamp(pc.planned_finish[p]) - pd.Timestamp(pc.planned_start[p])).days)))
            committed = round(b * float(rng.uniform(0.9, 1.06)), 2)
            own.append({"project_id": p, "description": desc, "budget": b, "committed": committed,
                        "spent": round(committed * done * float(rng.uniform(0.85, 1.0)), 2)})
            bud.append({"project_id": p, "cost_code": f"{p}-OWN-{len(own):02d}", "description": desc, "category": "Owner costs",
                        "prime_id": "", "original_budget": b})
        cont = round(B - sum(x["original_budget"] for x in bud if x["project_id"] == p), 2)
        bud.append({"project_id": p, "cost_code": f"{p}-CONT", "description": "Owner contingency", "category": "Contingency",
                    "prime_id": "", "original_budget": cont})
        for r in co[(co.project_id == p) & (co.status == "APPROVED")].sort_values("approval_period").itertuples():
            log.append({"project_id": p, "date": pd.Period(r.approval_period, "M").end_time.date(), "amount": round(r.co_amount, 2),
                        "reason": f"Change order {r.co_id}: {r.description}", "approved_by": "Program director", "reference": r.co_id})
        over = [o for o in own if o["project_id"] == p and o["committed"] > o["budget"]]
        for o in over:
            log.append({"project_id": p, "date": (DATA_DATE - pd.Timedelta(days=int(rng.integers(10, 90)))).date(),
                        "amount": round(o["committed"] - o["budget"], 2), "reason": f"Owner cost overrun: {o['description']}",
                        "approved_by": "Program director", "reference": "Budget transfer"})
    pd.DataFrame(bud).to_csv(RAW / "cost_budget.csv", index=False)
    pd.DataFrame(own).to_csv(RAW / "owner_costs.csv", index=False)
    pd.DataFrame(log).sort_values(["project_id", "date"]).to_csv(RAW / "contingency_log.csv", index=False)

    # ---------------- trends (early warnings) ----------------
    tr = [
        ("WTX-C1", "Acceleration to recover the late substation", "Electrical", 620000, 0.6, "Substation forecast 54 days late"),
        ("WTX-C1", "Temporary generators until permanent power", "Electrical", 280000, 0.7, "Bridge power for commissioning"),
        ("WTX-B2", "Phased energization while power capacity is short", "Electrical", 410000, 0.5, "Only 75% of power secured"),
        ("WTX-B2", "Generator expediting premium", "Electrical", 190000, 0.8, "Generator arriving after need date"),
        ("WTX-C2", "Rock excavation beyond the geotechnical baseline", "Civil", 340000, 0.4, "Hard caliche found in grid E"),
        ("WTX-C2", "Water hauling until permanent connection", "Civil", 95000, 0.6, "Water connection 21 days late"),
        ("WTX-A1", "Copper price escalation on remaining cable", "Electrical", 150000, 0.5, "Escalation clause on MV cable"),
        ("WTX-B1", "Additional fire-stopping after inspection", "Mechanical", 120000, 0.7, "Inspector comments on penetrations"),
        ("WTX-A2", "Extended general conditions (2 weeks)", "Civil", 160000, 0.3, "Possible delay to substantial completion"),
    ]
    pd.DataFrame([{"project_id": p, "trend": t, "trade": tr_, "amount": a, "probability": pr, "basis": b,
                   "raised": (DATA_DATE - pd.Timedelta(days=int(rng.integers(5, 60)))).date()} for p, t, tr_, a, pr, b in tr]
                 ).to_csv(RAW / "trends.csv", index=False)

    # ---------------- risk register ----------------
    rk = [
        ("WTX-C1", "Substation not energized in time for commissioning", "Utility", "Utility equipment lead time", "Commissioning and handover slip",
         4, 900000, 45, "Utilities lead", "Mitigate", "Weekly call with the utility; plan temporary generators for testing", 14, "Open"),
        ("WTX-B2", "Power capacity short of building demand", "Utility", "Interconnection agreement for 75% of load", "Cannot run all halls",
         3, 1200000, 30, "Program director", "Mitigate", "Negotiate a capacity amendment; phase hall energization", 21, "Open"),
        ("WTX-B2", "Generators arrive after the need date", "Supply", "Factory slot slipped", "Late energization", 4, 350000, 20,
         "Procurement lead", "Mitigate", "Pay the expediting premium; resequence load-bank tests", -2, "Open"),
        ("WTX-C1", "Electrical crew shortage", "Labor", "Tight West Texas labor market", "Slower electrical install", 3, 450000, 15,
         "Electrical prime PM", "Mitigate", "Add a second shift; bring travelling crews with per diem", 10, "Open"),
        ("WTX-C2", "Rock in remaining excavation", "Site", "Geotech borings missed a caliche layer", "Cost and two weeks of delay",
         3, 340000, 14, "Civil prime PM", "Accept", "Track as trend; confirm with additional borings", -4, "Open"),
        ("WTX-C2", "Late permanent water connection", "Utility", "District main extension behind schedule", "Chillers cannot be filled",
         3, 95000, 21, "Utilities lead", "Mitigate", "Water hauling for fill and flush", 10, "Open"),
        ("ALL", "Copper and steel price escalation", "Market", "Commodity prices rising", "Escalation claims on remaining work",
         3, 500000, 0, "Cost manager", "Transfer", "Lock remaining cable quantities at today's price", 30, "Watching"),
        ("ALL", "Severe weather (hail, high wind)", "Site", "West Texas storm season", "Lost days and roof damage", 2, 250000, 10,
         "Site manager", "Mitigate", "Weather windows in the lookahead; secure roofing before storm season", 45, "Watching"),
        ("WTX-C1", "Design clashes on chilled-water piping", "Design", "Late design change in Hall B", "Rework and delay",
         4, 220000, 12, "VDC / BIM lead", "Mitigate", "Daily clash sessions until cleared", 5, "Open"),
        ("WTX-A1", "Duplicate or inflated billing", "Commercial", "High monthly billing volume", "Overpayment", 2, 400000, 0,
         "Commercial manager", "Mitigate", "Bill checks before payment; lien waivers", 30, "Watching"),
        ("WTX-A2", "Switchgear factory test failure", "Supply", "New supplier for the lineup", "Re-test and late delivery", 2, 300000, 25,
         "Procurement lead", "Avoid", "Witness the factory test; second-source spare breakers", 0, "Closed"),
    ]
    rows = []
    for k, (p, title, cat, cause, cons, like, cost, days, owner, resp, action, due, st) in enumerate(rk, 1):
        rows.append({"risk_id": f"R-{k:03d}", "project_id": p, "title": title, "category": cat, "cause": cause, "consequence": cons,
                     "likelihood": like, "impact_cost": cost, "impact_days": days, "owner": owner, "response": resp, "action": action,
                     "due": (DATA_DATE + pd.Timedelta(days=due)).date(), "status": st,
                     "raised": (DATA_DATE - pd.Timedelta(days=int(rng.integers(15, 150)))).date()})
    pd.DataFrame(rows).to_csv(RAW / "risks.csv", index=False)

    # ---------------- handovers between primes ----------------
    hand = [("Foundations and slab released for steel", "Civil", "Shell contractor", "A05", "A07"),
            ("Duct banks complete for conduit", "Civil", "Electrical", "A04", "A09"),
            ("Building dried in; rooms released for MEP", "Shell contractor", "Electrical and Mechanical", "A07", "A10"),
            ("Equipment yard pads ready", "Civil", "Electrical and Mechanical", "A08", "A14"),
            ("Permanent power energized for start-up", "Electrical", "Mechanical and Commissioning", "A25", "A26"),
            ("Cooling systems ready for functional tests", "Mechanical", "Commissioning", "A23", "A26"),
            ("Data halls released for IT fit-out", "Commissioning", "Owner IT", "A27", "A28")]
    slips = {("WTX-C1", "A08"): 24, ("WTX-B2", "A25"): 18, ("WTX-C2", "A04"): 12, ("WTX-C1", "A25"): 35}
    hv = []
    for p in proj.project_id:
        for desc, frm, to, ft, tt in hand:
            planned = win.loc[(p, ft), "bl_finish"].normalize()
            slip = slips.get((p, ft), int(rng.integers(-3, 5)))
            forecast = planned + pd.Timedelta(days=slip)
            done = forecast <= DATA_DATE
            hv.append({"project_id": p, "handover": desc, "from_party": frm, "to_party": to, "from_task": ft, "to_task": tt,
                       "planned": planned.date(), "forecast": forecast.date(), "actual": forecast.date() if done else "",
                       "accepted_by_receiver": "Yes" if done else "",
                       "criteria": {"A05": "Slab cured; anchor bolts surveyed", "A04": "Duct banks proofed and mandrelled",
                                    "A07": "Roof watertight; temporary conditioning on", "A08": "Pads cured; embeds surveyed",
                                    "A25": "Utility energized; switchgear tested", "A23": "Pre-functional checklists signed",
                                    "A27": "L5 integrated test passed"}[ft]})
    pd.DataFrame(hv).to_csv(RAW / "handovers.csv", index=False)

    # ---------------- safety, quality, punch list, commissioning ----------------
    sf, qi = [], []
    periods = pd.period_range("2026-01", "2026-08", freq="M")
    for r in proj.itertuples():
        for per in periods:
            if per.start_time < pd.Timestamp(r.start):
                continue
            for prime in ("PRM-C", "PRM-M", "PRM-E"):
                crew = {"PRM-C": 80, "PRM-M": 70, "PRM-E": 90}[prime] * r.scale
                hours = round(crew * 10 * 22 * float(rng.uniform(0.85, 1.1)))
                rate = 0.0000025 if not (r.project_id == "WTX-C1" and prime == "PRM-E" and per >= pd.Period("2026-06")) else 0.000012
                rec = int(rng.poisson(hours * rate))
                if r.project_id == "WTX-C1" and prime == "PRM-E" and per >= pd.Period("2026-06"):
                    rec = max(rec, 1)
                sf.append({"project_id": r.project_id, "prime_id": prime, "period": str(per), "hours_worked": hours, "recordable": rec,
                           "lost_time": int(rec > 0 and rng.random() < 0.3), "near_miss": int(rng.poisson(3)),
                           "observations": int(rng.poisson(40))})
                ins = int(rng.integers(30, 70))
                fp = 0.93 if not (prime == "PRM-M" and r.project_id in ("WTX-B1", "WTX-C1")) else 0.78
                qi.append({"project_id": r.project_id, "prime_id": prime, "period": str(per), "inspections": ins,
                           "passed_first_time": int(round(ins * min(0.99, fp + float(rng.uniform(-0.04, 0.04))))),
                           "ncr_opened": int(rng.poisson(1.2)), "ncr_closed": int(rng.poisson(1.0))})
    pd.DataFrame(sf).to_csv(RAW / "safety.csv", index=False)
    pd.DataFrame(qi).to_csv(RAW / "inspections.csv", index=False)

    pl = []
    for p, n in [("WTX-A1", 140), ("WTX-A2", 120), ("WTX-B1", 95), ("WTX-B2", 40)]:
        for k in range(n):
            trade = ["Electrical", "Mechanical", "Civil", "Fire protection", "Architectural"][int(rng.choice(5, p=[.34, .3, .12, .1, .14]))]
            opened = DATA_DATE - pd.Timedelta(days=int(rng.integers(1, 60)))
            closed = opened + pd.Timedelta(days=int(rng.integers(2, 30)))
            pl.append({"project_id": p, "item_id": f"P-{p[-2:]}-{k + 1:04d}", "trade": trade, "priority": str(rng.choice(["A", "B", "C"], p=[.2, .5, .3])),
                       "description": {"Electrical": "Missing panel labels", "Mechanical": "Valve tag missing",
                                       "Civil": "Curb damage at gate", "Fire protection": "Sprinkler escutcheon missing",
                                       "Architectural": "Door hardware adjustment"}[trade],
                       "opened": opened.date(), "closed": closed.date() if closed <= DATA_DATE else "",
                       "status": "Closed" if closed <= DATA_DATE else "Open"})
    pd.DataFrame(pl).to_csv(RAW / "punch_list.csv", index=False)

    cx = []
    prog = {"WTX-A1": .92, "WTX-A2": .9, "WTX-B1": .8, "WTX-B2": .55, "WTX-C1": .35, "WTX-C2": .1}
    for p, g in prog.items():
        for sys_, n in [("Electrical", 220), ("Mechanical", 180), ("Controls (BMS/EPMS)", 140), ("Fire and life safety", 60)]:
            for lvl, lag in [("L1 factory tests", 0.0), ("L2 delivered and installed", 0.05), ("L3 pre-functional", 0.18),
                             ("L4 functional", 0.35), ("L5 integrated systems test", 0.6)]:
                share = max(0.0, min(1.0, (g - lag) / (1 - lag))) if g > lag else 0.0
                if p == "WTX-C1" and sys_ == "Electrical" and lvl.startswith("L3"):
                    share *= 0.5
                cx.append({"project_id": p, "system": sys_, "level": lvl, "planned_tests": n, "complete": int(round(n * share)),
                           "failed_retest": int(round(n * share * float(rng.uniform(0.02, 0.08))))})
    pd.DataFrame(cx).to_csv(RAW / "commissioning.csv", index=False)
    print("budget lines", len(bud), "· contingency draws", len(log), "· trends", len(tr), "· risks", len(rows),
          "· handovers", len(hv), "· safety rows", len(sf), "· punch items", len(pl), "· cx rows", len(cx))


if __name__ == "__main__":
    main()
