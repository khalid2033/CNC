# Zero-Gravity Workstation & Gaming Cockpit Engineering

Design rules for reclined Zero-Gravity (`Zero-G`) workstations and motorized gaming/dev cockpits (hybrid `4040`/`4080` T-slot aluminum + CNC-cut wood/acrylic panels). Always validate geometry with `scripts/calc_zero_g_kinematics.py` before CAD modeling.

---

## 1. Zero-Gravity Posture Geometry

| Biomechanical Parameter | Acceptable Range | Sweet Spot | Purpose |
| :--- | :--- | :--- | :--- |
| Torso-to-thigh open angle | `120°–135°` | `128°` | Minimizes lumbar disc compression vs `90°` upright sitting |
| Torso recline from horizontal | `35°–50°` | `42°` | Transfers upper-body weight smoothly onto full backrest & headrest |
| Knee flexion angle | `130°–145°` | `135°` | Supports lower legs without hamstring tension |
| Footrest elevation | Heart-level to `+50 mm` above | Near heart height | Reduces lower-leg venous pooling during long sessions |
| Gaze downward depression | `10°–20°` below torso-normal | `15°` | Keeps cervical spine neutral; **never** force neck flexion upward |

### Mode Presets (Programmable Actuator Memory)
1. **Work / Typing Upright:** Torso-thigh `100°–105°`, torso tilt `75°–80°` from horizontal.
2. **Relaxed Gaming / Controller:** Torso-thigh `115°–120°`.
3. **True Zero-G Mode:** Torso-thigh `128°–135°`, overhead monitor gantry tilted forward to match `15°` downward gaze.

---

## 2. Center of Mass (CoM), Pivot & Linear Actuator Sizing

1. **Pivot Placement Rule:** Locate the main cradle rotation pivot within **`±50 mm`** (horizontally) of the combined `(user + seat cradle)` Center of Mass in mid-recline. A well-balanced pivot turns the actuator into a smooth positioner/lock instead of lifting dead weight.
2. **Static Torque Estimate:**
   $$\tau_{\text{static}} = m_{\text{total}} \cdot g \cdot d_{\text{CoM}} \cdot \cos(\theta_{\text{worst}})$$
   where $m_{\text{total}} = m_{\text{user}} + m_{\text{cradle}}$, $g = 9.81\text{ m/s}^2$, and $d_{\text{CoM}}$ is the horizontal offset from the pivot to CoM.
3. **Actuator Required Thrust:**
   $$F_{\text{req}} = \frac{\tau_{\text{static}}}{r_{\text{arm}} \cdot \sin(\alpha_{\min})} \cdot SF$$
   - Use **Safety Factor `SF >= 2.5`** (accounts for dynamic shift, friction, and off-center leaning).
   - Minimum lever arm $r_{\text{arm}} \ge 220\text{ mm}$ and minimum bell-crank angle $\alpha_{\min} \ge 30^\circ$ across the full travel range.
4. **Recommended Hardware Spec:**
   - **Type:** `24V DC` (or `12V DC`) heavy-duty worm/acme screw linear actuator (**self-locking** when power cuts — never use non-locking gas springs alone for heavy overhead loads).
   - **Thrust Rating:** `3000 N – 6000 N` (`~300–600 kgf`) rated push/pull load.
   - **Stroke:** `200 – 400 mm` depending on lever arm (`250–300 mm` typical).
   - **Position Sensing:** Built-in **Hall-effect** or **potentiometer feedback** wired to an ESP32/H-bridge controller (`BTS7960` / `VNH5019` + limit switches) for preset memory and Home Assistant integration.
   - **Safety Hardware:** Mechanical hard end-stops (`bumpers`), emergency stop switch within easy right-hand reach, and side pinch-point guards cut from MDF/acrylic.

---

## 3. Structural Chassis & Anti-Bounce Overhead Gantry

| Structural Zone | Recommended Profile | Engineering Rule |
| :--- | :--- | :--- |
| Base Sled / Frame | `40×40 mm` or `40×80 mm` T-slot aluminum | Base footprint width `>= 750 mm`; rear sled extends `>= 250 mm` **behind** the reclined head vertical projection so center of gravity stays safely inside support polygon |
| Cantilevered Overhead Arch / Spine | Dual `40×80 mm` (or `45×90 mm` / `1530`) | Single `40×40` beams vibrate on every keystroke; keep predicted tip deflection `< 2.0 mm` under monitor + VESA arm load |
| Spine-to-Base Junction | `45°` diagonal triangulation gusset + twin steel joining plates | Eliminates forward/backward pitching resonance |
| Monitor Crossbar | `40×40 mm` or `40×80 mm` VESA rail | Supports `1–3` monitors (`<= 25 kg` total) with locking tilt brackets and safety tether cable |
| Articulated Lap / Keyboard Tray | Swing-arm on heavy friction/indexed pivot (`>= 650 × 260 mm`) | Must lock rigidly at tilt angle matching forearm angle (`~20°–35°` tilt in Zero-G), with raised front wrist lip (`12–15 mm`) so keyboard/mouse never slide toward chest |

### Cantilever Deflection Sanity Check
For an overhead beam of length $L$, modulus $E = 69\text{ GPa}$ (6063-T5 aluminum), second moment of area $I$, and end load $W$:
$$\delta_{\max} = \frac{W \cdot L^3}{3 E I}$$
Reference strong-axis moments of inertia:
- `4040` profile: $I \approx 9.0 \times 10^4\text{ mm}^4$ (avoid for long cantilevers `> 500 mm`)
- `4080` profile (80 mm vertical): $I \approx 6.5 \times 10^5\text{ mm}^4$ (~7× stiffer; target `< 1.5–2.0 mm` static tip deflection)
- Dual parallel `4080` beams: $I_{\text{eff}} \approx 1.3 \times 10^6\text{ mm}^4$.

---

## 4. Hybrid CNC + Aluminum Fabrication Strategy

Build the **load-bearing skeleton** from standard `4040`/`4080` aluminum extrusion (planned with `build123d` / `MayCad`), and fabricate **ergonomic fairings, trays, and cable channels** on the `1400×1400 mm` CO2 Laser / CNC:
1. **Side Fairings & Pinch Guards (`6 mm` or `8 mm` MDF / Plywood):** Bolt directly into T-slots using `M5`/`M6` roll-in T-nuts (`bd_warehouse` hardware specs) to hide actuators, wiring, and sharp brackets.
2. **Contoured Keyboard/Mouse Lap Tray (`6 mm` Plywood / Acrylic inlay):** Engraved wrist-rest channel, mouse fence lip, and magnetic retention slots.
3. **Under-Seat Electronics Bay:** Houses `24V PSU`, actuator controller (`ESP32`), USB hub, and power strip inside a ventilated slotted wood enclosure.
4. **Monitor Rear Cable Shroud:** Laser-cut lightweight cover channeling DisplayPort/power + WLED wiring cleanly down the `4080` spine.
