"""
Program-management reports: cost report, contingency, risk register scoring, handovers between primes,
safety, quality and commissioning. Plain arithmetic on the program's records; every figure can be traced to a file.

Cost report (per building and package)
  current budget   original budget + approved budget transfers (contingency draws move money into packages)
  committed        signed contracts + approved change orders; owner costs committed
  spent to date    work in place billed (contract items and change orders, first copy of each bill) + owner costs spent.
                   Reimbursables (per diem, T&M) sit outside the fixed contract sums and are checked under cost-plus.
  pending changes  change orders submitted but not approved (counted in full: the cautious view)
  likely trends    early warnings not yet change orders, weighted by probability
  forecast (EAC)   committed + pending changes + likely trends + owner costs still to commit
  variance         current budget - forecast; negative = forecast over budget
Contingency: original - used (draws) - earmarked (pending + likely trends) = free.
"""
from pathlib import Path

import numpy as np
import pandas as pd

DATA_DATE = pd.Timestamp("2026-08-31")
FILES = ["cost_budget", "owner_costs", "trends", "contingency_log", "risks", "handovers", "safety", "inspections", "punch_list",
         "commissioning"]


def load(folder):
    folder = Path(folder)
    if not (folder / "cost_budget.csv").exists():
        return None
    return {f: pd.read_csv(folder / f"{f}.csv") for f in FILES if (folder / f"{f}.csv").exists()}


def cost_report(t, pm):
    """One row per building and package (construction by prime, owner costs, contingency)."""
    po = t["purchase_orders"][["po_id", "project_id", "prime_id"]]
    pol = t["po_lines"].merge(po, on="po_id")
    pol["scheduled_value"] = pd.to_numeric(pol.scheduled_value, errors="coerce")
    co = t["change_orders"].copy()
    co["co_amount"] = pd.to_numeric(co.co_amount, errors="coerce")
    inv = t["invoices"].sort_values("invoice_id")
    inv = inv[~inv.duplicated(["po_id", "invoice_number"], keep="first")]
    ln = t["invoice_lines"].copy()
    ln["amount"] = pd.to_numeric(ln.amount, errors="coerce")
    ln = ln[ln.line_type.isin(["SOV", "CO"])].merge(inv[["invoice_id", "project_id", "prime_id"]], on="invoice_id")
    billed = ln.groupby(["project_id", "prime_id"]).amount.sum()  # work in place; reimbursables are reported separately
    committed = pol.groupby(["project_id", "prime_id"]).scheduled_value.sum()
    pending = co[co.status == "PENDING"].groupby(["project_id", "prime_id"]).co_amount.sum()
    trends = pm["trends"].assign(likely=lambda d: d.amount * d.probability)
    trade_prime = {"Civil": "PRM-C", "Electrical": "PRM-E", "Mechanical": "PRM-M"}
    trends["prime_id"] = trends.trade.map(trade_prime)
    tr = trends.groupby(["project_id", "prime_id"]).likely.sum()
    cb = pm["cost_budget"]
    used = pm["contingency_log"].groupby("project_id").amount.sum()
    rows = []
    for r in cb.itertuples():
        if r.category == "Construction":
            k = (r.project_id, r.prime_id)
            transfer = co[(co.project_id == r.project_id) & (co.prime_id == r.prime_id) & (co.status == "APPROVED")].co_amount.sum()
            cur = r.original_budget + transfer
            com, spent, pen, lik = committed.get(k, 0), billed.get(k, 0), pending.get(k, 0), tr.get(k, 0)
            eac = com + pen + lik
        elif r.category == "Owner costs":
            o = pm["owner_costs"]
            o = o[(o.project_id == r.project_id) & (o.description == r.description)].iloc[0]
            over = max(0.0, o.committed - o.budget)
            cur, com, spent, pen, lik = r.original_budget + over, o.committed, o.spent, 0.0, 0.0
            eac = max(o.committed, o.budget)
        else:  # contingency: what is left after draws; the forecast keeps nothing in reserve
            cur = r.original_budget - used.get(r.project_id, 0)
            com = spent = pen = lik = 0.0
            eac = 0.0
        rows.append({"project_id": r.project_id, "cost_code": r.cost_code, "package": r.description, "category": r.category,
                     "original_budget": r.original_budget, "current_budget": cur, "committed": com, "spent": spent,
                     "pending_changes": pen, "likely_trends": lik, "forecast": eac, "variance": cur - eac})
    return pd.DataFrame(rows)


def contingency(pm, rep):
    """Per building: original, used, earmarked (pending changes + likely trends), free."""
    cb = pm["cost_budget"]
    orig = cb[cb.category == "Contingency"].set_index("project_id").original_budget
    used = pm["contingency_log"].groupby("project_id").amount.sum().reindex(orig.index).fillna(0)
    ear = rep[rep.category == "Construction"].groupby("project_id")[["pending_changes", "likely_trends"]].sum().sum(axis=1)
    out = pd.DataFrame({"original": orig, "used": used, "earmarked": ear.reindex(orig.index).fillna(0)})
    out["free"] = out.original - out.used - out.earmarked
    return out.reset_index()


def risk_scores(risks):
    r = risks.copy()
    r["probability"] = r.likelihood.map({1: 0.05, 2: 0.15, 3: 0.35, 4: 0.6, 5: 0.85})
    r["impact_level"] = pd.cut(r.impact_cost, [-1, 100_000, 250_000, 500_000, 1_000_000, np.inf], labels=[1, 2, 3, 4, 5]).astype(int)
    r["score"] = r.likelihood * r.impact_level
    r["exposure"] = (r.probability * r.impact_cost).round(0)
    r["rating"] = np.where(r.score >= 15, "High", np.where(r.score >= 8, "Medium", "Low"))
    r["overdue"] = (pd.to_datetime(r.due) < DATA_DATE) & r.status.ne("Closed")
    return r.sort_values(["status", "exposure"], ascending=[True, False])


def handovers(pm):
    h = pm["handovers"].copy()
    h["planned"], h["forecast"] = pd.to_datetime(h.planned), pd.to_datetime(h.forecast)
    h["days_late"] = (h.forecast - h.planned).dt.days
    done = h.actual.notna() & (h.actual.astype(str) != "")
    h["status"] = np.where(done, np.where(h.days_late > 3, "Done late", "Done"),
                           np.where(h.days_late > 7, "Late", np.where(h.days_late > 0, "At risk", "On track")))
    return h


def safety(pm):
    s = pm["safety"].copy()
    g = s.groupby(["project_id", "prime_id"]).agg(hours=("hours_worked", "sum"), recordable=("recordable", "sum"),
                                                 lost_time=("lost_time", "sum"), near_miss=("near_miss", "sum")).reset_index()
    g["trir"] = (g.recordable * 200_000 / g.hours).round(2)
    g["ltir"] = (g.lost_time * 200_000 / g.hours).round(2)
    m = s.groupby("period").agg(hours=("hours_worked", "sum"), recordable=("recordable", "sum")).reset_index()
    m["trir_12m"] = (m.recordable.cumsum() * 200_000 / m.hours.cumsum()).round(2)
    return g, m


def quality(pm):
    q = pm["inspections"].groupby(["project_id", "prime_id"]).agg(inspections=("inspections", "sum"), passed=("passed_first_time", "sum"),
                                                                  ncr_opened=("ncr_opened", "sum"), ncr_closed=("ncr_closed", "sum")).reset_index()
    q["first_time_pass"] = (100 * q.passed / q.inspections).round(1)
    q["ncr_open"] = (q.ncr_opened - q.ncr_closed).clip(lower=0)
    return q


def punch(pm):
    p = pm["punch_list"].copy()
    p["age"] = (DATA_DATE - pd.to_datetime(p.opened)).dt.days
    return p


def commissioning(pm):
    c = pm["commissioning"].copy()
    c["pct"] = (100 * c.complete / c.planned_tests).round(0)
    return c


def reimbursables(t):
    inv = t["invoices"].sort_values("invoice_id")
    inv = inv[~inv.duplicated(["po_id", "invoice_number"], keep="first")]
    ln = t["invoice_lines"].copy()
    ln["amount"] = pd.to_numeric(ln.amount, errors="coerce")
    ln = ln[ln.line_type.isin(["PER_DIEM", "TM"])].merge(inv[["invoice_id", "project_id"]], on="invoice_id")
    return ln.pivot_table(index="project_id", columns="line_type", values="amount", aggfunc="sum").fillna(0)


# ---------------------------------------------------------------- earned value (EVM)
def earned_value(tables, gates, controls):
    """Earned value per building and month, from the program's own records:
      BAC  budget at completion = contract value (contract items + approved change orders)
      PV   planned value  = baseline planned % complete × BAC
      EV   earned value   = verified work in place at contract prices (quantities × rates; lump sums × verified %)
      AC   actual cost    = billed for that work (contract items and change orders, duplicates removed)
    CPI = EV/AC, SPI = EV/PV, CV = EV-AC, SV = EV-PV, EAC = BAC/CPI, TCPI = (BAC-EV)/(BAC-AC), VAC = BAC-EAC.
    On an owner's program 'actual cost' is what the contractors billed, not their internal cost."""
    import manager as M
    prog = M.progress_by_period(tables, gates, controls)
    if prog is None or not len(prog) or prog.planned_pct.isna().all():
        return None
    e = prog.rename(columns={"committed": "bac", "verified": "ev", "billed": "ac"})
    e["pv"] = e.planned_pct / 100 * e.bac
    e = e.dropna(subset=["ev", "ac"])
    e["cpi"] = e.ev / e.ac.replace(0, np.nan)
    e["spi"] = e.ev / e.pv.replace(0, np.nan)
    e["cv"], e["sv"] = e.ev - e.ac, e.ev - e.pv
    e["eac_cpi"] = e.bac / e.cpi
    e["eac_cpi_spi"] = e.ac + (e.bac - e.ev) / (e.cpi * e.spi)
    e["vac"] = e.bac - e.eac_cpi
    e["tcpi"] = (e.bac - e.ev) / (e.bac - e.ac).replace(0, np.nan)
    return e.sort_values(["project_id", "period"]).reset_index(drop=True)


def evm_status(cpi, spi):
    if pd.isna(cpi) or pd.isna(spi):
        return "No data"
    if cpi >= 0.98 and spi >= 0.95:
        return "On track"
    if cpi < 0.95 or spi < 0.90:
        return "Act now"
    return "Watch"
