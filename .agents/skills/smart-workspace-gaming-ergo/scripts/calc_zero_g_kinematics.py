#!/usr/bin/env python
"""Zero-Gravity workstation kinematic, center-of-mass, actuator, and gantry calculator.

Computes reclined human segment geometry, CoM-balanced pivot placement, required linear
actuator thrust (N) & stroke (mm), optimal overhead monitor position perpendicular to gaze,
4040/4080 aluminum extrusion deflection, and exports a JSON spec + side-elevation schematic.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as patches
import matplotlib.pyplot as plt


EXTRUSION_I_MM4 = {
    "4040": 9.0e4,
    "4080": 6.5e5,
    "dual_4080": 1.3e6,
}


def compute_zero_g_spec(
    height_cm: float = 178.0,
    weight_kg: float = 82.0,
    recline_deg: float = 128.0,
    monitor_inches: float = 34.0,
    monitor_weight_kg: float = 10.0,
    extrusion: str = "4080",
    cradle_kg: float = 26.0,
) -> dict[str, Any]:
    """Calculate anthropometric posture, actuator sizing, monitor placement, and deflection."""
    h_m = height_cm / 100.0
    # Winter anthropometric segment proportions
    l_torso = 0.305 * h_m
    l_neck_eye = 0.125 * h_m
    l_thigh = 0.245 * h_m
    l_shank = 0.246 * h_m

    m_torso_head = 0.678 * weight_kg
    m_thigh = 0.200 * weight_kg
    m_shank = 0.122 * weight_kg
    m_total = weight_kg + cradle_kg

    # Posture kinematics anchored at hip (0.0, 0.48m)
    hip_x, hip_z = 0.0, 0.48
    thigh_elev_deg = 18.0
    knee_flex_deg = 135.0
    gaze_down_deg = 15.0

    # Backrest angle measured from +X axis (e.g. 18 + 128 = 146 deg => 34 deg above -X)
    torso_ang_deg = thigh_elev_deg + recline_deg
    shank_ang_deg = thigh_elev_deg - (180.0 - knee_flex_deg)  # -27 deg

    th_rad = math.radians(thigh_elev_deg)
    to_rad = math.radians(torso_ang_deg)
    sh_rad = math.radians(shank_ang_deg)

    knee_x = hip_x + l_thigh * math.cos(th_rad)
    knee_z = hip_z + l_thigh * math.sin(th_rad)
    ankle_x = knee_x + l_shank * math.cos(sh_rad)
    ankle_z = knee_z + l_shank * math.sin(sh_rad)
    shoulder_x = hip_x + l_torso * math.cos(to_rad)
    shoulder_z = hip_z + l_torso * math.sin(to_rad)
    # Head/eye forward of torso line by ~0.06m
    eye_x = shoulder_x + l_neck_eye * math.cos(to_rad) + 0.065 * math.cos(to_rad - math.pi / 2.0)
    eye_z = shoulder_z + l_neck_eye * math.sin(to_rad) + 0.065 * math.sin(to_rad - math.pi / 2.0)
    head_top_x = shoulder_x + 0.22 * math.cos(to_rad)
    head_top_z = shoulder_z + 0.22 * math.sin(to_rad)

    # Combined CoM in Zero-G posture
    com_torso = (hip_x + 0.55 * l_torso * math.cos(to_rad), hip_z + 0.55 * l_torso * math.sin(to_rad))
    com_thigh = (hip_x + 0.43 * l_thigh * math.cos(th_rad), hip_z + 0.43 * l_thigh * math.sin(th_rad))
    com_shank = (knee_x + 0.43 * l_shank * math.cos(sh_rad), knee_z + 0.43 * l_shank * math.sin(sh_rad))
    com_cradle = (hip_x - 0.03, hip_z - 0.03)

    x_com_reclined = (
        m_torso_head * com_torso[0] + m_thigh * com_thigh[0] + m_shank * com_shank[0] + cradle_kg * com_cradle[0]
    ) / m_total
    z_com_reclined = (
        m_torso_head * com_torso[1] + m_thigh * com_thigh[1] + m_shank * com_shank[1] + cradle_kg * com_cradle[1]
    ) / m_total

    # Upright work posture CoM (recline 100 deg, thigh 4 deg) for worst-case sweep balance
    to_up_rad = math.radians(104.0)
    th_up_rad = math.radians(4.0)
    x_com_upright = (
        m_torso_head * (hip_x + 0.55 * l_torso * math.cos(to_up_rad))
        + m_thigh * (hip_x + 0.43 * l_thigh * math.cos(th_up_rad))
        + m_shank * (hip_x + l_thigh * math.cos(th_up_rad) + 0.05)
        + cradle_kg * (hip_x + 0.01)
    ) / m_total

    # Optimal pivot located halfway between upright & reclined CoM
    pivot_x = 0.5 * (x_com_reclined + x_com_upright)
    pivot_z = 0.40
    max_com_offset = max(abs(x_com_reclined - pivot_x), abs(x_com_upright - pivot_x))
    # Plus +60mm user leaning allowance
    worst_d = max_com_offset + 0.06
    worst_torque_nm = m_total * 9.81 * worst_d

    # Linear actuator geometry (lever arm 0.28m, minimum angle 35 deg, SF = 2.5)
    lever_arm_m = 0.28
    sweep_rad = math.radians(recline_deg - 100.0)
    stroke_needed_mm = round(2.0 * lever_arm_m * math.sin(sweep_rad / 2.0) * 1000.0 * 1.15, 1)
    recommended_stroke_mm = next((s for s in (200, 250, 300, 350, 400) if s >= stroke_needed_mm), 400)
    actuator_req_n = (worst_torque_nm / (lever_arm_m * math.sin(math.radians(35.0)))) * 2.5
    recommended_actuator_n = next((r for r in (2000, 3000, 4000, 6000) if r >= actuator_req_n), 6000)

    # Overhead monitor placement along natural 15-deg downward gaze ray
    torso_normal_deg = torso_ang_deg - 90.0
    gaze_deg = torso_normal_deg - gaze_down_deg
    gaze_rad = math.radians(gaze_deg)
    d_view_m = max(0.65, min(1.05, 0.022 * monitor_inches))
    mon_x = eye_x + d_view_m * math.cos(gaze_rad)
    mon_z = eye_z + d_view_m * math.sin(gaze_rad)

    # Cantilever overhead gantry & beam deflection check
    mast_x = min(head_top_x, shoulder_x) - 0.18
    gantry_top_z = mon_z + 0.24
    cantilever_len_m = max(0.35, mon_x - mast_x)
    end_load_n = (monitor_weight_kg + 4.5) * 9.81
    e_pa = 69.0e9
    i_mm4 = EXTRUSION_I_MM4.get(extrusion, 6.5e5)
    i_m4 = i_mm4 * 1e-12
    deflection_mm = ((end_load_n * (cantilever_len_m ** 3)) / (3.0 * e_pa * i_m4)) * 1000.0

    # Base footprint anti-tip sled
    base_rear_x = mast_x - 0.25
    base_front_x = max(ankle_x, mon_x) + 0.12
    base_length_m = base_front_x - base_rear_x

    return {
        "inputs": {
            "height_cm": height_cm,
            "weight_kg": weight_kg,
            "recline_deg": recline_deg,
            "monitor_inches": monitor_inches,
            "monitor_weight_kg": monitor_weight_kg,
            "extrusion": extrusion,
            "cradle_kg": cradle_kg,
        },
        "posture_check": {
            "in_zero_g_sweet_spot": 120.0 <= recline_deg <= 135.0,
            "torso_from_horizontal_deg": round(180.0 - torso_ang_deg, 1),
            "gaze_elevation_deg": round(gaze_deg, 1),
            "eye_to_monitor_m": round(d_view_m, 3),
        },
        "joints_m": {
            "hip": [round(hip_x, 3), round(hip_z, 3)],
            "knee": [round(knee_x, 3), round(knee_z, 3)],
            "ankle": [round(ankle_x, 3), round(ankle_z, 3)],
            "shoulder": [round(shoulder_x, 3), round(shoulder_z, 3)],
            "eye": [round(eye_x, 3), round(eye_z, 3)],
            "head_top": [round(head_top_x, 3), round(head_top_z, 3)],
            "monitor_center": [round(mon_x, 3), round(mon_z, 3)],
            "com_reclined": [round(x_com_reclined, 3), round(z_com_reclined, 3)],
            "pivot": [round(pivot_x, 3), round(pivot_z, 3)],
        },
        "mechanics": {
            "total_moving_mass_kg": round(m_total, 1),
            "worst_case_static_torque_nm": round(worst_torque_nm, 1),
            "required_actuator_thrust_n_sf25": round(actuator_req_n, 1),
            "recommended_actuator_spec": f"24V DC Self-Locking >= {recommended_actuator_n}N, {recommended_stroke_mm}mm stroke (Hall/Pot feedback)",
            "computed_stroke_mm": stroke_needed_mm,
        },
        "gantry_and_base": {
            "rear_mast_x_m": round(mast_x, 3),
            "gantry_top_z_m": round(gantry_top_z, 3),
            "cantilever_length_m": round(cantilever_len_m, 3),
            "predicted_tip_deflection_mm": round(deflection_mm, 3),
            "gantry_stiffness_pass": deflection_mm < 2.0,
            "base_sled_range_m": [round(base_rear_x, 3), round(base_front_x, 3)],
            "base_sled_total_length_m": round(base_length_m, 3),
            "recommended_base_width_m": 0.80,
        },
    }


def render_profile_png(spec: dict[str, Any], out_png: Path) -> None:
    """Render clean 2D side-elevation kinematic schematic of Zero-G workstation."""
    j = spec["joints_m"]
    g = spec["gantry_and_base"]
    m = spec["mechanics"]
    p = spec["posture_check"]

    fig, ax = plt.subplots(figsize=(10.5, 6.8), dpi=160)
    fig.patch.set_facecolor("#0F131A")
    ax.set_facecolor("#161C26")

    bx0, bx1 = g["base_sled_range_m"]
    mast_x = g["rear_mast_x_m"]
    top_z = g["gantry_top_z_m"]
    mon_x, mon_z = j["monitor_center"]

    # Floor line
    ax.axhline(0.0, color="#475569", lw=2.0, zorder=1)
    # Base sled + Rear vertical mast + Cantilever arm + 45-deg triangulation gusset
    ax.plot([bx0, bx1], [0.04, 0.04], color="#94A3B8", lw=7.0, solid_capstyle="butt", zorder=3, label="4040/4080 Aluminum Frame")
    ax.plot([mast_x, mast_x], [0.04, top_z], color="#94A3B8", lw=7.0, solid_capstyle="butt", zorder=3)
    ax.plot([mast_x, mon_x], [top_z, top_z], color="#CBD5E1", lw=7.0, solid_capstyle="butt", zorder=3)
    ax.plot([mast_x, mast_x + 0.32], [top_z - 0.32, top_z], color="#64748B", lw=3.5, zorder=3)
    ax.plot([mon_x, mon_x], [top_z, mon_z + 0.03], color="#64748B", lw=3.0, zorder=3)

    # Seat cradle & actuator line
    piv_x, piv_z = j["pivot"]
    hip_x, hip_z = j["hip"]
    ax.plot([piv_x, piv_x], [0.04, piv_z], color="#64748B", lw=5.0, zorder=2)
    ax.plot([piv_x - 0.22, piv_x - 0.08], [0.06, piv_z - 0.05], color="#F59E0B", lw=4.0, zorder=4, label="24V Linear Actuator")
    ax.scatter([piv_x], [piv_z], color="#F59E0B", s=95, zorder=7, edgecolor="#0F131A", lw=1.5)
    ax.annotate(f"Main Pivot\n({piv_x:.2f}, {piv_z:.2f}m)", xy=(piv_x, piv_z), xytext=(piv_x - 0.62, piv_z - 0.04),
                color="#FBBF24", fontsize=8.5, fontweight="bold",
                arrowprops=dict(arrowstyle="->", color="#FBBF24", lw=1.1))

    # Human body links (ankle -> knee -> hip -> shoulder -> head)
    xs = [j["ankle"][0], j["knee"][0], hip_x, j["shoulder"][0], j["head_top"][0]]
    zs = [j["ankle"][1], j["knee"][1], hip_z, j["shoulder"][1], j["head_top"][1]]
    ax.plot(xs, zs, color="#38BDF8", lw=5.0, solid_capstyle="round", zorder=5, label="Zero-G Posture")
    ax.scatter(xs, zs, color="#E0F2FE", s=55, zorder=6)
    ax.scatter([j["eye"][0]], [j["eye"][1]], color="#22D3EE", s=65, zorder=7)

    # Center of Mass marker
    cx, cz = j["com_reclined"]
    ax.scatter([cx], [cz], color="#EF4444", marker="X", s=110, zorder=8, label="Combined CoM")
    ax.annotate("CoM", xy=(cx, cz), xytext=(cx + 0.14, cz - 0.14), color="#F87171", fontsize=8.5,
                fontweight="bold", arrowprops=dict(arrowstyle="->", color="#F87171", lw=1.1))

    # Gaze ray and Monitor screen tilted perpendicular to gaze
    ax.plot([j["eye"][0], mon_x], [j["eye"][1], mon_z], color="#10B981", lw=1.6, linestyle="--", zorder=4,
            label=f"15° Down Gaze ({p['eye_to_monitor_m']:.2f} m)")
    gaze_rad = math.radians(p["gaze_elevation_deg"])
    dx_m = 0.18 * math.sin(gaze_rad)
    dz_m = 0.18 * math.cos(gaze_rad)
    ax.plot([mon_x - dx_m, mon_x + dx_m], [mon_z + dz_m, mon_z - dz_m], color="#38BDF8", lw=7.5, zorder=6)
    ax.text(mon_x + 0.10, mon_z - 0.04, f"{spec['inputs']['monitor_inches']:.0f}\" Monitor\n({mon_x:.2f}, {mon_z:.2f}m)",
            color="#E0F2FE", fontsize=8.5, fontweight="bold", ha="left", va="center")

    # Summary engineering spec box (top-left, clear of geometry)
    stiff_badge = "PASS (<2mm)" if g["gantry_stiffness_pass"] else "UPGRADE PROFILE"
    info_txt = (
        f"Recline Angle: {spec['inputs']['recline_deg']:.0f}°  |  Moving Mass: {m['total_moving_mass_kg']} kg\n"
        f"Max Torque: {m['worst_case_static_torque_nm']} N·m  |  Actuator: {m['recommended_actuator_spec']}\n"
        f"Gantry ({spec['inputs']['extrusion']}, L={g['cantilever_length_m']} m): Deflection = {g['predicted_tip_deflection_mm']} mm [{stiff_badge}]\n"
        f"Anti-Tip Base Sled: {g['base_sled_total_length_m']} m × {g['recommended_base_width_m']} m"
    )
    ax.text(0.02, 0.96, info_txt, transform=ax.transAxes, va="top", ha="left", fontsize=8.6, color="#E2E8F0",
            bbox=dict(boxstyle="round,pad=0.55", facecolor="#1E293B", edgecolor="#38BDF8", lw=1.2))

    ax.set_title("Zero-Gravity Workstation — Kinematic & Structural Side Elevation", color="#F8FAFC",
                 fontsize=12.5, fontweight="bold", pad=12)
    ax.set_xlabel("Horizontal Position X (m)", color="#94A3B8", fontsize=9.5)
    ax.set_ylabel("Height Z (m)", color="#94A3B8", fontsize=9.5)
    ax.tick_params(colors="#94A3B8")
    ax.grid(True, color="#232B38", lw=0.6)
    ax.set_xlim(bx0 - 0.25, bx1 + 0.35)
    ax.set_ylim(-0.08, top_z + 0.45)
    ax.set_aspect("equal", adjustable="box")
    ax.legend(loc="lower right", facecolor="#1E293B", edgecolor="#475569", labelcolor="#E2E8F0", fontsize=8.2)
    plt.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=160, facecolor=fig.get_facecolor())
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compute Zero-Gravity workstation kinematics & structural spec.")
    parser.add_argument("--height-cm", type=float, default=178.0)
    parser.add_argument("--weight-kg", type=float, default=82.0)
    parser.add_argument("--recline-deg", type=float, default=128.0)
    parser.add_argument("--monitor-inches", type=float, default=34.0)
    parser.add_argument("--monitor-weight-kg", type=float, default=10.0)
    parser.add_argument("--extrusion", choices=("4040", "4080", "dual_4080"), default="4080")
    parser.add_argument("--cradle-kg", type=float, default=26.0)
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--out-png", required=True)
    args = parser.parse_args()

    spec = compute_zero_g_spec(
        height_cm=args.height_cm,
        weight_kg=args.weight_kg,
        recline_deg=args.recline_deg,
        monitor_inches=args.monitor_inches,
        monitor_weight_kg=args.monitor_weight_kg,
        extrusion=args.extrusion,
        cradle_kg=args.cradle_kg,
    )
    out_json = Path(args.out_json)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    render_profile_png(spec, Path(args.out_png))
    print(json.dumps({
        "in_zero_g_sweet_spot": spec["posture_check"]["in_zero_g_sweet_spot"],
        "gantry_stiffness_pass": spec["gantry_and_base"]["gantry_stiffness_pass"],
        "deflection_mm": spec["gantry_and_base"]["predicted_tip_deflection_mm"],
        "actuator": spec["mechanics"]["recommended_actuator_spec"],
    }, indent=2))


if __name__ == "__main__":
    main()
