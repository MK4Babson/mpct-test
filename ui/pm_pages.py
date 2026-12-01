"""Program-management pages: 6-week lookahead, cost report, risk register, handovers between primes,
safety / quality / commissioning."""
import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

import decisions as D
import field as F
import pm as P
from insights import money
from schedule import DATACENTER
from ui.cost_pages import hero, howto
from ui.theme import SERIES

TASK = {t[0]: t[1] for t in DATACENTER}
PRIME = {"PRM-C": "Civil", "PRM-E": "Electrical", "PRM-M": "Mechanical"}
ICON = {"Ready": "🟢 Ready", "At risk": "🟠 At risk", "Blocked": "🔴 Blocked", "Done": "✅ Done", "Done late": "✅ Done late",
        "On track": "🟢 On track", "Late": "🔴 Late"}


@st.cache_data(show_spinner=False)
def _pm(folder):
    return P.load(folder) if folder else None


def pm_ctx(ctx):
    return _pm(str(ctx.data_folder)) if getattr(ctx, "data_folder", None) else None


def _none(ctx):
    st.info("This program has no program-management records loaded yet (budget lines, risks, handovers, safety). "
            "Switch to the West Texas program to see this page.")


def _names(ctx):
    return {**ctx.labels, "ALL": "All buildings", "HUB": "Odessa hub"}


# ---------------------------------------------------------------- 6-week lookahead
EQ_TASK = {"switchgear": "A14", "generator": "A17", "chiller": "A19", "transformer": "A25", "ups": "A15", "crah": "A23", "cdu": "A24"}


def lookahead_tasks(ctx, pmd):
    """Tasks under way or starting in the next 42 days, each with its list of constraints and a status."""
    names = _names(ctx)
    dd = P.DATA_DATE
    win = pd.read_csv(ctx.data_folder.parent / "scm" / "baseline_windows.csv", parse_dates=["bl_start", "bl_finish"]) \
        if (ctx.data_folder.parent / "scm" / "baseline_windows.csv").exists() else None
    if win is None:
        return None
    tasks = win[(win.bl_start <= dd + pd.Timedelta(days=42)) & (win.bl_finish >= dd - pd.Timedelta(days=30))].copy()
    cons = {k: [] for k in zip(tasks.project_id, tasks.task_id)}
    hard = set()

    def add(k, text, is_hard):
        if k in cons:
            cons[k].append(text)
            if is_hard:
                hard.add(k)

    # handovers into the task
    h = P.handovers(pmd)
    for r in h[h.status.isin(["Late", "At risk"])].itertuples():
        add((r.project_id, r.to_task), f"Handover from {r.from_party}: “{r.handover}” forecast {r.forecast:%d %b %Y} "
            f"({r.days_late} day{'s' if r.days_late != 1 else ''} late)", r.status == "Late")
    # site readiness and clashes / RFIs
    fd = F.load(ctx.data_folder) if getattr(ctx, "data_folder", None) else None
    if fd is not None:
        rd = fd["site_readiness"]
        for r in rd[pd.to_datetime(rd.forecast) > pd.to_datetime(rd.needed_by)].itertuples():
            add((r.project_id, r.gates_task), f"{r.item} forecast {r.forecast}, needed {r.needed_by} ({r.owner})", True)
        cl = fd["bim_clashes"]
        for (p, t_), g in cl[(cl.status == "Open") & (cl.severity == "High")].groupby(["project_id", "blocks_task"]):
            add((p, t_), f"{len(g)} high-severity design clash{'es' if len(g) != 1 else ''} open", False)
        rf = fd["rfis"]
        for (p, t_), g in rf[rf.answered.isna() | (rf.answered.astype(str) == "")].groupby(["project_id", "blocks_task"]):
            add((p, t_), f"{len(g)} RFI{'s' if len(g) != 1 else ''} unanswered", False)
    # material and long-lead equipment (from the supply model)
    try:
        from ui import scm_pages as SCM
        import inventory as I
        M = SCM.model(ctx)
        d = M["d"]
        la = I.lookahead(M["plan_items"], M["req"], M["bal"], d["open_pos"], M["windows"], d["locations"], dd)
        for r in la[la.status == "CONSTRAINT"].itertuples():
            add((r.project_id, r.task_id), f"Material short: {r.item} needs {r.need_6wk:,.0f} {r.unit}, short {r.shortfall:,.0f}", True)
        eq = M["eq"]
        for r in eq[eq.status.str.startswith(("LATE", "NOT ORDERED", "At risk"))].itertuples():
            task = next((v for k, v in EQ_TASK.items() if k in r.item.lower()), None)
            if task:
                add((r.project_id, task), f"Long-lead: {r.item} {r.status.lower()} (margin {r.margin_days:.0f} days)",
                    r.status.startswith(("LATE", "NOT ORDERED")))
    except Exception:  # supply model unavailable: the other checks still run
        pass
    tasks["constraints"] = [cons[(p, t_)] for p, t_ in zip(tasks.project_id, tasks.task_id)]
    tasks["status"] = ["Blocked" if (p, t_) in hard else "At risk" if c else "Ready"
                       for p, t_, c in zip(tasks.project_id, tasks.task_id, tasks.constraints)]
    tasks["building"] = tasks.project_id.map(names)
    tasks["task"] = tasks.task_id.map(TASK).fillna(tasks.task_id)
    return tasks


def lookahead_page(ctx):
    hero("This week · 6-week lookahead", "Is the work starting in the next six weeks ready?",
         "Every task under way or starting in the next 42 days, checked against everything that can stop it: material, long-lead "
         "equipment, the handover from the previous contractor, site readiness, and open design clashes or RFIs.")
    pmd = pm_ctx(ctx)
    if pmd is None:
        return _none(ctx)
    tasks = lookahead_tasks(ctx, pmd)
    if tasks is None:
        return _none(ctx)
    names, dd = _names(ctx), P.DATA_DATE
    k = st.columns(4)
    k[0].metric("Tasks in the window", len(tasks))
    k[1].metric("Blocked", int((tasks.status == "Blocked").sum()))
    k[2].metric("At risk", int((tasks.status == "At risk").sum()))
    k[3].metric("Ready", int((tasks.status == "Ready").sum()))
    pick = st.multiselect("Buildings", sorted(tasks.building.unique()), default=sorted(tasks.building.unique()))
    show = tasks[tasks.building.isin(pick)].assign(order=lambda d: d.status.map({"Blocked": 0, "At risk": 1, "Ready": 2}))
    for r in show.sort_values(["order", "bl_start"]).itertuples():
        icon = ICON[r.status].split()[0]
        when = "under way" if r.bl_start <= dd else f"starts {r.bl_start:%d %b}"
        with st.container(border=True):
            st.markdown(f"{icon} **{r.building} · {r.task}** · {when} · {r.trade}" if hasattr(r, "trade") else
                        f"{icon} **{r.building} · {r.task}** · {when}")
            if r.constraints:
                st.markdown("\n".join(f"- {c}" for c in r.constraints))
            else:
                st.caption("Material, equipment, handover, site readiness and design all clear.")
    howto("<b>How to use it:</b> run this every week with the contractors. Each blocked task gets an owner and a date to clear "
          "its constraint before the work is due to start: this is the last-planner discipline that keeps crews from standing idle.")


# ---------------------------------------------------------------- cost report
def cost_page(ctx):
    hero("This month · cost report", "Where will each building finish against its budget?",
         "Budget, committed, spent, pending changes and likely trends, giving a forecast at completion for every building and "
         "package, and what is left of the owner's contingency.")
    pmd = pm_ctx(ctx)
    if pmd is None:
        return _none(ctx)
    names = _names(ctx)
    rep = P.cost_report(ctx.tables, pmd)
    num = rep.select_dtypes("number").columns
    rep[num] = rep[num].round(0)
    rep["building"] = rep.project_id.map(names)
    tot = rep[["current_budget", "committed", "spent", "pending_changes", "likely_trends", "forecast", "variance"]].sum()
    k = st.columns(5)
    k[0].metric("Current budget", money(tot.current_budget))
    k[1].metric("Committed", money(tot.committed), f"{100 * tot.committed / tot.current_budget:.0f}% of budget", delta_color="off", delta_arrow="off")
    k[2].metric("Spent to date", money(tot.spent), f"{100 * tot.spent / tot.current_budget:.0f}% of budget", delta_color="off", delta_arrow="off")
    k[3].metric("Forecast at completion", money(tot.forecast))
    k[4].metric("Variance", money(abs(tot.variance)), "over budget" if tot.variance < 0 else "under budget",
                delta_color="inverse" if tot.variance < 0 else "normal", delta_arrow="off")
    by = rep.groupby(["project_id", "building"])[["current_budget", "committed", "spent", "pending_changes", "likely_trends", "forecast",
                                                  "variance"]].sum().reset_index().sort_values("variance")
    worst = by.iloc[0]
    if worst.variance < 0:
        cg0 = P.contingency(pmd, rep).set_index("project_id")
        left = "with no contingency left to cover it" if cg0.free[worst.project_id] < 0 else \
            f"with {money(cg0.free[worst.project_id])} of contingency still free"
        n_over = int((by.variance < 0).sum())
        st.error(f"**{worst.building}** is forecast **{money(-worst.variance)} over budget**, {left}. That needs a budget decision "
                 f"from the program director this month. {n_over} of {len(by)} buildings are forecast over budget.", icon=":material/warning:")
    st.markdown("##### By building")
    st.dataframe(by.drop(columns="project_id"), hide_index=True, width="stretch", column_config={
        "building": "Building", **{c: st.column_config.NumberColumn(lab, format="$%,.0f") for c, lab in [
            ("current_budget", "Current budget"), ("committed", "Committed"), ("spent", "Spent"), ("pending_changes", "Pending changes"),
            ("likely_trends", "Likely trends"), ("forecast", "Forecast (EAC)")]},
        "variance": st.column_config.NumberColumn("Variance (negative = over)", format="accounting")})
    c1, c2 = st.columns([1.1, 1])
    with c1:
        st.markdown("##### Contingency: used, earmarked and free")
        cg = P.contingency(pmd, rep)
        cg["building"] = cg.project_id.map(names)
        long = cg.melt(id_vars="building", value_vars=["used", "earmarked"], var_name="part", value_name="amount")
        long["k"] = long.part.map({"used": 0, "earmarked": 1})
        long["part"] = long.part.map({"used": "Used", "earmarked": "Earmarked (pending changes + likely trends)"})
        bars = alt.Chart(long).mark_bar(height=18).encode(
            y=alt.Y("building:N", title=None, sort=list(cg.sort_values("free").building)),
            x=alt.X("sum(amount):Q", title="Dollars", axis=alt.Axis(format="$.2s")),
            color=alt.Color("part:N", scale=alt.Scale(domain=["Used", "Earmarked (pending changes + likely trends)"],
                                                      range=[SERIES[0], SERIES[3]]), legend=alt.Legend(orient="top", title=None, labelLimit=320)),
            order=alt.Order("k:Q"),
            tooltip=["building", "part", alt.Tooltip("amount:Q", format="$,.0f")])
        tick = alt.Chart(cg).mark_tick(color="#1f1f1f", thickness=3, size=28).encode(
            y=alt.Y("building:N", sort=list(cg.sort_values("free").building)), x="original:Q",
            tooltip=["building", alt.Tooltip("original:Q", title="Contingency at start", format="$,.0f"),
                     alt.Tooltip("free:Q", title="Free", format="$,.0f")])
        st.altair_chart((bars + tick).properties(height=280), use_container_width=True)
        cg["status"] = np.where(cg.free < 0, "🔴 " + cg.free.abs().map(money) + " short", "🟢 " + cg.free.map(money) + " free")
        st.dataframe(cg.sort_values("free")[["building", "status"]], hide_index=True, width="stretch",
                     column_config={"building": "Building", "status": "Contingency left"})
        st.caption("Black tick = contingency the building started with. Bars past the tick mean the forecast already needs "
                   "more than that.")
    with c2:
        st.markdown("##### Likely trends (early warnings)")
        tr = pmd["trends"].assign(building=lambda d: d.project_id.map(names), likely=lambda d: d.amount * d.probability,
                                  chance=lambda d: d.probability * 100)
        st.dataframe(tr.sort_values("likely", ascending=False)[["building", "trend", "amount", "chance", "likely"]], hide_index=True,
                     width="stretch", column_config={"building": "Building", "trend": "Trend",
                                                     "amount": st.column_config.NumberColumn("If it happens", format="$%,.0f"),
                                                     "chance": st.column_config.NumberColumn("Chance", format="%.0f%%"),
                                                     "likely": st.column_config.NumberColumn("In forecast", format="$%,.0f")})
    _evm_section(ctx, names, by)
    st.markdown("##### One building, by package")
    b = st.selectbox("Building", list(by.building))
    st.dataframe(rep[rep.building == b][["package", "category", "original_budget", "current_budget", "committed", "spent", "pending_changes",
                                         "likely_trends", "forecast", "variance"]], hide_index=True, width="stretch", column_config={
        "package": "Package", "category": "Type", **{c: st.column_config.NumberColumn(lab, format="$%,.0f") for c, lab in [
            ("original_budget", "Original budget"), ("current_budget", "Current budget"), ("committed", "Committed"), ("spent", "Spent"),
            ("pending_changes", "Pending"), ("likely_trends", "Trends"), ("forecast", "Forecast")]},
        "variance": st.column_config.NumberColumn("Variance (negative = over)", format="accounting")})
    with st.expander("Contingency log (every draw)"):
        lg = pmd["contingency_log"].assign(building=lambda d: d.project_id.map(names))
        st.dataframe(lg[lg.building == b][["date", "amount", "reason", "approved_by", "reference"]], hide_index=True, width="stretch",
                     column_config={"amount": st.column_config.NumberColumn("Amount", format="$%,.0f")})
    rb = P.reimbursables(ctx.tables)
    howto("<b>How it works:</b> forecast at completion = committed + pending change orders (counted in full) + trends weighted by "
          "their chance + owner costs still to commit. Spent is work in place (contract items and change orders). "
          f"Reimbursables billed on top ({money(rb.values.sum())} of per diem and T&M so far) sit outside the fixed contract sums and "
          "are checked on the Pay applications page under cost-plus.")


@st.cache_data(show_spinner=False)
def _evm(ctx_key, _t, _g, _c):
    return P.earned_value(_t, _g, _c)


def _evm_section(ctx, names, by):
    e = _evm(ctx.source_key, ctx.tables, ctx.gates, ctx.controls)
    if e is None or not len(e):
        return
    st.markdown("##### Earned value: is the money turning into work?")
    st.caption("Three numbers per building. **Planned value**: what the baseline schedule said should be built by now. "
               "**Earned value**: what is verified as built, at contract prices. **Actual cost**: what was billed for it. "
               "On an owner's program the owner pays contract prices, so a cost index below 1 means billing is running "
               "ahead of verified work, not that the contractor is inefficient.")
    last = e.groupby("project_id").tail(1).copy()
    last["building"] = last.project_id.map(names)
    last["status"] = [P.evm_status(c, s_) for c, s_ in zip(last.cpi, last.spi)]
    fc = by.set_index("project_id").forecast
    last["eac_report"] = last.project_id.map(fc)
    tot = last[["bac", "pv", "ev", "ac"]].sum()
    k = st.columns(5)
    k[0].metric("Planned value (PV)", money(tot.pv))
    k[1].metric("Earned value (EV)", money(tot.ev), f"{100 * tot.ev / tot.bac:.0f}% of contract value", delta_color="off", delta_arrow="off")
    k[2].metric("Actual cost (AC, billed)", money(tot.ac))
    k[3].metric("Cost index (CPI)", f"{tot.ev / tot.ac:.2f}", f"billed {money(tot.ac - tot.ev)} ahead of work" if tot.ac > tot.ev
                else "work ahead of billing", delta_color="inverse" if tot.ac > tot.ev else "normal", delta_arrow="off",
                help="EV ÷ AC. 1.00 = every dollar billed is matched by verified work.")
    k[4].metric("Schedule index (SPI)", f"{tot.ev / tot.pv:.2f}", f"{money(tot.pv - tot.ev)} of planned work not yet done"
                if tot.pv > tot.ev else "ahead of plan", delta_color="inverse" if tot.pv > tot.ev else "normal", delta_arrow="off",
                help="EV ÷ PV. 1.00 = exactly as much work done as the baseline planned.")
    icon = {"On track": "🟢 On track", "Watch": "🟠 Watch", "Act now": "🔴 Act now", "No data": "No data"}
    tab = last.assign(status=last.status.map(icon), cv=(last.ev - last.ac).round(0), sv=(last.ev - last.pv).round(0)).sort_values("spi")
    st.dataframe(tab[["building", "status", "cpi", "spi", "cv", "sv", "eac_cpi", "eac_report", "tcpi"]], hide_index=True, width="stretch",
                 column_config={"building": "Building", "status": "Status",
                                "cpi": st.column_config.NumberColumn("CPI", format="%.2f", help="EV ÷ AC"),
                                "spi": st.column_config.NumberColumn("SPI", format="%.2f", help="EV ÷ PV"),
                                "cv": st.column_config.NumberColumn("Cost variance $ (EV − AC)", format="%,.0f"),
                                "sv": st.column_config.NumberColumn("Schedule variance $ (EV − PV)", format="%,.0f"),
                                "eac_cpi": st.column_config.NumberColumn("Forecast if CPI holds", format="$%,.0f",
                                                                         help="Budget at completion ÷ CPI"),
                                "eac_report": st.column_config.NumberColumn("Cost report forecast", format="$%,.0f",
                                                                            help="From commitments, pending changes and trends, above"),
                                "tcpi": st.column_config.NumberColumn("TCPI", format="%.2f",
                                                                      help="(BAC − EV) ÷ (BAC − AC): the cost index the remaining work "
                                                                           "would need to finish within the contract value")})
    worst = tab.iloc[0]
    st.markdown(f"**Reading it:** {worst.building} has the lowest schedule index ({worst.spi:.2f}): {money(worst.pv - worst.ev)} "
                f"of the work the baseline planned by now is not verified as built. "
                + " ".join(f"{r.building}'s TCPI of {r.tcpi:.2f} means the contract value left ({money(r.bac - r.ac)}) is far less "
                           f"than the work left to earn ({money(r.bac - r.ev)}): billing has run ahead and should be held back until "
                           "the work catches up." for r in tab[tab.tcpi > 1.3].sort_values("tcpi", ascending=False).head(1).itertuples())
                + " Where the two forecasts agree, the cost picture is consistent; where they differ, check the gap.")
    c1, c2 = st.columns(2)
    sel = c1.selectbox("Building for the S-curve", list(tab.building), key="evm_b")
    one = e[e.project_id == tab.set_index("building").project_id[sel]]
    long = one.melt(id_vars="period", value_vars=["pv", "ev", "ac"], var_name="m", value_name="v")
    long["m"] = long.m.map({"pv": "Planned value", "ev": "Earned value", "ac": "Actual cost (billed)"})
    dom = ["Planned value", "Earned value", "Actual cost (billed)"]
    with c1:
        st.altair_chart(alt.Chart(long).mark_line(point=alt.OverlayMarkDef(size=60), strokeWidth=2).encode(
            x=alt.X("period:O", title=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("v:Q", title="Cumulative", axis=alt.Axis(format="$.2s")),
            color=alt.Color("m:N", scale=alt.Scale(domain=dom, range=[SERIES[0], SERIES[2], SERIES[1]]),
                            legend=alt.Legend(orient="top", title=None)),
            strokeDash=alt.condition(alt.datum.m == "Planned value", alt.value([5, 4]), alt.value([1, 0])),
            tooltip=["period", "m", alt.Tooltip("v:Q", format="$,.0f")]).properties(height=280), use_container_width=True)
    with c2:
        st.markdown(" ")
        idx = one.melt(id_vars="period", value_vars=["cpi", "spi"], var_name="m", value_name="v")
        idx["m"] = idx.m.map({"cpi": "Cost index (CPI)", "spi": "Schedule index (SPI)"})
        st.altair_chart((alt.Chart(idx).mark_line(point=alt.OverlayMarkDef(size=60), strokeWidth=2).encode(
            x=alt.X("period:O", title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("v:Q", title="Index (1.00 = on plan)", scale=alt.Scale(zero=False)),
            color=alt.Color("m:N", scale=alt.Scale(range=[SERIES[1], SERIES[0]]), legend=alt.Legend(orient="top", title=None)),
            tooltip=["period", "m", alt.Tooltip("v:Q", format=".2f")])
            + alt.Chart(pd.DataFrame({"y": [1.0]})).mark_rule(strokeDash=[4, 4], color="#5e6368").encode(y="y:Q")
            ).properties(height=280), use_container_width=True)


# ---------------------------------------------------------------- risk register
def risk_page(ctx):
    hero("This week · risk register", "Which risks could hurt the program, and who is on them?",
         "Each risk has an owner, a response and a due date. The heat map shows where they sit; exposure (chance × cost) ranks them. "
         "Edit the register in place; every change is recorded.")
    pmd = pm_ctx(ctx)
    if pmd is None:
        return _none(ctx)
    names = _names(ctx)
    prog = ctx.source_key
    reg = D.risks_load(prog, pmd["risks"])
    sc = P.risk_scores(reg)
    open_ = sc[sc.status != "Closed"]
    k = st.columns(4)
    k[0].metric("Open risks", len(open_))
    k[1].metric("High rated", int((open_.rating == "High").sum()))
    k[2].metric("Total exposure", money(open_.exposure.sum()), help="Sum of chance × cost impact over open risks.")
    k[3].metric("Actions overdue", int(open_.overdue.sum()))
    c1, c2 = st.columns([1, 1.2])
    with c1:
        grid = pd.DataFrame([(l, i) for l in range(1, 6) for i in range(1, 6)], columns=["likelihood", "impact_level"])
        cnt = open_.groupby(["likelihood", "impact_level"]).size().rename("n").reset_index()
        grid = grid.merge(cnt, how="left").fillna({"n": 0})
        grid["zone"] = np.where(grid.likelihood * grid.impact_level >= 15, "High",
                                np.where(grid.likelihood * grid.impact_level >= 8, "Medium", "Low"))
        base = alt.Chart(grid).encode(x=alt.X("impact_level:O", title="Impact (1 = under $100K … 5 = over $1M)", axis=alt.Axis(labelAngle=0)),
                                      y=alt.Y("likelihood:O", title="Likelihood", sort="descending"))
        heat = base.mark_rect(stroke="#ffffff", strokeWidth=2).encode(
            color=alt.Color("zone:N", scale=alt.Scale(domain=["Low", "Medium", "High"], range=["#ceead6", "#feefc3", "#fad2cf"]),
                            legend=alt.Legend(orient="top", title=None, symbolType="square", symbolSize=200)))
        txt = base.mark_text(fontSize=16, fontWeight=600, color="#1f1f1f").encode(text=alt.Text("n:Q", format=".0f"),
                                                                                  opacity=alt.condition("datum.n > 0", alt.value(1), alt.value(0)))
        st.altair_chart((heat + txt).properties(height=300), use_container_width=True)
    with c2:
        st.markdown("##### Top risks by exposure")
        for r in open_.sort_values("exposure", ascending=False).head(5).itertuples():
            st.markdown(f"{'🔴' if r.rating == 'High' else '🟠' if r.rating == 'Medium' else '🟢'} **{r.title}** ({names.get(r.project_id, r.project_id)})  \n"
                        f"Owner: {r.owner} · {r.response.lower()}: {r.action} · due {r.due} · exposure {money(r.exposure)}"
                        + (" · **overdue**" if r.overdue else ""))
    st.markdown("##### The register")
    ed_cols = ["risk_id", "project_id", "title", "category", "likelihood", "impact_cost", "impact_days", "owner", "response", "action", "due",
               "status"]
    edited = st.data_editor(reg[ed_cols], hide_index=True, width="stretch", num_rows="dynamic", key=f"risk_ed_{prog}", column_config={
        "risk_id": st.column_config.TextColumn("ID", disabled=True), "project_id": st.column_config.SelectboxColumn(
            "Building", options=list(ctx.labels) + ["ALL"]), "title": "Risk",
        "category": st.column_config.SelectboxColumn("Category", options=["Utility", "Supply", "Labor", "Site", "Market", "Design",
                                                                           "Commercial", "Safety", "Schedule"]),
        "likelihood": st.column_config.NumberColumn("Likelihood 1-5", min_value=1, max_value=5, step=1),
        "impact_cost": st.column_config.NumberColumn("Cost impact", format="$%,.0f"),
        "impact_days": st.column_config.NumberColumn("Days", step=1),
        "owner": "Owner", "response": st.column_config.SelectboxColumn("Response", options=["Mitigate", "Accept", "Transfer", "Avoid"]),
        "action": "Action", "due": "Due", "status": st.column_config.SelectboxColumn("Status", options=["Open", "Watching", "Closed"])})
    c1, c2 = st.columns([2, 1])
    who = c1.text_input("Your name and role (recorded with every change)", key="risk_user")
    if c2.button("Save changes", type="primary"):
        try:
            n = D.risks_save(prog, edited, who)
            st.success(f"Saved {n} change{'s' if n != 1 else ''}.")
            st.rerun()
        except ValueError as e:
            st.error(str(e))
    with st.expander("Change history"):
        st.dataframe(D.risk_history(prog), hide_index=True, width="stretch")


# ---------------------------------------------------------------- handovers between primes
def handover_page(ctx):
    hero("This week · handovers between contractors", "Is each contractor handing over on time to the next?",
         "On a multi-prime program, the risk sits in the handovers: civil releasing pads to electrical, the shell releasing rooms to "
         "mechanical, electrical energizing power for commissioning. Each one is tied to the tasks on both sides.")
    pmd = pm_ctx(ctx)
    if pmd is None:
        return _none(ctx)
    names = _names(ctx)
    h = P.handovers(pmd)
    h["building"] = h.project_id.map(names)
    k = st.columns(4)
    k[0].metric("Handovers", len(h))
    k[1].metric("Late", int((h.status == "Late").sum()))
    k[2].metric("At risk", int((h.status == "At risk").sum()))
    k[3].metric("Done", int(h.status.str.startswith("Done").sum()))
    late = h[h.status.isin(["Late", "At risk"])].sort_values("days_late", ascending=False)
    if len(late):
        st.markdown("##### Late or at risk")
        for r in late.itertuples():
            st.markdown(f"{ICON[r.status].split()[0]} **{r.building} · {r.handover}**: {r.from_party} → {r.to_party}, planned "
                        f"{r.planned:%d %b %Y}, forecast {r.forecast:%d %b %Y} (**{r.days_late} day{'s' if r.days_late != 1 else ''} late**). Holds up *{TASK.get(r.to_task, r.to_task)}*. "
                        f"Acceptance: {r.criteria}.")
    st.markdown("##### Every handover, by building")
    grid = h.pivot_table(index="handover", columns="building", values="status", aggfunc="first").reindex(h.handover.drop_duplicates())
    st.dataframe(grid.apply(lambda c: c.map(ICON)), width="stretch")
    st.markdown("##### Planned vs forecast")
    sel = st.selectbox("Building", sorted(h.building.unique()), index=sorted(h.building.unique()).index("Plains C1")
                       if "Plains C1" in set(h.building) else 0)
    hh = h[h.building == sel]
    base = alt.Chart(hh).encode(y=alt.Y("handover:N", sort=list(hh.handover), title=None, axis=alt.Axis(labelLimit=320)))
    rule = base.mark_rule(strokeWidth=2, color="#c4c7c5").encode(x=alt.X("planned:T", title=None), x2="forecast:T")
    p1 = base.mark_point(filled=True, size=90, color=SERIES[0]).encode(x="planned:T", tooltip=["handover", alt.Tooltip("planned:T", title="Planned")])
    p2 = base.mark_point(filled=True, size=90, shape="diamond", color=SERIES[1]).encode(
        x="forecast:T", tooltip=["handover", alt.Tooltip("forecast:T", title="Forecast"), "days_late"])
    today = alt.Chart(pd.DataFrame({"d": [P.DATA_DATE]})).mark_rule(strokeDash=[4, 4], color="#5e6368").encode(x="d:T")
    st.altair_chart((rule + p1 + p2 + today).properties(height=280), use_container_width=True)
    st.caption("Blue dot = planned, orange diamond = forecast, dashed line = data date (31 Aug 2026).")


# ---------------------------------------------------------------- safety, quality, commissioning
def sqc_page(ctx):
    hero("This week · safety, quality & commissioning", "Is the work safe, right first time, and ready to hand over?",
         "Recordable incidents per contractor, inspections passed first time, open punch-list items, and commissioning progress "
         "from factory tests (L1) to the integrated systems test (L5).")
    pmd = pm_ctx(ctx)
    if pmd is None:
        return _none(ctx)
    names = _names(ctx)
    g, m = P.safety(pmd)
    g["building"], g["contractor"] = g.project_id.map(names), g.prime_id.map(PRIME)
    prog_trir = round(g.recordable.sum() * 200_000 / g.hours.sum(), 2)
    k = st.columns(5)
    k[0].metric("Hours worked", f"{g.hours.sum() / 1e6:.2f}M")
    k[1].metric("Recordable rate (TRIR)", prog_trir, help="Recordable incidents per 200,000 hours (100 people for a year). "
                "Data-center programs often target below 1.0.")
    k[2].metric("Recordable incidents", int(g.recordable.sum()))
    k[3].metric("Lost-time incidents", int(g.lost_time.sum()))
    k[4].metric("Near misses reported", int(g.near_miss.sum()), help="More reporting is a good sign: it means people speak up.")
    hot = g[(g.trir > 2 * max(prog_trir, 0.5)) & (g.recordable >= 2)].sort_values("trir", ascending=False)
    for r in hot.itertuples():
        st.error(f"**{r.contractor} at {r.building}**: recordable rate {r.trir:.1f}, against {prog_trir:.1f} for the program "
                 f"({r.recordable} incidents in {r.hours:,.0f} hours). Ask for a stand-down and a safety recovery plan.",
                 icon=":material/health_and_safety:")
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("##### Recordable rate by contractor and building")
        st.altair_chart(alt.Chart(g).mark_rect(stroke="#ffffff").encode(
            x=alt.X("building:N", title=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("contractor:N", title=None),
            color=alt.Color("trir:Q", scale=alt.Scale(scheme="oranges"), legend=alt.Legend(title="TRIR")),
            tooltip=["building", "contractor", "trir", "recordable", alt.Tooltip("hours:Q", format=",.0f")]).properties(height=170)
            + alt.Chart(g).mark_text(fontSize=13).encode(x="building:N", y="contractor:N", text=alt.Text("trir:Q", format=".1f"),
                                                          color=alt.condition("datum.trir > 2.5", alt.value("#ffffff"), alt.value("#1f1f1f"))),
            use_container_width=True)
    with c2:
        st.markdown("##### Inspections passed first time")
        q = P.quality(pmd)
        q["contractor"] = q.prime_id.map(PRIME)
        qq = q.groupby("contractor").agg(inspections=("inspections", "sum"), passed=("passed", "sum"), ncr_open=("ncr_open", "sum")).reset_index()
        qq["first_time_pass"] = (100 * qq.passed / qq.inspections).round(1)
        qb = alt.Chart(qq).encode(y=alt.Y("contractor:N", title=None))
        st.altair_chart((qb.mark_bar(cornerRadiusEnd=4, height=22).encode(
            x=alt.X("first_time_pass:Q", title="% passed first time (target 90%)", scale=alt.Scale(domain=[0, 100])),
            color=alt.condition("datum.first_time_pass < 90", alt.value(SERIES[1]), alt.value(SERIES[0])),
            tooltip=["contractor", "first_time_pass", "inspections", "ncr_open"])
            + qb.mark_text(align="left", dx=6, color="#1f1f1f").encode(x="first_time_pass:Q", text=alt.Text("first_time_pass:Q", format=".1f"))
            + alt.Chart(pd.DataFrame({"t": [90]})).mark_rule(strokeDash=[4, 4], color="#5e6368").encode(x="t:Q")
            ).properties(height=170), use_container_width=True)
        low = q[q.first_time_pass < 85].assign(building=lambda d: d.project_id.map(names))
        for r in low.itertuples():
            ncr = f"; {r.ncr_open} open non-conformance report{'s' if r.ncr_open != 1 else ''}" if r.ncr_open else ""
            st.markdown(f"🟠 **{PRIME[r.prime_id]} at {r.building}**: {r.first_time_pass:.0f}% passed first time{ncr}. "
                        "Review workmanship and supervision before more work is covered up.")
    st.markdown("##### Commissioning progress")
    cx = P.commissioning(pmd)
    cx["building"] = cx.project_id.map(names)
    cxb = cx.groupby(["building", "level"]).agg(planned=("planned_tests", "sum"), complete=("complete", "sum")).reset_index()
    cxb["pct"] = (100 * cxb.complete / cxb.planned).round(0)
    cxb["level"] = cxb.level.str.replace(" integrated systems test", " integrated", regex=False).str.replace(" delivered and installed", " installed", regex=False)
    st.altair_chart(alt.Chart(cxb).mark_rect(stroke="#ffffff").encode(
        x=alt.X("level:N", title=None, sort=sorted(cxb.level.unique()), axis=alt.Axis(labelAngle=0, orient="top")), y=alt.Y("building:N", title=None),
        color=alt.Color("pct:Q", scale=alt.Scale(scheme="blues", domain=[0, 100]), legend=alt.Legend(title="% complete")),
        tooltip=["building", "level", "complete", "planned", "pct"]).properties(height=44 * cxb.building.nunique())
        + alt.Chart(cxb).mark_text(fontSize=12).encode(x=alt.X("level:N", sort=sorted(cxb.level.unique())), y="building:N",
                                                        text=alt.Text("pct:Q", format=".0f"),
                                                        color=alt.condition("datum.pct > 60", alt.value("#ffffff"), alt.value("#1f1f1f"))),
        use_container_width=True)
    st.markdown("##### Punch list")
    pl = P.punch(pmd)
    op = pl[pl.status == "Open"].assign(building=lambda d: d.project_id.map(names))
    c1, c2 = st.columns([1.2, 1])
    with c1:
        st.altair_chart(alt.Chart(op).mark_bar().encode(
            y=alt.Y("trade:N", title=None, sort="-x"), x=alt.X("count():Q", title="Open items"),
            color=alt.Color("priority:N", scale=alt.Scale(domain=["A", "B", "C"], range=["#d93025", "#e37400", "#80868b"]),
                            legend=alt.Legend(orient="top", title="Priority (A = blocks handover)")),
            tooltip=["trade", "priority", "count()"]).properties(height=200), use_container_width=True)
    with c2:
        s = op.groupby("building").agg(open=("item_id", "count"), priority_a=("priority", lambda x: (x == "A").sum()),
                                       oldest_days=("age", "max")).reset_index()
        st.dataframe(s, hide_index=True, width="stretch", column_config={"building": "Building", "open": "Open", "priority_a": "Priority A",
                                                                          "oldest_days": "Oldest (days)"})
    howto("<b>Why it is here:</b> a building that is on budget and on schedule still cannot be handed over with an unsafe site, "
          "work that fails inspection, open priority-A punch items or unfinished L5 tests. These are the measures an owner's PM reviews "
          "every week with each contractor.")


def pulse(ctx):
    """One row for the front page: this week's and this month's PM signals, each linking to its page."""
    pmd = pm_ctx(ctx)
    if pmd is None:
        return
    try:
        tasks = lookahead_tasks(ctx, pmd)
        blocked = int((tasks.status == "Blocked").sum()) if tasks is not None else 0
        rep = P.cost_report(ctx.tables, pmd)
        var = rep.variance.sum()
        over = int((rep.groupby("project_id").variance.sum() < 0).sum())
        sc = P.risk_scores(D.risks_load(ctx.source_key, pmd["risks"]))
        sc = sc[sc.status != "Closed"]
        h = P.handovers(pmd)
        g, _ = P.safety(pmd)
        prog = g.recordable.sum() * 200_000 / g.hours.sum()
        hot = int(((g.trir > 2 * max(prog, 0.5)) & (g.recordable >= 2)).sum())
    except Exception:
        return
    st.markdown('<div class="fp-h2">This week and this month</div><div class="fp-sub">The program-management signals beyond the '
                'bills. Each opens its page.</div>', unsafe_allow_html=True)
    cards = [
        ("6-week lookahead", f"{blocked} task{'s' if blocked != 1 else ''} blocked", "lookahead", blocked > 0),
        ("Cost report", f"{money(abs(var))} {'over' if var < 0 else 'under'} budget · {over} building{'s' if over != 1 else ''} over",
         "costrep", var < 0),
        ("Risk register", f"{int((sc.rating == 'High').sum())} high · {int(sc.overdue.sum())} action{'s' if sc.overdue.sum() != 1 else ''} overdue",
         "risks", bool(sc.overdue.any())),
        ("Handovers", f"{int((h.status == 'Late').sum())} late · {int((h.status == 'At risk').sum())} at risk", "handovers",
         bool((h.status == "Late").any())),
        ("Safety & quality", f"{hot} contractor{'s' if hot != 1 else ''} above the safety threshold", "safety", hot > 0),
    ]
    cols = st.columns(len(cards))
    for c, (title, text, key, bad) in zip(cols, cards):
        with c.container(border=True):
            st.markdown(f"{'🔴' if bad else '🟢'} **{title}**  \n{text}")
            st.button("Open →", key=f"pulse_{key}", type="tertiary", on_click=ctx.go, args=(key,))
