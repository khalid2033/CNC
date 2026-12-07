# Smart Room, Lighting & Gaming IoT Pre-Wiring Guide

Design smart infrastructure **into the walls, desk, and CNC wood parts from day one** so zero messy wires or exposed power bricks appear in the finished room.

---

## 1. Pre-Wiring & Hidden Cable Infrastructure

1. **Dual-Height Wall Drops (Ideal Built-In Spec):**
   - **Lower Drop (`~550–600 mm` AFF, hidden behind desk):** `4–6` AC outlets (or dedicated UPS feed) + `2× Cat6A RJ45` Ethernet ports + brush pass-through conduit to upper TV/monitor drop.
   - **Upper Drop (`~1100–1200 mm` AFF, behind monitor):** AC outlet + pass-through conduit so monitor power & DisplayPort cables never dangle below the desktop.
2. **Concealed Rear Desk Cable Trough:**
   - Minimum internal cross-section: **`80 × 80 mm`** (`100 × 90 mm` ideal for bulky laptop/monitor bricks and surge bars).
   - Mount `60–80 mm` forward of desk rear edge (leaves room for clamp-on monitor arms and rear LED diffuser channel).
   - Laser-cut side pass-through slots (`30 × 50 mm` rounded oblongs) and magnetic drop-down service door for easy maintenance.
3. **Underware / openGrid Underside Grid (`tools\quackworks`):**
   - Screw `openGrid` base tiles to desk underside (`>= 580 mm` AFF, outside central knee zone); snap `Multiconnect` brackets for Mac Mini / NUC, audio interface, USB-C hub, surge strip, and individual cable channels.
4. **Floor-to-Desk Vertical Umbilical:**
   - Route AC + Ethernet inside a single braided sleeve, magnetic leg channel, or flexible cable spine down one rear desk leg (`>= 150 mm` slack for full sit-stand travel, or `>= 300 mm` flex loop for Zero-G recline travel).

---

## 2. Layered Lighting & Addressable LED (WLED / HyperHDR)

Match Atelier's lighting discipline (`docs/handbook/lighting.md` & `small-office.md`):

| Layer | Target Illuminance & CRI | Kelvin | Implementation |
| :--- | :--- | :--- | :--- |
| **1. Ambient General** | `200–300 lx`, `UGR <= 19`, `Ra >= 80` | `3500–4000 K` (day/work) | Dimmable ceiling linear/downlights; never place a bare spotlight directly above monitor (causes screen glare) |
| **2. Task / Keyboard** | `500 lx` on desk surface, `Ra >= 90` | `3500–4500 K` | Asymmetric **Monitor Light Bar** (`0` screen glare) or offset desk lamp outside camera frame |
| **3. Monitor Bias Light** | `10–15%` of screen peak luminance | `6500 K` (`Ra >= 90`) or Ambilight | Reduces eye fatigue in dark gaming sessions; sync via **HyperHDR** (`USB capture / screen grabber -> WLED UDP`) |
| **4. Accent / Wall Wash** | Soft grazing wash | `2200–3000 K` warm or RGBW | Embedded **CNC-routed `17×8 mm` aluminum diffuser channels** flush along desk rear edge and inside acoustic slat gaps |

### Addressable LED Hardware Sizing Checklist
- **Controller:** `ESP32` running **WLED** (supports multiple independent **Segments**: e.g. `Seg 0` Desk Rear Wall Wash, `Seg 1` Desk Underglow, `Seg 2` Acoustic Slat Accents, `Seg 3` Shelves).
- **LED Strip Choice:**
  - `SK6812 RGBW` (`5V`, `60 LEDs/m`, **Warm White 3000K** or **Neutral 4000K** channel) — best for dual Work + Gaming rooms because pure white looks clean, not bluish RGB white.
  - `WS2812B` (`5V`, `60 LEDs/m`) — budget pure RGB/Ambilight option.
- **Power Supply Sizing Formula:**
  - Budget **`60 mA` (`0.06 A`) per LED** at 100% full white (`~80 mA` for RGBW) + **`20%` headroom**:
    `I_PSU >= N_LEDs * 0.06 * 1.2` (e.g., `3 m × 60 LEDs/m = 180 LEDs` → `>= 13 A @ 5V`, use a dedicated `5V 15A` PSU + inline blade fuse).
  - **Safety Rules:** Never power long strips through the ESP32 USB port; add a `3.3V -> 5V` **logic level shifter** (`74AHCT125`) + `330 Ω` data resistor + `1000 µF` capacitor across 5V/GND at strip feed; inject power every `2.5–3.0 m` (`5V` drops voltage fast).

---

## 3. Smart Room & Desk Automation Architecture

| Component | Role in Smart Setup | Placement / Integration Note |
| :--- | :--- | :--- |
| **Home Assistant** | Central brain & scene orchestration | Automates Work, Gaming, Cinema, Focus, and Away modes |
| **24 GHz mmWave Radar Sensor** | True seated micro-motion presence | Mount `1.5–2.2 m` high angled at desk (`45°` cone); avoids lights turning off while sitting still (unlike PIR) |
| **Upsy Desky (`ESPHome`)** | Motorized sit-stand desk integration | Inline `RJ45` adapter on desk controller; exposes height presets (`Sit 735 mm`, `Stand 1080 mm`) and posture-change reminders |
| **HASS.Agent (Windows)** | PC ↔ Home Assistant telemetry & triggers | Launches Gaming scene (dim ceiling, enable HyperHDR, close motorized blinds) when game `.exe` opens; locks/sleeps room when PC locks |
| **OpenRGB** | Unified PC & peripheral lighting | Syncs motherboard, GPU, RAM, keyboard, mouse with WLED room state without vendor bloatware |
| **Smart Plugs w/ Power Metering** | Standby vampire-load cutoff & status | Monitors PC/monitor wattage (`> 80 W` = active work/gaming); cuts studio monitor amp & sub power automatically on room exit |
| **Thermal & Acoustic Control** | Quiet comfort (`PMV -0.5..+0.5`) | Trigger smart AC / exhaust fan if room temp rises `> 25 °C` during sustained GPU gaming loads |
