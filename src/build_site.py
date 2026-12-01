"""
Build the site readiness and field-data layer for the West Texas program (fictional, with an answer key).

  site_readiness.csv   due-diligence and readiness items per building, the schedule task each one gates
  utilities.csv        power, water and fiber per building: capacity needed vs secured, ready date vs needed date
  drone_surveys.csv    drone-measured cumulative quantities for earthwork and base course
  bim_quantities.csv   design-model quantities (Revit schedule export) per contract item
  gps_equipment.csv    equipment days billed vs days on site from GPS geofence
  gps_deliveries.csv   GPS arrival confirmation for material deliveries
  bim_clashes.csv      open and closed design clashes, by trade pair and the task they block
  rfis.csv             requests for information to the designers, open days and the task they block
  candidate_sites.csv  candidate sites for the next campus, with due-diligence criteria
  field_truth.csv      planted errors (answer key)
Run: python src/build_site.py
"""
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW, SCM = ROOT / "data" / "raw", ROOT / "data" / "scm"
rng = np.random.default_rng(2026)


def main():
    proj = pd.read_csv(RAW / "projects.csv")
    win = pd.read_csv(SCM / "baseline_windows.csv", parse_dates=["bl_start", "bl_finish"])
    inv = pd.read_csv(RAW / "invoices.csv", dtype=str)
    lines = pd.read_csv(RAW / "invoice_lines.csv")
    pol = pd.read_csv(RAW / "po_lines.csv")
    truth = []
    start = win.groupby("project_id").bl_start.min()
    need = win.set_index(["project_id", "task_id"]).bl_start

    # ---------------- readiness checklist ----------------
    items = [("Land and zoning", "A01", "Real estate", -120), ("Geotechnical survey", "A05", "Site engineering", -90),
             ("Environmental review", "A01", "Environmental", -60), ("Stormwater permit (SWPPP)", "A01", "Environmental", -20),
             ("Building permit", "A07", "Permitting", -30), ("Road access and haul route", "A02", "Site engineering", -15),
             ("Construction power (temporary)", "A01", "Utilities", -10), ("Utility interconnection agreement", "A25", "Utilities", -150),
             ("Substation and feeder", "A25", "Utilities", -30), ("Permanent water connection", "A19", "Utilities", -20),
             ("Fiber route and conduit", "A26", "Utilities", -40)]
    rows = []
    for p in proj.project_id:
        for area, task, owner, lead in items:
            nd = need[(p, task)].normalize()
            planned = nd + pd.Timedelta(days=lead)
            status, fc = "Complete", planned
            if task in ("A25", "A19", "A26", "A07") and nd > pd.Timestamp("2026-08-31"):
                status, fc = "In progress", planned + pd.Timedelta(days=int(rng.integers(-10, 12)))
            rows.append({"project_id": p, "item": area, "owner": owner, "gates_task": task, "needed_by": nd.date(),
                         "planned": planned.date(), "forecast": fc.date(), "status": status})
    rd = pd.DataFrame(rows)
    for p, item, slip in [("WTX-C1", "Substation and feeder", 54), ("WTX-B2", "Utility interconnection agreement", 38),
                          ("WTX-C2", "Permanent water connection", 21), ("WTX-C2", "Fiber route and conduit", 12)]:
        i = rd[(rd.project_id == p) & (rd.item == item)].index[0]
        rd.at[i, "forecast"] = (pd.Timestamp(rd.at[i, "needed_by"]) + pd.Timedelta(days=slip)).date()
        rd.at[i, "status"] = "At risk"
        truth.append({"ref": f"{p}|{item}", "check": "READINESS_LATE", "amount": slip})
    rd.to_csv(RAW / "site_readiness.csv", index=False)

    # ---------------- utilities ----------------
    ut = []
    for r in proj.itertuples():
        mw = round(60 * r.scale, 1)
        ut += [{"project_id": r.project_id, "utility": "Power", "provider": "Permian Electric Coop (fictional)", "unit": "MW",
                "needed": mw, "secured": mw, "queue_position": int(rng.integers(3, 40)),
                "ready_date": (need[(r.project_id, "A25")] - pd.Timedelta(days=25)).date(), "needed_date": need[(r.project_id, "A25")].date()},
               {"project_id": r.project_id, "utility": "Water", "provider": "Llano Estacado Water District (fictional)", "unit": "acre-ft/yr",
                "needed": round(140 * r.scale), "secured": round(140 * r.scale), "queue_position": np.nan,
                "ready_date": (need[(r.project_id, "A19")] - pd.Timedelta(days=15)).date(), "needed_date": need[(r.project_id, "A19")].date()},
               {"project_id": r.project_id, "utility": "Fiber", "provider": "Caprock Fiber (fictional)", "unit": "Gbps",
                "needed": 400, "secured": 400, "queue_position": np.nan,
                "ready_date": (need[(r.project_id, "A26")] - pd.Timedelta(days=30)).date(), "needed_date": need[(r.project_id, "A26")].date()}]
    ut = pd.DataFrame(ut)
    i = ut[(ut.project_id == "WTX-C1") & (ut.utility == "Power")].index[0]
    ut.at[i, "ready_date"] = (pd.Timestamp(ut.at[i, "needed_date"]) + pd.Timedelta(days=54)).date()
    truth.append({"ref": "WTX-C1|Power", "check": "UTILITY_LATE", "amount": 54})
    i = ut[(ut.project_id == "WTX-B2") & (ut.utility == "Power")].index[0]
    ut.at[i, "secured"] = round(ut.at[i, "needed"] * 0.75, 1)
    truth.append({"ref": "WTX-B2|Power", "check": "UTILITY_CAPACITY_SHORT", "amount": 0})
    i = ut[(ut.project_id == "WTX-C2") & (ut.utility == "Water")].index[0]
    ut.at[i, "secured"] = round(ut.at[i, "needed"] * 0.8)
    truth.append({"ref": "WTX-C2|Water", "check": "UTILITY_CAPACITY_SHORT", "amount": 0})
    ut.to_csv(RAW / "utilities.csv", index=False)

    # ---------------- cumulative billed quantities ----------------
    x = lines.merge(inv[["invoice_id", "po_id", "period", "project_id"]], on="invoice_id")
    dup = inv.sort_values("invoice_id").duplicated(["po_id", "invoice_number"])
    x = x[~x.invoice_id.isin(inv.sort_values("invoice_id")[dup].invoice_id)]
    cum = x[x.line_type == "SOV"].groupby(["project_id", "po_id", "ref_id", "period"]).qty.sum().groupby(level=[0, 1, 2]).cumsum().reset_index()

    # ---------------- drone surveys (earthwork + base course) ----------------
    gr = pd.read_csv(RAW / "goods_receipts.csv")
    gr = gr[gr.item_code.isin(["C-301", "C-304"])].merge(pol[["po_id"]].drop_duplicates(), on="po_id")
    ver = gr.groupby(["po_id", "item_code", "period"]).verified_qty.sum().groupby(level=[0, 1]).cumsum().rename("ver")
    dr = cum[cum.ref_id.isin(["C-301", "C-304"])].copy()
    dr["ver"] = [ver.get((a, b, c), np.nan) for a, b, c in zip(dr.po_id, dr.ref_id, dr.period)]
    dr["ver"] = dr.ver.fillna(dr.qty)
    dr["measured_cum_qty"] = (dr.ver * rng.uniform(0.99, 1.01, len(dr))).round(0)
    dr = dr.drop(columns=["ver"])
    dr["survey_date"] = pd.to_datetime(dr.period) + pd.offsets.MonthEnd(0) - pd.Timedelta(days=2)
    dr["accuracy_pct"] = 2.0
    dr = dr.rename(columns={"ref_id": "item_code"}).drop(columns=["qty"])
    for i in rng.choice(dr[dr.period >= "2026-03"].index, 4, replace=False):
        dr.at[i, "measured_cum_qty"] = round(dr.at[i, "measured_cum_qty"] * float(rng.uniform(0.88, 0.93)))
        truth.append({"ref": f"{dr.at[i, 'po_id']}|{dr.at[i, 'item_code']}|{dr.at[i, 'period']}", "check": "DRONE_QTY_SHORT", "amount": 0})
    dr["method"] = "Drone photogrammetry (RTK), surface compared with the pre-construction survey"
    dr.to_csv(RAW / "drone_surveys.csv", index=False)

    # ---------------- BIM quantities ----------------
    bim_items = ["E-101", "E-102", "E-103", "M-201", "M-202", "M-206"]
    last = cum[cum.ref_id.isin(bim_items)].sort_values("period").groupby(["project_id", "po_id", "ref_id"]).tail(1)
    cq = pol.set_index(["po_id", "item_code"]).contract_qty
    bm = []
    for r in last.itertuples():
        c = float(cq.get((r.po_id, r.ref_id), r.qty))
        bm.append({"project_id": r.project_id, "po_id": r.po_id, "item_code": r.ref_id,
                   "model_qty": round(max(c * float(rng.uniform(0.98, 1.04)), r.qty * 1.02)), "model_version": "IFC export v14, 2026-08-28"})
    bm = pd.DataFrame(bm)
    lq = last.set_index(["po_id", "ref_id"]).qty
    for i in rng.choice(bm.index, 4, replace=False):
        bq = float(lq.get((bm.at[i, "po_id"], bm.at[i, "item_code"])))
        bm.at[i, "model_qty"] = round(bq * float(rng.uniform(0.86, 0.92)))
        truth.append({"ref": f"{bm.at[i, 'po_id']}|{bm.at[i, 'item_code']}", "check": "BIM_QTY_EXCEEDED", "amount": 0})
    bm.to_csv(RAW / "bim_quantities.csv", index=False)

    # ---------------- GPS: equipment days ----------------
    eq = []
    kinds = [("Crawler crane 300 t", "PRM-C", 4200), ("Hydraulic excavator", "PRM-C", 1450), ("Telehandler", "PRM-M", 520),
             ("Aerial lift", "PRM-E", 380), ("Rental generator 500 kW", "PRM-E", 610)]
    for p in proj.project_id:
        for per in sorted(inv[inv.project_id == p].period.unique())[-4:]:
            for name, prime, rate in kinds:
                billed = int(rng.integers(14, 23))
                eq.append({"project_id": p, "prime_id": prime, "equipment": name, "unit_id": f"{name[:3].upper()}-{p[-2:]}",
                           "period": per, "days_billed": billed, "days_on_site_gps": billed - int(rng.integers(0, 2)),
                           "day_rate": rate})
    eq = pd.DataFrame(eq)
    for i in rng.choice(eq.index, 5, replace=False):
        eq.at[i, "days_on_site_gps"] = eq.at[i, "days_billed"] - int(rng.integers(4, 8))
        truth.append({"ref": f"{eq.at[i, 'unit_id']}|{eq.at[i, 'period']}", "check": "GPS_EQUIPMENT_DAYS", "amount": 0})
    eq.to_csv(RAW / "gps_equipment.csv", index=False)

    # ---------------- GPS: deliveries ----------------
    dl = pd.read_csv(SCM / "deliveries.csv")
    dl = dl[dl.delivered_date.notna()].copy()
    dl["delivery_ref"] = [f"DLV-{i + 1:04d}" for i in range(len(dl))]
    g = pd.DataFrame({"delivery_ref": dl.delivery_ref, "po_id": dl.po_id, "project_id": dl.project_id, "item_id": dl.item_id,
                      "qty_delivered": dl.qty_delivered, "recorded_date": pd.to_datetime(dl.delivered_date).dt.date,
                      "gps_arrival": (pd.to_datetime(dl.delivered_date) - pd.to_timedelta(rng.integers(1, 6, len(dl)), "h")).dt.strftime("%Y-%m-%d %H:%M"),
                      "geofence": np.where(dl.project_id.isna(), "Odessa hub gate", "Site gate")})
    g["project_id"] = g.project_id.fillna("HUB")
    for i in rng.choice(g.index, 4, replace=False):
        g.at[i, "gps_arrival"] = ""
        truth.append({"ref": g.at[i, "delivery_ref"], "check": "GPS_DELIVERY_UNCONFIRMED", "amount": 0})
    g.to_csv(RAW / "gps_deliveries.csv", index=False)

    # ---------------- BIM clashes and RFIs ----------------
    pairs = [("Electrical", "Mechanical", "A10", "Cable tray runs through chilled-water pipe route"),
             ("Mechanical", "Structural", "A22", "Duct main hits a roof beam"),
             ("Electrical", "Structural", "A12", "Busway hanger lands on a beam splice"),
             ("Mechanical", "Electrical", "A20", "Pipe rack crosses the busway corridor"),
             ("Civil", "Electrical", "A04", "Duct bank crosses the storm drain"),
             ("Mechanical", "Mechanical", "A21", "Coolant pipe and condensate drain at the same elevation")]
    cl, rf = [], []
    for p in proj.project_id:
        for k in range(int(rng.integers(10, 18))):
            a, b, task, desc = pairs[int(rng.integers(0, len(pairs)))]
            opened = min(start[p] + pd.Timedelta(days=int(rng.integers(30, 240))), pd.Timestamp("2026-08-28"))
            closed = opened + pd.Timedelta(days=int(rng.integers(5, 40)))
            st = "Closed" if closed < pd.Timestamp("2026-08-31") else "Open"
            cl.append({"project_id": p, "clash_id": f"CL-{p[-2:]}-{k + 1:03d}", "trade_a": a, "trade_b": b, "description": desc,
                       "location": f"Hall {'AB'[k % 2]}, grid {chr(67 + k % 6)}-{1 + k % 9}", "blocks_task": task,
                       "severity": ["High", "Medium", "Low"][int(rng.integers(0, 3))], "opened": opened.date(),
                       "closed": closed.date() if st == "Closed" else "", "status": st})
        for k in range(int(rng.integers(6, 12))):
            task = ["A10", "A20", "A22", "A14", "A23", "A26"][int(rng.integers(0, 6))]
            sent = min(start[p] + pd.Timedelta(days=int(rng.integers(40, 235))), pd.Timestamp("2026-08-30") - pd.Timedelta(days=int(rng.integers(0, 20))))
            ans = sent + pd.Timedelta(days=int(rng.integers(3, 25)))
            rf.append({"project_id": p, "rfi_id": f"RFI-{p[-2:]}-{k + 1:03d}", "from_trade": ["Electrical", "Mechanical", "Civil"][k % 3],
                       "subject": ["Conflicting elevations on sheet E-401", "Missing anchor detail for chiller pad",
                                   "Cable size differs between schedule and single-line", "Duct size change after design update",
                                   "Grounding detail at transformer pad"][k % 5],
                       "blocks_task": task, "sent": sent.date(), "due": (sent + pd.Timedelta(days=7)).date(),
                       "answered": ans.date() if ans < pd.Timestamp("2026-08-31") else ""})
    cl = pd.DataFrame(cl)
    for p, task in [("WTX-C1", "A20"), ("WTX-C1", "A22"), ("WTX-B2", "A12")]:
        for k in range(3):
            cl.loc[len(cl)] = {"project_id": p, "clash_id": f"CL-{p[-2:]}-9{k}{task[-1]}", "trade_a": "Mechanical", "trade_b": "Electrical",
                               "description": "Unresolved routing conflict in the next work area", "location": f"Hall B, grid E-{k + 2}",
                               "blocks_task": task, "severity": "High", "opened": pd.Timestamp("2026-08-10").date(), "closed": "", "status": "Open"}
        truth.append({"ref": f"{p}|{task}", "check": "CLASH_BLOCKS_WORK", "amount": 0})
    cl.to_csv(RAW / "bim_clashes.csv", index=False)
    pd.DataFrame(rf).to_csv(RAW / "rfis.csv", index=False)

    # ---------------- candidate sites for the next campus ----------------
    names = ["Big Spring North", "Lamesa East", "Andrews Flats", "Snyder Ridge", "Seminole South", "Post Junction",
             "Brownfield West", "Levelland Crossroads"]
    cs = pd.DataFrame({
        "site": [n + " (fictional)" for n in names],
        "county": ["Howard", "Dawson", "Andrews", "Scurry", "Gaines", "Garza", "Terry", "Hockley"],
        "latitude": [32.29, 32.74, 32.32, 32.72, 32.68, 33.19, 33.18, 33.59],
        "longitude": [-101.47, -101.95, -102.55, -100.92, -102.65, -101.38, -102.27, -102.38],
        "power_available_mw": [300, 180, 420, 240, 150, 260, 200, 320],
        "months_to_energize": [30, 22, 40, 26, 18, 34, 24, 28],
        "water_acre_ft": [900, 600, 400, 1100, 750, 500, 850, 650],
        "fiber_km": [4, 12, 25, 6, 18, 9, 14, 7],
        "land_cost_per_acre": [5200, 3100, 2600, 4800, 2900, 3600, 3300, 4100],
        "flood_zone_pct": [2, 0, 1, 8, 0, 12, 3, 1],
        "permit_months": [8, 6, 10, 7, 5, 9, 6, 7],
        "tax_abatement": ["Yes", "Yes", "No", "Yes", "No", "Yes", "Yes", "No"],
    })
    cs.to_csv(RAW / "candidate_sites.csv", index=False)

    pd.DataFrame(truth).to_csv(RAW / "field_truth.csv", index=False)
    print(f"readiness {len(rd)} · utilities {len(ut)} · drone {len(dr)} · bim {len(bm)} · gps equip {len(eq)} · gps deliveries {len(g)} · "
          f"clashes {len(cl)} · rfis {len(rf)} · sites {len(cs)} · planted {len(truth)}")


if __name__ == "__main__":
    main()
