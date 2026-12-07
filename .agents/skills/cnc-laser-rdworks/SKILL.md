---
name: cnc-laser-rdworks
description: >-
  Operational runbook for designing, validating, nesting, and exporting
  interlocking and bolted wood assemblies for the 1400x1400mm CO2 Laser CNC
  (Ruida / RDWorks) using parametric materials, vpype cleaning, and Blender 3D
  previews. Activate on any CNC laser wood design, kerf calibration, nesting,
  or RDWorks DXF export task.
---

# CNC Laser CO2 (Ruida / RDWorks) Manufacturing Runbook

Follow this workflow for every wooden interlocking or bolt-fastened assembly in this repository.

## 1. Machine & Parametric Configuration

Always read machine and material values from config files — never hardcode dimensions, thickness, or kerf in design scripts:

- Machine spec: [machine.json](../../../config/machine.json) (`1400.0 x 1400.0 mm` bed, Ruida controller, RDWorks CAM, `R2000` DXF, `$INSUNITS=4` mm).
- Materials & fasteners: [materials.json](../../../config/materials.json) (`mdf_3mm`, `mdf_4mm`, `mdf_6mm`, `mdf_8mm`, `plywood_3mm`, `plywood_4mm`, `plywood_6mm`, plus `M3`–`M6` fastener clearances).
- Environment paths: [environment.json](../../../config/environment.json).

## 2. RDWorks DXF Compatibility Contract

Every production DXF placed in `exports/dxf/` MUST satisfy all of these rules:

1. **DXF Version & Units:** `R2000` (or `R12` fallback via `--dxf-version R12`), explicit millimeters (`$INSUNITS = 4`, `$MEASUREMENT = 1`).
2. **Clean Entities Only:** No `SPLINE`, no `ELLIPSE`, no unexploded `INSERT` blocks, and no font-dependent `TEXT`/`MTEXT`. Convert text into single-stroke vector polylines via `scripts/vector_font.py` so labels engrave reliably without missing AutoCAD fonts.
3. **Origin & Bed Bounds:** Shift the layout bounding box so `min_x = 0, min_y = 0` and verify `width <= 1400.0 mm` and `height <= 1400.0 mm`.
4. **Canonical ACI Layers & Cut Order:**

| Layer Name | ACI Color | Visual Color | Cut Order | Purpose |
| :--- | :---: | :--- | :---: | :--- |
| `LAYER_ENGRAVE` | `3` | Green | `1` (First) | Surface engraving / alignment marks |
| `LAYER_LABELS` | `5` | Blue | `1` (First) | Part IDs and slot markings (vector strokes) |
| `LAYER_CUT_INNER` | `4` | Cyan | `2` (Second) | Interior holes, slots, bolt holes, T-slots |
| `LAYER_CUT_OUTER` | `1` | Red | `3` (Last) | Outer part perimeter contours |

## 3. Kerf, Tolerance & Joint Design Rules

### A. Kerf Calibration Before First Production Cut
1. Generate a test comb matching the stock nominal thickness:
   ```powershell
   .venv\Scripts\python.exe scripts\kerf_comb.py --thickness 3.0
   .venv\Scripts\python.exe scripts\rdworks_export.py designs\kerf_comb\kerf_comb_3.00mm_raw.dxf
   ```
2. Cut the DXF on the CO2 laser using target speed/power.
3. Slide the mating gauge strip into the slots, measure actual sheet thickness with calipers, and update `actual_thickness_mm`, `kerf_mm`, and `"calibrated": true` in `config/materials.json`.

### B. Interlocking Finger / Tab-and-Slot Formulas
Given `T = actual_thickness_mm`, `K = kerf_mm`, and `C = fit_clearance_mm` (`press_fit_clearance_mm` or `sliding_clearance_mm`):
- **Slot width:** `slot_w = nominal_w - K + C`
- **Tab width:** `tab_w = nominal_w + K`
- **Slot/Tab depth:** `depth = T` (flush) or `T + 0.2` (slight proud sand-flush)
- **Minimum tab width:** Never go below `min_tab_width_mm` from `config/materials.json` to prevent MDF/plywood delamination.

### C. Bolted / Captive Cross-Nut (T-Slot) Wood Joints
When assembling panels with machine screws + nuts (from `materials.json -> fasteners`):
- **Through-bolt hole diameter:** `clearance_hole_mm` (e.g., `4.4 mm` for `M4`).
- **T-slot cross-nut pocket:** Slot width = `clearance_hole_mm`, nut pocket width = `nut_width_mm - K` (tight press hold on hex flats), pocket depth = `nut_thickness_mm + 0.5 mm`, plus sufficient screw engagement past the nut.
- **Edge distance:** Center of any bolt hole or T-slot pocket must be at least `min_edge_distance_mm` from any outer edge.

## 4. Mandatory Export, Nesting & Visual Verification Pipeline

Never hand a raw CAD DXF directly to RDWorks. Always run:

1. **Optional 2D Nesting (for multi-part sheets):**
   - Primary (true-shape): `tools/nestbolt` CLI on clean DXF parts.
   - Fallback (bounding-box): `.venv\Scripts\python.exe scripts\nest_fallback.py <input.dxf> -o <nested.dxf> --spacing 4.0`.
2. **Clean, Validate & Preview 2D (`scripts/rdworks_export.py`):**
   ```powershell
   .venv\Scripts\python.exe scripts\rdworks_export.py <raw_or_nested.dxf> -o exports\dxf\<name>.dxf -p exports\previews\<name>_2d.png
   ```
   - Runs `vpype` (`deduplicate` + `linemerge` + `linesort`), enforces RDWorks layers/ACI colors, shifts to `(0, 0)`, checks `1400x1400mm` bounds, runs `ezdxf` audit, and saves a 2D PNG.
3. **3D Assembly Render (`scripts/blender_preview.py`):**
   ```powershell
   & "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" --background --factory-startup --python scripts\blender_preview.py -- --input designs\<product>\stl\*.stl --output exports\previews\<name>_3d.png
   ```
4. **Visual Inspection Gate:**
   - Open and visually inspect BOTH `exports/previews/<name>_2d.png` and `exports/previews/<name>_3d.png`.
   - Confirm zero duplicate/stray lines, readable part labels, inner cuts in cyan (`LAYER_CUT_INNER`), outer cuts in red (`LAYER_CUT_OUTER`), and zero interlocking clashes in the 3D render before delivering `exports/dxf/<name>.dxf`.
