# Smart Room Space Optimization Patterns ("Zero Wasted Centimeter")

Rules and patterns for maximizing usable volume in compact offices, bedrooms, gaming setups, and studios using **4-band vertical zoning**, modular wall/under-desk systems, and `.venv` mathematical solvers.

---

## 1. The 4-Band Vertical Wall Utilization Model

Never solve storage purely on the floor plane. Map every wall behind and beside the desk into 4 vertical bands:

| Height Band | Zone Role | Target Depth | Installed / CNC Systems to Use |
| :--- | :--- | :--- | :--- |
| **Zone 1 (`0–720 mm`)** | Under-desk & Floor Perimeter | `300–550 mm` | `QuackWorks` **Underware 2.0 / openGrid** cable & power-brick grid, suspended PC mount (`>= 100 mm` off floor), rolling drawer pedestal (`350–450 mm` W) outside `760 mm` knee zone, footrest |
| **Zone 2 (`720–1350 mm`)** | Active Reach & Surface Zone | `150–800 mm` | Desk surface (`750–850 mm` D), `120–140 mm` high **Monitor Desk Shelf / Riser** (doubles footprint above keyboard), clamp-on mic/camera arms, `Deskware` tray modules |
| **Zone 3 (`1350–2100 mm`)** | Vertical Gear & Acoustic Wall | `20–280 mm` | **IKEA SKÅDIS / Multiboard / openGrid** pegboards (headset, controllers, stream deck, router), CNC **Acoustic Wood Slat Panels** with hidden LED channels, shallow floating shelves (`200–250 mm` D, `>= 250 mm` above monitor top) |
| **Zone 4 (`2100–2700 mm`)** | High Archive / Overhead Storage | `280–380 mm` | High wall cabinets above desk or doorway for boxes, spare hardware, UPS/NAS ventilation shelf (`>= 200 mm` ceiling gap for airflow) |

---

## 2. Small-Room High-Density Layout Patterns (`5 m² – 12 m²`)

1. **Corner Anchor + Central Void Rule:** Push solid furniture (`desk`, `bed`, `tall cabinet`) flush to walls in an L- or U-perimeter so remaining free floor forms **one contiguous central circulation zone** instead of fragmented narrow strips.
2. **Door Swing Recovery:** If an inward-swinging hinged door blocks a desk/chair placement in rooms `< 3.0 m` wide, consider outward swing, sliding barn/pocket door, or placing shallow storage (`<= 300 mm` D) behind the door stop.
3. **Under-Desk Dead Space Capture:** Standard `1600 mm` desks have `~840 mm` outside the `760 mm` center knee clearance — split into `400 mm` under-desk drawer/PC bay on one flank + `Underware` cable/power grid mounted directly to the **underside** of the tabletop (`>= 580 mm` above floor so knees never hit bricks).
4. **Dual-Function Fold / Murphy Surfaces:** For hybrid bedroom + gaming offices `< 8 m²`, use wall-mounted fold-down side wings or `1400 mm` wall-to-wall spanning desktop with floating legs (eliminates side leg collision with chair wheels).
5. **Dual-Desk Layouts:**
   - *Linear Wall (`>= 2800–3200 mm` wide):* Two `1400–1600 mm` tops sharing a center `450 mm` drawer/printer bridge (keeps monitors away from side walls and isolates mic pickup).
   - *L-Corner Dual:* `90°` shared corner with `>= 1100 mm` chair separation radius.

---

## 3. CNC & Maker Ecosystems Already Installed (`tools\`)

| Ecosystem | Local Path | Best Use In Design |
| :--- | :--- | :--- |
| **QuackWorks** | `tools\quackworks` (`Underware`, `openGrid`, `Deskware`, `Multiconnect`, `ElectricalBoxes`) | Parametric OpenSCAD under-desk cable channels, power-brick holders, mini-PC mounts, wall grids |
| **Opendesk** | `tools\opendesk` (`lean-desk`, `lift-standing-desk`, `team-desk`, `pedestal`, `fin-bookshelf`) | Ready CNC `DXF/DWG` structural desk and shelving blueprints |
| **Standesk** | `tools\standesk` | Parametric OpenSCAD interlocking sit-stand wood desk with dogbones & flat DXF |
| **Furniture-Kit** | `tools\furniture-kit` | Parametric furniture BOM, cut lists & templates |
| **Acoustic Slat Wall Tiles (CO2 Laser)** | Built with `build123d` + `rdworks_export.py` | Cut modular `<= 1350×1350 mm` MDF/plywood slat & felt backers (`28 mm` slat, `16 mm` gap, `6–8 mm` wood over `9 mm` felt) fitting the `1400×1400 mm` laser bed |

---

## 4. Mathematical Optimization Pipeline (`.venv` Solvers)

When solving tight rooms or multi-unit storage, combine the installed Python solvers cleanly:
1. **`scripts/optimize_room_layout.py` (`shapely` + `rtree`):** Searches valid wall-aligned placements and rotations, strictly forbidding wall clipping, furniture overlap, door-swing conflicts, and ergonomic clearance violations while maximizing contiguous open floor and window glare comfort.
2. **`scipy.optimize.milp` (HiGHS):** Discrete selection / grid-slot assignment (e.g., choosing which pegboard modules, cabinet widths, or power drops fit wall budget and capacity limits).
3. **`pymoo` (NSGA-II):** Multi-objective Pareto trade-offs when balancing conflicting goals (e.g., maximizing desk width vs maximizing free center floor area vs minimizing walking distance).
4. **`py3dbp`:** 3D bin packing for drawer organizers (`Gridfinity`), cabinet shelves, and under-desk hardware boxes.
5. **`networkx`:** Shortest-path circulation verification (`door -> chair`, `door -> bed`) and smart cable-routing topology (`AC wall outlet -> UPS -> PC/Monitors/WLED`).
