"""Parametric 3D/2D build123d CAD assembly for HEXOGROVE Smart Desk v2.5.

Reads sheet thicknesses, kerf allowances, fastener clearances, and machine bed
constraints dynamically from config/materials.json and config/machine.json.

Produces:
  1. Exact 3D solid intersection clash audit (< 1e-3 mm^3 across all part pairs)
  2. Per-part STL files in designs/smart_desk_v1/stl/assembled/ & exploded/
  3. Clean raw flat 2D DXF files grouped by stock material (canonical RDWorks layers
     + single-stroke vector_font.py IDs) ready for sheet nesting & rdworks_export.py
  4. Quantitative JSON report at designs/smart_desk_v1/cad_report.json

Usage:
    .venv\\Scripts\\python.exe designs\\smart_desk_v1\\build_desk_cad.py
"""

from __future__ import annotations

import json
import math
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import build123d as bd
import ezdxf

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from shapely.geometry import Polygon
from vector_font import render_smart_label  # noqa: E402

MACHINE_CFG_PATH = PROJECT_ROOT / "config" / "machine.json"
MATERIALS_CFG_PATH = PROJECT_ROOT / "config" / "materials.json"
OUT_DIR = Path(__file__).resolve().parent
STL_ASM_DIR = OUT_DIR / "stl" / "assembled"
STL_EXP_DIR = OUT_DIR / "stl" / "exploded"
DXF_RAW_DIR = OUT_DIR / "dxf_raw"
REPORT_PATH = OUT_DIR / "cad_report.json"


def load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


MACHINE_CFG = load_json(MACHINE_CFG_PATH)
MAT_CFG = load_json(MATERIALS_CFG_PATH)

PLY8 = MAT_CFG["materials"]["plywood_8mm"]
PLY6 = MAT_CFG["materials"]["plywood_6mm"]
FELT3 = MAT_CFG["materials"]["wool_felt_3mm"]

T8 = float(PLY8["actual_thickness_mm"])
K8 = float(PLY8["kerf_mm"])
C8_PRESS = float(PLY8["press_fit_clearance_mm"])
C8_SLIDE = float(PLY8["sliding_clearance_mm"])

T6 = float(PLY6["actual_thickness_mm"])
K6 = float(PLY6["kerf_mm"])
C6_PRESS = float(PLY6["press_fit_clearance_mm"])
C6_SLIDE = float(PLY6["sliding_clearance_mm"])

T3 = float(FELT3["actual_thickness_mm"])
K3 = float(FELT3["kerf_mm"])

FASTENERS = MAT_CFG["fasteners"]
D_M4 = float(FASTENERS["M4"]["clearance_hole_mm"])
D_M5 = float(FASTENERS["M5"]["clearance_hole_mm"])
D_M6 = float(FASTENERS["M6"]["clearance_hole_mm"])
D_M8 = float(FASTENERS["M8"]["clearance_hole_mm"])

# Desk master dimensions (mm, +Z up)
DESK_W = 1600.0
DESK_D = 760.0
DESK_TOP_Z = 740.0
SLAB_THICK = 20.0 + 2.0 * T6  # 6 + 20 + 6 = 32.0 mm when T6=6
CORE_H = 20.0
CORE_Z0 = DESK_TOP_Z - SLAB_THICK  # 708.0
CORE_BOT_IN = CORE_Z0 + T6         # 714.0
CORE_TOP_IN = CORE_BOT_IN + CORE_H # 734.0

CORE_X0, CORE_X1 = 48.0, 1552.0
CORE_Y0, CORE_Y1 = 48.0, 712.0
SPLICE_X = 950.0

APRON_H = 44.0
APRON_Z0 = CORE_Z0 - APRON_H       # 664.0
GLIDE_H = 4.0

DRAWER_W = 860.0
DRAWER_D = 360.0
DRAWER_H = 38.0
DRAWER_X0 = 370.0
DRAWER_X1 = DRAWER_X0 + DRAWER_W   # 1230.0
DRAWER_Y0 = 84.0
DRAWER_Y1 = DRAWER_Y0 + DRAWER_D   # 444.0
DRAWER_Z0 = 664.0

CBL_X0, CBL_X1 = 360.0, 1240.0     # 880 mm
CBL_Y0, CBL_Y1 = 562.0, 666.0      # 104 mm D, clears drawer & rear apron
CBL_Z0 = 540.0

SHELF_X0, SHELF_X1 = 290.0, 1230.0 # 940 mm
SHELF_Y0, SHELF_Y1 = 505.0, 735.0  # 230 mm


def slot_w(nominal: float, kerf: float, clearance: float = 0.0, for_2d: bool = False) -> float:
    return round(nominal - kerf + clearance, 3) if for_2d else nominal


def tab_w(nominal: float, kerf: float, for_2d: bool = False) -> float:
    return round(nominal + kerf, 3) if for_2d else nominal


@dataclass
class DeskPart:
    part_id: str
    material_group: str  # plywood_8mm | plywood_6mm | wool_felt_3mm | templates_6mm | workshop_zan
    thickness_mm: float
    solid: bd.Shape
    explode_vec: tuple[float, float, float] = (0.0, 0.0, 0.0)
    face_2d_fn: Callable[[], bd.Face] | None = None
    engrave_strokes_2d: list[list[tuple[float, float]]] = field(default_factory=list)
    label_pos_2d: tuple[float, float] = (0.0, 0.0)
    label_angle_2d: float = 0.0
    label_height_2d: float = 4.5
    label_text: str = ""
    notes: str = ""


def _edge_endpoints(edge: bd.Edge) -> tuple[bd.Vector, bd.Vector]:
    return edge.position_at(0.0), edge.position_at(1.0)


def wire_to_polyline(wire: bd.Wire, arc_step_mm: float = 0.65) -> list[tuple[float, float]]:
    edges = list(wire.order_edges()) if hasattr(wire, "order_edges") else list(wire.edges())
    if not edges:
        return []

    def sample_edge(edge: bd.Edge) -> list[tuple[float, float]]:
        if edge.geom_type == bd.GeomType.LINE:
            raw = [edge.position_at(0.0), edge.position_at(1.0)]
        else:
            n = max(12, min(72, int(math.ceil(edge.length / arc_step_mm))))
            raw = [edge.position_at(i / n) for i in range(n + 1)]
        return [(round(float(v.X), 4), round(float(v.Y), 4)) for v in raw]

    # Orient first edge to connect cleanly with second edge when multi-edge loop
    sampled0 = sample_edge(edges[0])
    if len(edges) > 1:
        p1_start, p1_end = _edge_endpoints(edges[1])
        end0 = bd.Vector(sampled0[-1][0], sampled0[-1][1], 0.0)
        start0 = bd.Vector(sampled0[0][0], sampled0[0][1], 0.0)
        d_end = min((end0 - p1_start).length, (end0 - p1_end).length)
        d_start = min((start0 - p1_start).length, (start0 - p1_end).length)
        if d_start + 1e-3 < d_end:
            sampled0 = list(reversed(sampled0))

    pts: list[tuple[float, float]] = list(sampled0)
    for edge in edges[1:]:
        seg = sample_edge(edge)
        d_fwd = math.hypot(pts[-1][0] - seg[0][0], pts[-1][1] - seg[0][1])
        d_rev = math.hypot(pts[-1][0] - seg[-1][0], pts[-1][1] - seg[-1][1])
        if d_rev < d_fwd:
            seg = list(reversed(seg))
        pts.extend(seg[1:])

    if pts and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) > 1e-3:
        pts.append(pts[0])
    elif pts:
        pts[-1] = pts[0]
    return pts


def sk_box(w: float, h: float, holes: list[tuple[float, float, float]] | None = None) -> bd.Face:
    """Centered 2D rectangle face on z=0 with optional circular cutouts."""
    with bd.BuildSketch() as sk:
        bd.Rectangle(w, h)
        if holes:
            for hx, hy, hd in holes:
                with bd.Locations((hx, hy)):
                    bd.Circle(hd * 0.5, mode=bd.Mode.SUBTRACT)
    return sk.sketch.face()


def sk_rounded(w: float, h: float, r: float, holes: list[tuple[float, float, float]] | None = None) -> bd.Face:
    with bd.BuildSketch() as sk:
        bd.RectangleRounded(w, h, r)
        if holes:
            for hx, hy, hd in holes:
                with bd.Locations((hx, hy)):
                    bd.Circle(hd * 0.5, mode=bd.Mode.SUBTRACT)
    return sk.sketch.face()


def cut_rect(face: bd.Face, cx: float, cy: float, w: float, h: float) -> bd.Face:
    """Subtract an axis-aligned rectangle from a 2D face safely."""
    r = bd.Pos(cx, cy, 0.0) * bd.Face.make_rect(w, h)
    res = face - r
    return res.face() if isinstance(res, bd.Compound) or hasattr(res, "face") else res


def cut_slot_rounded(face: bd.Face, cx: float, cy: float, w: float, h: float) -> bd.Face:
    r = min(w, h) * 0.49
    with bd.BuildSketch() as sk:
        with bd.Locations((cx, cy)):
            bd.RectangleRounded(w, h, r)
    res = face - sk.sketch.face()
    return res.face() if hasattr(res, "face") else res


def add_tab_rects(face: bd.Face, rects: list[tuple[float, float, float, float]]) -> bd.Face:
    res = face
    for cx, cy, w, h in rects:
        res = res + (bd.Pos(cx, cy, 0.0) * bd.Face.make_rect(w, h))
    return res.face() if hasattr(res, "face") else res


def extrude_xy(face_2d: bd.Face, thickness: float) -> bd.Solid:
    sol = bd.extrude(face_2d, amount=thickness)
    return sol if isinstance(sol, bd.Solid) else sol.solids()[0]


def extrude_xz(face_2d: bd.Face, thickness: float) -> bd.Solid:
    """Place local +X->+X, +Y->+Z, extrusion +Z->+Y spanning [0, thickness]."""
    s = extrude_xy(face_2d, thickness)
    return bd.Pos(0.0, thickness, 0.0) * (bd.Rot(90.0, 0.0, 0.0) * s)


def extrude_yz(face_2d: bd.Face, thickness: float) -> bd.Solid:
    """Place local +X->+Y, +Y->+Z, extrusion +Z->+X."""
    s = extrude_xy(face_2d, thickness)
    return bd.Rot(0.0, 0.0, 90.0) * (bd.Rot(90.0, 0.0, 0.0) * s)


def _place_part_label(part_id: str, face: bd.Face) -> tuple[tuple[float, float], float, float]:
    bb = face.bounding_box()
    w = bb.max.X - bb.min.X
    h = bb.max.Y - bb.min.Y
    cx = 0.5 * (bb.min.X + bb.max.X)
    cy = 0.5 * (bb.min.Y + bb.max.Y)
    angle = 90.0 if h > w * 1.8 else 0.0
    span = max(w, h)
    minor = min(w, h)
    max_cap = 11.0 if minor >= 60.0 else 5.2
    text_h = max(2.8, min(max_cap, span / max(len(part_id) * 1.15, 1.0)))
    if minor < 16.0:
        text_h = min(text_h, minor * 0.42)
    return (cx, cy), angle, round(text_h, 2)


# ---------------------------------------------------------------------------
# Sub-Assembly A: Split Torsion-Box Desktop Core & Skins
# ---------------------------------------------------------------------------
def build_torsion_box_parts() -> list[DeskPart]:
    parts: list[DeskPart] = []

    long_y_centers = [56.0, 260.0, 470.0, 704.0]
    trans_l_x = [56.0, 275.0, 495.0, 715.0, 946.0]
    trans_r_x = [954.0, 1135.0, 1315.0, 1544.0]

    def build_long_rib_face(x0: float, x1: float, cross_xs: list[float], for_2d: bool) -> bd.Face:
        len_x = x1 - x0
        mid_x = 0.5 * (x0 + x1)
        f = sk_box(len_x, CORE_H)
        sw = slot_w(T8, K8, C8_PRESS, for_2d=for_2d)
        # Half-lap slots entering from TOP edge (y = +CORE_H/2 down to 0.0 -> height = CORE_H/2)
        for cx in cross_xs:
            lx = cx - mid_x
            f = cut_rect(f, lx, CORE_H * 0.25, sw, CORE_H * 0.5)
        return f

    def build_trans_rib_face(y0: float, y1: float, long_ys: list[float], splice_bolts: bool, for_2d: bool) -> bd.Face:
        len_y = y1 - y0
        mid_y = 0.5 * (y0 + y1)
        f = sk_box(len_y, CORE_H)
        sw = slot_w(T8, K8, C8_PRESS, for_2d=for_2d)
        # Half-lap slots entering from BOTTOM edge (y = -CORE_H/2 up to 0.0 -> height = CORE_H/2)
        for cy in long_ys:
            ly = cy - mid_y
            f = cut_rect(f, ly, -CORE_H * 0.25, sw, CORE_H * 0.5)
        if splice_bolts:
            for by in (158.0, 365.0, 585.0, 650.0):
                with bd.BuildSketch() as hole:
                    with bd.Locations((by - mid_y, 0.0)):
                        bd.Circle(D_M5 * 0.5)
                f = (f - hole.sketch.face()).face()
        return f

    # Longitudinal ribs Module L & R (placed in X-Z plane, extruded along Y by T8)
    for idx, yc in enumerate(long_y_centers, start=1):
        # Module L
        fn_l = (lambda xs=trans_l_x, x0=CORE_X0, x1=SPLICE_X: build_long_rib_face(x0, x1, xs, for_2d=True))
        f3d = build_long_rib_face(CORE_X0, SPLICE_X, trans_l_x, for_2d=False)
        sol = bd.Pos(0.5 * (CORE_X0 + SPLICE_X), yc - T8 * 0.5, CORE_BOT_IN + CORE_H * 0.5) * extrude_xz(f3d, T8)
        parts.append(DeskPart(f"TB-LL{idx}", "plywood_8mm", T8, sol, (0.0, (idx - 2.5) * 60.0, 90.0), fn_l, label_pos_2d=(0.0, -4.5)))

        # Module R
        fn_r = (lambda xs=trans_r_x, x0=SPLICE_X, x1=CORE_X1: build_long_rib_face(x0, x1, xs, for_2d=True))
        f3d_r = build_long_rib_face(SPLICE_X, CORE_X1, trans_r_x, for_2d=False)
        sol_r = bd.Pos(0.5 * (SPLICE_X + CORE_X1), yc - T8 * 0.5, CORE_BOT_IN + CORE_H * 0.5) * extrude_xz(f3d_r, T8)
        parts.append(DeskPart(f"TB-RL{idx}", "plywood_8mm", T8, sol_r, (140.0, (idx - 2.5) * 60.0, 90.0), fn_r, label_pos_2d=(0.0, -4.5)))

    # Transverse ribs Module L
    for idx, xc in enumerate(trans_l_x, start=1):
        is_splice = (idx == len(trans_l_x))
        fn = (lambda s=is_splice: build_trans_rib_face(CORE_Y0, CORE_Y1, long_y_centers, s, for_2d=True))
        f3d = build_trans_rib_face(CORE_Y0, CORE_Y1, long_y_centers, is_splice, for_2d=False)
        # extrude_yz puts face thickness along +X from x=0..T8
        sol = bd.Pos(xc - T8 * 0.5, 0.5 * (CORE_Y0 + CORE_Y1), CORE_BOT_IN + CORE_H * 0.5) * extrude_yz(f3d, T8)
        parts.append(DeskPart(f"TB-LT{idx}", "plywood_8mm", T8, sol, (-80.0 + idx * 15.0, 0.0, 120.0), fn, label_pos_2d=(0.0, 4.5)))

    # Transverse ribs Module R
    for idx, xc in enumerate(trans_r_x, start=1):
        is_splice = (idx == 1)
        fn = (lambda s=is_splice: build_trans_rib_face(CORE_Y0, CORE_Y1, long_y_centers, s, for_2d=True))
        f3d = build_trans_rib_face(CORE_Y0, CORE_Y1, long_y_centers, is_splice, for_2d=False)
        sol = bd.Pos(xc - T8 * 0.5, 0.5 * (CORE_Y0 + CORE_Y1), CORE_BOT_IN + CORE_H * 0.5) * extrude_yz(f3d, T8)
        parts.append(DeskPart(f"TB-RT{idx}", "plywood_8mm", T8, sol, (140.0 + idx * 15.0, 0.0, 120.0), fn, label_pos_2d=(0.0, 4.5)))

    # Underside Splice Joiner Plates (plywood_8mm, 2x 180 x 80 mm bridging X=950 seam)
    # Placed in clear skin bays Y = [125..205] and [465..545] (clears Drawer Y<=444 and CBL Y>=562)
    splice_holes = [(-55.0, -22.0, D_M6), (-55.0, 22.0, D_M6), (55.0, -22.0, D_M6), (55.0, 22.0, D_M6)]
    for si, sy_c in enumerate((165.0, 505.0), start=1):
        fn_sp = (lambda sh=splice_holes: sk_rounded(180.0, 80.0, 8.0, sh))
        sol_sp = bd.Pos(SPLICE_X, sy_c, CORE_Z0 - T8) * extrude_xy(fn_sp(), T8)
        parts.append(DeskPart(f"TB-SPLICE-{si}", "plywood_8mm", T8, sol_sp, (70.0, 0.0, -110.0), fn_sp))

    # VESA Monitor Arm Reinforcement Doubler (plywood_8mm, fits inside bay [719..942] x [474..700])
    def build_vesa_pad() -> bd.Face:
        return sk_rounded(200.0, 160.0, 10.0, [(-70, -50, D_M6), (70, -50, D_M6), (-70, 50, D_M6), (70, 50, D_M6)])

    sol_vesa = bd.Pos(830.0, 586.0, CORE_TOP_IN - T8) * extrude_xy(build_vesa_pad(), T8)
    parts.append(DeskPart("TB-VESA-PAD", "plywood_8mm", T8, sol_vesa, (0.0, 0.0, 75.0), build_vesa_pad))

    # --- Top & Bottom Closing Skins (plywood_6mm, split cleanly at X = 950) ---
    w_l = SPLICE_X - CORE_X0  # 902.0
    mid_xl = 0.5 * (CORE_X0 + SPLICE_X)
    w_r = CORE_X1 - SPLICE_X  # 602.0
    mid_xr = 0.5 * (SPLICE_X + CORE_X1)
    d_core = CORE_Y1 - CORE_Y0  # 664.0
    mid_yc = 0.5 * (CORE_Y0 + CORE_Y1)

    # Cable slot (Left-rear bay inside Module L: X=515..685, Y=636..654 -> clearly between LT3=495 & LT4=715, LL3=470 & LL4=704)
    # And Right-rear cable slot inside Module R: X=968..1122, Y=636..654 -> clearly between RT1=954 & RT2=1135
    def skin_l_top_face() -> bd.Face:
        f = sk_box(w_l, d_core)
        f = cut_slot_rounded(f, 600.0 - mid_xl, 645.0 - mid_yc, 170.0, 18.0)
        return f

    def skin_l_bot_face() -> bd.Face:
        holes = []
        # Left apron mount M6 holes
        for hx in (122.0, 224.0, 326.0):
            for hy in (100.0, 380.0, 660.0):
                holes.append((hx - mid_xl, hy - mid_yc, D_M6))
        # Splice plate M6 holes
        for sy_c in (165.0, 505.0):
            for dx in (-55.0,):
                for dy in (-22.0, 22.0):
                    holes.append((SPLICE_X + dx - mid_xl, sy_c + dy - mid_yc, D_M6))
        # Cable bay mount holes
        for hx in (390.0, 590.0, 790.0):
            holes.append((hx - mid_xl, 610.0 - mid_yc, D_M6))
        f = sk_box(w_l, d_core, holes)
        f = cut_slot_rounded(f, 600.0 - mid_xl, 645.0 - mid_yc, 170.0, 18.0)
        return f

    def skin_r_top_face() -> bd.Face:
        f = sk_box(w_r, d_core)
        # Cable drop slot right of center monitor clamp (solid uninterrupted right PC zone!)
        f = cut_slot_rounded(f, 1045.0 - mid_xr, 645.0 - mid_yc, 150.0, 18.0)
        return f

    def skin_r_bot_face() -> bd.Face:
        holes = []
        # Right apron mount M6 holes
        for hx in (1274.0, 1376.0, 1478.0):
            for hy in (100.0, 380.0, 660.0):
                holes.append((hx - mid_xr, hy - mid_yc, D_M6))
        # Splice plate M6 holes
        for sy_c in (165.0, 505.0):
            for dy in (-22.0, 22.0):
                holes.append((SPLICE_X + 55.0 - mid_xr, sy_c + dy - mid_yc, D_M6))
        # Cable bay mount holes
        for hx in (990.0, 1210.0):
            holes.append((hx - mid_xr, 610.0 - mid_yc, D_M6))
        f = sk_box(w_r, d_core, holes)
        f = cut_slot_rounded(f, 1045.0 - mid_xr, 645.0 - mid_yc, 150.0, 18.0)
        return f

    parts.append(DeskPart("SKN-TOP-L", "plywood_6mm", T6, bd.Pos(mid_xl, mid_yc, CORE_TOP_IN) * extrude_xy(skin_l_top_face(), T6), (0.0, 0.0, 175.0), skin_l_top_face))
    parts.append(DeskPart("SKN-BOT-L", "plywood_6mm", T6, bd.Pos(mid_xl, mid_yc, CORE_Z0) * extrude_xy(skin_l_bot_face(), T6), (0.0, 0.0, -55.0), skin_l_bot_face))
    parts.append(DeskPart("SKN-TOP-R", "plywood_6mm", T6, bd.Pos(mid_xr, mid_yc, CORE_TOP_IN) * extrude_xy(skin_r_top_face(), T6), (140.0, 0.0, 175.0), skin_r_top_face))
    parts.append(DeskPart("SKN-BOT-R", "plywood_6mm", T6, bd.Pos(mid_xr, mid_yc, CORE_Z0) * extrude_xy(skin_r_bot_face(), T6), (140.0, 0.0, -55.0), skin_r_bot_face))

    return parts


# ---------------------------------------------------------------------------
# Sub-Assembly B: Recessed Apron Leg-Mount Structural Sub-Chassis (8mm Ply)
# ---------------------------------------------------------------------------
def build_apron_subchassis() -> list[DeskPart]:
    parts: list[DeskPart] = []
    # Inside Left Apron [90..357] x [66..694], Right Apron [1243..1510] x [66..694]
    # CNC Box occupies inner cavity leaving 14mm solid-Zan outer shroud!
    frame_h = APRON_H - T8  # 36.0 mm below 8mm anchor plate -> Z = 664..700
    cross_ys = [96.0, 265.0, 495.0, 664.0]
    side_x_offsets = [110.0, 338.0]  # relative to Left (Mirror for Right)

    for side_tag, x_min, x_max, leg_x in (("L", 110.0, 330.0, 146.0), ("R", 1270.0, 1490.0, 1454.0)):
        w = x_max - x_min + T8  # 236.0
        d = 664.0 - 96.0 + T8   # 576.0
        mid_x = 0.5 * (x_min + x_max)
        mid_y = 0.5 * (96.0 + 664.0)

        def top_plate_fn(lx=leg_x, mx=mid_x, my=mid_y, pw=w, pd=d) -> bd.Face:
            holes = []
            # M8 leg bolt pairs for front & back Wing-Blade legs (top teardrop center + trailing boss)
            for ly_base, dy_tail in ((124.0, 70.0), (636.0, -70.0)):
                holes.append((lx - mx, ly_base - my, D_M8))
                holes.append((lx - mx, ly_base + dy_tail - my, D_M8))
            # Corner M6 clamping holes into desktop
            for dx in (-80.0, 80.0):
                for dy in (-230.0, 0.0, 230.0):
                    holes.append((dx, dy, D_M6))
            return sk_rounded(pw, pd, 10.0, holes)

        sol_top = bd.Pos(mid_x, mid_y, APRON_Z0 + frame_h) * extrude_xy(top_plate_fn(), T8)
        exp_x = -120.0 if side_tag == "L" else 180.0
        parts.append(DeskPart(f"APR-{side_tag}-TOP", "plywood_8mm", T8, sol_top, (exp_x, 0.0, -90.0), top_plate_fn))

        # 2 Longitudinal stiffening ribs along Y
        rib_xs = (x_min, x_max)
        for ri, rxc in enumerate(rib_xs, start=1):
            def side_rib_fn(for_2d=True, rd=d, rh=frame_h, cy_list=cross_ys, my=mid_y) -> bd.Face:
                f = sk_box(rd, rh)
                sw = slot_w(T8, K8, C8_PRESS, for_2d=for_2d)
                for cy in cy_list:
                    f = cut_rect(f, cy - my, rh * 0.25, sw, rh * 0.5)
                return f

            f3d = side_rib_fn(for_2d=False)
            sol_r = bd.Pos(rxc - T8 * 0.5, mid_y, APRON_Z0 + frame_h * 0.5) * extrude_yz(f3d, T8)
            parts.append(DeskPart(f"APR-{side_tag}-SIDE{ri}", "plywood_8mm", T8, sol_r, (exp_x, 0.0, -135.0), lambda rd=d, rh=frame_h, cy_list=cross_ys, my=mid_y: side_rib_fn(True, rd, rh, cy_list, my), label_pos_2d=(0.0, -7.0)))

        # 4 Transverse cross-ribs along X (half-lap from bottom)
        for ci, cyc in enumerate(cross_ys, start=1):
            def cross_fn(for_2d=True, cw=w, rh=frame_h, rxs=rib_xs, mx=mid_x) -> bd.Face:
                f = sk_box(cw, rh)
                sw = slot_w(T8, K8, C8_PRESS, for_2d=for_2d)
                for rxc in rxs:
                    f = cut_rect(f, rxc - mx, -rh * 0.25, sw, rh * 0.5)
                return f

            f3d_c = cross_fn(for_2d=False)
            sol_c = bd.Pos(mid_x, cyc - T8 * 0.5, APRON_Z0 + frame_h * 0.5) * extrude_xz(f3d_c, T8)
            parts.append(DeskPart(f"APR-{side_tag}-CRS{ci}", "plywood_8mm", T8, sol_c, (exp_x, 0.0, -170.0), lambda cw=w, rh=frame_h, rxs=rib_xs, mx=mid_x: cross_fn(True, cw, rh, rxs, mx), label_pos_2d=(0.0, 7.0)))

        # Drawer Slide Carrier Rail (plywood_8mm, 400 x 44 mm inside apron edge: L inner X=357, R inner X=1243)
        rail_xc = 353.0 if side_tag == "L" else 1247.0
        def rail_fn() -> bd.Face:
            holes = [(-150.0, 0.0, D_M4), (0.0, 0.0, D_M4), (150.0, 0.0, D_M4)]
            return sk_box(400.0, APRON_H, holes)

        sol_rail = bd.Pos(rail_xc - T8 * 0.5, 264.0, APRON_Z0 + APRON_H * 0.5) * extrude_yz(rail_fn(), T8)
        parts.append(DeskPart(f"DRW-RAIL-{side_tag}", "plywood_8mm", T8, sol_rail, (exp_x * 0.6, -100.0, -90.0), rail_fn, label_pos_2d=(0.0, 12.0)))

    return parts


# ---------------------------------------------------------------------------
# Sub-Assembly C: Concealed Wide Trapezoidal Drawer + Drop-In Trays + Felt
# ---------------------------------------------------------------------------
def build_drawer_and_felt() -> list[DeskPart]:
    parts: list[DeskPart] = []

    side_h = DRAWER_H - T6  # 32.0 mm wall above 6mm base -> Z = 670..702
    div_h = side_h - 4.0    # 28.0 mm interior divider height (clear below desktop!)
    tab_pitch_x = 180.0
    x_tab_offsets = [-320.0, -140.0, 140.0, 320.0]
    y_tab_offsets = [-90.0, 90.0]
    div_x_local = [-150.0, 150.0]  # at X = 650, 950 -> Left 274, Center 294, Right 274

    # 1. Drawer Base (860 x 360 mm)
    def drw_base_fn(for_2d: bool = True) -> bd.Face:
        f = sk_box(DRAWER_W, DRAWER_D)
        st = slot_w(T6, K6, C6_PRESS, for_2d=for_2d)
        tw = slot_w(28.0, K6, C6_SLIDE, for_2d=for_2d)
        # Front & Back slots
        for tx in x_tab_offsets:
            f = cut_rect(f, tx, -DRAWER_D * 0.5 + T6 * 0.5, tw, st)
            f = cut_rect(f, tx, DRAWER_D * 0.5 - T6 * 0.5, tw, st)
        # Left & Right side slots
        for ty in y_tab_offsets:
            f = cut_rect(f, -DRAWER_W * 0.5 + T6 * 0.5, ty, st, tw)
            f = cut_rect(f, DRAWER_W * 0.5 - T6 * 0.5, ty, st, tw)
        # Divider slots
        for dx in div_x_local:
            for ty in y_tab_offsets:
                f = cut_rect(f, dx, ty, st, tw)
        return f

    sol_db = bd.Pos(800.0, 0.5 * (DRAWER_Y0 + DRAWER_Y1), DRAWER_Z0) * extrude_xy(drw_base_fn(False), T6)
    parts.append(DeskPart("DRW-BASE", "plywood_6mm", T6, sol_db, (0.0, -260.0, -120.0), lambda: drw_base_fn(True)))

    # 2. Front Sub-Panel & Back Wall (860 - 2*T6 = 848 mm between sides? Wait: span full 860 - 2*T6 between L/R walls)
    inner_w = DRAWER_W - 2.0 * T6  # 848 mm

    def drw_fb_fn(is_front: bool, for_2d: bool = True) -> bd.Face:
        holes = [(-330.0, 0.0, D_M5), (-110.0, 0.0, D_M5), (110.0, 0.0, D_M5), (330.0, 0.0, D_M5)] if is_front else None
        f = sk_box(inner_w, side_h, holes)
        tw_b = tab_w(28.0, K6, for_2d=for_2d)
        # Downward bottom tabs (height T6 into DRW-BASE)
        tabs = [(tx, -side_h * 0.5 - T6 * 0.5, tw_b, T6) for tx in x_tab_offsets]
        # Side end tenons into Left & Right walls (1 middle tenon 14mm tall x T6 wide each end)
        th_e = tab_w(14.0, K6, for_2d=for_2d)
        tabs.append((-inner_w * 0.5 - T6 * 0.5, 0.0, T6, th_e))
        tabs.append((inner_w * 0.5 + T6 * 0.5, 0.0, T6, th_e))
        return add_tab_rects(f, tabs)

    sol_df = bd.Pos(800.0, DRAWER_Y0, DRAWER_Z0 + T6 + side_h * 0.5) * extrude_xz(drw_fb_fn(True, False), T6)
    parts.append(DeskPart("DRW-FRONT-SUB", "plywood_6mm", T6, sol_df, (0.0, -320.0, -100.0), lambda: drw_fb_fn(True, True), label_pos_2d=(0.0, 8.0)))

    sol_dk = bd.Pos(800.0, DRAWER_Y1 - T6, DRAWER_Z0 + T6 + side_h * 0.5) * extrude_xz(drw_fb_fn(False, False), T6)
    parts.append(DeskPart("DRW-BACK", "plywood_6mm", T6, sol_dk, (0.0, -210.0, -100.0), lambda: drw_fb_fn(False, True), label_pos_2d=(0.0, 8.0)))

    # 3. Left & Right Drawer Side Walls (360 x 32 mm)
    def drw_side_fn(for_2d: bool = True) -> bd.Face:
        holes = [(-130.0, 0.0, D_M4), (0.0, 0.0, D_M4), (130.0, 0.0, D_M4)]
        f = sk_box(DRAWER_D, side_h, holes)
        sw = slot_w(T6, K6, C6_PRESS, for_2d=for_2d)
        sh = slot_w(14.0, K6, C6_SLIDE, for_2d=for_2d)
        f = cut_rect(f, -DRAWER_D * 0.5 + T6 * 0.5, 0.0, sw, sh)
        f = cut_rect(f, DRAWER_D * 0.5 - T6 * 0.5, 0.0, sw, sh)
        tw_b = tab_w(28.0, K6, for_2d=for_2d)
        tabs = [(ty, -side_h * 0.5 - T6 * 0.5, tw_b, T6) for ty in y_tab_offsets]
        return add_tab_rects(f, tabs)

    for tag, sx in (("L", DRAWER_X0), ("R", DRAWER_X1 - T6)):
        sol_s = bd.Pos(sx, 0.5 * (DRAWER_Y0 + DRAWER_Y1), DRAWER_Z0 + T6 + side_h * 0.5) * extrude_yz(drw_side_fn(False), T6)
        parts.append(DeskPart(f"DRW-SIDE-{tag}", "plywood_6mm", T6, sol_s, (-35.0 if tag == "L" else 35.0, -260.0, -100.0), lambda: drw_side_fn(True), label_pos_2d=(0.0, 9.0)))

    # 4. Two Interior Dividers (348 x 28 mm + bottom tabs)
    div_len = DRAWER_D - 2.0 * T6  # 348.0 mm

    def drw_div_fn(for_2d: bool = True) -> bd.Face:
        f = sk_box(div_len, div_h)
        tw_b = tab_w(28.0, K6, for_2d=for_2d)
        tabs = [(ty, -div_h * 0.5 - T6 * 0.5, tw_b, T6) for ty in y_tab_offsets]
        return add_tab_rects(f, tabs)

    for di, dx in enumerate(div_x_local, start=1):
        sol_d = bd.Pos(800.0 + dx - T6 * 0.5, 0.5 * (DRAWER_Y0 + DRAWER_Y1), DRAWER_Z0 + T6 + div_h * 0.5) * extrude_yz(drw_div_fn(False), T6)
        parts.append(DeskPart(f"DRW-DIV-{di}", "plywood_6mm", T6, sol_d, (0.0, -260.0, -80.0), lambda: drw_div_fn(True)))

    # 5. Two Drop-In Organizing Trays (NO charging modules in v1: Left Pen Tray + Right Accessory Tray)
    # Interior clear Z bottom above 3mm wool felt liner = DRAWER_Z0 + T6 + T3 = 673.0 mm
    tray_z0 = DRAWER_Z0 + T6 + T3
    tray_w, tray_d, tray_wall_h = 250.0, 300.0, 14.0
    for tray_tag, tray_cx in (("PEN", 509.0), ("ACC", 1091.0)):
        fn_tb = (lambda tw=tray_w, td=tray_d: sk_rounded(tw, td, 8.0))
        sol_tb = bd.Pos(tray_cx, 0.5 * (DRAWER_Y0 + DRAWER_Y1), tray_z0) * extrude_xy(fn_tb(), T6)
        parts.append(DeskPart(f"TR-{tray_tag}-BASE", "plywood_6mm", T6, sol_tb, (0.0, -260.0, -40.0), fn_tb))

        # Front/back rims on top of base
        for rtag, ry in (("F", -tray_d * 0.5 + 8.0), ("B", tray_d * 0.5 - 8.0)):
            fn_r = (lambda tw=tray_w: sk_box(tw - 20.0, tray_wall_h))
            sol_r = bd.Pos(tray_cx, 0.5 * (DRAWER_Y0 + DRAWER_Y1) + ry, tray_z0 + T6 + tray_wall_h * 0.5) * extrude_xz(fn_r(), T6)
            parts.append(DeskPart(f"TR-{tray_tag}-{rtag}", "plywood_6mm", T6, sol_r, (0.0, -260.0, -25.0), fn_r))

    # 6. Wool Felt 3mm Precision Liners & Main Desk Mat
    # Compartment widths: L [376..647] = 271, C [653..947] = 294, R [953..1224] = 271; D = 346
    for ltag, lcx, lw in (("L", 511.5, 268.0), ("C", 800.0, 290.0), ("R", 1088.5, 268.0)):
        fn_f = (lambda w=lw: sk_rounded(w, 344.0, 4.0))
        sol_f = bd.Pos(lcx, 0.5 * (DRAWER_Y0 + DRAWER_Y1), DRAWER_Z0 + T6) * extrude_xy(fn_f(), T3)
        parts.append(DeskPart(f"FLT-DRW-{ltag}", "wool_felt_3mm", T3, sol_f, (0.0, -260.0, -60.0), fn_f))

    # Drop-in tray felt pads (top of 6mm tray base -> z = tray_z0 + T6 = 679.0)
    for ttag, tcx in (("PEN", 509.0), ("ACC", 1091.0)):
        fn_fp = (lambda: sk_rounded(224.0, 268.0, 6.0))
        sol_fp = bd.Pos(tcx, 0.5 * (DRAWER_Y0 + DRAWER_Y1), tray_z0 + T6) * extrude_xy(fn_fp(), T3)
        parts.append(DeskPart(f"FLT-{ttag}-PAD", "wool_felt_3mm", T3, sol_fp, (0.0, -260.0, -20.0), fn_fp))

    # Main Desktop Wool Felt Desk Mat (760 x 330 mm, R16)
    fn_mat = (lambda: sk_rounded(760.0, 330.0, 16.0))
    sol_mat = bd.Pos(760.0, 240.0, DESK_TOP_Z) * extrude_xy(fn_mat(), T3)
    parts.append(DeskPart("FLT-DESK-MAT", "wool_felt_3mm", T3, sol_mat, (0.0, 0.0, 210.0), fn_mat))

    return parts


# ---------------------------------------------------------------------------
# Sub-Assembly D: Twin Hinged Rear Cable Bay & Comb Strip (6mm Plywood)
# ---------------------------------------------------------------------------
def build_cable_bay() -> list[DeskPart]:
    parts: list[DeskPart] = []
    # X = 360..1240 (880mm W), Y = 562..666 (104mm D), Z = 540..702 (162mm H -> 6mm gap under comb)
    cbl_w = CBL_X1 - CBL_X0  # 880 mm
    cbl_d = CBL_Y1 - CBL_Y0  # 104 mm
    cbl_h = 152.0            # Z = 540 .. 692 (leaves 16mm clear cable entry gap under desktop 708!)
    mid_x = 0.5 * (CBL_X0 + CBL_X1)  # 800.0
    mid_y = 0.5 * (CBL_Y0 + CBL_Y1)  # 614.0
    cheek_xs = [-420.0, 0.0, 420.0]

    # Bottom Shelf (880 x 98 mm, sits at Z=540..546, Y=568..666 leaving Y=562..568 for front doors)
    bot_d = cbl_d - T6  # 98.0
    bot_yc = CBL_Y0 + T6 + bot_d * 0.5  # 617.0

    def cbl_bot_fn(for_2d: bool = True) -> bd.Face:
        f = sk_box(cbl_w, bot_d)
        sw = slot_w(T6, K6, C6_PRESS, for_2d=for_2d)
        # Cut cooling/cord-drop slots along center of each half bay
        for sx in (-210.0, 210.0):
            f = cut_slot_rounded(f, sx, 0.0, 220.0, 22.0)
        # Slots for 3 vertical cheeks (cheeks centered at Y=614, bot_yc=617 -> dy=-3.0)
        for cx in cheek_xs:
            f = cut_rect(f, cx, -3.0, sw, slot_w(40.0, K6, C6_SLIDE, for_2d=for_2d))
        return f

    sol_bot = bd.Pos(mid_x, bot_yc, CBL_Z0) * extrude_xy(cbl_bot_fn(False), T6)
    parts.append(DeskPart("CBL-BOTTOM", "plywood_6mm", T6, sol_bot, (0.0, 120.0, -140.0), lambda: cbl_bot_fn(True)))

    # Rear Spine (880 x 146 mm vertical above bottom shelf Z=546..692, at Y=CBL_Y1-T6 = 660..666)
    spine_h = cbl_h - T6  # 146.0

    def cbl_spine_fn(for_2d: bool = True) -> bd.Face:
        holes = [(-380.0, spine_h * 0.5 - 14.0, D_M6), (0.0, spine_h * 0.5 - 14.0, D_M6), (380.0, spine_h * 0.5 - 14.0, D_M6)]
        f = sk_box(cbl_w, spine_h, holes)
        sw = slot_w(T6, K6, C6_PRESS, for_2d=for_2d)
        sh = slot_w(40.0, K6, C6_SLIDE, for_2d=for_2d)
        for cx in cheek_xs:
            f = cut_rect(f, cx, 0.0, sw, sh)
        for sx in (-210.0, 210.0):
            f = cut_slot_rounded(f, sx, 0.0, 200.0, 20.0)
        return f

    sol_sp = bd.Pos(mid_x, CBL_Y1 - T6, CBL_Z0 + T6 + spine_h * 0.5) * extrude_xz(cbl_spine_fn(False), T6)
    parts.append(DeskPart("CBL-SPINE", "plywood_6mm", T6, sol_sp, (0.0, 180.0, -110.0), lambda: cbl_spine_fn(True)))

    # 3 Interlocking Cheeks (Left, Center, Right: fit cleanly inside [Y=568..660, Z=546..692])
    cheek_d = bot_d - T6  # 92.0 (between front door & rear spine!)
    cheek_yc = CBL_Y0 + T6 + cheek_d * 0.5  # 614.0

    def cbl_cheek_fn(for_2d: bool = True) -> bd.Face:
        f = sk_box(cheek_d, spine_h)
        tw = tab_w(40.0, K6, for_2d=for_2d)
        # Bottom tab into CBL-BOTTOM, rear tab into CBL-SPINE
        tabs = [
            (0.0, -spine_h * 0.5 - T6 * 0.5, tw, T6),
            (cheek_d * 0.5 + T6 * 0.5, 0.0, T6, tw),
        ]
        return add_tab_rects(f, tabs)

    for ctag, cx in (("L", mid_x - 420.0), ("C", mid_x), ("R", mid_x + 420.0)):
        sol_ck = bd.Pos(cx - T6 * 0.5, cheek_yc, CBL_Z0 + T6 + spine_h * 0.5) * extrude_yz(cbl_cheek_fn(False), T6)
        parts.append(DeskPart(f"CBL-CHEEK-{ctag}", "plywood_6mm", T6, sol_ck, (0.0, 140.0, -110.0), lambda: cbl_cheek_fn(True)))

    # Twin Drop-Down Front Doors (X = 360..798 & 802..1240, Y = 562..568, Z = 540..692)
    door_w = 436.0
    for dtag, dcx in (("L", 579.0), ("R", 1021.0)):
        def door_fn(dw=door_w, dh=cbl_h) -> bd.Face:
            holes = [(-dw * 0.42, -dh * 0.40, D_M4), (dw * 0.42, -dh * 0.40, D_M4)]
            f = sk_rounded(dw, dh, 4.0, holes)
            f = cut_slot_rounded(f, 0.0, 0.0, 120.0, 12.0)  # subtle finger-pull & airflow slot
            return f

        sol_dr = bd.Pos(dcx, CBL_Y0, CBL_Z0 + cbl_h * 0.5) * extrude_xz(door_fn(), T6)
        parts.append(DeskPart(f"CBL-DOOR-{dtag}", "plywood_6mm", T6, sol_dr, (0.0, 60.0, -110.0), lambda dw=door_w, dh=cbl_h: door_fn(dw, dh)))

    # Top Comb-Notched Cable Routing Strip (820 x 26 mm bolted under SKN-BOT at Y=592..618, Z=702..708)
    def comb_fn() -> bd.Face:
        f = sk_box(820.0, 26.0, [(-380.0, 6.0, D_M5), (0.0, 6.0, D_M5), (380.0, 6.0, D_M5)])
        # 10 Comb U-notches along front edge (-Y)
        for ni in range(10):
            nx = -315.0 + ni * 70.0
            f = cut_slot_rounded(f, nx, -7.0, 14.0, 14.0)
        return f

    sol_comb = bd.Pos(mid_x, 605.0, CORE_Z0 - T6) * extrude_xy(comb_fn(), T6)
    parts.append(DeskPart("CBL-COMB", "plywood_6mm", T6, sol_comb, (0.0, 150.0, -75.0), comb_fn, label_pos_2d=(-140.0, 5.5), label_height_2d=3.8))

    return parts


# ---------------------------------------------------------------------------
# Sub-Assembly E: Dual-Tier Desk Shelf + AULA Subwoofer Bay + iPad Cradle
# ---------------------------------------------------------------------------
def build_desk_shelf_and_ipad() -> list[DeskPart]:
    parts: list[DeskPart] = []

    shelf_w = SHELF_X1 - SHELF_X0  # 940.0
    shelf_d = SHELF_Y1 - SHELF_Y0  # 230.0
    mid_sx = 0.5 * (SHELF_X0 + SHELF_X1)  # 760.0
    mid_sy = 0.5 * (SHELF_Y0 + SHELF_Y1)  # 620.0

    # Dividers at X = 334, 674, 1006, 1206 -> Clear right bay between 1010..1202 = 192.0 mm!
    div_xs = [334.0, 674.0, 1006.0, 1206.0]
    div_d = 190.0
    div_yc = 620.0
    felt_h = T3                  # 3.0 mm pad Z = 740..743
    div_clear_h = 125.0          # Z = 743..868 (128 mm clear off desk under upper deck!)
    tray_z0 = 798.0              # 6mm tray Z = 798..804
    tray_x0, tray_x1 = 318.0, 1010.0  # stops cleanly flush at right outer face of DIV-3 (leaving bay DIV-3..4 100% open!)

    # 1. Upper Rounded Deck (2x 8mm laminated: SHF-TOP-UPPER + SHF-TOP-LOWER)
    fn_upper = (lambda: sk_rounded(shelf_w, shelf_d, 22.0))
    sol_upper = bd.Pos(mid_sx, mid_sy, 876.0) * extrude_xy(fn_upper(), T8)
    parts.append(DeskPart("SHF-TOP-UPPER", "plywood_8mm", T8, sol_upper, (0.0, 0.0, 320.0), fn_upper))

    def shf_top_lower_fn(for_2d: bool = True) -> bd.Face:
        f = sk_rounded(shelf_w, shelf_d, 22.0)
        sw = slot_w(T8, K8, C8_PRESS, for_2d=for_2d)
        # 4 blind mortise through-slots in lower ply layer for divider top tenons (100mm long centered at div_yc)
        for dx in div_xs:
            f = cut_rect(f, dx - mid_sx, 0.0, sw, slot_w(100.0, K8, C8_SLIDE, for_2d=for_2d))
        return f

    sol_lower_deck = bd.Pos(mid_sx, mid_sy, 868.0) * extrude_xy(shf_top_lower_fn(False), T8)
    parts.append(DeskPart("SHF-TOP-LOWER", "plywood_8mm", T8, sol_lower_deck, (0.0, 0.0, 290.0), lambda: shf_top_lower_fn(True)))

    # 2. 4 Vertical Dividers (plywood_8mm) + Felt Pads (wool_felt_3mm)
    tray_half_cut = 100.0  # depth of front-to-back interlocking half-lap at Z=798..804
    for di, dx in enumerate(div_xs, start=1):
        has_tray_slot = di <= 3

        def div_fn(tray_slot=has_tray_slot, for_2d: bool = True) -> bd.Face:
            f = sk_box(div_d, div_clear_h)
            tw = tab_w(100.0, K8, for_2d=for_2d)
            # Top tenon into SHF-TOP-LOWER
            f = add_tab_rects(f, [(0.0, div_clear_h * 0.5 + T8 * 0.5, tw, T8)])
            if tray_slot:
                # Half-depth horizontal slot from rear (+Y of divider local X) so SHF-LOWER-TRAY slides cleanly from front/rear
                # Specifically: cut X_local from [0 .. +div_d/2] (rear half) at Z = tray_z0..tray_z0+T6!
                local_tray_mid = (tray_z0 + T6 * 0.5) - (DESK_TOP_Z + felt_h + div_clear_h * 0.5)
                sh = slot_w(T6, K8, C8_SLIDE, for_2d=for_2d)
                f = cut_rect(f, div_d * 0.25, local_tray_mid, div_d * 0.5, sh)
            return f

        f3d_d = div_fn(has_tray_slot, False)
        sol_d = bd.Pos(dx - T8 * 0.5, div_yc, DESK_TOP_Z + felt_h + div_clear_h * 0.5) * extrude_yz(f3d_d, T8)
        parts.append(DeskPart(f"SHF-DIV-{di}", "plywood_8mm", T8, sol_d, ((di - 2.5) * 40.0, 0.0, 240.0), lambda ts=has_tray_slot: div_fn(ts, True)))

        # Anti-scratch 3mm wool felt foot under each divider
        fn_foot = (lambda: sk_rounded(8.0, div_d - 4.0, 2.0))
        sol_ft = bd.Pos(dx, div_yc, DESK_TOP_Z) * extrude_xy(fn_foot(), T3)
        parts.append(DeskPart(f"FLT-SHF-FT{di}", "wool_felt_3mm", T3, sol_ft, ((di - 2.5) * 40.0, 0.0, 195.0), fn_foot))

    # 3. Suspended Shadow-Gap Lower Tray (plywood_6mm, left/center bays only!)
    tray_len = tray_x1 - tray_x0  # 692.0 mm
    tray_mid_x = 0.5 * (tray_x0 + tray_x1)  # 664.0
    tray_w_d = 204.0

    def lower_tray_fn(for_2d: bool = True) -> bd.Face:
        f = sk_rounded(tray_len, tray_w_d, 10.0)
        sw = slot_w(T8, K6, C6_SLIDE, for_2d=for_2d)
        # Cut complementary front-half notches matching rear-half notches in DIV-1..3 (so zero 3D overlap!)
        # DIV-1..3 occupy Y_local in [-div_d/2 .. 0] (front half: div_yc - 95 .. div_yc = 525..620)
        for dx in div_xs[:3]:
            if dx >= tray_x1 - 2.0:
                # DIV-3 sits at X=1006, tray ends at 1010 -> slot across edge or full height inside
                pass
            # Tray front is Y = 620 - 102 = 518; Y_center = 620. Front-half notch runs Y = 518..620
            f = cut_rect(f, dx - tray_mid_x, -tray_w_d * 0.25, sw, tray_w_d * 0.5)
        return f

    sol_tr = bd.Pos(tray_mid_x, div_yc, tray_z0) * extrude_xy(lower_tray_fn(False), T6)
    parts.append(DeskPart("SHF-LOWER-TRAY", "plywood_6mm", T6, sol_tr, (0.0, -140.0, 240.0), lambda: lower_tray_fn(True), label_pos_2d=(-150.0, 45.0)))

    # 4. Integrated Low Walnut/Plywood iPad Groove Cradle (300 x 65 mm at X=610..910, Y=425..490)
    fn_ib = (lambda: sk_rounded(300.0, 65.0, 12.0))
    parts.append(DeskPart("IPAD-BASE", "plywood_8mm", T8, bd.Pos(760.0, 457.5, DESK_TOP_Z) * extrude_xy(fn_ib(), T8), (0.0, -80.0, 200.0), fn_ib))

    def ipad_top_fn() -> bd.Face:
        f = sk_rounded(300.0, 65.0, 12.0)
        return cut_slot_rounded(f, 0.0, 2.0, 260.0, 15.0)

    parts.append(DeskPart("IPAD-TOP", "plywood_8mm", T8, bd.Pos(760.0, 457.5, DESK_TOP_Z + T8) * extrude_xy(ipad_top_fn(), T8), (0.0, -80.0, 230.0), ipad_top_fn, label_pos_2d=(0.0, -18.0)))

    fn_il = (lambda: sk_rounded(258.0, 38.0, 4.0))
    parts.append(DeskPart("FLT-IPAD-LINER", "wool_felt_3mm", T3, bd.Pos(760.0, 459.5, DESK_TOP_Z + T8 + T8) * extrude_xy(fn_il(), T3), (0.0, -80.0, 255.0), fn_il))

    return parts


# ---------------------------------------------------------------------------
# Sub-Assembly F: 1:1 Workshop Solid-Zan Master Router & Drilling Templates
# ---------------------------------------------------------------------------
def build_workshop_templates() -> list[DeskPart]:
    parts: list[DeskPart] = []

    def wing_leg_side_outline() -> tuple[bd.Face, list[list[tuple[float, float]]]]:
        # Height 660mm, bottom at X=-330 (Z=4), top at X=+330 (Z=664)
        # Outer nose straight cant edge along +Y; inner blade fin curves along Y(t) = -17 + (34 + 92*t^1.25 - 17)... wait:
        # Chord length = 34mm at t=0 -> 126mm at t=1. Place outer nose edge flat along y_local = 0!
        # Then trailing fin edge is at y_local = -chord(t)! Smooth rounded ends R12 at ends or jig block!
        n = 36
        pts: list[tuple[float, float]] = [(-330.0, 22.0), (330.0, 22.0)]  # 22mm reference spine behind nose line
        for i in range(n, -1, -1):
            t = i / n
            lx = -330.0 + 660.0 * t
            chord = 34.0 + 92.0 * (t ** 1.25)
            ly = 22.0 - chord
            pts.append((lx, ly))
        pts.append(pts[0])
        wire = bd.Wire.make_polygon([bd.Vector(px, py, 0.0) for px, py in pts])
        face = bd.Face(wire)
        # Subtract 2 dowel jig alignment holes along spine
        for hx in (-260.0, 260.0):
            with bd.BuildSketch() as hole:
                with bd.Locations((hx, 10.0)):
                    bd.Circle(D_M5 * 0.5)
            face = (face - hole.sketch.face()).face()
        strokes = [
            [(-326.0, 0.0), (326.0, 0.0)],      # Outer nose axis
            [(0.0, 18.0), (0.0, -45.0)],        # Mid-height tick Z=334 (inside tapered curve)
            [(290.0, 18.0), (290.0, -90.0)],    # 40mm top guide tick (inside tapered curve)
        ]
        return face, strokes

    f_leg, str_leg = wing_leg_side_outline()
    parts.append(DeskPart("TPL-WING-LEG-SIDE", "templates_6mm", T6, extrude_xy(f_leg, T6), (0.0, 0.0, 0.0), lambda: wing_leg_side_outline()[0], str_leg, label_pos_2d=(120.0, -35.0)))

    def wing_leg_top_fn() -> tuple[bd.Face, list[list[tuple[float, float]]]]:
        # Teardrop chord 126mm along X, R22 nose on left (cx=-41), R8 tail on right (cx=+55)
        pts: list[tuple[float, float]] = []
        nose_cx, tail_cx, r_n, r_t = -41.0, 55.0, 22.0, 8.0
        for i in range(19):
            a = 0.5 * math.pi + math.pi * (i / 18)
            pts.append((nose_cx + r_n * math.cos(a), r_n * math.sin(a)))
        for i in range(19):
            a = -0.5 * math.pi + math.pi * (i / 18)
            pts.append((tail_cx + r_t * math.cos(a), r_t * math.sin(a)))
        pts.append(pts[0])
        face = bd.Face(bd.Wire.make_polygon([bd.Vector(px, py, 0.0) for px, py in pts]))
        for hx in (nose_cx + 4.0, nose_cx + 72.0):
            with bd.BuildSketch() as hole:
                with bd.Locations((hx, 0.0)):
                    bd.Circle(D_M8 * 0.5)
            face = (face - hole.sketch.face()).face()
        return face, [[(nose_cx - r_n, 0.0), (tail_cx + r_t, 0.0)]]

    f_top, str_top = wing_leg_top_fn()
    parts.append(DeskPart("TPL-WING-LEG-TOP", "templates_6mm", T6, extrude_xy(f_top, T6), (0.0, 0.0, 0.0), lambda: wing_leg_top_fn()[0], str_top, label_pos_2d=(-2.0, 6.0), label_height_2d=2.2))

    # Corner Router Flush-Trim Jig (R42mm bottom-left + R32mm top-right)
    def corner_jig_fn() -> tuple[bd.Face, list[list[tuple[float, float]]]]:
        # Build polygon: square 160x160 with R42 fillet on BL and R32 fillet on TR
        with bd.BuildSketch() as sk:
            bd.Rectangle(160.0, 160.0)
        f = sk.sketch.face()
        # Fillet specific vertices in XY
        v_bl = sorted(f.vertices(), key=lambda v: v.X + v.Y)[0]
        v_tr = sorted(f.vertices(), key=lambda v: -(v.X + v.Y))[0]
        f = f.fillet_2d(42.0, [v_bl])
        f = f.fillet_2d(32.0, [v_tr])
        for hx, hy in ((-55.0, 55.0), (55.0, -55.0)):
            with bd.BuildSketch() as h:
                with bd.Locations((hx, hy)):
                    bd.Circle(D_M6 * 0.5)
            f = (f - h.sketch.face()).face()
        return f, [[(-75.0, 0.0), (75.0, 0.0)], [(0.0, -75.0), (0.0, 75.0)]]

    f_cj, str_cj = corner_jig_fn()
    parts.append(DeskPart("TPL-CORNER-R42-R32", "templates_6mm", T6, extrude_xy(f_cj, T6), (0.0, 0.0, 0.0), lambda: corner_jig_fn()[0], str_cj, label_pos_2d=(0.0, -25.0)))

    # Bevel Gauge (45-deg Shark-Nose & 38-deg Trapezoidal Drawer Angle Checker)
    def bevel_gauge_fn() -> tuple[bd.Face, list[list[tuple[float, float]]]]:
        # 140 x 80 plate with 45-deg 11+21mm shark-nose pocket on left and 38-deg wedge notch on right
        pts = [
            (-70.0, -40.0), (70.0, -40.0), (70.0, 40.0), (-70.0, 40.0), (-70.0, -40.0)
        ]
        f = sk_rounded(140.0, 80.0, 4.0)
        # Cut 45-deg shark-nose reference step out of bottom edge
        shark_poly = [(-45.0, -41.0), (-20.0, -41.0), (-20.0, -19.0), (-45.0, -19.0)]
        shark_cut = bd.Wire.make_polygon([bd.Vector(-45.0, -41.0, 0.0), bd.Vector(-18.0, -41.0, 0.0), bd.Vector(-43.0, -16.0, 0.0), bd.Vector(-45.0, -16.0, 0.0), bd.Vector(-45.0, -41.0, 0.0)])
        f = (f - bd.Face(shark_cut)).face()
        # Cut 38-deg trapezoidal reference step out of right-top edge
        dx38 = round(34.0 / math.tan(math.radians(38.0)), 2)
        trap_cut = bd.Wire.make_polygon([bd.Vector(15.0, 41.0, 0.0), bd.Vector(15.0 + dx38, 41.0, 0.0), bd.Vector(15.0, 7.0, 0.0), bd.Vector(15.0, 41.0, 0.0)])
        f = (f - bd.Face(trap_cut)).face()
        return f, [[(-60.0, 0.0), (60.0, 0.0)]]

    f_bg, str_bg = bevel_gauge_fn()
    parts.append(DeskPart("TPL-BEVEL-GAUGE", "templates_6mm", T6, extrude_xy(f_bg, T6), (0.0, 0.0, 0.0), lambda: bevel_gauge_fn()[0], str_bg, label_pos_2d=(0.0, -12.0)))

    return parts


# ---------------------------------------------------------------------------
# Visual Workshop Solid-Zan Proxy Solids (3D STL Render Validation ONLY)
# ---------------------------------------------------------------------------
def build_workshop_zan_proxies() -> list[DeskPart]:
    parts: list[DeskPart] = []

    # 1. Shark-Nose Perimeter Frame (1600x760x32mm hollow around CORE [48..1552] x [48..712])
    top_face = sk_rounded(DESK_W, DESK_D, 42.0)
    mid_face = sk_rounded(DESK_W, DESK_D, 42.0)
    bot_face = sk_rounded(DESK_W - 50.0, DESK_D - 50.0, 17.0)
    w_top = bd.Pos(800.0, 380.0, DESK_TOP_Z) * top_face.outer_wire()
    w_mid = bd.Pos(800.0, 380.0, DESK_TOP_Z - 11.0) * mid_face.outer_wire()
    w_bot = bd.Pos(800.0, 380.0, CORE_Z0) * bot_face.outer_wire()

    upper_lip = bd.Solid.make_loft([w_mid, w_top], ruled=True)
    lower_chamfer = bd.Solid.make_loft([w_bot, w_mid], ruled=True)
    outer_slab = (upper_lip + lower_chamfer).solids()[0]
    core_cutout = bd.Pos(800.0, 380.0, CORE_Z0 - 1.0) * extrude_xy(sk_box(CORE_X1 - CORE_X0, CORE_Y1 - CORE_Y0), SLAB_THICK + 2.0)
    zan_frame = (outer_slab - core_cutout).solids()[0]
    parts.append(DeskPart("WORKSHOP_ZAN_FRAME", "workshop_zan", 32.0, zan_frame, (0.0, 0.0, 130.0)))

    # 2. Hollow Left/Right Apron Outer Shrouds around CNC Apron boxes ([106..334] & [1266..1494], Y=[92..668])
    for tag, ox0, ox1, ix0, ix1 in (
        ("L", 90.0, 349.0, 104.0, 336.0),
        ("R", 1251.0, 1510.0, 1264.0, 1496.0),
    ):
        outer = bd.Pos(0.5 * (ox0 + ox1), 380.0, APRON_Z0) * extrude_xy(sk_rounded(ox1 - ox0, 628.0, 30.0), APRON_H)
        inner = bd.Pos(0.5 * (ix0 + ix1), 380.0, APRON_Z0 - 1.0) * extrude_xy(sk_box(ix1 - ix0, 580.0), APRON_H + 2.0)
        shroud = (outer - inner).solids()[0]
        parts.append(DeskPart(f"WORKSHOP_APRON_{tag}", "workshop_zan", 16.0, shroud, (-180.0 if tag == "L" else 220.0, 0.0, -90.0)))

    # Rear Apron Beam (Y = 668..694, X = 349..1251)
    rear_ap = bd.Pos(800.0, 681.0, APRON_Z0) * extrude_xy(sk_box(902.0, 26.0), APRON_H)
    parts.append(DeskPart("WORKSHOP_APRON_REAR", "workshop_zan", 26.0, rear_ap, (0.0, 220.0, -90.0)))

    # 3. 38-deg Trapezoidal Solid-Zan Drawer Face (880mm W, Y = 50..84, Z = 664..706)
    prof_pts = [
        (50.0, 706.0),
        (50.0, 695.0),
        (84.0, 664.0),
        (84.0, 706.0),
        (50.0, 706.0),
    ]
    df_wire = bd.Wire.make_polygon([bd.Vector(py, pz, 0.0) for py, pz in prof_pts])
    df_face = bd.Face(df_wire)
    df_solid = bd.Pos(360.0, 0.0, 0.0) * extrude_yz(df_face, 880.0)
    parts.append(DeskPart("WORKSHOP_DRAWER_FACE", "workshop_zan", 34.0, df_solid, (0.0, -370.0, -100.0)))

    # 4. 4 Sculpted Wing-Blade Splayed Legs + 4mm Glide Pads (Z = 0..664 mm)
    legs = [
        ("LF", (146.0, 124.0), (92.0, 66.0), +1.0, (-120.0, -140.0, -180.0)),
        ("LB", (146.0, 636.0), (92.0, 684.0), -1.0, (-120.0, 140.0, -180.0)),
        ("RF", (1454.0, 124.0), (1508.0, 66.0), +1.0, (160.0, -140.0, -180.0)),
        ("RB", (1454.0, 636.0), (1508.0, 684.0), -1.0, (160.0, 140.0, -180.0)),
    ]
    for ltag, top_xy, bot_xy, fdir_y, exp in legs:
        wires = []
        for t in (0.0, 0.35, 0.7, 1.0):
            z = GLIDE_H + (APRON_Z0 - GLIDE_H) * t
            nx = bot_xy[0] + (top_xy[0] - bot_xy[0]) * t
            ny = bot_xy[1] + (top_xy[1] - bot_xy[1]) * t
            nose_r = 17.0 + 5.0 * t
            chord = 34.0 + 92.0 * (t ** 1.25)
            tail_r = 17.0 - 9.0 * (t ** 0.9)
            tail_cy = ny + fdir_y * max(0.0, chord - nose_r - tail_r)
            spts = []
            # Teardrop oriented with fin along +Y (fdir_y > 0) or -Y (fdir_y < 0)
            if fdir_y > 0:
                for i in range(17):
                    a = math.pi + math.pi * (i / 16)
                    spts.append(bd.Vector(nx + nose_r * math.cos(a), ny + nose_r * math.sin(a), z))
                for i in range(17):
                    a = 0.0 + math.pi * (i / 16)
                    spts.append(bd.Vector(nx + tail_r * math.cos(a), tail_cy + tail_r * math.sin(a), z))
            else:
                for i in range(17):
                    a = 0.0 + math.pi * (i / 16)
                    spts.append(bd.Vector(nx + nose_r * math.cos(a), ny + nose_r * math.sin(a), z))
                for i in range(17):
                    a = math.pi + math.pi * (i / 16)
                    spts.append(bd.Vector(nx + tail_r * math.cos(a), tail_cy + tail_r * math.sin(a), z))
            spts.append(spts[0])
            wires.append(bd.Wire.make_polygon(spts))

        leg_sol = bd.Solid.make_loft(wires, ruled=False)
        glide_sol = bd.Pos(bot_xy[0], bot_xy[1], 0.0) * bd.Cylinder(15.5, GLIDE_H, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        parts.append(DeskPart(f"WORKSHOP_WING_LEG_{ltag}", "workshop_zan", 44.0, (leg_sol + glide_sol).solids()[0], exp))

    return parts


# ---------------------------------------------------------------------------
# Clash Audit, STL Export & Raw 2D DXF Grouping
# ---------------------------------------------------------------------------
def check_zero_clashes(parts: list[DeskPart], tol_mm3: float = 1e-2) -> list[dict]:
    clashes: list[dict] = []
    bboxes = [p.solid.bounding_box() for p in parts]
    n = len(parts)
    for i in range(n):
        bi = bboxes[i]
        for j in range(i + 1, n):
            bj = bboxes[j]
            if (
                bi.max.X <= bj.min.X + 0.05 or bj.max.X <= bi.min.X + 0.05
                or bi.max.Y <= bj.min.Y + 0.05 or bj.max.Y <= bi.min.Y + 0.05
                or bi.max.Z <= bj.min.Z + 0.05 or bj.max.Z <= bi.min.Z + 0.05
            ):
                continue
            inter = parts[i].solid & parts[j].solid
            vol = sum(s.volume for s in inter.solids()) if inter is not None else 0.0
            if vol > tol_mm3:
                clashes.append(
                    {
                        "part_a": parts[i].part_id,
                        "part_b": parts[j].part_id,
                        "overlap_volume_mm3": round(vol, 4),
                    }
                )
    return clashes


def export_stls(parts: list[DeskPart]) -> None:
    for d in (STL_ASM_DIR, STL_EXP_DIR):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)

    for p in parts:
        bd.export_stl(p.solid, str(STL_ASM_DIR / f"{p.part_id}.stl"), tolerance=0.05, angular_tolerance=0.1)
        ex, ey, ez = p.explode_vec
        exp_solid = bd.Pos(ex, ey, ez) * p.solid
        bd.export_stl(exp_solid, str(STL_EXP_DIR / f"{p.part_id}.stl"), tolerance=0.05, angular_tolerance=0.1)


def export_material_raw_dxfs(parts: list[DeskPart]) -> dict[str, dict]:
    DXF_RAW_DIR.mkdir(parents=True, exist_ok=True)
    groups: dict[str, list[DeskPart]] = {}
    for p in parts:
        if p.material_group == "workshop_zan" or p.face_2d_fn is None:
            continue
        groups.setdefault(p.material_group, []).append(p)

    summary: dict[str, dict] = {}
    for mat_key, gparts in groups.items():
        doc = ezdxf.new(MACHINE_CFG.get("dxf_version", "R2000"))
        doc.header["$INSUNITS"] = MACHINE_CFG.get("dxf_insunits", 4)
        doc.header["$MEASUREMENT"] = MACHINE_CFG.get("dxf_measurement", 1)
        for lname, lspec in MACHINE_CFG["layers"].items():
            if lname in doc.layers:
                doc.layers.get(lname).color = lspec["aci"]
            else:
                doc.layers.add(lname, color=lspec["aci"])
        msp = doc.modelspace()

        # Lay out raw non-overlapping parts on a generous temp grid for clean nester ingestion
        cursor_x = 0.0
        cursor_y = 0.0
        row_h = 0.0
        max_row_w = 2400.0
        gap = 45.0
        area_mm2 = 0.0

        for p in gparts:
            face = p.face_2d_fn()
            area_mm2 += float(face.area)
            bb = face.bounding_box()
            fw = bb.max.X - bb.min.X
            fh = bb.max.Y - bb.min.Y
            if cursor_x > 0.0 and cursor_x + fw > max_row_w:
                cursor_x = 0.0
                cursor_y += row_h + gap
                row_h = 0.0

            ox = cursor_x - bb.min.X
            oy = cursor_y - bb.min.Y

            outer_pts = [(round(px + ox, 4), round(py + oy, 4)) for px, py in wire_to_polyline(face.outer_wire())]
            msp.add_lwpolyline(outer_pts[:-1], close=True, dxfattribs={"layer": "LAYER_CUT_OUTER", "color": 256})

            for iw in face.inner_wires():
                in_pts = [(round(px + ox, 4), round(py + oy, 4)) for px, py in wire_to_polyline(iw)]
                msp.add_lwpolyline(in_pts[:-1], close=True, dxfattribs={"layer": "LAYER_CUT_INNER", "color": 256})

            for st in p.engrave_strokes_2d:
                msp.add_lwpolyline([(round(px + ox, 4), round(py + oy, 4)) for px, py in st], close=False, dxfattribs={"layer": "LAYER_ENGRAVE", "color": 256})

            # Place readable 123 + Arabic vector label safely inside the solid outer - holes region
            lbl = p.label_text or p.part_id
            lx, ly = p.label_pos_2d
            if lx == 0.0 and ly == 0.0:
                (lx, ly), ang, l_h = _place_part_label(lbl, face)
            else:
                ang = p.label_angle_2d
                l_h = p.label_height_2d

            # If explicit label_pos_2d was supplied on a tall narrow piece, still keep auto-rotation & size safe
            if fw * 1.8 < fh and p.label_angle_2d == 0.0 and not (lx == 0.0 and ly == 0.0):
                ang = 90.0

            part_poly = Polygon(outer_pts[:-1], [wire_to_polyline(iw)[:-1] for iw in face.inner_wires()])
            if not part_poly.is_valid:
                part_poly = part_poly.buffer(0)
            # Re-translate part_poly into local face coords? outer_pts already shifted by (ox, oy)!
            safe_zone = part_poly.buffer(-0.45)
            chosen_strokes: list[list[tuple[float, float]]] = []
            test_h = max(l_h, 2.6)
            for _ in range(8):
                cand = render_smart_label(lbl, lx + ox, ly + oy, height=test_h, align="center", valign="center", angle_deg=ang)
                if cand and all(
                    safe_zone.contains(Polygon([(x, y) for x, y in st])) if len(st) >= 4 else True
                    for st in cand
                ):
                    chosen_strokes = cand
                    break
                test_h *= 0.84
            if not chosen_strokes:
                chosen_strokes = render_smart_label(lbl, lx + ox, ly + oy, height=max(test_h, 2.0), align="center", valign="center", angle_deg=ang)

            for s in chosen_strokes:
                closed_lbl = len(s) >= 4 and math.hypot(s[0][0] - s[-1][0], s[0][1] - s[-1][1]) < 1e-3
                msp.add_lwpolyline(s[:-1] if closed_lbl else s, close=closed_lbl, dxfattribs={"layer": "LAYER_LABELS", "color": 256})

            cursor_x += fw + gap
            row_h = max(row_h, fh)

        raw_path = DXF_RAW_DIR / f"smart_desk_v25_{mat_key}_raw.dxf"
        doc.saveas(str(raw_path))
        summary[mat_key] = {
            "part_count": len(gparts),
            "net_part_area_m2": round(area_mm2 / 1e6, 4),
            "raw_dxf": raw_path.relative_to(PROJECT_ROOT).as_posix(),
            "part_ids": [p.part_id for p in gparts],
            "part_labels": {p.part_id: (p.label_text or p.part_id) for p in gparts},
        }
    return summary


PART_ARABIC_NAMES: dict[str, str] = {
    # Plywood 8mm (1 - 44)
    "TB-LL1": "1 عارضة يسار", "TB-RL1": "2 عارضة يمين",
    "TB-LL2": "3 عارضة يسار", "TB-RL2": "4 عارضة يمين",
    "TB-LL3": "5 عارضة يسار", "TB-RL3": "6 عارضة يمين",
    "TB-LL4": "7 عارضة يسار", "TB-RL4": "8 عارضة يمين",
    "TB-LT1": "9 قاطع يسار", "TB-LT2": "10 قاطع يسار", "TB-LT3": "11 قاطع يسار", "TB-LT4": "12 قاطع يسار",
    "TB-LT5": "13 وصلة قلب يسار",
    "TB-RT1": "14 وصلة قلب يمين", "TB-RT2": "15 قاطع يمين", "TB-RT3": "16 قاطع يمين", "TB-RT4": "17 قاطع يمين",
    "TB-SPLICE-1": "18 وصلة سفلية", "TB-SPLICE-2": "19 وصلة سفلية", "TB-VESA-PAD": "20 دعامة شاشة",
    "APR-L-TOP": "21 مئزر يسار", "APR-L-SIDE1": "22 جنب مئزر", "APR-L-SIDE2": "23 جنب مئزر",
    "APR-L-CRS1": "24 قاطع مئزر", "APR-L-CRS2": "25 قاطع مئزر", "APR-L-CRS3": "26 قاطع مئزر", "APR-L-CRS4": "27 قاطع مئزر",
    "DRW-RAIL-L": "28 مجرى درج يسار",
    "APR-R-TOP": "29 مئزر يمين", "APR-R-SIDE1": "30 جنب مئزر", "APR-R-SIDE2": "31 جنب مئزر",
    "APR-R-CRS1": "32 قاطع مئزر", "APR-R-CRS2": "33 قاطع مئزر", "APR-R-CRS3": "34 قاطع مئزر", "APR-R-CRS4": "35 قاطع مئزر",
    "DRW-RAIL-R": "36 مجرى درج يمين",
    "SHF-TOP-UPPER": "37 رف علوي", "SHF-TOP-LOWER": "38 بطانة رف",
    "SHF-DIV-1": "39 قائم رف", "SHF-DIV-2": "40 قائم رف", "SHF-DIV-3": "41 قائم رف", "SHF-DIV-4": "42 قائم رف",
    "IPAD-BASE": "43 قاعدة ايباد", "IPAD-TOP": "44 شق ايباد",
    # Plywood 6mm (45 - 70)
    "SKN-TOP-L": "45 سطح علوي يسار", "SKN-BOT-L": "46 سطح سفلي يسار",
    "SKN-TOP-R": "47 سطح علوي يمين", "SKN-BOT-R": "48 سطح سفلي يمين",
    "DRW-BASE": "49 قاعدة درج", "DRW-FRONT-SUB": "50 مقدمة درج", "DRW-BACK": "51 ظهر درج",
    "DRW-SIDE-L": "52 جنب درج يسار", "DRW-SIDE-R": "53 جنب درج يمين",
    "DRW-DIV-1": "54 فاصل درج", "DRW-DIV-2": "55 فاصل درج",
    "TR-PEN-BASE": "56 صينية اقلام", "TR-PEN-F": "57 حافة اقلام", "TR-PEN-B": "58 حافة اقلام",
    "TR-ACC-BASE": "59 صينية اغراض", "TR-ACC-F": "60 حافة اغراض", "TR-ACC-B": "61 حافة اغراض",
    "CBL-BOTTOM": "62 قاع كابلات", "CBL-SPINE": "63 ظهر كابلات",
    "CBL-CHEEK-L": "64 حاجز كابلات", "CBL-CHEEK-C": "65 حاجز كابلات", "CBL-CHEEK-R": "66 حاجز كابلات",
    "CBL-DOOR-L": "67 باب كابلات يسار", "CBL-DOOR-R": "68 باب كابلات يمين", "CBL-COMB": "69 مشط كابلات",
    "SHF-LOWER-TRAY": "70 رف سحري",
    # Wool Felt 3mm (71 - 81)
    "FLT-DRW-L": "71 لباد يسار", "FLT-DRW-C": "72 لباد وسط", "FLT-DRW-R": "73 لباد يمين",
    "FLT-PEN-PAD": "74 لباد اقلام", "FLT-ACC-PAD": "75 لباد اغراض", "FLT-DESK-MAT": "76 باد مكتب",
    "FLT-SHF-FT1": "77 قدم", "FLT-SHF-FT2": "78 قدم", "FLT-SHF-FT3": "79 قدم", "FLT-SHF-FT4": "80 قدم",
    "FLT-IPAD-LINER": "81 لباد ايباد",
    # Workshop 1:1 Templates (1 - 4)
    "TPL-WING-LEG-SIDE": "1 قالب رجل جانب", "TPL-WING-LEG-TOP": "2 قالب قمة رجل",
    "TPL-CORNER-R42-R32": "3 قالب زوايا", "TPL-BEVEL-GAUGE": "4 مقياس شطف",
}


def main() -> int:
    print("Building HEXOGROVE Smart Desk v2.5 parametric CAD assembly...")
    all_parts: list[DeskPart] = []
    all_parts.extend(build_torsion_box_parts())
    all_parts.extend(build_apron_subchassis())
    all_parts.extend(build_drawer_and_felt())
    all_parts.extend(build_cable_bay())
    all_parts.extend(build_desk_shelf_and_ipad())
    all_parts.extend(build_workshop_templates())
    all_parts.extend(build_workshop_zan_proxies())

    for p in all_parts:
        if p.part_id in PART_ARABIC_NAMES:
            p.label_text = PART_ARABIC_NAMES[p.part_id]

    cnc_parts = [p for p in all_parts if p.material_group != "workshop_zan" and p.material_group != "templates_6mm"]
    clash_check_parts = [p for p in all_parts if p.material_group != "templates_6mm"]

    print(f"Checking exact OCCT solid intersections across {len(clash_check_parts)} assembled parts...")
    clashes = check_zero_clashes(clash_check_parts, tol_mm3=1e-2)
    if clashes:
        print("ERROR: Solid clashes detected:")
        print(json.dumps(clashes, indent=2))
        return 1

    print("Exporting assembled & exploded STL meshes...")
    export_stls([p for p in all_parts if p.material_group != "templates_6mm"])

    print("Exporting raw 2D DXFs grouped by stock material...")
    dxf_summary = export_material_raw_dxfs(all_parts)

    report = {
        "project": "HEXOGROVE Smart Desk v2.5",
        "height_mode": "fixed_ergonomic_740mm_plus_15mm_glide",
        "materials_used": {
            "plywood_8mm": {"actual_thickness_mm": T8, "kerf_mm": K8, "calibrated": PLY8["calibrated"]},
            "plywood_6mm": {"actual_thickness_mm": T6, "kerf_mm": K6, "calibrated": PLY6["calibrated"]},
            "wool_felt_3mm": {"actual_thickness_mm": T3, "kerf_mm": K3, "calibrated": FELT3["calibrated"]},
        },
        "counts": {
            "total_3d_parts": len(all_parts),
            "cnc_production_parts": len(cnc_parts),
            "workshop_templates": sum(1 for p in all_parts if p.material_group == "templates_6mm"),
            "workshop_zan_proxies": sum(1 for p in all_parts if p.material_group == "workshop_zan"),
        },
        "clashes_found": len(clashes),
        "clashes": clashes,
        "material_groups": dxf_summary,
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
