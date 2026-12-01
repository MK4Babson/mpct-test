"""
Site readiness and field-data checks. Independent field evidence is set against the bills (a four-way match):
  DRONE_QTY_SHORT          earthwork or base course billed beyond what the drone survey measured (beyond its accuracy)
  BIM_QTY_EXCEEDED         an item billed beyond the quantity in the design model (Revit schedule export)
  GPS_EQUIPMENT_DAYS       equipment days billed beyond the days GPS shows the unit inside the site geofence
  GPS_DELIVERY_UNCONFIRMED a delivery recorded as received with no GPS arrival at the site gate
Readiness:
  READINESS_LATE           a due-diligence or readiness item forecast after the date the schedule needs it
  UTILITY_LATE             power, water or fiber ready after it is needed
  UTILITY_CAPACITY_SHORT   less capacity secured than the building needs
  CLASH_BLOCKS_WORK        high-severity design clashes still open on work under way or starting within 45 days
Every finding is a recommendation for a person to decide.
"""
from pathlib import Path

import numpy as np
import pandas as pd

DATA_DATE = pd.Timestamp("2026-08-31")
FILES = ["site_readiness", "utilities", "drone_surveys", "bim_quantities", "gps_equipment", "gps_deliveries", "bim_clashes",
         "rfis", "candidate_sites", "field_truth"]
LABEL = {
    "DRONE_QTY_SHORT": "billed beyond the drone-measured quantity",
    "BIM_QTY_EXCEEDED": "billed beyond the design-model quantity",
    "GPS_EQUIPMENT_DAYS": "equipment days billed beyond GPS days on site",
    "GPS_DELIVERY_UNCONFIRMED": "delivery with no GPS arrival at the site",
    "READINESS_LATE": "readiness item late for the schedule",
    "UTILITY_LATE": "utility ready after it is needed",
    "UTILITY_CAPACITY_SHORT": "utility capacity short of need",
    "CLASH_BLOCKS_WORK": "open design clashes block upcoming work",
}
ACTION = {
    "DRONE_QTY_SHORT": "Pay to the surveyed quantity; ask the contractor to reconcile with the next survey.",
    "BIM_QTY_EXCEEDED": "Ask whether the design changed; quantities beyond the model need an approved change order.",
    "GPS_EQUIPMENT_DAYS": "Pay for the GPS-confirmed days; ask for daily logs for the rest.",
    "GPS_DELIVERY_UNCONFIRMED": "Check the signed delivery ticket and gate log before paying for the material.",
    "READINESS_LATE": "Escalate with the owner of the item; resequence the dependent work or add float.",
    "UTILITY_LATE": "Escalate with the utility; plan temporary power or water, or resequence commissioning.",
    "UTILITY_CAPACITY_SHORT": "Secure the remaining capacity or phase the building's load.",
    "CLASH_BLOCKS_WORK": "Hold a coordination session with both trades and the designer before the work starts.",
}
SEVERITY = {"DRONE_QTY_SHORT": "HOLD", "GPS_EQUIPMENT_DAYS": "HOLD"}


def load(folder):
    folder = Path(folder)
    if not (folder / "site_readiness.csv").exists():
        return None
    return {f: pd.read_csv(folder / f"{f}.csv") for f in FILES if (folder / f"{f}.csv").exists()}


def _row(ref, rule, amount, detail, project_id, prime_id=None, period=None, invoice_id=None):
    return {"invoice_id": invoice_id or ref, "line_no": None, "rule": rule, "severity": SEVERITY.get(rule, "REVIEW"),
            "detail": detail, "amount_at_risk": round(float(amount or 0), 2), "prime_id": prime_id, "period": period,
            "project_id": project_id, "ref": ref, "source": "Field data"}


def _cum_billed(t):
    inv, lines = t["invoices"], t["invoice_lines"].copy()
    lines["qty"] = pd.to_numeric(lines.qty, errors="coerce")
    x = lines[lines.line_type == "SOV"].merge(inv[["invoice_id", "po_id", "period", "project_id", "prime_id", "invoice_number"]],
                                               on="invoice_id")
    x = x.sort_values("invoice_id")
    x = x[~x.duplicated(["po_id", "invoice_number", "ref_id"], keep="first")]
    per = x.groupby(["po_id", "ref_id", "period"]).agg(qty=("qty", "sum"), invoice_id=("invoice_id", "first"),
                                                      prime_id=("prime_id", "first"), project_id=("project_id", "first")).reset_index()
    per["cum"] = per.groupby(["po_id", "ref_id"]).qty.cumsum()
    return per


def checks(t, fd):
    if fd is None:
        return pd.DataFrame()
    out = []
    per = _cum_billed(t)
    pol = t["po_lines"].copy()
    rate = pd.to_numeric(pol.set_index(["po_id", "item_code"]).contract_unit_rate, errors="coerce")
    rate = rate[~rate.index.duplicated()]
    # drone
    d = fd["drone_surveys"].merge(per, left_on=["po_id", "item_code", "period"], right_on=["po_id", "ref_id", "period"],
                                  suffixes=("", "_b"))
    for r in d.itertuples():
        allow = r.measured_cum_qty * (1 + r.accuracy_pct / 100)
        if r.cum > allow:
            gap = r.cum - allow
            out.append(_row(f"{r.po_id}|{r.item_code}|{r.period}", "DRONE_QTY_SHORT", gap * rate.get((r.po_id, r.item_code), 0),
                            f"{r.item_code}: billed {r.cum:,.0f} to date; drone survey on {r.survey_date} measured {r.measured_cum_qty:,.0f} "
                            f"(±{r.accuracy_pct:.0f}%).", r.project_id, r.prime_id, r.period, r.invoice_id))
    # BIM
    last = per.sort_values("period").groupby(["po_id", "ref_id"]).tail(1)
    b = fd["bim_quantities"].merge(last, left_on=["po_id", "item_code"], right_on=["po_id", "ref_id"], suffixes=("", "_b"))
    for r in b.itertuples():
        if r.cum > r.model_qty * 1.01:
            out.append(_row(f"{r.po_id}|{r.item_code}", "BIM_QTY_EXCEEDED", (r.cum - r.model_qty) * rate.get((r.po_id, r.item_code), 0),
                            f"{r.item_code}: billed {r.cum:,.0f} to date; the design model ({r.model_version}) has {r.model_qty:,.0f}.",
                            r.project_id, r.prime_id, r.period, r.invoice_id))
    # GPS equipment
    for r in fd["gps_equipment"].itertuples():
        gap = r.days_billed - r.days_on_site_gps
        if gap > 1:
            out.append(_row(f"{r.unit_id}|{r.period}", "GPS_EQUIPMENT_DAYS", gap * r.day_rate,
                            f"{r.equipment} ({r.unit_id}): {r.days_billed} days billed, {r.days_on_site_gps} days inside the site geofence.",
                            r.project_id, r.prime_id, r.period))
    # GPS deliveries
    items = names = None
    try:
        it = pd.read_csv(Path(__file__).resolve().parents[1] / "data" / "scm" / "items.csv").set_index("item_id")
        items, names = it.unit_cost_usd, it.name
    except OSError:
        pass
    g = fd["gps_deliveries"]
    for r in g[g.gps_arrival.isna() | (g.gps_arrival.astype(str).str.strip() == "")].itertuples():
        val = r.qty_delivered * float(items.get(r.item_id, 0)) if items is not None else 0
        nm = names.get(r.item_id, r.item_id) if names is not None else r.item_id
        out.append(_row(r.delivery_ref, "GPS_DELIVERY_UNCONFIRMED", val, f"{r.qty_delivered:,.0f} × {nm} ({r.delivery_ref}) recorded as "
                        f"received on {r.recorded_date}; no GPS arrival at the {r.geofence.lower()}.", r.project_id))
    # readiness
    rd = fd["site_readiness"]
    for r in rd[pd.to_datetime(rd.forecast) > pd.to_datetime(rd.needed_by)].itertuples():
        slip = (pd.Timestamp(r.forecast) - pd.Timestamp(r.needed_by)).days
        out.append(_row(f"{r.project_id}|{r.item}", "READINESS_LATE", 0, f"{r.item}: forecast {r.forecast}, needed by {r.needed_by} "
                        f"for task {r.gates_task} ({slip} days late). Owner: {r.owner}.", r.project_id))
    u = fd["utilities"]
    for r in u.itertuples():
        if pd.Timestamp(r.ready_date) > pd.Timestamp(r.needed_date):
            out.append(_row(f"{r.project_id}|{r.utility}", "UTILITY_LATE", 0, f"{r.utility} from {r.provider}: ready {r.ready_date}, "
                            f"needed {r.needed_date}.", r.project_id))
        if r.secured < r.needed:
            out.append(_row(f"{r.project_id}|{r.utility}", "UTILITY_CAPACITY_SHORT", 0, f"{r.utility}: {r.secured:g} {r.unit} secured "
                            f"of {r.needed:g} needed.", r.project_id))
    # clashes blocking work starting soon
    cl = fd["bim_clashes"]
    win = None
    try:
        win = pd.read_csv(Path(__file__).resolve().parents[1] / "data" / "scm" / "baseline_windows.csv",
                          parse_dates=["bl_start", "bl_finish"]).set_index(["project_id", "task_id"])
    except OSError:
        pass
    op = cl[(cl.status == "Open") & (cl.severity == "High")]
    for (p, task), g2 in op.groupby(["project_id", "blocks_task"]):
        if win is None or (p, task) not in win.index:
            continue
        start, finish = win.loc[(p, task), "bl_start"], win.loc[(p, task), "bl_finish"]
        if start <= DATA_DATE + pd.Timedelta(days=45) and finish >= DATA_DATE - pd.Timedelta(days=30):  # allow for slip
            when = "under way" if start <= DATA_DATE else f"starting {start:%d %b %Y}"
            out.append(_row(f"{p}|{task}", "CLASH_BLOCKS_WORK", 0, f"{len(g2)} high-severity clash{'es' if len(g2) != 1 else ''} open on task {task} ({when}).", p))
    return pd.DataFrame(out)


def accuracy(found, fd):
    if fd is None or "field_truth" not in fd or found.empty:
        return pd.DataFrame()
    truth = fd["field_truth"]
    f = set(zip(found.ref.astype(str), found.rule))
    tr = set(zip(truth.ref.astype(str), truth.check))
    rows = []
    for rule in sorted({r for _, r in tr | f}):
        d, t_ = {x for x in f if x[1] == rule}, {x for x in tr if x[1] == rule}
        rows.append({"check": LABEL.get(rule, rule), "planted": len(t_), "caught": len(d & t_), "missed": len(t_ - d),
                     "found_not_planted": len(d - t_)})
    return pd.DataFrame(rows)


def site_scores(cs, weights):
    """Score candidate sites 0-100 on weighted, normalised criteria. Higher is better on every criterion after flipping."""
    better_high = {"power_available_mw": True, "months_to_energize": False, "water_acre_ft": True, "fiber_km": False,
                   "land_cost_per_acre": False, "flood_zone_pct": False, "permit_months": False}
    s = pd.DataFrame(index=cs.index)
    for c, hi in better_high.items():
        x = cs[c].astype(float)
        n = (x - x.min()) / (x.max() - x.min()) if x.max() > x.min() else x * 0 + 1
        s[c] = n if hi else 1 - n
    w = pd.Series(weights, dtype=float).reindex(s.columns).fillna(0)
    score = 100 * (s * w).sum(axis=1) / max(w.sum(), 1e-9)
    bonus = np.where(cs.tax_abatement.eq("Yes"), 3, 0)
    out = cs.assign(score=(score + bonus).clip(upper=100).round(1))
    out["dealbreaker"] = np.where(out.months_to_energize > 36, "Power later than 36 months",
                                  np.where(out.flood_zone_pct > 10, "More than 10% in a flood zone", ""))
    return out.sort_values(["dealbreaker", "score"], ascending=[True, False])
