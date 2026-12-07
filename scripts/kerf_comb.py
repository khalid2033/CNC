"""Parametric Kerf Calibration Test Comb generator for CO2 Laser (RDWorks).

Generates a graduated slot comb plus a matching test gauge strip in mm DXF
using canonical RDWorks layers (LAYER_CUT_OUTER, LAYER_CUT_INNER, LAYER_LABELS,
LAYER_ENGRAVE).
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import ezdxf

from vector_font import write_text_to_dxf_msp

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MACHINE_CFG_PATH = PROJECT_ROOT / "config" / "machine.json"
MATERIALS_CFG_PATH = PROJECT_ROOT / "config" / "materials.json"


def load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def setup_dxf_document(machine_cfg: dict) -> ezdxf.document.Drawing:
    doc = ezdxf.new(machine_cfg.get("dxf_version", "R2000"))
    doc.header["$INSUNITS"] = machine_cfg.get("dxf_insunits", 4)
    doc.header["$MEASUREMENT"] = machine_cfg.get("dxf_measurement", 1)
    for layer_name, spec in machine_cfg["layers"].items():
        if layer_name in doc.layers:
            doc.layers.get(layer_name).color = spec["aci"]
        else:
            doc.layers.add(layer_name, color=spec["aci"])
    return doc


def circle_points(cx: float, cy: float, diameter: float, segments: int = 36) -> list[tuple[float, float]]:
    r = diameter / 2.0
    pts = [
        (cx + r * math.cos(2.0 * math.pi * i / segments), cy + r * math.sin(2.0 * math.pi * i / segments))
        for i in range(segments)
    ]
    pts.append(pts[0])
    return pts


def build_kerf_comb(
    thickness: float,
    min_delta: float,
    max_delta: float,
    step: float,
    slot_depth: float,
    tooth_width: float,
    output_path: Path,
) -> dict:
    machine_cfg = load_json(MACHINE_CFG_PATH)
    doc = setup_dxf_document(machine_cfg)
    msp = doc.modelspace()

    # Build exact slot widths rounded cleanly to 0.001 mm
    num_steps = int(round((max_delta - min_delta) / step)) + 1
    slot_widths = [round(thickness + min_delta + i * step, 3) for i in range(num_steps)]
    if any(w <= 0.2 for w in slot_widths):
        raise ValueError(f"Slot width became non-positive for thickness={thickness}, min_delta={min_delta}")

    side_margin = 14.0
    comb_height = slot_depth + 28.0
    total_comb_width = 2.0 * side_margin + sum(slot_widths) + (len(slot_widths) - 1) * tooth_width

    # Build continuous comb outer boundary counter-clockwise
    outer_pts: list[tuple[float, float]] = [
        (0.0, 0.0),
        (total_comb_width, 0.0),
        (total_comb_width, comb_height),
    ]

    # Compute slot X spans left-to-right, then emit right-to-left along top edge
    slots_meta: list[tuple[float, float, float]] = []  # (x_left, x_right, width)
    cursor_x = side_margin
    for w in slot_widths:
        slots_meta.append((cursor_x, cursor_x + w, w))
        cursor_x += w + tooth_width

    slot_bottom_y = comb_height - slot_depth
    for x_left, x_right, _ in reversed(slots_meta):
        outer_pts.append((x_right, comb_height))
        outer_pts.append((x_right, slot_bottom_y))
        outer_pts.append((x_left, slot_bottom_y))
        outer_pts.append((x_left, comb_height))

    outer_pts.append((0.0, comb_height))
    outer_pts.append((0.0, 0.0))

    msp.add_lwpolyline(outer_pts, dxfattribs={"layer": "LAYER_CUT_OUTER", "color": 256})

    # Hanging hole on comb (cut before outer contour)
    msp.add_lwpolyline(
        circle_points(7.0, 7.0, 5.0),
        dxfattribs={"layer": "LAYER_CUT_INNER", "color": 256},
    )

    # Slot width labels rotated 90 deg vertically below each slot
    for x_left, x_right, w in slots_meta:
        cx = 0.5 * (x_left + x_right)
        write_text_to_dxf_msp(
            msp,
            text=f"{w:.2f}",
            x=cx,
            y=slot_bottom_y - 2.5,
            height=2.6,
            layer="LAYER_LABELS",
            align="right",
            valign="center",
            angle_deg=90.0,
        )

    # Comb title along the bottom strip
    write_text_to_dxf_msp(
        msp,
        text=f"KERF COMB T={thickness:.2f}MM STEP={step:.2f}",
        x=total_comb_width * 0.5 + 3.0,
        y=3.5,
        height=3.2,
        layer="LAYER_ENGRAVE",
        align="center",
        valign="bottom",
    )

    # Mating test gauge strip beside the comb
    gauge_x0 = total_comb_width + 10.0
    gauge_w = 22.0
    gauge_h = max(comb_height, 50.0)
    gauge_pts = [
        (gauge_x0, 0.0),
        (gauge_x0 + gauge_w, 0.0),
        (gauge_x0 + gauge_w, gauge_h),
        (gauge_x0, gauge_h),
        (gauge_x0, 0.0),
    ]
    msp.add_lwpolyline(gauge_pts, dxfattribs={"layer": "LAYER_CUT_OUTER", "color": 256})
    msp.add_lwpolyline(
        circle_points(gauge_x0 + gauge_w * 0.5, gauge_h - 7.0, 5.0),
        dxfattribs={"layer": "LAYER_CUT_INNER", "color": 256},
    )
    write_text_to_dxf_msp(
        msp,
        text="GAUGE",
        x=gauge_x0 + gauge_w * 0.5,
        y=gauge_h * 0.45,
        height=3.0,
        layer="LAYER_LABELS",
        align="center",
        valign="center",
        angle_deg=90.0,
    )
    write_text_to_dxf_msp(
        msp,
        text=f"T{thickness:.2f}",
        x=gauge_x0 + gauge_w * 0.5,
        y=5.0,
        height=2.4,
        layer="LAYER_ENGRAVE",
        align="center",
        valign="bottom",
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(str(output_path))

    return {
        "thickness_mm": thickness,
        "slot_widths_mm": slot_widths,
        "total_width_mm": round(gauge_x0 + gauge_w, 2),
        "total_height_mm": round(gauge_h, 2),
        "output": str(output_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate parametric kerf calibration comb DXF.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--thickness", type=float, help="Nominal material thickness in mm (e.g. 3.0).")
    group.add_argument("--material", type=str, help="Material key from config/materials.json.")
    parser.add_argument("--min-delta", type=float, default=-0.30, help="Min offset from thickness (mm).")
    parser.add_argument("--max-delta", type=float, default=0.20, help="Max offset from thickness (mm).")
    parser.add_argument("--step", type=float, default=0.05, help="Step increment (mm).")
    parser.add_argument("--slot-depth", type=float, default=12.0, help="Depth of test slots (mm).")
    parser.add_argument("--tooth-width", type=float, default=10.0, help="Width between slots (mm).")
    parser.add_argument("-o", "--output", type=str, default=None, help="Output DXF path.")
    args = parser.parse_args()

    if args.material:
        mat_cfg = load_json(MATERIALS_CFG_PATH)
        if args.material not in mat_cfg["materials"]:
            raise SystemExit(f"Unknown material '{args.material}'. Available: {list(mat_cfg['materials'].keys())}")
        thickness = float(mat_cfg["materials"][args.material]["actual_thickness_mm"])
    elif args.thickness is not None:
        thickness = float(args.thickness)
    else:
        mat_cfg = load_json(MATERIALS_CFG_PATH)
        default_mat = mat_cfg["default_material"]
        thickness = float(mat_cfg["materials"][default_mat]["actual_thickness_mm"])

    out = (
        Path(args.output)
        if args.output
        else PROJECT_ROOT / "designs" / "kerf_comb" / f"kerf_comb_{thickness:.2f}mm_raw.dxf"
    )
    info = build_kerf_comb(
        thickness=thickness,
        min_delta=args.min_delta,
        max_delta=args.max_delta,
        step=args.step,
        slot_depth=args.slot_depth,
        tooth_width=args.tooth_width,
        output_path=out,
    )
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
