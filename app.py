"""Hospital space planner — single-page Streamlit app.

Sidebar: project name, the four required inputs, project type, department checklist
(include / basement), Calculate, status and exports.
Main area: four tabs — Data, 2D plans, 3D, Medical gases.

Run:  streamlit run app.py
"""
from __future__ import annotations

import streamlit as st

import ui_shared as ui
from core import viz
from core.export import (bed_table, gas_o2_calc_table, gas_reference_table, core_table, department_table, distances_table, entrances_table, flows_table,
                         floor_departments_table, floor_table, gas_outlets_table, gas_plant_table, gas_summary_table,
                         lox_table, parking_table, project_title, room_layout_table, room_table, units_table)
from core.models import Result

st.set_page_config(page_title="Hospital space planner", page_icon=":material/local_hospital:", layout="wide",
                   initial_sidebar_state=400)


# ---------------------------------------------------------------------------
# Data tab
# ---------------------------------------------------------------------------
def data_tab(res: Result) -> None:
    m, b = res.massing, res.beds
    r1 = st.columns(4)
    ui.metric(r1[0], "Total beds", f"{b.total_beds}" + (f" + {b.nicu_cots} cots" if b.nicu_cots else ""), res,
              "total_beds")
    ui.metric(r1[1], "Gross floor area", f"{m.gfa:,.0f} m²", res, "gfa")
    ui.metric(r1[2], "Footprint", f"{m.footprint:,.0f} m²", res, "footprint")
    ui.metric(r1[3], "Floors", f"{m.floors_above}" + (f" + B{m.basement_levels}" if m.basement_levels else ""),
              res, "floors")
    r2 = st.columns(4)
    ui.metric(r2[0], "Height", f"{m.height:.1f} m", res, "height")
    ui.metric(r2[1], "GFA per bed", f"{res.gfa_per_bed:,.0f} m²", res, "gfa_per_bed")
    ui.metric(r2[2], "Coverage used", f"{m.coverage_used_pct:.1f} %", res, "coverage_used")
    ui.metric(r2[3], "FAR", f"{m.far:.2f}", res, "far")

    t = st.tabs(["Overview", "Departments", "Floors", "Beds & units", "Rooms", "Routes & distances",
                 "Cores & parking"])
    with t[0]:
        c1, c2 = st.columns([3, 2])
        c1.plotly_chart(viz.area_by_floor(res), width="stretch",
                        alt="Area of each floor split into departments, cores, circulation and free space")
        c2.plotly_chart(viz.bed_mix_donut(res), width="stretch", alt=f"Bed mix of the {b.total_beds} beds")
        st.plotly_chart(viz.area_by_department(res), width="stretch",
                        alt="Gross area of each department, largest at the top")
    with t[1]:
        st.dataframe(department_table(res), hide_index=True, width="stretch",
                     alt="Departments with floors, size driver, net and gross areas and share of GFA",
                     column_config={"% of GFA": st.column_config.ProgressColumn("% of GFA", format="%.1f %%",
                                                                                 min_value=0, max_value=30)})
    with t[2]:
        st.dataframe(floor_table(res), hide_index=True, width="stretch",
                     alt="Area balance of every floor and the departments on it",
                     column_config={"Utilization %": st.column_config.ProgressColumn(
                         "Utilization %", format="%.0f %%", min_value=0, max_value=100)})
    with t[3]:
        c1, c2 = st.columns([1, 1])
        c1.dataframe(bed_table(res).astype({"Value": str}), hide_index=True, width="stretch", alt="Bed numbers by type")
        c2.dataframe(units_table(res), hide_index=True, width="stretch", alt="Nursing and ICU units with their floors")
    with t[4]:
        st.caption("Room schedule from the Egyptian code (one row per room type), then every room as drawn on the "
                   "plans.")
        st.dataframe(room_table(res, ui.standards()), hide_index=True, width="stretch",
                     alt="Room schedule with code source of each room area")
        with st.expander("Rooms as drawn on the plans", icon=":material/grid_view:"):
            st.dataframe(room_layout_table(res), hide_index=True, width="stretch",
                         alt="Every drawn room with floor, size and gas outlets")
    with t[5]:
        st.plotly_chart(viz.travel_chart(res), width="stretch", alt="Travel time of each movement route")
        st.dataframe(flows_table(res), hide_index=True, width="stretch", alt="Movement routes with walk and lift")
        st.markdown("**Travel between key departments**")
        st.dataframe(distances_table(res), hide_index=True, width="stretch",
                     alt="Travel distance and time between key department pairs, with code limits")
    with t[6]:
        c1, c2 = st.columns(2)
        c1.dataframe(core_table(res).astype({"Value": str}), hide_index=True, width="stretch", alt="Lifts, stairs and core areas")
        c2.dataframe(parking_table(res).astype({"Value": str}), hide_index=True, width="stretch", alt="Parking and site areas")
        st.dataframe(entrances_table(res), hide_index=True, width="stretch", alt="Building entrances")


# ---------------------------------------------------------------------------
# 2D tab
# ---------------------------------------------------------------------------
def _route_picker(res: Result, key: str, floor: int | None = None) -> list[str]:
    opts = [f.key for f in res.flows]
    names = {f.key: f.name for f in res.flows}
    default = opts if floor is None else [f.key for f in res.flows if any(s.floor == floor for s in f.segments)]
    return st.pills("Movement routes", opts, selection_mode="multi", default=default, key=key,
                    format_func=lambda k: names[k],
                    help="Pick the routes to draw. Each route follows the corridors and the lifts.") or []


def plan_tab(res: Result) -> None:
    view = st.segmented_control("View", ["Floor plan", "Section (vertical movement)", "Site plan", "All floors"],
                                default="Floor plan", key="plan_view")
    if view == "Section (vertical movement)":
        sel = _route_picker(res, "routes_section")
        st.plotly_chart(viz.section_flows(res, sel), width="stretch",
                        alt="Long section: floors with their departments and the selected routes through the lifts")
        st.dataframe(flows_table(res), hide_index=True, width="stretch", alt="Movement routes")
        return
    if view == "Site plan":
        st.plotly_chart(viz.site_plan(res, height=720), width="stretch",
                        alt="Site plan with building, road, parking, landscape, entrances and the oxygen tank")
        c1, c2 = st.columns(2)
        c1.dataframe(entrances_table(res), hide_index=True, width="stretch", alt="Entrances")
        c2.dataframe(lox_table(res), hide_index=True, width="stretch", alt="Oxygen tank setback check")
        return
    if view == "All floors":
        st.plotly_chart(viz.all_floors_grid(res), width="stretch", alt="Department blocks on every floor")
        return
    floors = sorted(res.floors, key=lambda f: f.index)
    c1, c2, c3 = st.columns([2, 1, 1], vertical_alignment="bottom")
    idx = c1.selectbox("Floor", [f.index for f in floors], index=[f.index for f in floors].index(0),
                       format_func=lambda i: next(f.name for f in floors if f.index == i), key="plan_floor")
    labels = c2.toggle("Room names", value=True, key="plan_labels")
    gas = c3.toggle("Medical gas layer", value=False, key="plan_gas")
    sel = _route_picker(res, f"routes_floor_{idx}", idx)
    f = res.floor(idx)
    assert f is not None
    h = int(min(max(1150 * (f.bounding_depth + 29) / (f.width + 28) + 160, 480), 950))
    st.plotly_chart(viz.floor_plan(res, idx, flows=sel, room_labels=labels, gas_layer=gas, height=h), width="stretch",
                    alt=f"Plan of {f.name}: departments, rooms, doors, cores and the selected movement routes")
    st.caption("Lines with arrows = routes along the corridors · ▲/▼ = take the lift up/down · red arrows = entrances "
               "(ground floor) · dark marks on room edges = doors to the corridor · street at the bottom. Hover a "
               "room for its name, area and gas outlets; click legend items to hide them.")
    c1, c2 = st.columns([3, 2])
    with c1:
        st.markdown("**Departments on this floor**")
        st.dataframe(floor_departments_table(res, idx), hide_index=True, width="stretch",
                     alt=f"Departments on {f.name}")
    with c2:
        st.markdown("**Routes on this floor**")
        on = [fp for fp in res.flows if any(s.floor == idx for s in fp.segments)]
        for fp in on:
            st.markdown(f"<span style='color:{fp.color}'>■</span> **{fp.name}** — {' → '.join(fp.nodes)} "
                        f"({fp.horizontal_m:,.0f} m, {fp.time_min:.1f} min)", unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# 3D tab
# ---------------------------------------------------------------------------
def model_tab(res: Result) -> None:
    floors = sorted(res.floors, key=lambda f: f.index)
    c1, c2, c3, c4 = st.columns([2, 2, 2, 2], vertical_alignment="bottom")
    focus = c1.selectbox("Show floor", [None] + [f.index for f in floors],
                         format_func=lambda i: "Whole building" if i is None else
                         f"{next(f.name for f in floors if f.index == i)} (floors above hidden)", key="m3_focus")
    explode = c2.slider("Separate floors (m)", 0.0, 12.0, 0.0, 1.0, key="m3_explode",
                        help="Pull the floors apart to see inside")
    cam = c3.segmented_control("Camera", ["iso", "front", "back", "top"], default="iso", key="m3_cam",
                               format_func=str.capitalize)
    with c4:
        site = st.toggle("Site", value=True, key="m3_site")
        gas = st.toggle("Gas risers", value=False, key="m3_gas")
    sel = st.pills("Routes in 3D", [f.key for f in res.flows], selection_mode="multi", default=[], key="m3_routes",
                   format_func=lambda k: next(f.name for f in res.flows if f.key == k))
    fig = viz.massing_3d(res, focus_floor=focus, explode=explode, show_site=site, flows=sel or [], show_gas=gas,
                         camera=cam or "iso", height=720)
    st.plotly_chart(fig, width="stretch", alt="3D model of the hospital on its site, coloured by department")
    st.caption("Drag to rotate · scroll to zoom · hover a block for the department and area · click legend items to "
               "hide them. Basement levels are semi-transparent below ground; lift cores are the darkest blocks.")


# ---------------------------------------------------------------------------
# Medical gases tab
# ---------------------------------------------------------------------------
def gas_tab(res: Result) -> None:
    g = res.gases
    if g is None or not g.rows:
        st.info("No rooms with medical gas outlets in this program.", icon=":material/info:")
        return
    st.info("Outlets per bed / room follow the reference table (slide 7, recovery from slide 4). Oxygen flows use "
            "Table 13 (slide 6), worked for each unit and added (slide 5). Oxygen use per month and the LOX tank "
            "setbacks are Egyptian-code values. Air, vacuum and AGSS flows and the plant sizes are not in the slides: "
            "they are planning defaults to be confirmed by a medical gas engineer.", icon=":material/info:")
    cols = st.columns(5)
    o2 = g.totals_outlets.get("O2", 0)
    cols[0].metric("Oxygen outlets", f"{o2:,}", border=True)
    cols[1].metric("Vacuum outlets", f"{g.totals_outlets.get('VAC', 0):,}", border=True)
    cols[2].metric("All outlets", f"{sum(g.totals_outlets.values()):,}", border=True,
                   help="All gases: O₂, medical air, surgical air, vacuum, AGSS")
    cols[3].metric("O₂ per month (code)", f"{g.o2_monthly_m3[0]:,.0f}–{g.o2_monthly_m3[1]:,.0f} m³", border=True,
                   help=f"({res.beds.total_beds} beds + {g.anaesthesia_points} anaesthesia points) × 10–30 m³/month")
    cols[4].metric("Zone valve boxes", f"{g.zone_valves}", border=True,
                   help="1 per department per floor + 1 per operating / C-section room")
    c1, c2 = st.columns([2, 3])
    with c1:
        st.markdown("**Outlets and design flow per gas**")
        st.dataframe(gas_summary_table(res), hide_index=True, width="stretch",
                     alt="Terminal units and design flow of each gas")
        st.markdown("**Sources and plant**")
        st.dataframe(gas_plant_table(res), hide_index=True, width="stretch",
                     alt="Oxygen supply, compressors, vacuum pumps, valves and alarms")
    with c2:
        st.plotly_chart(viz.gas_riser_diagram(res), width="stretch",
                        alt="Riser diagram: each gas pipe from the plant level to the floors it serves")
        st.plotly_chart(viz.gas_outlets_by_floor(res), width="stretch", alt="Gas outlets on each floor by gas")
    st.markdown("**Outlets per department and floor**")
    st.dataframe(gas_outlets_table(res), hide_index=True, width="stretch",
                 alt="Terminal units and design flow per department and floor")
    c1, c2 = st.columns([3, 2])
    with c1:
        st.markdown("**Oxygen flow — Table 13 per unit (slides 5–6)**")
        st.dataframe(gas_o2_calc_table(res), hide_index=True, width="stretch",
                     alt="How the oxygen flow of each department and floor was worked out")
    with c2:
        st.markdown("**Reference: outlets per bed / room (slide 7)**")
        st.dataframe(gas_reference_table(), hide_index=True, width="stretch",
                     alt="Outlets per bed or room for each department type")
        st.caption("Optional outlets are added when **Optional gas outlets** is ticked in the sidebar"
                   + (" (now on)." if res.settings.gas_optional_outlets else " (now off)."))
    st.markdown("**Distribution on a floor**")
    floors = sorted({r.floor for r in g.rows})
    idx = st.selectbox("Floor", floors, format_func=lambda i: res.floor(i).name if res.floor(i) else str(i),
                       key="gas_floor")
    f = res.floor(idx)
    assert f is not None
    h = int(min(max(1150 * (f.bounding_depth + 29) / (f.width + 28) + 160, 480), 950))
    st.plotly_chart(viz.floor_plan(res, idx, flows=[], room_labels=False, gas_layer=True, height=h), width="stretch",
                    alt=f"Gas riser, mains, zone valve boxes and outlet rooms on {f.name}")
    st.markdown("**Liquid-oxygen tank setbacks (Egyptian code)**")
    st.dataframe(lox_table(res), hide_index=True, width="stretch", alt="LOX tank distances required and provided")
    for n in g.notes:
        st.caption("• " + n)


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------
ui.init_state()
res, rep = ui.result()
ui.sidebar(res, rep)

st.title(project_title(res) if res else "Hospital space planner")
if res is not None:
    i = res.inputs
    st.caption(f"Land {i.land_area_m2:,.0f} m² · allowed building {i.coverage_pct:g} % · height limit "
               f"{i.height_limit_m:g} m · {i.patients:g} patients/day · {res.settings.project_type}")
for m in rep.errors:
    ui.message(m)
others = [m for m in rep.messages if m.level in ("warning", "suggestion")]
if others:
    with st.expander(f"{sum(m.level == 'warning' for m in others)} warning(s) and "
                     f"{sum(m.level == 'suggestion' for m in others)} suggestion(s)", icon=":material/warning:",
                     expanded=bool(rep.errors)):
        for m in others:
            ui.message(m)

if res is None:
    st.info("Enter the four inputs in the sidebar and press Calculate.", icon=":material/arrow_back:")
else:
    tabs = st.tabs([":material/table_chart: Data", ":material/map: 2D plans", ":material/view_in_ar: 3D",
                    ":material/air: Medical gases"], key="main_tab", on_change="rerun")
    for tab, fn in zip(tabs, (data_tab, plan_tab, model_tab, gas_tab)):
        if tab.open:
            with tab:
                fn(res)
ui.footer()
