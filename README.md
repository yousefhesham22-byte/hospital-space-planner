# Hospital Space Planner

Preliminary hospital planning based on the Egyptian hospital design code.

![Ground floor plan with departments and movement routes](docs/plan-2d.png)

A Streamlit app for preliminary hospital planning. From **four inputs** and a department checklist it produces:

- the space program (beds, nursing units, departments, room schedule);
- floor stacking and schematic 2D plans with rooms, doors, entrances and movement routes;
- a vertical section of the movement through the lifts, and travel distances;
- an interactive 3D model on its site;
- a medical gas pre-design (outlets, flows, plant, valves, risers, oxygen tank);
- a PDF report, a formatted Excel workbook, a CAD drawing (DXF) and a project file (JSON).

The four inputs are:

| Input | Unit |
|---|---|
| Total available land area | m² |
| Allowed building percentage (coverage) | % |
| Height limit | m |
| Number of patients (daily in-patient census) | patients/day |

Every number comes from `config/`; none are hard-coded.

- **Egyptian code values** (`config/standards.yaml` → `egyptian_code`) are used unchanged: room areas, unit sizes, lifts, stairs, corridor widths, the labour-delivery → theatre travel limit, the oxygen-volume formula and the LOX tank setbacks. The room schedule lists the document, PDF page and clause of each room.
- **Planning assumptions** fill what the code does not give (occupancy, bed mix, grossing factors, floor heights, parking, site setbacks, travel speeds). They are in `config/supplementary_assumptions.yaml`, each with a basis, and marked *not verified*.
- **Medical gases** follow the reference "Medical planning (Final)", slides 4–7: outlets per bed / room from the reference table used in Egypt (slide 7, recovery from slide 4) and oxygen flows from Table 13 (HTM 02-01), worked per unit and added (slides 5–6). Air, vacuum and AGSS flows and the plant sizes are not in the slides; they are planning defaults in `config/medical_gases.yaml`, marked *not verified*. A medical gas engineer must confirm them.

> Preliminary planning tool — results must be reviewed by a qualified healthcare architect and verified against the current Egyptian code and MoH requirements.

## Screenshots

| Space program | 3D model | Medical gases |
|---|---|---|
| ![Data tab](docs/data.png) | ![3D tab](docs/model-3d.png) | ![Medical gases tab](docs/medical-gases.png) |

**Built with:** Python, Streamlit, Plotly, pandas, Pydantic, ReportLab, openpyxl, ezdxf, pytest

## Install

You need Python 3.11 or newer.

```bash
git clone https://github.com/yousefhesham22-byte/hospital-space-planner.git
cd hospital-space-planner
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

If pip fails with `CERTIFICATE_VERIFY_FAILED`, which happens behind a corporate proxy or antivirus HTTPS inspection, use the system certificate store:

```bash
pip install --use-feature=truststore -r requirements.txt
```

## Run

```bash
streamlit run app.py
```

Then open http://localhost:8501. The worked example (20,000 m², 40 %, 30 m, 150 patients/day) is loaded on start.

## Tests

```bash
pytest -q
```

## Using the app

**Sidebar (left)**

- Project name, the four inputs and the project type (*New hospital* or *Upgrade of existing hospital*, which uses the relaxed Part 3 values).
- **Departments** checklist: *Include* switches optional departments on or off (core departments are locked on). *Basement* puts a back-of-house department below ground. Only kitchen, laundry, stores, maintenance, morgue, MEP plant, staff facilities and CSSD may go to the basement; patient departments never do.
- **Calculate** applies the changes; **Example** loads the worked example.
- Status, then the exports: PDF report, Excel workbook, CAD drawing (DXF) and Save / Open project (JSON).

When the program does not fit the site, the errors and suggestions appear above the tabs: minimum land, minimum height, maximum patients, and whether putting the back-of-house departments in the basement would solve it.

**Tabs**

1. **Data**: key figures (with the formula and source on hover), then sub-tabs for the overview charts, departments, floors, beds & units, rooms, routes & distances, cores & parking.
2. **2D plans**:
   - *Floor plan*: each department with its rooms, its support area and the doors to the main corridor; lift and stair cores; the bridge links across the light courts; entrances on the ground floor; the movement routes chosen above the plan, drawn along the corridors with arrows (▲/▼ mark the lift rides); scale bar, north arrow and overall dimensions. Optional medical gas layer.
   - *Section*: the floors with their departments and the selected routes going up and down the lifts.
   - *Site plan*: the building, access road, parking, landscape, service yard, entrances and the LOX tank with its code setback circles.
   - *All floors*: every floor side by side.
3. **3D**: the building on its site. Show one floor (the floors above are hidden and the others are ghosted), separate the floors, change the camera, show routes and gas risers. Basements are semi-transparent below ground.
4. **Medical gases**: outlets and design flow per gas, the oxygen flow worked per unit (Table 13), the reference outlets table, the oxygen use per month (code formula), the LOX tank and cylinder room, compressors and vacuum pumps, zone valves and alarms, the riser diagram, the outlets per department and floor, the distribution on a floor plan, and the LOX setback check.

## Exports

- **PDF report** (A4 landscape): cover; summary; beds and units; departments; one page per floor with the plan and its departments; section, routes and travel distances; 3D; site plan and LOX setbacks; medical gases; cores and parking; room schedule; notes. The project name and page number are on every page.
- **Excel workbook**: a *Summary* sheet first, then one formatted sheet per table, with frozen headers, filters, totals and A4 landscape print settings.
- **CAD drawing (DXF)**, in metres: the site plan plus one schematic plan per floor, on named layers (`A-SITE*`, `A-DEPT`, `A-ROOM`, `A-SUPPORT`, `A-DOOR`, `A-CORR`, `A-CORE`, `A-ENTRANCE`, `A-DIM`, `A-FLOW-<route>`, `M-GAS-ZVB`, `M-GAS-RISER`). It opens in AutoCAD or any CAD program. These are programming drawings, not construction drawings.
- **Project file (JSON)**: the inputs and the sidebar choices. Files from the earlier version still open.

## Project layout

```
app.py                      the page: sidebar + four tabs
ui_shared.py                session state, cached calculation, sidebar, exports
core/
  models.py                 pydantic data models
  standards.py              YAML loading, categories, Part-3 overlay
  sizing.py                 beds, nursing/ICU units, room schedules, departments
  massing.py                footprint/floors solver, wings, cores, lifts, stairs, parking
  stacking.py               department-to-floor stacking (with per-department basement)
  layout.py                 2D strip layout per floor, bridge links
  rooms.py                  rooms inside each department, doors
  site.py                   site plan, entrances, LOX tank setbacks
  flows.py                  movement routes and travel distances
  gases.py                  medical gas pre-design
  validation.py             input validation, warnings, feasibility suggestions
  pipeline.py               runs the whole calculation
  viz.py                    Plotly figures
  export.py                 tables, Excel, PDF, JSON
  dxf.py                    CAD export
config/
  standards.yaml            the standards file (used as-is)
  supplementary_assumptions.yaml
  flows.yaml                movement routes and distance pairs
  medical_gases.yaml        outlets per bed / room (slide 7), Table 13 O₂ flows, planning defaults
tests/                      pytest suite
```

## Method notes

- **Floor plate.** The plate is made of parallel wings. Each wing is no deeper than the daylight limit (`max_building_depth_wards`), and wings are separated by light courts. The solver uses the fewest wings that fit a square site of side √land and searches for the smallest footprint (lower bound, then bisection).
- **Cores.** Escape stairs per wing are set so that stairs are no more than the code distance apart. Bed, visitor, service and firefighter lifts follow the code rules. Each wing has one lift core; the wings are linked across the light courts at the lift cores.
- **GFA.** GFA = (department gross + MEP plant + cores) × building grossing factor. MEP plant is a fixed share of GFA.
- **Ground floor.** Emergency sits at the street end with its own side entrance for ambulances; the main lobby faces the street; radiology is next to emergency.
- **Rooms.** The rooms of the room schedule are packed into each department block (large rooms as full-depth bays, small rooms in columns along the corridor). The rest of the block is the department's support and internal circulation.
- **Routes.** Routes (`config/flows.yaml`) follow the corridor centre lines, cross courts on the bridge links and change floors in the lift core with the bed, visitor or service lift. Time = walk ÷ stretcher speed + lift wait + time per floor.
- **Medical gases.** Outlets = beds / rooms × outlets each (slide 7 reference; the circled ones only with *Optional gas outlets* ticked). Oxygen flow per unit = Table 13 equation, e.g. ward Qw = 10 + (n − 1)·6/4, OR Q = 100 + (nT − 1)·10, recovery Q = 10 + (n − 1)·6, ICU Q = 10 + (nB − 1)·6 for each ICU unit; the units are added (slide 5). Air / vacuum / AGSS per department and floor = first outlet + (n − 1) × flow × diversity (defaults). Oxygen per month = (beds + anaesthesia points) × 10–30 m³ (code). The LOX tank holds 14 days at the high use. Reserve cylinders use the code note (weekly = monthly ÷ 4).

## Notes for PDF export (kaleido)

- `kaleido==0.2.1` is pinned because it bundles its own Chromium and needs no extra install.
- If the project folder path contains non-ASCII characters (e.g. Arabic), kaleido cannot load `plotly.min.js` from it. The app copies the file to an ASCII temporary folder automatically.
- kaleido's headless Chromium has no WebGL, so the PDF shows the 3D as an axonometric drawing. The interactive 3D tab is not affected.
