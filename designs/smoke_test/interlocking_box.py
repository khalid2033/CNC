"""Smoke test parametric 5-panel interlocking finger-joint box in build123d.

Reads material parameters from config/materials.json, builds 5 interlocking
3D panels with zero solid interference, exports per-part & combined STL meshes
for Blender 3D preview, and exports a flat 2D DXF for rdworks_export.py.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import ezdxf
from build123d import Box, Cylinder, Location, export_stl

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from vector_font import write_text_to_dxf_msp  # noqa: E402

MATERIALS_CFG_PATH = PROJECT_ROOT / "config" / "materials.json"
MACHINE_CFG_PATH = PROJECT_ROOT / "config" / "machine.json"


def load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def make_box_world(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float):
    w, d, h = x1 - x0, y1 - y0, z1 - z0
    cx, cy, cz = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
    return Location((cx, cy, cz)) * Box(w, d, h)


def make_handle_cutout_y(cx: float, cy_mid: float, cz: float, slot_w: float, slot_h: float, thickness: float):
    """Oblong handle slot along X-Z cut through a Y-normal wall."""
    r = slot_h * 0.5
    inner_w = max(slot_w - slot_h, 0.1)
    depth = thickness + 4.0
    center_box = Location((cx, cy_mid, cz)) * Box(inner_w, depth, slot_h)
    c_left = Location((cx - inner_w * 0.5, cy_mid, cz), (90, 0, 0)) * Cylinder(r, depth)
    c_right = Location((cx + inner_w * 0.5, cy_mid, cz), (90, 0, 0)) * Cylinder(r, depth)
    return center_box + c_left + c_right


def extract_panel_2d_outline_with_slots(
    width: float,
    height: float,
    bottom_tabs: list[tuple[float, float]] | None = None,
    bottom_notches: list[tuple[float, float]] | None = None,
    top_notches: list[tuple[float, float]] | None = None,
    left_bands: list[tuple[float, float, bool]] | None = None,
    right_bands: list[tuple[float, float, bool]] | None = None,
    tab_depth: float = 3.0,
    kerf: float = 0.0,
) -> list[tuple[float, float]]:
    """Build exact 2D polygon perimeter for a panel in local (u, v) coordinates.

    For simplicity & precision, build via Shapely union/difference of exact
    2D rectangles so kerf compensation on tabs/slots is clean and watertight!
    """
    from shapely.geometry import box as sbox
    from shapely.ops import unary_union

    # Base body rectangle: for walls, v runs [tab_depth, height] and bottom tabs extend to [0, tab_depth]
    # For bottom panel, use build_bottom_2d_outline directly.
    body = sbox(tab_depth, tab_depth, width - tab_depth, height)
    parts = [body]

    # Bottom tabs (protrude downward to v=0)
    for x0, x1 in bottom_tabs or []:
        parts.append(sbox(x0 - kerf * 0.5, 0.0, x1 + kerf * 0.5, tab_depth + 0.01))

    # Left & Right finger bands along vertical edges
    for z0, z1, is_tab in left_bands or []:
        if is_tab:
            parts.append(sbox(0.0, z0 - kerf * 0.5, tab_depth + 0.01, z1 + kerf * 0.5))
    for z0, z1, is_tab in right_bands or []:
        if is_tab:
            parts.append(sbox(width - tab_depth - 0.01, z0 - kerf * 0.5, width, z1 + kerf * 0.5))

    geom = unary_union(parts)
    if bottom_notches:
        for x0, x1 in bottom_notches:
            geom = geom.difference(sbox(x0 + kerf * 0.5, 0.0, x1 - kerf * 0.5, tab_depth))
    if top_notches:
        for x0, x1 in top_notches:
            geom = geom.difference(sbox(x0 + kerf * 0.5, height - tab_depth, x1 - kerf * 0.5, height))

    coords = list(geom.exterior.coords)
    return [(round(float(x), 4), round(float(y), 4)) for x, y in coords]


def main() -> int:
    parser = argparse.ArgumentParser(description="Build smoke test interlocking finger-joint box.")
    parser.add_argument("--material", default="mdf_3mm", help="Material key from config/materials.json.")
    parser.add_argument("--width", type=float, default=120.0, help="Outer box width X (mm).")
    parser.add_argument("--depth", type=float, default=90.0, help="Outer box depth Y (mm).")
    parser.add_argument("--height", type=float, default=65.0, help="Outer box height Z (mm).")
    args = parser.parse_args()

    mat_cfg = load_json(MATERIALS_CFG_PATH)
    machine_cfg = load_json(MACHINE_CFG_PATH)
    mat = mat_cfg["materials"][args.material]

    T = float(mat["actual_thickness_mm"])
    K = float(mat["kerf_mm"])
    W, D, H = float(args.width), float(args.depth), float(args.height)

    # Finger joint spans (carefully non-overlapping at corners)
    fb_bottom_tabs = [(18.0, 38.0), (50.0, 70.0), (82.0, 102.0)]
    lr_bottom_tabs = [(15.0, 35.0), (55.0, 75.0)]

    # 5 vertical finger bands from Z=T to Z=H
    band_h = (H - T) / 5.0
    z_edges = [round(T + i * band_h, 4) for i in range(6)]
    # Band 0,2,4 -> Front/Back own corner; Band 1,3 -> Left/Right own corner
    fb_bands = [(z_edges[i], z_edges[i + 1], (i % 2 == 0)) for i in range(5)]
    lr_bands = [(z_edges[i], z_edges[i + 1], (i % 2 == 1)) for i in range(5)]

    # --- 1. Build exact 3D solids in build123d (nominal kerf=0 for flush assembly) ---
    bottom_3d = make_box_world(0.0, W, 0.0, D, 0.0, T)
    for x0, x1 in fb_bottom_tabs:
        bottom_3d = bottom_3d - make_box_world(x0, x1, 0.0, T, 0.0, T)
        bottom_3d = bottom_3d - make_box_world(x0, x1, D - T, D, 0.0, T)
    for y0, y1 in lr_bottom_tabs:
        bottom_3d = bottom_3d - make_box_world(0.0, T, y0, y1, 0.0, T)
        bottom_3d = bottom_3d - make_box_world(W - T, W, y0, y1, 0.0, T)

    def build_fb_wall_3d(y0: float, y1: float):
        solid = make_box_world(T, W - T, y0, y1, T, H)
        for x0, x1 in fb_bottom_tabs:
            solid = solid + make_box_world(x0, x1, y0, y1, 0.0, T)
        for z0, z1, is_tab in fb_bands:
            if is_tab:
                solid = solid + make_box_world(0.0, T, y0, y1, z0, z1)
                solid = solid + make_box_world(W - T, W, y0, y1, z0, z1)
        solid = solid - make_handle_cutout_y(W * 0.5, 0.5 * (y0 + y1), H - 18.0, 36.0, 10.0, T)
        return solid

    def build_lr_wall_3d(x0: float, x1: float):
        solid = make_box_world(x0, x1, T, D - T, T, H)
        for y0, y1 in lr_bottom_tabs:
            solid = solid + make_box_world(x0, x1, y0, y1, 0.0, T)
        for z0, z1, is_tab in lr_bands:
            if is_tab:
                solid = solid + make_box_world(x0, x1, 0.0, T, z0, z1)
                solid = solid + make_box_world(x0, x1, D - T, D, z0, z1)
        return solid

    front_3d = build_fb_wall_3d(0.0, T)
    back_3d = build_fb_wall_3d(D - T, D)
    left_3d = build_lr_wall_3d(0.0, T)
    right_3d = build_lr_wall_3d(W - T, W)

    panels_3d = {
        "bottom": bottom_3d,
        "front": front_3d,
        "back": back_3d,
        "left": left_3d,
        "right": right_3d,
    }

    # Check zero solid interference between all pairs
    max_overlap_vol = 0.0
    names = list(panels_3d.keys())
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            inter = panels_3d[names[i]].intersect(panels_3d[names[j]])
            vol = float(inter.volume) if inter is not None else 0.0
            max_overlap_vol = max(max_overlap_vol, vol)
            if vol > 1e-3:
                raise RuntimeError(f"Solid interference between {names[i]} and {names[j]}: {vol:.4f} mm^3")

    out_dir = Path(__file__).resolve().parent
    stl_dir = out_dir / "stl"
    stl_dir.mkdir(parents=True, exist_ok=True)

    for pname, solid in panels_3d.items():
        export_stl(solid, str(stl_dir / f"{pname}.stl"))

    combined = bottom_3d + front_3d + back_3d + left_3d + right_3d
    export_stl(combined, str(out_dir / "box_assembly.stl"))

    # --- 2. Build flat kerf-compensated 2D DXF layout ---
    from shapely.geometry import box as sbox
    from shapely.geometry import Point

    bottom_geom = sbox(0.0, 0.0, W, D)
    for x0, x1 in fb_bottom_tabs:
        bottom_geom = bottom_geom.difference(sbox(x0 + K * 0.5, 0.0, x1 - K * 0.5, T - K * 0.5))
        bottom_geom = bottom_geom.difference(sbox(x0 + K * 0.5, D - T + K * 0.5, x1 - K * 0.5, D))
    for y0, y1 in lr_bottom_tabs:
        bottom_geom = bottom_geom.difference(sbox(0.0, y0 + K * 0.5, T - K * 0.5, y1 - K * 0.5))
        bottom_geom = bottom_geom.difference(sbox(W - T + K * 0.5, y0 + K * 0.5, W, y1 - K * 0.5))
    bottom_2d = [(round(float(x), 4), round(float(y), 4)) for x, y in bottom_geom.exterior.coords]

    front_2d = extract_panel_2d_outline_with_slots(
        width=W, height=H, bottom_tabs=fb_bottom_tabs, left_bands=fb_bands, right_bands=fb_bands, tab_depth=T, kerf=K
    )
    left_2d = extract_panel_2d_outline_with_slots(
        width=D, height=H, bottom_tabs=lr_bottom_tabs, left_bands=lr_bands, right_bands=lr_bands, tab_depth=T, kerf=K
    )

    # Oblong slot cutout polygon for Front/Back inner cut
    def handle_slot_pts(cx: float, cy: float, slot_w: float, slot_h: float) -> list[tuple[float, float]]:
        r = (slot_h - K) * 0.5
        half_len = max((slot_w - slot_h) * 0.5, 0.1)
        shape = sbox(cx - half_len, cy - r, cx + half_len, cy + r).union(
            Point(cx - half_len, cy).buffer(r, resolution=24)
        ).union(Point(cx + half_len, cy).buffer(r, resolution=24))
        return [(round(float(x), 4), round(float(y), 4)) for x, y in shape.exterior.coords]

    doc = ezdxf.new(machine_cfg.get("dxf_version", "R2000"))
    doc.header["$INSUNITS"] = 4
    doc.header["$MEASUREMENT"] = 1
    for layer_name, spec in machine_cfg["layers"].items():
        if layer_name in doc.layers:
            doc.layers.get(layer_name).color = spec["aci"]
        else:
            doc.layers.add(layer_name, color=spec["aci"])
    msp = doc.modelspace()

    gap = 8.0
    placements = [
        ("BOTTOM", bottom_2d, (0.0, 0.0), (W * 0.5, D * 0.5), None),
        ("FRONT", front_2d, (W + gap, 0.0), (W * 0.5, 22.0), handle_slot_pts(W * 0.5, H - 18.0, 36.0, 10.0)),
        ("BACK", front_2d, (2.0 * (W + gap), 0.0), (W * 0.5, 22.0), handle_slot_pts(W * 0.5, H - 18.0, 36.0, 10.0)),
        ("LEFT", left_2d, (0.0, D + gap), (D * 0.5, H * 0.5), None),
        ("RIGHT", left_2d, (D + gap, D + gap), (D * 0.5, H * 0.5), None),
    ]

    for label, pts, (ox, oy), (lx, ly), inner_slot in placements:
        outer_shifted = [(round(x + ox, 4), round(y + oy, 4)) for x, y in pts]
        msp.add_lwpolyline(outer_shifted[:-1], close=True, dxfattribs={"layer": "LAYER_CUT_OUTER", "color": 256})
        if inner_slot:
            inner_shifted = [(round(x + ox, 4), round(y + oy, 4)) for x, y in inner_slot]
            msp.add_lwpolyline(inner_shifted[:-1], close=True, dxfattribs={"layer": "LAYER_CUT_INNER", "color": 256})
        write_text_to_dxf_msp(
            msp,
            text=label,
            x=ox + lx,
            y=oy + ly,
            height=4.0,
            layer="LAYER_LABELS",
            align="center",
            valign="center",
        )

    raw_dxf = out_dir / "box_flat_raw.dxf"
    doc.saveas(str(raw_dxf))

    print(
        json.dumps(
            {
                "material": args.material,
                "thickness_mm": T,
                "kerf_mm": K,
                "dimensions_mm": [W, D, H],
                "max_3d_overlap_mm3": round(max_overlap_vol, 6),
                "stl_dir": str(stl_dir),
                "raw_dxf": str(raw_dxf),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
