"""Site readiness & field data: due diligence and utilities, the four-way match (drone, BIM, GPS), BIM/VDC coordination,
and site selection for the next campus."""
import altair as alt
import pandas as pd
import streamlit as st

import field as F
from insights import money
from schedule import DATACENTER
from ui.cost_pages import hero, howto
from ui.theme import SERIES

TASK = {t[0]: t[1] for t in DATACENTER}
STATUS_ICON = {"Complete": "✅ Complete", "In progress": "🔵 In progress", "At risk": "🔴 At risk", "Not started": "⚪ Not started"}


@st.cache_data(show_spinner=False)
def _fd(folder):
    return F.load(folder) if folder else None


def fd_ctx(ctx):
    return _fd(str(ctx.data_folder)) if getattr(ctx, "data_folder", None) else None


def page(ctx):
    hero("Site readiness & field data", "Is each site ready, and does the field agree with the bills?",
         "Due diligence and utilities against the dates the schedule needs them, drone, design-model and GPS evidence set "
         "against what contractors bill, design coordination, and where to build next.")
    fd = fd_ctx(ctx)
    if fd is None:
        st.info("This program has no site-readiness or field data loaded. Switch to the West Texas program to see this page.")
        return
    t = ctx.tables
    f = F.checks(t, fd)
    names = {**ctx.labels, "HUB": "Odessa hub"}
    money_f = f[f.amount_at_risk > 0]
    k = st.columns(5)
    k[0].metric("Readiness items late", int((f.rule == "READINESS_LATE").sum()), help="Due-diligence or readiness items forecast after "
                "the schedule needs them.")
    k[1].metric("Utility issues", int(f.rule.isin(["UTILITY_LATE", "UTILITY_CAPACITY_SHORT"]).sum()))
    k[2].metric("Field evidence vs bills", money(money_f.amount_at_risk.sum()), f"{len(money_f)} findings", delta_color="off",
                delta_arrow="off", help="Billed beyond drone, design-model or GPS evidence. Some overlap with the bill checks.")
    k[3].metric("Clashes blocking work", int((f.rule == "CLASH_BLOCKS_WORK").sum()))
    cl = fd["bim_clashes"]
    k[4].metric("Open design clashes", int((cl.status == "Open").sum()))
    tabs = st.tabs(["Site readiness & utilities", "Four-way match · drone · BIM · GPS", "BIM / VDC coordination", "Site selection",
                    "Accuracy"])

    with tabs[0]:
        rd = fd["site_readiness"].copy()
        rd["building"] = rd.project_id.map(names)
        rd["needed_by"], rd["forecast"] = pd.to_datetime(rd.needed_by), pd.to_datetime(rd.forecast)
        rd["days_late"] = (rd.forecast - rd.needed_by).dt.days.clip(lower=0)
        late = rd[rd.days_late > 0].sort_values("days_late", ascending=False)
        if len(late):
            st.markdown(f"##### {len(late)} readiness item{'s' if len(late) != 1 else ''} will be late for the work they gate")
            ch = alt.Chart(late.assign(label=late.building + " · " + late["item"])).mark_bar(cornerRadiusEnd=4, height=16).encode(
                y=alt.Y("label:N", sort="-x", title=None, axis=alt.Axis(labelLimit=420)),
                x=alt.X("days_late:Q", title="Days late against the date the schedule needs it"),
                color=alt.value("#d93025"),
                tooltip=["building", "item", "owner", alt.Tooltip("needed_by:T", title="Needed by"),
                         alt.Tooltip("forecast:T", title="Forecast"), "days_late"]).properties(height=36 * len(late) + 30)
            st.altair_chart(ch, use_container_width=True)
            for r in late.itertuples():
                st.markdown(f"- **{r.building} · {r.item}** ({r.owner}): forecast {r.forecast:%d %b}, needed by {r.needed_by:%d %b} "
                            f"for *{TASK.get(r.gates_task, r.gates_task)}*. {F.ACTION['READINESS_LATE']}")
        st.markdown("##### Readiness by building")
        grid = rd.pivot_table(index="item", columns="building", values="status", aggfunc="first").reindex(
            rd["item"].drop_duplicates()).apply(lambda c: c.map(STATUS_ICON))
        st.dataframe(grid, width="stretch")
        st.markdown("##### Utilities")
        u = fd["utilities"].copy()
        u["building"] = u.project_id.map(names)
        u["status"] = [("🔴 Late" if pd.Timestamp(r.ready_date) > pd.Timestamp(r.needed_date) else "") +
                       (" 🟠 Capacity short" if r.secured < r.needed else "") or "✅ On track" for r in u.itertuples()]
        st.dataframe(u[["building", "utility", "provider", "needed", "secured", "unit", "queue_position", "ready_date", "needed_date",
                        "status"]], hide_index=True, width="stretch", column_config={
            "building": "Building", "utility": "Utility", "provider": "Provider", "needed": "Needed", "secured": "Secured",
            "unit": "Unit", "queue_position": "Queue position", "ready_date": "Ready", "needed_date": "Needed by", "status": "Status"})
        howto("<b>Why it matters:</b> in West Texas, power interconnection and water often decide when a data center can energize, "
              "not the building work. Each readiness item is tied to the schedule task it gates, so a late substation shows up as "
              "a risk to energization weeks before anyone is waiting on site.")

    with tabs[1]:
        howto("<b>The four-way match:</b> the bill checks already compare each bill with the contract, site verification and "
              "approvals. This adds independent field evidence: drone surveys for earthwork, the design model (Revit / IFC export) "
              "for installed quantities, and GPS for equipment and deliveries. The tools themselves stay specialist software; the "
              "app takes their exported results.")
        tm = money_f.copy()
        tm["what"] = tm.rule.map(F.LABEL)
        tm["building"] = tm.project_id.map(names)
        st.dataframe(tm.sort_values("amount_at_risk", ascending=False)[["building", "what", "detail", "amount_at_risk", "severity"]],
                     hide_index=True, width="stretch", column_config={
                         "building": "Building", "what": "Finding", "detail": "Evidence",
                         "amount_at_risk": st.column_config.NumberColumn("In question", format="$%,.0f"),
                         "severity": "Recommended"})
        st.markdown("##### Drone survey vs billed quantity")
        d = fd["drone_surveys"].copy()
        d["label"] = d.project_id.map(names) + " · " + d.item_code.map({"C-301": "Mass excavation (CY)", "C-304": "Aggregate base (SY)"})
        pick = st.selectbox("Item", sorted(d.label.unique()), index=0)
        dd = d[d.label == pick]
        per = F._cum_billed(t)
        bb = per[(per.po_id == dd.po_id.iloc[0]) & (per.ref_id == dd.item_code.iloc[0])][["period", "cum"]]
        long = pd.concat([dd[["period", "measured_cum_qty"]].rename(columns={"measured_cum_qty": "qty"}).assign(series="Drone measured"),
                          bb.rename(columns={"cum": "qty"}).assign(series="Billed to date")])
        long["period"] = pd.to_datetime(long.period)
        st.altair_chart(alt.Chart(long).mark_line(point=True, strokeWidth=2.5).encode(
            x=alt.X("period:T", title=None), y=alt.Y("qty:Q", title="Cumulative quantity"),
            color=alt.Color("series:N", scale=alt.Scale(domain=["Billed to date", "Drone measured"], range=[SERIES[1], SERIES[0]]),
                            legend=alt.Legend(orient="top", title=None)),
            tooltip=["series", alt.Tooltip("period:T", format="%b %Y"), alt.Tooltip("qty:Q", format=",.0f")]).properties(height=280),
            use_container_width=True)
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("##### Equipment: billed days vs GPS days on site")
            e = fd["gps_equipment"].copy()
            e["gap"] = e.days_billed - e.days_on_site_gps
            e["building"] = e.project_id.map(names)
            st.dataframe(e[e.gap > 1].sort_values("gap", ascending=False)[["building", "equipment", "period", "days_billed",
                                                                              "days_on_site_gps", "gap"]],
                         hide_index=True, width="stretch", column_config={"building": "Building", "equipment": "Equipment",
                                                                          "period": "Month", "days_billed": "Days billed",
                                                                          "days_on_site_gps": "GPS days", "gap": "Gap"})
        with c2:
            st.markdown("##### Design model vs billed quantity")
            bm = fd["bim_quantities"].merge(per.sort_values("period").groupby(["po_id", "ref_id"]).tail(1),
                                            left_on=["po_id", "item_code"], right_on=["po_id", "ref_id"])
            bm["building"] = bm.project_id_x.map(names)
            bm["billed_vs_model"] = (100 * bm.cum / bm.model_qty).round(0)
            st.dataframe(bm.sort_values("billed_vs_model", ascending=False)[["building", "item_code", "model_qty", "cum",
                                                                             "billed_vs_model"]].head(10),
                         hide_index=True, width="stretch", column_config={
                             "building": "Building", "item_code": "Item", "model_qty": st.column_config.NumberColumn("Model qty", format="%,.0f"),
                             "cum": st.column_config.NumberColumn("Billed to date", format="%,.0f"),
                             "billed_vs_model": st.column_config.NumberColumn("% of model", format="%.0f%%")})

    with tabs[2]:
        cl = fd["bim_clashes"].copy()
        cl["building"] = cl.project_id.map(names)
        cl["pair"] = cl.trade_a + " × " + cl.trade_b
        op = cl[cl.status == "Open"]
        rf = fd["rfis"].copy()
        rf["building"] = rf.project_id.map(names)
        rf["open_days"] = [(pd.Timestamp(F.DATA_DATE) - pd.Timestamp(r.sent)).days if not (isinstance(r.answered, str) and r.answered)
                           else (pd.Timestamp(r.answered) - pd.Timestamp(r.sent)).days for r in rf.itertuples()]
        open_rf = rf[rf.answered.isna() | (rf.answered.astype(str) == "")]
        m = st.columns(4)
        m[0].metric("Open clashes", len(op))
        m[1].metric("High severity", int((op.severity == "High").sum()))
        m[2].metric("Open RFIs", len(open_rf))
        m[3].metric("RFIs past due", int((pd.to_datetime(open_rf.due) < F.DATA_DATE).sum()))
        blk = f[f.rule == "CLASH_BLOCKS_WORK"]
        if len(blk):
            st.markdown("##### Clashes blocking work under way or starting soon")
            for r in blk.itertuples():
                p, task = r.ref.split("|")
                st.markdown(f"- 🔴 **{names.get(p, p)} · {TASK.get(task, task)}**: {r.detail.split(' open')[0]} open. "
                            f"{F.ACTION['CLASH_BLOCKS_WORK']}")
        st.markdown("##### Open clashes by trade pair and building")
        st.altair_chart(alt.Chart(op).mark_bar(cornerRadiusEnd=3).encode(
            y=alt.Y("pair:N", title=None, sort="-x", axis=alt.Axis(labelLimit=300)), x=alt.X("count():Q", title="Open clashes"),
            color=alt.Color("building:N", scale=alt.Scale(range=SERIES), legend=alt.Legend(orient="top", title=None)),
            tooltip=["building", "pair", "count()"]).properties(height=230), use_container_width=True)
        st.markdown("##### Open RFIs, oldest first")
        open_rf = open_rf.assign(open_days=open_rf.open_days.clip(lower=0))
        st.dataframe(open_rf.sort_values("open_days", ascending=False)[["building", "rfi_id", "from_trade", "subject", "blocks_task",
                                                                       "sent", "due", "open_days"]].assign(
            blocks_task=lambda d: d.blocks_task.map(TASK)), hide_index=True, width="stretch", column_config={
            "building": "Building", "rfi_id": "RFI", "from_trade": "From", "subject": "Question", "blocks_task": "Blocks",
            "sent": "Sent", "due": "Due", "open_days": "Days open"})
        howto("<b>For the owner's-rep team:</b> clashes and RFIs matter when they sit on work that is about to start. This view "
              "ties each one to its schedule task, so the VDC/BIM coordinators, site engineers and trades know which to clear first.")

    with tabs[3]:
        cs = fd["candidate_sites"]
        st.markdown("Score candidate sites for the next campus. Set how much each factor matters; the ranking updates. "
                    "A site with a deal-breaker drops to the bottom whatever its score.")
        cols = st.columns(4)
        w = {"power_available_mw": cols[0].slider("Power available", 0, 5, 4), "months_to_energize": cols[1].slider("Time to power", 0, 5, 5),
             "water_acre_ft": cols[2].slider("Water", 0, 5, 3), "fiber_km": cols[3].slider("Fiber distance", 0, 5, 2)}
        cols = st.columns(4)
        w.update({"land_cost_per_acre": cols[0].slider("Land cost", 0, 5, 2), "flood_zone_pct": cols[1].slider("Flood risk", 0, 5, 3),
                  "permit_months": cols[2].slider("Permitting time", 0, 5, 2)})
        cols[3].caption("Sites with a local tax abatement get a 3-point bonus.")
        sc = F.site_scores(cs, w)
        best = sc[sc.dealbreaker == ""].iloc[0]
        st.success(f"**Top site: {best.site.replace(' (fictional)', '')}** ({best.county} County), score {best.score:.0f}: "
                   f"{best.power_available_mw} MW in {best.months_to_energize} months, {best.water_acre_ft} acre-ft of water, "
                   f"fiber {best.fiber_km} km away.", icon=":material/location_on:")
        st.dataframe(sc[["site", "county", "score", "dealbreaker", "power_available_mw", "months_to_energize", "water_acre_ft",
                         "fiber_km", "land_cost_per_acre", "flood_zone_pct", "permit_months", "tax_abatement"]],
                     hide_index=True, width="stretch", column_config={
                         "site": "Site", "county": "County", "score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%.0f"),
                         "dealbreaker": "Deal-breaker", "power_available_mw": "Power (MW)", "months_to_energize": "Months to power",
                         "water_acre_ft": "Water (acre-ft/yr)", "fiber_km": "Fiber (km)", "land_cost_per_acre": st.column_config.NumberColumn(
                             "Land $/acre", format="$%,.0f"), "flood_zone_pct": "Flood zone %", "permit_months": "Permit months",
                         "tax_abatement": "Tax abatement"})
        howto("<b>How the score works:</b> each factor is scaled from worst (0) to best (1) across the candidates, multiplied by its "
              "weight, and averaged to 0-100. It is a transparent screening tool for due diligence, not a site decision: the shortlist "
              "still needs utility studies, a geotechnical survey and title work.")

    with tabs[4]:
        st.dataframe(F.accuracy(f, fd), hide_index=True, width="stretch", column_config={
            "check": "Check", "planted": "Planted", "caught": "Caught", "missed": "Missed", "found_not_planted": "Found, not planted"})
        st.caption("Errors planted for testing, with an answer key: a perfect catch rate proves the checks run, not that they work on "
                   "real field data. 'Found, not planted' are real patterns in the base data: drone surveys confirming over-billing the "
                   "bill checks already flagged, and a clash in the base data that blocks work.")
