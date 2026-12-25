"""Parametric 3D/2D build123d CAD suite for HEXOGROVE Room Companions v1 (All-Wood, Zero Felt).

Builds 3 interlocking plywood assemblies strictly from config/materials.json
(plywood_8mm and plywood_6mm only — 0% wool felt, 0% plastic):
  1. wall_organizer   (WO-*): Side-flank 640x880mm modular pegboard + 5 hook-on holders
  2. underdesk_grid   (UD-*): 3 under-desk grid plates + spacers + power strip/brick cradles + 6 cable clips
  3. rocking_footrest (FR-*): 480x300x120mm curved Wing-Blade rocking footrest + wedged spine keys

Validates:
  - Exact OCCT 3D solid intersection check (< 1e-2 mm^3 across all parts in each sub-assembly)
  - Programmatic keep-out clearance audit for UD-* against HEXOGROVE Smart Desk v2.5
    (drawer, rear cable bay, and 4 sculpted wing-blade legs)
  - Material constraint check (zero wool felt)

Exports:
  - Assembled & exploded STLs grouped by sub-assembly under designs/hexogrove_companions/stl/
  - Kerf-compensated raw 2D DXFs grouped by stock material (plywood_8mm, plywood_6mm)
  - Quantitative JSON report at designs/hexogrove_companions/cad_report.json

Usage:
    .venv\\Scripts\\python.exe designs\\hexogrove_companions\\build_companions_cad.py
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
from shapely.geometry import Polygon

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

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

T8 = float(PLY8["actual_thickness_mm"])
K8 = float(PLY8["kerf_mm"])
C8_PRESS = float(PLY8["press_fit_clearance_mm"])
C8_SLIDE = float(PLY8["sliding_clearance_mm"])

T6 = float(PLY6["actual_thickness_mm"])
K6 = float(PLY6["kerf_mm"])
C6_PRESS = float(PLY6["press_fit_clearance_mm"])
C6_SLIDE = float(PLY6["sliding_clearance_mm"])

FASTENERS = MAT_CFG["fasteners"]
D_M4 = float(FASTENERS["M4"]["clearance_hole_mm"])
D_M5 = float(FASTENERS["M5"]["clearance_hole_mm"])
D_M6 = float(FASTENERS["M6"]["clearance_hole_mm"])


def slot_w(nominal: float, kerf: float, clearance: float = 0.0, for_2d: bool = False) -> float:
    return round(nominal - kerf + clearance, 3) if for_2d else nominal


def tab_w(nominal: float, kerf: float, for_2d: bool = False) -> float:
    return round(nominal + kerf, 3) if for_2d else nominal


@dataclass
class CompPart:
    part_id: str
    subasm: str  # wall_organizer | underdesk_grid | rocking_footrest
    material_group: str  # plywood_8mm | plywood_6mm
    thickness_mm: float
    solid: bd.Shape
    explode_vec: tuple[float, float, float] = (0.0, 0.0, 0.0)
    face_2d_fn: Callable[[], bd.Face] | None = None
    engrave_strokes_2d: list[list[tuple[float, float]]] = field(default_factory=list)
    label_pos_2d: tuple[float, float] | None = None
    label_angle_2d: float = 0.0
    label_height_2d: float = 4.2
    label_text: str = ""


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
            n = max(12, min(96, int(math.ceil(edge.length / arc_step_mm))))
            raw = [edge.position_at(i / n) for i in range(n + 1)]
        return [(round(float(v.X), 4), round(float(v.Y), 4)) for v in raw]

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


def _as_face(shape) -> bd.Face:
    return shape.face() if hasattr(shape, "face") else shape


def sk_box(w: float, h: float, holes: list[tuple[float, float, float]] | None = None) -> bd.Face:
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


def sk_polygon(pts: list[tuple[float, float]], holes: list[tuple[float, float, float]] | None = None) -> bd.Face:
    with bd.BuildSketch() as sk:
        bd.Polygon(*pts, align=None)
        if holes:
            for hx, hy, hd in holes:
                with bd.Locations((hx, hy)):
                    bd.Circle(hd * 0.5, mode=bd.Mode.SUBTRACT)
    return sk.sketch.face()


def cut_rect(face: bd.Face, cx: float, cy: float, w: float, h: float) -> bd.Face:
    r = bd.Pos(cx, cy, 0.0) * bd.Face.make_rect(w, h)
    return _as_face(face - r)


def cut_slot_rounded(face: bd.Face, cx: float, cy: float, w: float, h: float) -> bd.Face:
    r = min(w, h) * 0.48
    with bd.BuildSketch() as sk:
        with bd.Locations((cx, cy)):
            bd.RectangleRounded(w, h, r)
    return _as_face(face - sk.sketch.face())


def add_tab_rects(face: bd.Face, rects: list[tuple[float, float, float, float]]) -> bd.Face:
    res = face
    for cx, cy, w, h in rects:
        res = res + (bd.Pos(cx, cy, 0.0) * bd.Face.make_rect(w, h))
    return _as_face(res)


def extrude_xy(face_2d: bd.Face, thickness: float) -> bd.Solid:
    sol = bd.extrude(face_2d, amount=thickness)
    return sol if isinstance(sol, bd.Solid) else sol.solids()[0]


def extrude_xz(face_2d: bd.Face, thickness: float) -> bd.Solid:
    """Place local +X->+X, +Y->+Z, extrusion +Z->+Y spanning [0, thickness]."""
    s = extrude_xy(face_2d, thickness)
    return bd.Pos(0.0, thickness, 0.0) * (bd.Rot(90.0, 0.0, 0.0) * s)


def extrude_yz(face_2d: bd.Face, thickness: float) -> bd.Solid:
    """Place local +X->+Y, +Y->+Z, extrusion +Z->+X spanning [0, thickness]."""
    s = extrude_xy(face_2d, thickness)
    return bd.Rot(0.0, 0.0, 90.0) * (bd.Rot(90.0, 0.0, 0.0) * s)


def _auto_label_pose(lbl: str, face: bd.Face) -> tuple[tuple[float, float], float, float]:
    bb = face.bounding_box()
    w = bb.max.X - bb.min.X
    h = bb.max.Y - bb.min.Y
    cx = 0.5 * (bb.min.X + bb.max.X)
    cy = 0.5 * (bb.min.Y + bb.max.Y)
    angle = 90.0 if h > w * 1.55 else 0.0
    span = max(w, h)
    minor = min(w, h)
    max_cap = 9.0 if minor >= 55.0 else 4.8
    text_h = max(2.4, min(max_cap, span / max(len(lbl) * 0.95, 1.0)))
    if minor < 18.0:
        text_h = min(text_h, minor * 0.36)
    return (cx, cy), angle, round(text_h, 2)


# ---------------------------------------------------------------------------
# Sub-Assembly 1: Side-Flank Modular Wood Wall Organizer (WO-*, 640x880mm)
# Local coords: X in [-320, +320], Y >= 0 outward from North wall, Z in [0, 880]
# ---------------------------------------------------------------------------
WO_SLOT_XS = [-240.0, -180.0, -120.0, -60.0, 0.0, 60.0, 120.0, 180.0, 240.0]
WO_SLOT_ZS = [140.0, 215.0, 290.0, 365.0, 440.0, 515.0, 590.0, 665.0, 740.0]
WO_SLOT_H = 32.0


def _hook_cheek_face(
    y0: float,
    y_front: float,
    z_bot: float,
    z_top: float,
    z_hook_row: float,
    z_pin_row: float | None,
    front_poly_yz: list[tuple[float, float]],
    for_2d: bool = True,
) -> tuple[bd.Face, float, float]:
    """Build vertical cheek in local (X_face=Y - yc, Y_face=Z - zc) with zero-clash L-hook."""
    yc = 0.5 * (y0 + y_front)
    zc = 0.5 * (z_bot + z_top)

    # Start from front body polygon (strictly Y >= 3*T8 = 24.0), then fuse hook + optional pin
    front_local = [(py - yc, pz - zc) for py, pz in front_poly_yz]
    face = sk_polygon(front_local)

    # Upper L-hook pass-through neck: Y in [2*T8, 3*T8], Z in [z_hook_row - 16, z_hook_row]
    # and downward rear tail: Y in [7.0, 2*T8], Z in [z_hook_row - 30, z_hook_row]
    # Slight overlap inside joint ensures single manifold union
    y_board_back = 2.0 * T8
    y_board_front = 3.0 * T8
    y_tail_back = 7.0
    hook_h = tab_w(16.0, K8, for_2d=for_2d) if for_2d else 16.0
    if not for_2d:
        # In 3D keep exact flush inside [z_hook_row - 16, z_hook_row] and strictly avoid Y in [16, 24] outside slot
        z_neck_lo = z_hook_row - 16.0
        z_neck_hi = z_hook_row
    else:
        z_neck_lo = z_hook_row - 16.0
        z_neck_hi = z_hook_row - 16.0 + hook_h

    rects = [
        # Neck spans [15.9..24.1] ONLY inside the 32mm slot [z_hook_row-16, z_hook_row] to fuse cleanly with tail & front
        (0.5 * (y_board_back + y_board_front) - yc, 0.5 * (z_neck_lo + z_neck_hi) - zc, (y_board_front - y_board_back) + 0.2, z_neck_hi - z_neck_lo),
        # Rear tail stops flush at Y=16.0 (y_board_back) so it never pokes into WO-BOARD below the slot
        (0.5 * (y_tail_back + y_board_back) - yc, (z_hook_row - 15.0) - zc, y_board_back - y_tail_back, 30.0),
    ]
    if z_pin_row is not None:
        pin_h = tab_w(16.0, K8, for_2d=for_2d) if for_2d else 16.0
        rects.append((0.5 * (y_board_back + y_board_front + 0.2) - yc, (z_pin_row - 16.0 + 0.5 * pin_h) - zc, (y_board_front - y_board_back) + 0.2, pin_h))

    face = add_tab_rects(face, rects)
    return face, yc, zc


def build_wall_organizer() -> list[CompPart]:
    parts: list[CompPart] = []

    # 1. Wall Standoff Bars (2x2 layers of 8mm = 16mm rear cavity Y=0..16 at Z=52 & Z=828)
    bar_w, bar_h = 560.0, 48.0
    anchor_xs = [-220.0, 0.0, 220.0]
    bolt_xs = [-250.0, -110.0, 110.0, 250.0]

    for tag, zc in (("BOT", 52.0), ("TOP", 828.0)):
        def wall_bar_fn() -> bd.Face:
            holes = [(ax, 0.0, D_M6) for ax in anchor_xs] + [(bx, 0.0, D_M5) for bx in bolt_xs]
            return sk_rounded(bar_w, bar_h, 8.0, holes)

        def spc_bar_fn() -> bd.Face:
            holes = [(ax, 0.0, 14.0) for ax in anchor_xs] + [(bx, 0.0, D_M5) for bx in bolt_xs]
            return sk_rounded(bar_w, bar_h, 8.0, holes)

        parts.append(CompPart(f"WO-WALL-{tag}", "wall_organizer", "plywood_8mm", T8, bd.Pos(0.0, 0.0, zc) * extrude_xz(wall_bar_fn(), T8), (0.0, -90.0, 0.0), wall_bar_fn, label_pos_2d=(-165.0, 0.0), label_height_2d=4.0))
        parts.append(CompPart(f"WO-SPC-{tag}", "wall_organizer", "plywood_8mm", T8, bd.Pos(0.0, T8, zc) * extrude_xz(spc_bar_fn(), T8), (0.0, -45.0, 0.0), spc_bar_fn, label_pos_2d=(-165.0, 0.0), label_height_2d=4.0))

    # 2. Main Modular Pegboard (640 x 880 mm, R28mm corners, 9x9 slot array, Y=16..24)
    board_w, board_h = 640.0, 880.0
    board_zc = 440.0

    def board_fn(for_2d: bool = True) -> bd.Face:
        holes = [(bx, 828.0 - board_zc, D_M5) for bx in bolt_xs] + [(bx, 52.0 - board_zc, D_M5) for bx in bolt_xs]
        f = sk_rounded(board_w, board_h, 28.0, holes)
        sw = slot_w(T8, K8, C8_SLIDE, for_2d=for_2d)
        sh = slot_w(WO_SLOT_H, K8, C8_SLIDE, for_2d=for_2d)
        for sx in WO_SLOT_XS:
            for sz in WO_SLOT_ZS:
                f = cut_rect(f, sx, sz - board_zc, sw, sh)
        return f

    # Chamfered inset border on LAYER_ENGRAVE
    bx0, bx1, bz0, bz1, ch = -302.0, 302.0, -422.0, 422.0, 16.0
    board_engrave = [[
        (bx0 + ch, bz0), (bx1 - ch, bz0), (bx1, bz0 + ch),
        (bx1, bz1 - ch), (bx1 - ch, bz1), (bx0 + ch, bz1),
        (bx0, bz1 - ch), (bx0, bz0 + ch), (bx0 + ch, bz0),
    ]]
    parts.append(CompPart(
        "WO-BOARD", "wall_organizer", "plywood_8mm", T8,
        bd.Pos(0.0, 2.0 * T8, board_zc) * extrude_xz(board_fn(False), T8),
        (0.0, 0.0, 0.0), lambda: board_fn(True),
        engrave_strokes_2d=board_engrave, label_pos_2d=(0.0, -392.0), label_height_2d=5.5,
    ))

    # 3. Headphone Cradle (WO-HP-* at X=-180, Z_hook=215, Z_pin=140)
    hp_x = -180.0
    hp_poly = [
        (24.0, 122.0), (50.0, 122.0), (74.0, 184.0), (108.0, 196.0),
        (122.0, 212.0), (122.0, 240.0), (110.0, 240.0), (110.0, 228.0),
        (24.0, 228.0),
    ]
    hp_fin_ys = [54.0, 76.0, 98.0]

    def hp_arm_fn(for_2d: bool = True) -> tuple[bd.Face, float, float]:
        f, yc, zc = _hook_cheek_face(7.0, 122.0, 122.0, 240.0, 215.0, 140.0, hp_poly, for_2d=for_2d)
        sw = slot_w(T6, K8, C8_PRESS, for_2d=for_2d)
        for fy in hp_fin_ys:
            f = cut_rect(f, fy - yc, (218.0 + 5.0) - zc, sw, 10.0)
        return f, yc, zc

    f3d_hp, yc_hp, zc_hp = hp_arm_fn(False)
    parts.append(CompPart(
        "WO-HP-ARM", "wall_organizer", "plywood_8mm", T8,
        bd.Pos(hp_x - T8 * 0.5, yc_hp, zc_hp) * extrude_yz(f3d_hp, T8),
        (-30.0, 120.0, 0.0), lambda: hp_arm_fn(True)[0],
        label_pos_2d=(64.0 - yc_hp, 204.0 - zc_hp), label_height_2d=3.6,
    ))

    for fi, fy in enumerate(hp_fin_ys, start=1):
        def hp_fin_fn(for_2d: bool = True) -> bd.Face:
            # 68mm wide x 30mm tall arched saddle fin (Z=210..240), center notch Z=210..218
            pts = [
                (-34.0, -15.0), (34.0, -15.0), (34.0, 5.0), (24.0, 12.0),
                (10.0, 15.0), (-10.0, 15.0), (-24.0, 12.0), (-34.0, 5.0),
            ]
            f = sk_polygon(pts)
            sw = slot_w(T8, K6, C6_PRESS, for_2d=for_2d)
            return cut_rect(f, 0.0, -11.0, sw, 8.0)

        parts.append(CompPart(
            f"WO-HP-FIN-{fi}", "wall_organizer", "plywood_6mm", T6,
            bd.Pos(hp_x, fy - T6 * 0.5, 225.0) * extrude_xz(hp_fin_fn(False), T6),
            (-30.0, 120.0 + fi * 18.0, 55.0), lambda: hp_fin_fn(True),
            label_pos_2d=(0.0, 4.0), label_height_2d=3.5,
        ))

    # 4. Twin External SSD/HDD Dock (WO-SSD-* at X=-240 & -120, Z_hook=440, Z_pin=365)
    ssd_xs = (-240.0, -120.0)
    ssd_poly = [(24.0, 344.0), (102.0, 344.0), (102.0, 424.0), (76.0, 450.0), (24.0, 450.0)]
    ssd_base_z = 350.0
    ssd_tab_ys = (46.0, 76.0)
    ssd_vert_zs = (377.0, 405.0)

    def ssd_side_fn(for_2d: bool = True) -> tuple[bd.Face, float, float]:
        f, yc, zc = _hook_cheek_face(7.0, 102.0, 344.0, 450.0, 440.0, 365.0, ssd_poly, for_2d=for_2d)
        sw = slot_w(T6, K8, C8_PRESS, for_2d=for_2d)
        tw = slot_w(18.0, K8, C8_SLIDE, for_2d=for_2d)
        for ty in ssd_tab_ys:
            f = cut_rect(f, ty - yc, (ssd_base_z + 0.5 * T6) - zc, tw, sw)
        for vy in (61.0, 97.0):  # DIV at Y=58..64 (c=61), FRONT at Y=94..100 (c=97)
            for vz in ssd_vert_zs:
                f = cut_rect(f, vy - yc, vz - zc, sw, tw)
        return f, yc, zc

    f3d_ss, yc_ss, zc_ss = ssd_side_fn(False)
    for stag, sx in (("L", ssd_xs[0]), ("R", ssd_xs[1])):
        parts.append(CompPart(
            f"WO-SSD-SIDE-{stag}", "wall_organizer", "plywood_8mm", T8,
            bd.Pos(sx - T8 * 0.5, yc_ss, zc_ss) * extrude_yz(f3d_ss, T8),
            (-115.0 if stag == "L" else -45.0, 110.0, 0.0), lambda: ssd_side_fn(True)[0],
            label_pos_2d=(58.0 - yc_ss, 424.0 - zc_ss), label_height_2d=3.6,
        ))

    ssd_cx = 0.5 * (ssd_xs[0] + ssd_xs[1])  # -180.0
    ssd_in_w = (ssd_xs[1] - ssd_xs[0]) - T8  # 112.0
    ssd_base_yc = 60.0  # Y=26..94 (68mm)

    def ssd_base_fn(for_2d: bool = True) -> bd.Face:
        f = sk_box(ssd_in_w, 68.0)
        # USB-C pass-through slots for rear & front SSD bays
        f = cut_slot_rounded(f, 0.0, 41.0 - ssd_base_yc, 28.0, 11.0)
        f = cut_slot_rounded(f, 0.0, 78.0 - ssd_base_yc, 28.0, 11.0)
        # Divider slots at Y=61
        sw = slot_w(T6, K6, C6_PRESS, for_2d=for_2d)
        sl = slot_w(18.0, K6, C6_SLIDE, for_2d=for_2d)
        for dx in (-25.0, 25.0):
            f = cut_rect(f, dx, 61.0 - ssd_base_yc, sl, sw)
        # Side tabs + front tabs
        tw = tab_w(18.0, K6, for_2d=for_2d)
        tabs = []
        for ty in ssd_tab_ys:
            tabs.append((-0.5 * ssd_in_w - 0.5 * T8, ty - ssd_base_yc, T8, tw))
            tabs.append((0.5 * ssd_in_w + 0.5 * T8, ty - ssd_base_yc, T8, tw))
        for fx in (-25.0, 25.0):
            tabs.append((fx, 34.0 + 0.5 * T6, tw, T6))
        return add_tab_rects(f, tabs)

    parts.append(CompPart(
        "WO-SSD-BASE", "wall_organizer", "plywood_6mm", T6,
        bd.Pos(ssd_cx, ssd_base_yc, ssd_base_z) * extrude_xy(ssd_base_fn(False), T6),
        (-80.0, 110.0, -40.0), lambda: ssd_base_fn(True),
        label_pos_2d=(0.0, 0.0), label_height_2d=3.6,
    ))

    def ssd_div_fn(for_2d: bool = True) -> bd.Face:
        h = 64.0  # Z=356..420 (c=388)
        f = sk_box(ssd_in_w, h)
        tw = tab_w(18.0, K6, for_2d=for_2d)
        tabs = []
        for dx in (-25.0, 25.0):
            tabs.append((dx, -0.5 * h - 0.5 * T6, tw, T6))
        for vz in ssd_vert_zs:
            tabs.append((-0.5 * ssd_in_w - 0.5 * T8, vz - 388.0, T8, tw))
            tabs.append((0.5 * ssd_in_w + 0.5 * T8, vz - 388.0, T8, tw))
        return add_tab_rects(f, tabs)

    parts.append(CompPart(
        "WO-SSD-DIV", "wall_organizer", "plywood_6mm", T6,
        bd.Pos(ssd_cx, 58.0, 388.0) * extrude_xz(ssd_div_fn(False), T6),
        (-80.0, 120.0, 35.0), lambda: ssd_div_fn(True),
        label_pos_2d=(0.0, 0.0), label_height_2d=3.8,
    ))

    def ssd_front_fn(for_2d: bool = True) -> bd.Face:
        h = 72.0  # Z=350..422 (c=386)
        f = sk_box(ssd_in_w, h)
        f = cut_slot_rounded(f, 0.0, 36.0, 44.0, 28.0)  # top finger-grab cutout
        sw = slot_w(T6, K6, C6_PRESS, for_2d=for_2d)
        sl = slot_w(18.0, K6, C6_SLIDE, for_2d=for_2d)
        for fx in (-25.0, 25.0):
            f = cut_rect(f, fx, (ssd_base_z + 0.5 * T6) - 386.0, sl, sw)
        tw = tab_w(18.0, K6, for_2d=for_2d)
        tabs = []
        for vz in ssd_vert_zs:
            tabs.append((-0.5 * ssd_in_w - 0.5 * T8, vz - 386.0, T8, tw))
            tabs.append((0.5 * ssd_in_w + 0.5 * T8, vz - 386.0, T8, tw))
        return add_tab_rects(f, tabs)

    parts.append(CompPart(
        "WO-SSD-FRONT", "wall_organizer", "plywood_6mm", T6,
        bd.Pos(ssd_cx, 94.0, 386.0) * extrude_xz(ssd_front_fn(False), T6),
        (-80.0, 175.0, 0.0), lambda: ssd_front_fn(True),
        label_pos_2d=(0.0, -8.0), label_height_2d=3.8,
    ))

    # 5. Memory Card & USB Rack (WO-CARD-* at X=0 & +120, Z_hook=440)
    crd_xs = (0.0, 120.0)
    crd_poly = [(24.0, 398.0), (96.0, 398.0), (96.0, 448.0), (24.0, 448.0)]
    crd_tab_ys = (47.0, 75.0)
    crd_top_z, crd_bot_z = 428.0, 408.0

    def crd_side_fn(for_2d: bool = True) -> tuple[bd.Face, float, float]:
        f, yc, zc = _hook_cheek_face(7.0, 96.0, 398.0, 448.0, 440.0, None, crd_poly, for_2d=for_2d)
        sw = slot_w(T6, K8, C8_PRESS, for_2d=for_2d)
        tw = slot_w(16.0, K8, C8_SLIDE, for_2d=for_2d)
        for tz in (crd_top_z + 0.5 * T6, crd_bot_z + 0.5 * T6):
            for ty in crd_tab_ys:
                f = cut_rect(f, ty - yc, tz - zc, tw, sw)
        return f, yc, zc

    f3d_cr, yc_cr, zc_cr = crd_side_fn(False)
    for stag, sx in (("L", crd_xs[0]), ("R", crd_xs[1])):
        parts.append(CompPart(
            f"WO-CARD-SIDE-{stag}", "wall_organizer", "plywood_8mm", T8,
            bd.Pos(sx - T8 * 0.5, yc_cr, zc_cr) * extrude_yz(f3d_cr, T8),
            (-25.0 if stag == "L" else 25.0, 100.0, 0.0), lambda: crd_side_fn(True)[0],
            label_pos_2d=(60.0 - yc_cr, 421.0 - zc_cr), label_height_2d=3.3,
        ))

    crd_cx = 60.0
    crd_in_w = 112.0
    crd_yc = 60.0  # Y=26..94 (68mm)

    def crd_top_fn(for_2d: bool = True) -> bd.Face:
        f = sk_box(crd_in_w, 68.0)
        # Row 1 & 2: 6x SD Card slots (25.2 x 3.2 mm)
        for ry in (19.0, 9.0):
            for rx in (-34.0, 0.0, 34.0):
                f = cut_rect(f, rx, ry, 25.2, 3.2)
        # Row 3: 6x microSD slots (12.2 x 2.0 mm)
        for rx in (-42.5, -25.5, -8.5, 8.5, 25.5, 42.5):
            f = cut_rect(f, rx, -1.0, 12.2, 2.0)
        # Row 4: 3x USB-A/C dongle slots (13.2 x 5.8 mm)
        for rx in (-34.0, 0.0, 34.0):
            f = cut_rect(f, rx, -12.0, 13.2, 5.8)

        tw = tab_w(16.0, K6, for_2d=for_2d)
        tabs = []
        for ty in crd_tab_ys:
            tabs.append((-0.5 * crd_in_w - 0.5 * T8, ty - crd_yc, T8, tw))
            tabs.append((0.5 * crd_in_w + 0.5 * T8, ty - crd_yc, T8, tw))
        return add_tab_rects(f, tabs)

    def crd_bot_fn(for_2d: bool = True) -> bd.Face:
        f = sk_box(crd_in_w, 68.0)
        tw = tab_w(16.0, K6, for_2d=for_2d)
        tabs = []
        for ty in crd_tab_ys:
            tabs.append((-0.5 * crd_in_w - 0.5 * T8, ty - crd_yc, T8, tw))
            tabs.append((0.5 * crd_in_w + 0.5 * T8, ty - crd_yc, T8, tw))
        return add_tab_rects(f, tabs)

    parts.append(CompPart(
        "WO-CARD-TOP", "wall_organizer", "plywood_6mm", T6,
        bd.Pos(crd_cx, crd_yc, crd_top_z) * extrude_xy(crd_top_fn(False), T6),
        (0.0, 130.0, 30.0), lambda: crd_top_fn(True),
        label_pos_2d=(0.0, -25.0), label_height_2d=3.6,
    ))
    parts.append(CompPart(
        "WO-CARD-BOT", "wall_organizer", "plywood_6mm", T6,
        bd.Pos(crd_cx, crd_yc, crd_bot_z) * extrude_xy(crd_bot_fn(False), T6),
        (0.0, 130.0, -30.0), lambda: crd_bot_fn(True),
        label_pos_2d=(0.0, 0.0), label_height_2d=3.8,
    ))

    # 6. Laptop Power Brick Holster + Cord-Wrap Horn (WO-BRICK-* at X=+60 & +180, Z_hook=215, Z_pin=140)
    brk_xs = (60.0, 180.0)
    brk_poly = [
        (24.0, 122.0), (54.0, 122.0), (62.0, 108.0), (56.0, 96.0),
        (72.0, 90.0), (88.0, 96.0), (88.0, 224.0), (24.0, 224.0),
    ]
    brk_base_z = 126.0
    brk_tab_ys = (45.0, 69.0)
    brk_front_zs = (155.0, 195.0)

    def brk_side_fn(for_2d: bool = True) -> tuple[bd.Face, float, float]:
        f, yc, zc = _hook_cheek_face(7.0, 88.0, 90.0, 224.0, 215.0, 140.0, brk_poly, for_2d=for_2d)
        sw = slot_w(T6, K8, C8_PRESS, for_2d=for_2d)
        tw = slot_w(16.0, K8, C8_SLIDE, for_2d=for_2d)
        for ty in brk_tab_ys:
            f = cut_rect(f, ty - yc, (brk_base_z + 0.5 * T6) - zc, tw, sw)
        for fz in brk_front_zs:
            f = cut_rect(f, 83.0 - yc, fz - zc, sw, tw)  # FRONT at Y=80..86 (c=83)
        return f, yc, zc

    f3d_bk, yc_bk, zc_bk = brk_side_fn(False)
    for stag, sx in (("L", brk_xs[0]), ("R", brk_xs[1])):
        parts.append(CompPart(
            f"WO-BRICK-SIDE-{stag}", "wall_organizer", "plywood_8mm", T8,
            bd.Pos(sx - T8 * 0.5, yc_bk, zc_bk) * extrude_yz(f3d_bk, T8),
            (30.0 if stag == "L" else 90.0, 100.0, 0.0), lambda: brk_side_fn(True)[0],
            label_pos_2d=(52.0 - yc_bk, 178.0 - zc_bk), label_height_2d=3.6,
        ))

    brk_cx = 120.0
    brk_in_w = 112.0
    brk_yc = 53.0  # Y=26..80 (54mm)

    def brk_base_fn(for_2d: bool = True) -> bd.Face:
        f = sk_box(brk_in_w, 54.0)
        f = cut_slot_rounded(f, 0.0, -5.0, 26.0, 16.0)
        tw = tab_w(16.0, K6, for_2d=for_2d)
        tabs = []
        for ty in brk_tab_ys:
            tabs.append((-0.5 * brk_in_w - 0.5 * T8, ty - brk_yc, T8, tw))
            tabs.append((0.5 * brk_in_w + 0.5 * T8, ty - brk_yc, T8, tw))
        for fx in (-28.0, 28.0):
            tabs.append((fx, 27.0 + 0.5 * T6, tw, T6))
        return add_tab_rects(f, tabs)

    def brk_front_fn(for_2d: bool = True) -> bd.Face:
        h = 92.0  # Z=126..218 (c=172)
        f = sk_box(brk_in_w, h)
        for vz in (-16.0, 4.0, 24.0):
            f = cut_slot_rounded(f, 0.0, vz, 68.0, 9.0)
        sw = slot_w(T6, K6, C6_PRESS, for_2d=for_2d)
        sl = slot_w(16.0, K6, C6_SLIDE, for_2d=for_2d)
        for fx in (-28.0, 28.0):
            f = cut_rect(f, fx, (brk_base_z + 0.5 * T6) - 172.0, sl, sw)
        tw = tab_w(16.0, K6, for_2d=for_2d)
        tabs = []
        for fz in brk_front_zs:
            tabs.append((-0.5 * brk_in_w - 0.5 * T8, fz - 172.0, T8, tw))
            tabs.append((0.5 * brk_in_w + 0.5 * T8, fz - 172.0, T8, tw))
        return add_tab_rects(f, tabs)

    parts.append(CompPart(
        "WO-BRICK-BASE", "wall_organizer", "plywood_6mm", T6,
        bd.Pos(brk_cx, brk_yc, brk_base_z) * extrude_xy(brk_base_fn(False), T6),
        (60.0, 100.0, -35.0), lambda: brk_base_fn(True),
        label_pos_2d=(0.0, 13.0), label_height_2d=3.6,
    ))
    parts.append(CompPart(
        "WO-BRICK-FRONT", "wall_organizer", "plywood_6mm", T6,
        bd.Pos(brk_cx, 80.0, 172.0) * extrude_xz(brk_front_fn(False), T6),
        (60.0, 165.0, 0.0), lambda: brk_front_fn(True),
        label_pos_2d=(0.0, -31.0), label_height_2d=3.6,
    ))

    # 7. Angled Notebook & 3-Pen Pocket (WO-BOOK-* at X=-120 & +120, Z_hook=665, Z_pin=590)
    bk_xs = (-120.0, 120.0)
    bk_poly = [(24.0, 562.0), (88.0, 562.0), (88.0, 668.0), (66.0, 676.0), (24.0, 676.0)]
    bk_base_z = 572.0
    bk_tab_ys = (44.0, 66.0)
    bk_front_zs = (600.0, 640.0)
    pen_top_z, pen_bot_z = 648.0, 592.0  # clear of BASE(572..578) and FRONT(Y=80..86)

    def bk_side_fn(is_right: bool, for_2d: bool = True) -> tuple[bd.Face, float, float]:
        f, yc, zc = _hook_cheek_face(7.0, 88.0, 562.0, 676.0, 665.0, 590.0, bk_poly, for_2d=for_2d)
        sw = slot_w(T6, K8, C8_PRESS, for_2d=for_2d)
        tw = slot_w(16.0, K8, C8_SLIDE, for_2d=for_2d)
        for ty in bk_tab_ys:
            f = cut_rect(f, ty - yc, (bk_base_z + 0.5 * T6) - zc, tw, sw)
        for fz in bk_front_zs:
            f = cut_rect(f, 83.0 - yc, fz - zc, sw, tw)  # FRONT at Y=80..86 (c=83)
        if is_right:
            for pz in (pen_top_z + 0.5 * T6, pen_bot_z + 0.5 * T6):
                for ty in bk_tab_ys:
                    f = cut_rect(f, ty - yc, pz - zc, tw, sw)
        return f, yc, zc

    for stag, sx, is_r in (("L", bk_xs[0], False), ("R", bk_xs[1], True)):
        f3d_bk_s, yc_bs, zc_bs = bk_side_fn(is_r, False)
        parts.append(CompPart(
            f"WO-BOOK-SIDE-{stag}", "wall_organizer", "plywood_8mm", T8,
            bd.Pos(sx - T8 * 0.5, yc_bs, zc_bs) * extrude_yz(f3d_bk_s, T8),
            (-70.0 if stag == "L" else 70.0, 105.0, 0.0), lambda ir=is_r: bk_side_fn(ir, True)[0],
            label_pos_2d=(53.0 - yc_bs, 622.0 - zc_bs), label_height_2d=3.6,
        ))

    bk_cx = 0.0
    bk_in_w = 232.0  # -116..+116
    bk_yc = 53.0     # Y=26..80 (54mm)

    def bk_base_fn(for_2d: bool = True) -> bd.Face:
        f = sk_box(bk_in_w, 54.0)
        tw = tab_w(16.0, K6, for_2d=for_2d)
        tabs = []
        for ty in bk_tab_ys:
            tabs.append((-0.5 * bk_in_w - 0.5 * T8, ty - bk_yc, T8, tw))
            tabs.append((0.5 * bk_in_w + 0.5 * T8, ty - bk_yc, T8, tw))
        for fx in (-72.0, 0.0, 72.0):
            tabs.append((fx, 27.0 + 0.5 * T6, tw, T6))
        return add_tab_rects(f, tabs)

    def bk_front_fn(for_2d: bool = True) -> bd.Face:
        h = 96.0  # Z=572..668 (c=620)
        f = sk_box(bk_in_w, h)
        f = cut_slot_rounded(f, 0.0, 42.0, 76.0, 32.0)  # top thumb-grab cutout
        sw = slot_w(T6, K6, C6_PRESS, for_2d=for_2d)
        sl = slot_w(16.0, K6, C6_SLIDE, for_2d=for_2d)
        for fx in (-72.0, 0.0, 72.0):
            f = cut_rect(f, fx, (bk_base_z + 0.5 * T6) - 620.0, sl, sw)
        tw = tab_w(16.0, K6, for_2d=for_2d)
        tabs = []
        for fz in bk_front_zs:
            tabs.append((-0.5 * bk_in_w - 0.5 * T8, fz - 620.0, T8, tw))
            tabs.append((0.5 * bk_in_w + 0.5 * T8, fz - 620.0, T8, tw))
        return add_tab_rects(f, tabs)

    parts.append(CompPart(
        "WO-BOOK-BASE", "wall_organizer", "plywood_6mm", T6,
        bd.Pos(bk_cx, bk_yc, bk_base_z) * extrude_xy(bk_base_fn(False), T6),
        (0.0, 105.0, -45.0), lambda: bk_base_fn(True),
        label_pos_2d=(0.0, 0.0), label_height_2d=4.0,
    ))
    parts.append(CompPart(
        "WO-BOOK-FRONT", "wall_organizer", "plywood_6mm", T6,
        bd.Pos(bk_cx, 80.0, 620.0) * extrude_xz(bk_front_fn(False), T6),
        (0.0, 175.0, 0.0), lambda: bk_front_fn(True),
        label_pos_2d=(0.0, -8.0), label_height_2d=4.5,
    ))

    # Side 3-Pen Holder mounted onto outer right face of WO-BOOK-SIDE-R (X=124..164, Y=30..80)
    pen_w, pen_d = 40.0, 50.0
    pen_cx, pen_yc = 144.0, 55.0

    def pen_plate_fn(with_holes: bool, for_2d: bool = True) -> bd.Face:
        holes = [(2.0, py - pen_yc, 14.5) for py in (40.0, 55.0, 70.0)] if with_holes else None
        f = sk_rounded(pen_w, pen_d, 8.0, holes)
        tw = tab_w(16.0, K6, for_2d=for_2d)
        tabs = [(-0.5 * pen_w - 0.5 * T8, ty - pen_yc, T8, tw) for ty in bk_tab_ys]
        return add_tab_rects(f, tabs)

    parts.append(CompPart(
        "WO-BOOK-PENBAR", "wall_organizer", "plywood_6mm", T6,
        bd.Pos(pen_cx, pen_yc, pen_top_z) * extrude_xy(pen_plate_fn(True, False), T6),
        (115.0, 105.0, 25.0), lambda: pen_plate_fn(True, True),
        label_pos_2d=(-10.0, 0.0), label_angle_2d=90.0, label_height_2d=3.0,
    ))
    parts.append(CompPart(
        "WO-BOOK-PENBOT", "wall_organizer", "plywood_6mm", T6,
        bd.Pos(pen_cx, pen_yc, pen_bot_z) * extrude_xy(pen_plate_fn(False, False), T6),
        (115.0, 105.0, -25.0), lambda: pen_plate_fn(False, True),
        label_pos_2d=(0.0, 0.0), label_angle_2d=90.0, label_height_2d=3.2,
    ))

    return parts


# ---------------------------------------------------------------------------
# Sub-Assembly 2: All-Wood Under-Desk Cable & Power Grid (UD-*, plywood_6mm)
# Desk-local coords: X in [0..1600], Y in [0..760], Z in [0..740]
# ---------------------------------------------------------------------------
def _grid_hook_rib_u(
    span_x_center: float,
    hook_x_offsets: tuple[float, float],
    rib_half_w: float,
    inner_half_w: float,
    z_bot: float,
    z_grid_bot: float,
    y_center: float,
    slot_cut_zs: list[float],
    slot_cut_xs: list[float],
    for_2d: bool = True,
) -> tuple[bd.Face, float, float]:
    """U-shaped under-desk cradle rib with twin inverted-L bayonet hooks."""
    z_grid_top = z_grid_bot + T6
    z_flange_top = z_grid_top + 5.5  # fits strictly inside 12mm standoff cavity!
    z_inner_bot = z_bot + 18.0
    zc = 0.5 * (z_bot + z_flange_top)

    # Outer U-contour in (X, Z) relative to (span_x_center, zc)
    pts = [
        (-rib_half_w, z_bot - zc),
        (rib_half_w, z_bot - zc),
        (rib_half_w, z_grid_bot - zc),
        (inner_half_w, z_grid_bot - zc),
        (inner_half_w, z_inner_bot - zc),
        (-inner_half_w, z_inner_bot - zc),
        (-inner_half_w, z_grid_bot - zc),
        (-rib_half_w, z_grid_bot - zc),
    ]
    f = sk_polygon(pts)

    # Twin inverted-L bayonet hooks engaging 30x6mm grid slots at hook_x_offsets
    neck_w = tab_w(14.0, K6, for_2d=for_2d) if for_2d else 14.0
    for hx in hook_x_offsets:
        # Neck sits in [hx - 15, hx - 15 + neck_w], Z in [z_grid_bot - 0.1, z_grid_top]
        neck_cx = hx - 15.0 + 0.5 * neck_w
        flange_cx = hx - 20.5 + 0.5 * (neck_w + 11.0)
        f = add_tab_rects(f, [
            (neck_cx, 0.5 * (z_grid_bot + z_grid_top) - zc, neck_w, T6 + 0.2),
            (flange_cx, 0.5 * (z_grid_top + z_flange_top) - zc, neck_w + 11.0, 5.5),
        ])

    # Horizontal slots for bottom tray tabs & side containment rails
    sw = slot_w(T6, K6, C6_PRESS, for_2d=for_2d)
    sl = slot_w(20.0, K6, C6_SLIDE, for_2d=for_2d)
    for tx in (-22.0, 22.0):
        f = cut_rect(f, tx, (z_bot + 6.0 + 0.5 * T6) - zc, sl, sw)
    for rz in slot_cut_zs:
        for rx in slot_cut_xs:
            f = cut_rect(f, rx, rz - zc, sw, 24.0)
    return f, span_x_center, zc


def build_underdesk_grid() -> list[CompPart]:
    parts: list[CompPart] = []

    # 1. Left & Right Under-Apron Grid Plates (210 x 290 mm) + 16 Standoff Washers (12mm cavity)
    side_w, side_d = 210.0, 290.0
    side_y_rows = [-96.0, -48.0, 0.0, 48.0, 96.0]
    side_x_cols = [-55.0, 55.0]
    side_mounts = [(-90.0, -130.0), (90.0, -130.0), (-90.0, 130.0), (90.0, 130.0)]
    z_side_bot = 646.0

    def side_grid_fn(for_2d: bool = True) -> bd.Face:
        holes = [(mx, my, D_M5) for mx, my in side_mounts]
        f = sk_rounded(side_w, side_d, 14.0, holes)
        sl = slot_w(30.0, K6, C6_SLIDE, for_2d=for_2d)
        sw = slot_w(T6, K6, C6_SLIDE, for_2d=for_2d)
        for sx in side_x_cols:
            for sy in side_y_rows:
                f = cut_rect(f, sx, sy, sl, sw)
        return f

    def spc_washer_fn() -> bd.Face:
        return sk_rounded(26.0, 26.0, 4.0, [(0.0, 0.0, D_M5)])

    for stag, gcx, exp_x in (("L", 220.0, -140.0), ("R", 1380.0, 140.0)):
        parts.append(CompPart(
            f"UD-GRID-{stag}", "underdesk_grid", "plywood_6mm", T6,
            bd.Pos(gcx, 380.0, z_side_bot) * extrude_xy(side_grid_fn(False), T6),
            (exp_x, 0.0, -40.0), lambda: side_grid_fn(True),
            label_pos_2d=(0.0, -124.0), label_height_2d=4.0,
        ))
        w_idx = 1
        for mx, my in side_mounts:
            for layer_i in range(2):
                parts.append(CompPart(
                    f"UD-SPC-{stag}{w_idx}", "underdesk_grid", "plywood_6mm", T6,
                    bd.Pos(gcx + mx, 380.0 + my, z_side_bot + T6 + layer_i * T6) * extrude_xy(spc_washer_fn(), T6),
                    (exp_x, 0.0, -12.0 + layer_i * 10.0), spc_washer_fn,
                    label_pos_2d=(0.0, 7.5), label_height_2d=2.4,
                ))
                w_idx += 1

    # 2. Center Under-Desktop Cable Grid (720 x 88 mm, Z=690..696 + 12mm spacers Z=696..708)
    ctr_w, ctr_d = 720.0, 88.0
    ctr_xc, ctr_yc, z_ctr_bot = 800.0, 506.0, 690.0
    ctr_slot_xs = [-270.0, -210.0, -150.0, -90.0, -30.0, 30.0, 90.0, 150.0, 210.0, 270.0]
    ctr_mount_xs = [-335.0, -120.0, 120.0, 335.0]

    def ctr_grid_fn(for_2d: bool = True) -> bd.Face:
        holes = [(mx, 0.0, D_M5) for mx in ctr_mount_xs]
        f = sk_rounded(ctr_w, ctr_d, 12.0, holes)
        sl = slot_w(30.0, K6, C6_SLIDE, for_2d=for_2d)
        sw = slot_w(T6, K6, C6_SLIDE, for_2d=for_2d)
        for sx in ctr_slot_xs:
            f = cut_rect(f, sx, 0.0, sl, sw)
        return f

    parts.append(CompPart(
        "UD-GRID-CTR", "underdesk_grid", "plywood_6mm", T6,
        bd.Pos(ctr_xc, ctr_yc, z_ctr_bot) * extrude_xy(ctr_grid_fn(False), T6),
        (0.0, 0.0, -30.0), lambda: ctr_grid_fn(True),
        label_pos_2d=(0.0, -26.0), label_height_2d=4.0,
    ))
    c_idx = 1
    for mx in ctr_mount_xs:
        for layer_i in range(2):
            parts.append(CompPart(
                f"UD-SPC-C{c_idx}", "underdesk_grid", "plywood_6mm", T6,
                bd.Pos(ctr_xc + mx, ctr_yc, z_ctr_bot + T6 + layer_i * T6) * extrude_xy(spc_washer_fn(), T6),
                (0.0, 0.0, -10.0 + layer_i * 10.0), spc_washer_fn,
                label_pos_2d=(0.0, 7.5), label_height_2d=2.4,
            ))
            c_idx += 1

    # 3. Surge-Protector / Power-Strip Cradle on UD-GRID-R (ribs at Y=284, 476 -> dy=+-96)
    pwr_xc = 1380.0
    pwr_rib_ys = (284.0, 476.0)
    pwr_z_bot = 568.0
    pwr_rail_zc = 612.0  # 24mm tall rail Z=600..624 inside rib upright [-72..-44] & [+44..+72]

    def pwr_rib_fn(for_2d: bool = True) -> tuple[bd.Face, float, float]:
        return _grid_hook_rib_u(
            pwr_xc, (-55.0, 55.0), 72.0, 44.0, pwr_z_bot, z_side_bot, 0.0,
            [pwr_rail_zc], [-47.0, 47.0], for_2d=for_2d,
        )

    f3d_pr, _, pwr_rib_zc = pwr_rib_fn(False)
    for rtag, ry in (("F", pwr_rib_ys[0]), ("B", pwr_rib_ys[1])):
        parts.append(CompPart(
            f"UD-PWR-RIB-{rtag}", "underdesk_grid", "plywood_6mm", T6,
            bd.Pos(pwr_xc, ry - 0.5 * T6, pwr_rib_zc) * extrude_xz(f3d_pr, T6),
            (140.0, -30.0 if rtag == "F" else 30.0, -85.0), lambda: pwr_rib_fn(True)[0],
            label_pos_2d=(0.0, pwr_z_bot + 10.0 - pwr_rib_zc), label_height_2d=3.4,
        ))

    def pwr_base_fn(for_2d: bool = True) -> bd.Face:
        # Three tray zones separated by ribs at Y=+-96, bridged cleanly by 20mm tabs at X=+-22
        f = sk_box(88.0, 186.0)
        for vy in (-58.0, 0.0, 58.0):
            f = cut_slot_rounded(f, 0.0, vy, 34.0, 14.0)
        tw = tab_w(20.0, K6, for_2d=for_2d)
        tabs = []
        for ry_off in (-96.0, 96.0):
            for tx in (-22.0, 22.0):
                tabs.append((tx, ry_off, tw, T6 + 0.4))
        # Add bridging tabs FIRST, then outer wings so face stays a single connected Face
        f = add_tab_rects(f, tabs)
        return add_tab_rects(f, [(0.0, -106.5, 88.0, 15.0), (0.0, 106.5, 88.0, 15.0)])

    parts.append(CompPart(
        "UD-PWR-BASE", "underdesk_grid", "plywood_6mm", T6,
        bd.Pos(pwr_xc, 380.0, pwr_z_bot + 6.0) * extrude_xy(pwr_base_fn(False), T6),
        (140.0, 0.0, -125.0), lambda: pwr_base_fn(True),
        label_pos_2d=(0.0, -90.0), label_height_2d=3.6,
    ))

    def pwr_rail_fn() -> bd.Face:
        return sk_rounded(224.0, 24.0, 4.0)

    for rtag, rx in (("L", pwr_xc - 50.0), ("R", pwr_xc + 44.0)):
        parts.append(CompPart(
            f"UD-PWR-RAIL-{rtag}", "underdesk_grid", "plywood_6mm", T6,
            bd.Pos(rx, 380.0, pwr_rail_zc) * extrude_yz(pwr_rail_fn(), T6),
            (110.0 if rtag == "L" else 170.0, 0.0, -85.0), pwr_rail_fn,
            label_pos_2d=(0.0, 0.0), label_height_2d=3.6,
        ))

    # 4. 2x Power-Brick Holsters on UD-GRID-L (BRK1 at Y=284,332; BRK2 at Y=428,476)
    brk_xc = 220.0
    brk_z_bot = 576.0

    def brk_rib_fn(for_2d: bool = True) -> tuple[bd.Face, float, float]:
        return _grid_hook_rib_u(
            brk_xc, (-55.0, 55.0), 70.0, 44.0, brk_z_bot, z_side_bot, 0.0,
            [], [], for_2d=for_2d,
        )

    f3d_br, _, brk_rib_zc = brk_rib_fn(False)

    for b_idx, (ry1, ry2) in enumerate(((284.0, 332.0), (428.0, 476.0)), start=1):
        yc_b = 0.5 * (ry1 + ry2)
        for rtag, ry in (("F", ry1), ("B", ry2)):
            parts.append(CompPart(
                f"UD-BRK{b_idx}-RIB-{rtag}", "underdesk_grid", "plywood_6mm", T6,
                bd.Pos(brk_xc, ry - 0.5 * T6, brk_rib_zc) * extrude_xz(f3d_br, T6),
                (-140.0, -15.0 if rtag == "F" else 15.0, -85.0), lambda: brk_rib_fn(True)[0],
                label_pos_2d=(0.0, brk_z_bot + 10.0 - brk_rib_zc), label_height_2d=3.3,
            ))

        def brk_base_fn(for_2d: bool = True) -> bd.Face:
            # Center span [-21..+21] + front [-58..-27] + rear [+27..+58] bridged by 20mm tabs across ribs at Y=+-24
            f = sk_box(88.0, 42.0)
            f = cut_slot_rounded(f, 0.0, 0.0, 34.0, 18.0)
            tw = tab_w(20.0, K6, for_2d=for_2d)
            tabs = []
            for r_off in (-24.0, 24.0):
                for tx in (-22.0, 22.0):
                    tabs.append((tx, r_off, tw, T6 + 0.4))
            f = add_tab_rects(f, tabs)
            return add_tab_rects(f, [(0.0, -42.5, 88.0, 31.0), (0.0, 42.5, 88.0, 31.0)])

        parts.append(CompPart(
            f"UD-BRK{b_idx}-BASE", "underdesk_grid", "plywood_6mm", T6,
            bd.Pos(brk_xc, yc_b, brk_z_bot + 6.0) * extrude_xy(brk_base_fn(False), T6),
            (-140.0, 0.0, -125.0), lambda: brk_base_fn(True),
            label_pos_2d=(0.0, -40.0), label_height_2d=3.6,
        ))

    # 5. 6x Wooden Cable Routing Clips (5 on UD-GRID-CTR, 1 on UD-GRID-L center slot)
    clip_mounts = [
        (530.0, 506.0, z_ctr_bot, (0.0, 0.0, -65.0)),
        (650.0, 506.0, z_ctr_bot, (0.0, 0.0, -65.0)),
        (770.0, 506.0, z_ctr_bot, (0.0, 0.0, -65.0)),
        (890.0, 506.0, z_ctr_bot, (0.0, 0.0, -65.0)),
        (1010.0, 506.0, z_ctr_bot, (0.0, 0.0, -65.0)),
        (220.0 - 55.0, 380.0, z_side_bot, (-140.0, 0.0, -85.0)),
    ]

    def clip_fn(for_2d: bool = True) -> tuple[bd.Face, float]:
        # C-shaped cable clip in (X, Z): body Z in [z_bot, z_grid_bot] (height 38mm)
        # internal hole 24x22mm with 10mm side entry throat on +X
        h_body = 38.0
        zc_rel = -0.5 * h_body + 5.75  # center roughly between -38 and +11.5
        # Build relative to z_grid_bot = 0
        pts = [
            (-22.0, -38.0), (22.0, -38.0), (22.0, -20.0),
            (12.0, -20.0), (12.0, -30.0), (-12.0, -30.0),
            (-12.0, -8.0), (12.0, -8.0), (12.0, -11.0),
            (22.0, -11.0), (22.0, 0.0), (-22.0, 0.0),
        ]
        f = sk_polygon([(px, pz - zc_rel) for px, pz in pts])
        neck_w = tab_w(14.0, K6, for_2d=for_2d) if for_2d else 14.0
        neck_cx = -15.0 + 0.5 * neck_w
        flange_cx = -20.5 + 0.5 * (neck_w + 11.0)
        f = add_tab_rects(f, [
            (neck_cx, 0.5 * T6 - zc_rel, neck_w, T6 + 0.2),
            (flange_cx, (T6 + 2.75) - zc_rel, neck_w + 11.0, 5.5),
        ])
        return f, zc_rel

    f3d_cl, cl_zc_rel = clip_fn(False)
    for ci, (cx, cy, zb, exp_v) in enumerate(clip_mounts, start=1):
        parts.append(CompPart(
            f"UD-CLIP-{ci}", "underdesk_grid", "plywood_6mm", T6,
            bd.Pos(cx, cy - 0.5 * T6, zb + cl_zc_rel) * extrude_xz(f3d_cl, T6),
            exp_v, lambda: clip_fn(True)[0],
            label_pos_2d=(-16.5, -19.0 - cl_zc_rel), label_angle_2d=90.0, label_height_2d=2.8,
        ))

    return parts


# ---------------------------------------------------------------------------
# Sub-Assembly 3: Ergonomic All-Wood Rocking Footrest (FR-*, 480x300x120mm, 8mm)
# Local coords: X in [-240..+240], Y in [-148..+148], Z in [0..120]
# ---------------------------------------------------------------------------
def _rocker_z(y: float) -> float:
    ay = abs(y)
    r = 380.0
    if ay <= 98.0:
        return r - math.sqrt(r * r - ay * ay)
    z98 = r - math.sqrt(r * r - 98.0 * 98.0)
    return z98 + (ay - 98.0) * math.tan(math.radians(17.5))


def build_rocking_footrest() -> list[CompPart]:
    parts: list[CompPart] = []

    rib_xs = (-200.0, 0.0, 200.0)
    slat_ys = (-120.0, -80.0, -40.0, 0.0, 40.0, 80.0, 120.0)
    spine_ys = (-66.0, 66.0)
    top_deck_z = 112.0  # slats sit at Z=112..120
    spine_z0, spine_z1 = 44.0, 84.0
    spine_zc = 0.5 * (spine_z0 + spine_z1)  # 64.0
    rib_zc = 56.0

    # Smooth sampled curved rocker polygon in (Y, Z)
    def rocker_poly_pts() -> list[tuple[float, float]]:
        pts: list[tuple[float, float]] = []
        # Bottom continuous arc + flat 17.5-deg anti-tip stops from Y=-138..+138
        n_arc = 36
        for i in range(n_arc + 1):
            y = -138.0 + 276.0 * (i / n_arc)
            pts.append((round(y, 4), round(_rocker_z(y), 4)))
        # Right swept Wing-Blade nose rising smoothly to Z=112
        pts.extend([(146.5, 42.0), (149.0, 72.0), (147.0, 96.0), (142.0, top_deck_z)])
        # Top edge back to left nose
        pts.extend([(-142.0, top_deck_z), (-147.0, 96.0), (-149.0, 72.0), (-146.5, 42.0)])
        return pts

    raw_rib_pts = rocker_poly_pts()

    def rib_fn(for_2d: bool = True) -> bd.Face:
        local_pts = [(py, pz - rib_zc) for py, pz in raw_rib_pts]
        f = sk_polygon(local_pts)
        # 2x Closed through-mortises for Spine Beams (Y=+-66, Z=44..84)
        sw = slot_w(T8, K8, C8_SLIDE, for_2d=for_2d)
        sh = slot_w(spine_z1 - spine_z0, K8, C8_SLIDE, for_2d=for_2d)
        for sy in spine_ys:
            f = cut_rect(f, sy, spine_zc - rib_zc, sw, sh)
        # Central carry/relief rounded cutout (72 x 36 mm centered at Y=0, Z=64)
        f = cut_slot_rounded(f, 0.0, spine_zc - rib_zc, 72.0, 36.0)
        # 7x Flush top tenons into FR-SLAT-1..7
        tw = tab_w(18.0, K8, for_2d=for_2d)
        tabs = [(sy, (top_deck_z + 0.5 * T8) - rib_zc, tw, T8) for sy in slat_ys]
        return add_tab_rects(f, tabs)

    f3d_rib = rib_fn(False)
    for rtag, rx in (("L", rib_xs[0]), ("C", rib_xs[1]), ("R", rib_xs[2])):
        parts.append(CompPart(
            f"FR-RIB-{rtag}", "rocking_footrest", "plywood_8mm", T8,
            bd.Pos(rx - 0.5 * T8, 0.0, rib_zc) * extrude_yz(f3d_rib, T8),
            (-80.0 if rtag == "L" else (80.0 if rtag == "R" else 0.0), 0.0, -35.0),
            lambda: rib_fn(True), label_pos_2d=(0.0, 96.0 - rib_zc), label_height_2d=4.5,
        ))

    # 2x Full-Span Spine Beams (468 x 40 mm, X=-234..+234, Z=44..84) with wedged key slots at X=+-208
    spine_len = 468.0
    spine_h = spine_z1 - spine_z0  # 40.0
    key_xs = (-208.0, 208.0)       # inner face at +-204 flush against outer faces of FR-RIB-L/R!

    def spine_fn(for_2d: bool = True) -> bd.Face:
        f = sk_rounded(spine_len, spine_h, 4.0)
        kw = slot_w(T8, K8, C8_SLIDE, for_2d=for_2d)
        kh = slot_w(18.0, K8, C8_SLIDE, for_2d=for_2d)
        for kx in key_xs:
            f = cut_rect(f, kx, 0.0, kw, kh)
        return f

    for stag, sy in (("F", spine_ys[0]), ("B", spine_ys[1])):
        parts.append(CompPart(
            f"FR-SPINE-{stag}", "rocking_footrest", "plywood_8mm", T8,
            bd.Pos(0.0, sy - 0.5 * T8, spine_zc) * extrude_xz(spine_fn(False), T8),
            (0.0, -70.0 if stag == "F" else 70.0, 0.0), lambda: spine_fn(True),
            label_pos_2d=(0.0, 0.0), label_height_2d=5.5,
        ))

    # 4x Wooden Locking Keys (44 x 18 mm chamfered pins passing horizontally along Y through X=+-208)
    def key_fn() -> bd.Face:
        pts = [(-22.0, -7.5), (-19.0, -9.0), (19.0, -9.0), (22.0, -7.5), (22.0, 7.5), (19.0, 9.0), (-19.0, 9.0), (-22.0, 7.5)]
        return sk_polygon(pts)

    k_idx = 1
    for sy in spine_ys:
        for kx in key_xs:
            parts.append(CompPart(
                f"FR-KEY-{k_idx}", "rocking_footrest", "plywood_8mm", T8,
                bd.Pos(kx - 0.5 * T8, sy, spine_zc) * extrude_yz(key_fn(), T8),
                (-115.0 if kx < 0 else 115.0, -70.0 if sy < 0 else 70.0, 0.0),
                key_fn, label_pos_2d=(0.0, 0.0), label_height_2d=3.0,
            ))
            k_idx += 1

    # 7x Flush-Tenon Grooved Tread Slats (480 x 30 mm, R6 corners, Z=112..120)
    slat_w, slat_d = 480.0, 30.0

    def slat_fn(for_2d: bool = True) -> bd.Face:
        f = sk_rounded(slat_w, slat_d, 6.0)
        sw = slot_w(T8, K8, C8_PRESS, for_2d=for_2d)
        sl = slot_w(18.0, K8, C8_PRESS, for_2d=for_2d)
        for rx in rib_xs:
            f = cut_rect(f, rx, 0.0, sw, sl)
        return f

    # Laser-engraved anti-slip tread grooves (skip middle line on left span to leave clean room for label!)
    slat_engrave: list[list[tuple[float, float]]] = []
    for gy in (-9.0, -4.5, 4.5, 9.0):
        slat_engrave.append([(-184.0, gy), (-16.0, gy)])
        slat_engrave.append([(16.0, gy), (184.0, gy)])
    slat_engrave.append([(16.0, 0.0), (184.0, 0.0)])

    for si, sy in enumerate(slat_ys, start=1):
        parts.append(CompPart(
            f"FR-SLAT-{si}", "rocking_footrest", "plywood_8mm", T8,
            bd.Pos(0.0, sy, top_deck_z) * extrude_xy(slat_fn(False), T8),
            (0.0, (si - 4) * 14.0, 60.0), lambda: slat_fn(True),
            engrave_strokes_2d=slat_engrave, label_pos_2d=(-100.0, 0.0), label_height_2d=3.6,
        ))

    return parts


# ---------------------------------------------------------------------------
# Arabic + Numeric Part Labels
# ---------------------------------------------------------------------------
PART_ARABIC_NAMES: dict[str, str] = {
    # Wall Organizer (1 - 24)
    "WO-BOARD": "1 لوح التنظيم",
    "WO-WALL-BOT": "2 قاعدة حائط سفلي", "WO-WALL-TOP": "3 قاعدة حائط علوي",
    "WO-SPC-BOT": "4 سبيسر سفلي", "WO-SPC-TOP": "5 سبيسر علوي",
    "WO-HP-ARM": "6 ذراع سماعة", "WO-HP-FIN-1": "7 قوس سماعة", "WO-HP-FIN-2": "8 قوس سماعة", "WO-HP-FIN-3": "9 قوس سماعة",
    "WO-SSD-SIDE-L": "10 جنب هارد يسار", "WO-SSD-SIDE-R": "11 جنب هارد يمين",
    "WO-SSD-BASE": "12 قاعدة هاردات", "WO-SSD-DIV": "13 فاصل هاردات", "WO-SSD-FRONT": "14 واجهة هاردات",
    "WO-CARD-SIDE-L": "15 جنب كروت يسار", "WO-CARD-SIDE-R": "16 جنب كروت يمين",
    "WO-CARD-TOP": "17 رف كروت الذاكرة", "WO-CARD-BOT": "18 قاع كروت",
    "WO-BRICK-SIDE-L": "19 جنب شاحن يسار", "WO-BRICK-SIDE-R": "20 جنب شاحن يمين",
    "WO-BRICK-BASE": "21 قاعدة شاحن", "WO-BRICK-FRONT": "22 واجهة شاحن",
    "WO-BOOK-SIDE-L": "23 جنب نوتبوك يسار", "WO-BOOK-SIDE-R": "24 جنب نوتبوك يمين",
    "WO-BOOK-BASE": "25 قاعدة نوتبوك", "WO-BOOK-FRONT": "26 واجهة نوتبوك",
    "WO-BOOK-PENBAR": "27 حامل اقلام", "WO-BOOK-PENBOT": "28 قاعدة اقلام",
    # Under-Desk Grid (29 - 67)
    "UD-GRID-L": "29 شبكة يسار", "UD-GRID-R": "30 شبكة يمين", "UD-GRID-CTR": "31 شبكة وسط",
    "UD-PWR-RIB-F": "32 ضلع مشترك", "UD-PWR-RIB-B": "33 ضلع مشترك",
    "UD-PWR-BASE": "34 صينية مشترك", "UD-PWR-RAIL-L": "35 حاجز مشترك", "UD-PWR-RAIL-R": "36 حاجز مشترك",
    "UD-BRK1-RIB-F": "37 ضلع محول 1", "UD-BRK1-RIB-B": "38 ضلع محول 1", "UD-BRK1-BASE": "39 صينية محول 1",
    "UD-BRK2-RIB-F": "40 ضلع محول 2", "UD-BRK2-RIB-B": "41 ضلع محول 2", "UD-BRK2-BASE": "42 صينية محول 2",
    "UD-CLIP-1": "43 مشبك كابل", "UD-CLIP-2": "44 مشبك كابل", "UD-CLIP-3": "45 مشبك كابل",
    "UD-CLIP-4": "46 مشبك كابل", "UD-CLIP-5": "47 مشبك كابل", "UD-CLIP-6": "48 مشبك كابل",
    # Rocking Footrest (68 - 81)
    "FR-RIB-L": "65 ضلع مسند يسار", "FR-RIB-C": "66 ضلع مسند وسط", "FR-RIB-R": "67 ضلع مسند يمين",
    "FR-SPINE-F": "68 عارضة مسند امام", "FR-SPINE-B": "69 عارضة مسند خلف",
    "FR-KEY-1": "70 خابور 1", "FR-KEY-2": "71 خابور 2", "FR-KEY-3": "72 خابور 3", "FR-KEY-4": "73 خابور 4",
    "FR-SLAT-1": "74 شريحة قدم 1", "FR-SLAT-2": "75 شريحة قدم 2", "FR-SLAT-3": "76 شريحة قدم 3",
    "FR-SLAT-4": "77 شريحة قدم 4", "FR-SLAT-5": "78 شريحة قدم 5", "FR-SLAT-6": "79 شريحة قدم 6", "FR-SLAT-7": "80 شريحة قدم 7",
}
for i in range(1, 9):
    PART_ARABIC_NAMES[f"UD-SPC-L{i}"] = f"{48 + i} وردة"
    PART_ARABIC_NAMES[f"UD-SPC-R{i}"] = f"{56 + i} وردة"
    PART_ARABIC_NAMES[f"UD-SPC-C{i}"] = f"{64 + i} وردة"
# Offset Rocking Footrest numbers cleanly so every single number is unique (73-88)
PART_ARABIC_NAMES.update({
    "FR-RIB-L": "73 ضلع مسند يسار", "FR-RIB-C": "74 ضلع مسند وسط", "FR-RIB-R": "75 ضلع مسند يمين",
    "FR-SPINE-F": "76 عارضة مسند امام", "FR-SPINE-B": "77 عارضة مسند خلف",
    "FR-KEY-1": "78 خابور", "FR-KEY-2": "79 خابور", "FR-KEY-3": "80 خابور", "FR-KEY-4": "81 خابور",
    "FR-SLAT-1": "82 شريحة قدم", "FR-SLAT-2": "83 شريحة قدم", "FR-SLAT-3": "84 شريحة قدم",
    "FR-SLAT-4": "85 شريحة قدم", "FR-SLAT-5": "86 شريحة قدم", "FR-SLAT-6": "87 شريحة قدم", "FR-SLAT-7": "88 شريحة قدم",
})


# ---------------------------------------------------------------------------
# Exact OCCT Clash Audit, Desk Keep-Out Audit, STL & Raw DXF Exports
# ---------------------------------------------------------------------------
def check_subasm_clashes(parts: list[CompPart], tol_mm3: float = 1e-2) -> list[dict]:
    clashes: list[dict] = []
    by_sub: dict[str, list[CompPart]] = {}
    for p in parts:
        by_sub.setdefault(p.subasm, []).append(p)

    for sub, plist in by_sub.items():
        bboxes = [p.solid.bounding_box() for p in plist]
        n = len(plist)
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
                inter = plist[i].solid & plist[j].solid
                vol = sum(s.volume for s in inter.solids()) if inter is not None else 0.0
                if vol > tol_mm3:
                    clashes.append({
                        "subasm": sub,
                        "part_a": plist[i].part_id,
                        "part_b": plist[j].part_id,
                        "overlap_volume_mm3": round(vol, 4),
                    })
    return clashes


def check_underdesk_keepouts(parts: list[CompPart]) -> list[dict]:
    """Verify UD-* solids clear HEXOGROVE v2.5 drawer, cable bay, and 4 wing-blade legs."""
    keepouts = [
        ("DESK_DRAWER", (350.0, 60.0, 655.0), (1250.0, 456.0, 708.0)),
        ("DESK_CABLE_BAY", (355.0, 558.0, 535.0), (1245.0, 675.0, 702.0)),
        ("WING_LEG_LF", (90.0, 66.0, 0.0), (357.0, 210.0, 664.0)),
        ("WING_LEG_LB", (90.0, 550.0, 0.0), (357.0, 694.0, 664.0)),
        ("WING_LEG_RF", (1243.0, 66.0, 0.0), (1510.0, 210.0, 664.0)),
        ("WING_LEG_RB", (1243.0, 550.0, 0.0), (1510.0, 694.0, 664.0)),
        ("DESK_UNDERSIDE_SKN", (0.0, 0.0, 708.0), (1600.0, 760.0, 740.0)),
        ("DESK_APRON_L_BODY", (90.0, 66.0, 664.0), (357.0, 694.0, 708.0)),
        ("DESK_APRON_R_BODY", (1243.0, 66.0, 664.0), (1510.0, 694.0, 708.0)),
    ]
    violations: list[dict] = []
    for p in parts:
        if p.subasm != "underdesk_grid":
            continue
        bb = p.solid.bounding_box()
        for kname, (kx0, ky0, kz0), (kx1, ky1, kz1) in keepouts:
            ix = min(bb.max.X, kx1) - max(bb.min.X, kx0)
            iy = min(bb.max.Y, ky1) - max(bb.min.Y, ky0)
            iz = min(bb.max.Z, kz1) - max(bb.min.Z, kz0)
            if ix > 0.05 and iy > 0.05 and iz > 0.05:
                violations.append({
                    "part_id": p.part_id,
                    "keepout": kname,
                    "overlap_mm": [round(ix, 2), round(iy, 2), round(iz, 2)],
                })
    return violations


def export_stls(parts: list[CompPart]) -> None:
    for root in (STL_ASM_DIR, STL_EXP_DIR):
        if root.exists():
            shutil.rmtree(root)
        for sub in ("wall_organizer", "underdesk_grid", "rocking_footrest"):
            (root / sub).mkdir(parents=True, exist_ok=True)

    for p in parts:
        bd.export_stl(p.solid, str(STL_ASM_DIR / p.subasm / f"{p.part_id}.stl"), tolerance=0.04, angular_tolerance=0.1)
        ex, ey, ez = p.explode_vec
        exp_sol = bd.Pos(ex, ey, ez) * p.solid
        bd.export_stl(exp_sol, str(STL_EXP_DIR / p.subasm / f"{p.part_id}.stl"), tolerance=0.04, angular_tolerance=0.1)


def export_material_raw_dxfs(parts: list[CompPart]) -> dict[str, dict]:
    DXF_RAW_DIR.mkdir(parents=True, exist_ok=True)
    groups: dict[str, list[CompPart]] = {}
    for p in parts:
        if p.face_2d_fn is None:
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

            hole_loops: list[list[tuple[float, float]]] = []
            for iw in face.inner_wires():
                in_pts = [(round(px + ox, 4), round(py + oy, 4)) for px, py in wire_to_polyline(iw)]
                msp.add_lwpolyline(in_pts[:-1], close=True, dxfattribs={"layer": "LAYER_CUT_INNER", "color": 256})
                hole_loops.append(in_pts[:-1])

            for st in p.engrave_strokes_2d:
                msp.add_lwpolyline([(round(px + ox, 4), round(py + oy, 4)) for px, py in st], close=False, dxfattribs={"layer": "LAYER_ENGRAVE", "color": 256})

            # Safe label placement with BOTH outer_pts and hole_loops properly shifted by (ox, oy)!
            lbl = p.label_text or p.part_id
            if p.label_pos_2d is not None:
                lx, ly = p.label_pos_2d
                ang = p.label_angle_2d
                l_h = p.label_height_2d
            else:
                (lx, ly), ang, l_h = _auto_label_pose(lbl, face)

            if fw * 1.8 < fh and p.label_angle_2d == 0.0 and p.label_pos_2d is not None:
                ang = 90.0

            part_poly = Polygon(outer_pts[:-1], hole_loops)
            if not part_poly.is_valid:
                part_poly = part_poly.buffer(0)
            safe_zone = part_poly.buffer(-0.45)

            chosen_strokes: list[list[tuple[float, float]]] = []
            test_h = max(l_h, 2.4)
            for _ in range(9):
                cand = render_smart_label(lbl, lx + ox, ly + oy, height=test_h, align="center", valign="center", angle_deg=ang)
                if cand and all(
                    safe_zone.contains(Polygon(st)) if len(st) >= 4 else True
                    for st in cand
                ):
                    chosen_strokes = cand
                    break
                test_h *= 0.84
            if not chosen_strokes:
                chosen_strokes = render_smart_label(lbl, lx + ox, ly + oy, height=max(test_h, 1.8), align="center", valign="center", angle_deg=ang)

            for s in chosen_strokes:
                closed_lbl = len(s) >= 4 and math.hypot(s[0][0] - s[-1][0], s[0][1] - s[-1][1]) < 1e-3
                msp.add_lwpolyline(s[:-1] if closed_lbl else s, close=closed_lbl, dxfattribs={"layer": "LAYER_LABELS", "color": 256})

            cursor_x += fw + gap
            row_h = max(row_h, fh)

        raw_path = DXF_RAW_DIR / f"hexogrove_companions_{mat_key}_raw.dxf"
        doc.saveas(str(raw_path))
        summary[mat_key] = {
            "part_count": len(gparts),
            "net_part_area_m2": round(area_mm2 / 1e6, 4),
            "raw_dxf": raw_path.relative_to(PROJECT_ROOT).as_posix(),
            "part_ids": [p.part_id for p in gparts],
        }
    return summary


def main() -> int:
    print("Building HEXOGROVE Room Companion Suite v1 (All-Wood, Zero Felt)...")
    all_parts: list[CompPart] = []
    all_parts.extend(build_wall_organizer())
    all_parts.extend(build_underdesk_grid())
    all_parts.extend(build_rocking_footrest())

    for p in all_parts:
        if p.material_group not in ("plywood_8mm", "plywood_6mm"):
            raise ValueError(f"Disallowed material group on {p.part_id}: {p.material_group}")
        if p.part_id in PART_ARABIC_NAMES:
            p.label_text = PART_ARABIC_NAMES[p.part_id]

    print(f"Checking exact OCCT solid intersections across {len(all_parts)} parts...")
    clashes = check_subasm_clashes(all_parts, tol_mm3=1e-2)
    if clashes:
        print("ERROR: Solid clashes detected:")
        print(json.dumps(clashes, indent=2))
        return 1

    print("Checking under-desk keep-out clearance against HEXOGROVE Smart Desk v2.5...")
    keepout_violations = check_underdesk_keepouts(all_parts)
    if keepout_violations:
        print("ERROR: Under-desk keep-out violations detected:")
        print(json.dumps(keepout_violations, indent=2))
        return 1

    print("Exporting assembled & exploded STL meshes...")
    export_stls(all_parts)

    print("Exporting raw 2D DXFs grouped by stock material...")
    dxf_summary = export_material_raw_dxfs(all_parts)

    report = {
        "project": "HEXOGROVE Room Companion Suite v1",
        "zero_felt_verified": True,
        "materials_used": {
            "plywood_8mm": {"actual_thickness_mm": T8, "kerf_mm": K8, "calibrated": PLY8["calibrated"]},
            "plywood_6mm": {"actual_thickness_mm": T6, "kerf_mm": K6, "calibrated": PLY6["calibrated"]},
        },
        "counts": {
            "total_parts": len(all_parts),
            "wall_organizer": sum(1 for p in all_parts if p.subasm == "wall_organizer"),
            "underdesk_grid": sum(1 for p in all_parts if p.subasm == "underdesk_grid"),
            "rocking_footrest": sum(1 for p in all_parts if p.subasm == "rocking_footrest"),
        },
        "clashes_found": len(clashes),
        "clashes": clashes,
        "underdesk_keepout_clashes": len(keepout_violations),
        "keepout_violations": keepout_violations,
        "material_groups": dxf_summary,
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
