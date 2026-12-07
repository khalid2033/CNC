---
name: smart-workspace-gaming-ergo
description: >-
  End-to-end engineering workflow for designing smart rooms (zero wasted space),
  ergonomic offices, gaming rooms, custom gaming desks, and motorized Zero-Gravity
  workstations. Combines anthropometric & ANSI/BIFMA/Neufert clearance checks,
  rtree/shapely spatial layout optimization, Zero-G CoM/actuator kinematics, smart
  IoT/WLED/cable pre-wiring, Atelier Blender 5.2 OPTIX rendering, and CNC laser
  fabrication via build123d + rdworks_export.py. Activate whenever designing a
  home office, gaming room, smart compact room, custom desk, or Zero-G rig.
---

# Smart Workspace, Gaming Room & Zero-Gravity Workstation Design

Follow this 6-phase closed-loop workflow for any room layout, gaming setup, custom desk, or Zero-Gravity (`Zero-G`) cockpit request. Load only the reference file(s) needed for the active task.

## Reference Library & Helpers

| Resource | When to Read / Run |
| :--- | :--- |
| [ergonomics-and-clearances.md](./references/ergonomics-and-clearances.md) | Desk depth/height, monitor distances, chair pullback, door/window glare rules |
| [zero-gravity-engineering.md](./references/zero-gravity-engineering.md) | Zero-G posture angles, CoM pivot balance, linear actuators, `4040`/`4080` gantry stiffness |
| [space-optimization-patterns.md](./references/space-optimization-patterns.md) | 4-band vertical walls, compact rooms, `QuackWorks`/`Opendesk`/`build123d` & `.venv` solvers |
| [smart-room-iot-infrastructure.md](./references/smart-room-iot-infrastructure.md) | Hidden cable troughs, dual-height drops, WLED/HyperHDR sizing, Home Assistant/ESPHome |
| [sample_gaming_room.json](./resources/sample_gaming_room.json) | Starter JSON schema for room boundaries, openings, and furniture inventory |
| [optimize_room_layout.py](./scripts/optimize_room_layout.py) | Clash-free layout solver (`rtree` + `shapely`) exporting JSON + 2D floorplan PNG |
| [calc_zero_g_kinematics.py](./scripts/calc_zero_g_kinematics.py) | Zero-G joint kinematics, actuator thrust/stroke, and beam deflection schematic |

---

## 6-Phase Closed-Loop Workflow

### Phase 1 — Intake & Constraints
Collect exact physical limits before modeling:
1. **Room shell & openings:** Width, depth, ceiling height (`m`), door wall/offset/width/swing direction, window wall/offset/sill/head height.
2. **Design mode:** `Office`, `Gaming Battlestation`, `Smart Compact Room`, `Dual Setup`, or `Zero-G Workstation`.
3. **Gear & furniture inventory:** Monitor sizes/count, PC tower size, chair/bed/storage items, and desired materials/CNC stock (`config/materials.json`).
4. Never invent unverified room dimensions; label any placeholders explicitly as assumptions.

### Phase 2 — Ergonomics & Space-Optimization Gate
Verify zero clashes and strict ergonomic compliance mathematically **before** opening Blender:
- **For Rooms & Desks:** Build a room JSON modeled on [sample_gaming_room.json](./resources/sample_gaming_room.json) and run:
  ```powershell
  .venv\Scripts\python.exe .agents\skills\smart-workspace-gaming-ergo\scripts\optimize_room_layout.py `
    --input designs\<project>\room.json `
    --out-json designs\<project>\layout.json `
    --out-png exports\previews\<project>_plan_2d.png
  ```
  - Enforce `audit_passed: true`, zero door-swing overlap, `>= 900 mm` chair pullback, `>= 750 mm` walking path, and optimal window glare angle (`90°` perpendicular preferred).
  - For cabinet/drawer packing or multi-objective layout tradeoffs, leverage `.venv` packages (`py3dbp`, `scipy.optimize.milp`, `pymoo`, `networkx`).
- **For Zero-G Cockpits:** Run:
  ```powershell
  .venv\Scripts\python.exe .agents\skills\smart-workspace-gaming-ergo\scripts\calc_zero_g_kinematics.py `
    --height-cm 178 --weight-kg 82 --recline-deg 128 --monitor-inches 34 --extrusion 4080 `
    --out-json designs\<project>\zerog_spec.json `
    --out-png exports\previews\<project>_zerog_2d.png
  ```
  - Confirm `in_zero_g_sweet_spot: true` (`120°–135°`), `gantry_stiffness_pass: true` (`< 2.0 mm` tip deflection), and anti-tip sled length.
- Inspect the generated 2D PNGs via `read_file` before advancing.

### Phase 3 — Smart IoT & 4-Band Vertical Wall Plan
Overlay infrastructure onto the validated 2D layout:
1. Map walls across **Zone 1 (`0–720 mm`)** through **Zone 4 (`2100–2700 mm`)** per [space-optimization-patterns.md](./references/space-optimization-patterns.md).
2. Reserve under-desk `QuackWorks` (`tools\quackworks`) **Underware/openGrid** mounting zones outside the `760 mm` central knee box.
3. Specify dual-height wall drops (`600 mm` & `1150 mm`), `>= 80×80 mm` concealed desk cable trough, `17×8 mm` LED channels (`WLED` + `5V` PSU amperage budget), and sensor/automation hooks (`mmWave`, `Upsy Desky`, `HASS.Agent`, `HyperHDR`).

### Phase 4 — 3D Scene Build & Photoreal Render (Atelier MCP + Blender 5.2)
If Blender 5.2 is connected via `atelier` MCP (`.\scripts\launch_blender_mcp.ps1` on port `9876`):
1. Build the room shell with open camera-facing sides (avoid placing solid walls between the hero camera and desk) using exact dimensions from `layout.json` / `zerog_spec.json`.
2. Ground all furniture cleanly (`place_on_ground` / exact `z = 0.0`) and respect Atelier's lighting hierarchy (`setup_lighting` + desk task/bias lights, `UGR <= 19` discipline).
3. Frame views with `frame_camera_to_objects` and render via `render_image` (`engine="CYCLES"`, `use_gpu=True`, `resolution=[1280, 720]` or higher).
   - **Blender 5.2 Color Management Rule:** When using `view_transform="AgX"`, pass `look="AgX - Medium High Contrast"` (never `"Medium High Contrast"`).
4. Inspect every rendered PNG visually via `read_file` and fix framing, floating parts, or exposure before proceeding.

### Phase 5 — Parametric CNC & Fabrication Outputs
Whenever producing physical custom desks, acoustic wood slat tiles, cable trays, pegboard mounts, or Zero-G side fairings/lap trays:
1. Reuse or adapt blueprints from `tools\opendesk`, `tools\standesk`, `tools\furniture-kit`, or `tools\quackworks`.
2. Write parametric 3D/2D assemblies in `build123d` (`.venv\Scripts\python.exe`) with `bd_warehouse` fasteners and material thickness/kerf from `config/materials.json`.
3. Export 2D cut sheets through the mandatory RDWorks gate:
   ```powershell
   .venv\Scripts\python.exe scripts\rdworks_export.py <raw.dxf> -o exports\dxf\<name>.dxf -p exports\previews\<name>_cnc_2d.png
   ```
   Confirm `<= 1400×1400 mm` bed bounds, canonical ACI layers, and Blender 3D assembly preview (`scripts/blender_preview.py`) per `cnc-laser-rdworks`.
4. Compile a complete **Bill of Materials (BOM)** covering wood/acrylic sheets, `4040/4080` extrusions, actuator/hardware fasteners, and LED/IoT electronics (including PSU amperage).

### Phase 6 — Final Verification Gate
Never deliver a design until you have verified:
- [ ] `optimize_room_layout.py` / `calc_zero_g_kinematics.py` passed and their 2D PNGs were visually inspected.
- [ ] Blender 5.2 Cycles GPU render PNG was visually inspected (zero wall occlusion, zero clipping).
- [ ] Any CNC DXF passed `scripts/rdworks_export.py` and its 2D layer preview was inspected.
