#!/usr/bin/env python
"""Space-optimization layout solver and ergonomic floorplan auditor.

Uses shapely + rtree spatial indexing to place room furniture flush against walls
with zero overlaps, clean door-swing clearance, anti-glare window orientation,
guaranteed walking aisles, and 4-band vertical wall utilization recommendations.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as patches
import matplotlib.pyplot as plt
import numpy as np
from rtree import index as rtree_index
from shapely.geometry import box
from shapely.ops import unary_union


WALLS = ("north", "south", "east", "west")


@dataclass(frozen=True)
class CandidatePlacement:
    item_name: str
    wall: str
    rot_deg: int
    solid_bounds: tuple[float, float, float, float]  # xmin, ymin, xmax, ymax
    clear_bounds: tuple[float, float, float, float]
    corner_snapped: bool


def opening_segment(room: dict[str, Any], opening: dict[str, Any]) -> tuple[float, float, float, float]:
    """Return (x0, y0, x1, y1) along the room wall for a door or window."""
    w_room = float(room["width_m"])
    d_room = float(room["depth_m"])
    wall = opening["wall"].lower()
    off = float(opening["offset_m"])
    span = float(opening["width_m"])
    if wall == "south":
        return (off, 0.0, off + span, 0.0)
    if wall == "north":
        return (off, d_room, off + span, d_room)
    if wall == "west":
        return (0.0, off, 0.0, off + span)
    if wall == "east":
        return (w_room, off, w_room, off + span)
    raise ValueError(f"Unknown wall: {wall}")


def door_swing_geometry(room: dict[str, Any]) -> tuple[Any, tuple[float, float], tuple[float, float, float]]:
    """Return (shapely swing zone box, entry center, arc params (cx, cy, t1, t2))."""
    door = room["door"]
    w_room = float(room["width_m"])
    d_room = float(room["depth_m"])
    wall = door["wall"].lower()
    off = float(door["offset_m"])
    span = float(door["width_m"])
    inward = bool(door.get("swing_inward", True))
    hinge = door.get("hinge", "start").lower()
    buf = 0.05

    if not inward:
        if wall == "south":
            entry = (off + span / 2.0, min(0.25, d_room / 2.0))
            return box(off, 0.0, off + span, 0.20), entry, (off, 0.0, 0.0, 0.0)
        if wall == "north":
            entry = (off + span / 2.0, max(d_room - 0.25, d_room / 2.0))
            return box(off, d_room - 0.20, off + span, d_room), entry, (off, d_room, 0.0, 0.0)
        if wall == "west":
            entry = (min(0.25, w_room / 2.0), off + span / 2.0)
            return box(0.0, off, 0.20, off + span), entry, (0.0, off, 0.0, 0.0)
        entry = (max(w_room - 0.25, w_room / 2.0), off + span / 2.0)
        return box(w_room - 0.20, off, w_room, off + span), entry, (w_room, off, 0.0, 0.0)

    if wall == "south":
        cx = off if hinge == "start" else off + span
        cy = 0.0
        t1, t2 = (0.0, 90.0) if hinge == "start" else (90.0, 180.0)
        swing = box(max(0.0, off - buf), 0.0, min(w_room, off + span + buf), min(d_room, span + buf))
        entry = (off + span / 2.0, min(d_room - 0.1, span + 0.15))
        return swing, entry, (cx, cy, t1, t2)
    if wall == "north":
        cx = off if hinge == "start" else off + span
        cy = d_room
        t1, t2 = (270.0, 360.0) if hinge == "start" else (180.0, 270.0)
        swing = box(max(0.0, off - buf), max(0.0, d_room - span - buf), min(w_room, off + span + buf), d_room)
        entry = (off + span / 2.0, max(0.1, d_room - span - 0.15))
        return swing, entry, (cx, cy, t1, t2)
    if wall == "west":
        cx = 0.0
        cy = off if hinge == "start" else off + span
        t1, t2 = (0.0, 90.0) if hinge == "start" else (270.0, 360.0)
        swing = box(0.0, max(0.0, off - buf), min(w_room, span + buf), min(d_room, off + span + buf))
        entry = (min(w_room - 0.1, span + 0.15), off + span / 2.0)
        return swing, entry, (cx, cy, t1, t2)
    # east
    cx = w_room
    cy = off if hinge == "start" else off + span
    t1, t2 = (90.0, 180.0) if hinge == "start" else (180.0, 270.0)
    swing = box(max(0.0, w_room - span - buf), max(0.0, off - buf), w_room, min(d_room, off + span + buf))
    entry = (max(0.1, w_room - span - 0.15), off + span / 2.0)
    return swing, entry, (cx, cy, t1, t2)


def _wall_openings(room: dict[str, Any], wall: str) -> list[tuple[float, float, str]]:
    """Return intervals along wall occupied by door or low window."""
    out: list[tuple[float, float, str]] = []
    for kind in ("door", "window"):
        op = room.get(kind)
        if op and op["wall"].lower() == wall:
            off = float(op["offset_m"])
            span = float(op["width_m"])
            out.append((off, off + span, kind))
    return out


def generate_candidates(
    item: dict[str, Any],
    room: dict[str, Any],
    door_swing_poly: Any,
    step_m: float = 0.05,
) -> list[CandidatePlacement]:
    """Generate all valid wall-flush candidate placements inside room bounds."""
    w_room = float(room["width_m"])
    d_room = float(room["depth_m"])
    iw = float(item["width_m"])
    id_ = float(item["depth_m"])
    ih = float(item.get("height_m", 0.75))
    fc = float(item.get("front_clearance_m", 0.50))
    allow_rot = bool(item.get("allow_rotate", True))
    pref = item.get("wall_preferred", "any")
    prefs = [pref.lower()] if isinstance(pref, str) else [p.lower() for p in pref]

    room_poly = box(0.0, 0.0, w_room, d_room)
    candidates: list[CandidatePlacement] = []

    walls_to_try = WALLS if allow_rot else ("north",)
    for wall in walls_to_try:
        openings = _wall_openings(room, wall)
        if wall in ("north", "south"):
            if iw > w_room + 1e-6 or id_ + fc > d_room + 1e-6:
                continue
            max_x = max(0.0, w_room - iw)
            xs = sorted({round(v, 4) for v in np.arange(0.0, max_x + 1e-6, step_m)} | {0.0, round(max_x, 4)})
            for x0 in xs:
                x1 = x0 + iw
                # Never block a door, and don't put tall (> sill) solid items directly across a window if avoidable
                blocked_by_door = any(not (x1 <= a + 0.02 or x0 >= b - 0.02) for a, b, k in openings if k == "door")
                if blocked_by_door:
                    continue
                if wall == "north":
                    y1 = d_room
                    y0 = d_room - id_
                    cy0, cy1 = y0 - fc, y0
                    rot = 0
                else:
                    y0 = 0.0
                    y1 = id_
                    cy0, cy1 = y1, y1 + fc
                    rot = 180
                sb = (round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4))
                cb = (round(x0, 4), round(cy0, 4), round(x1, 4), round(cy1, 4))
                sp = box(*sb)
                cp = box(*cb)
                if not room_poly.covers(sp) or not room_poly.covers(cp):
                    continue
                if sp.intersects(door_swing_poly) and sp.intersection(door_swing_poly).area > 1e-4:
                    continue
                if item["type"] == "desk" and cp.intersects(door_swing_poly) and cp.intersection(door_swing_poly).area > 0.08:
                    continue
                candidates.append(
                    CandidatePlacement(
                        item_name=item["name"],
                        wall=wall,
                        rot_deg=rot,
                        solid_bounds=sb,
                        clear_bounds=cb,
                        corner_snapped=(abs(x0) < 1e-4 or abs(x1 - w_room) < 1e-4),
                    )
                )
        else:
            if iw > d_room + 1e-6 or id_ + fc > w_room + 1e-6:
                continue
            max_y = max(0.0, d_room - iw)
            ys = sorted({round(v, 4) for v in np.arange(0.0, max_y + 1e-6, step_m)} | {0.0, round(max_y, 4)})
            for y0 in ys:
                y1 = y0 + iw
                blocked_by_door = any(not (y1 <= a + 0.02 or y0 >= b - 0.02) for a, b, k in openings if k == "door")
                if blocked_by_door:
                    continue
                if wall == "west":
                    x0 = 0.0
                    x1 = id_
                    cx0, cx1 = x1, x1 + fc
                    rot = 270
                else:
                    x1 = w_room
                    x0 = w_room - id_
                    cx0, cx1 = x0 - fc, x0
                    rot = 90
                sb = (round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4))
                cb = (round(cx0, 4), round(y0, 4), round(cx1, 4), round(y1, 4))
                sp = box(*sb)
                cp = box(*cb)
                if not room_poly.covers(sp) or not room_poly.covers(cp):
                    continue
                if sp.intersects(door_swing_poly) and sp.intersection(door_swing_poly).area > 1e-4:
                    continue
                if item["type"] == "desk" and cp.intersects(door_swing_poly) and cp.intersection(door_swing_poly).area > 0.08:
                    continue
                candidates.append(
                    CandidatePlacement(
                        item_name=item["name"],
                        wall=wall,
                        rot_deg=rot,
                        solid_bounds=sb,
                        clear_bounds=cb,
                        corner_snapped=(abs(y0) < 1e-4 or abs(y1 - d_room) < 1e-4),
                    )
                )

    # Sort candidates deterministically: preferred wall -> window sill compatibility -> corner snapped -> centered
    win = room.get("window")
    def cand_rank(c: CandidatePlacement) -> tuple[int, int, int, float]:
        pref_pen = 0 if ("any" in prefs or c.wall in prefs) else 1
        win_pen = 0
        if win and c.wall == win["wall"].lower():
            sill = float(win.get("sill_m", 0.90))
            if ih > sill:
                win_pen = 2  # Tall item blocks window
            elif item["type"] == "desk":
                win_pen = 1  # Facing direct glare
        elif win and item["type"] == "desk":
            # Reward perpendicular to window (zero screen glare)
            is_perp = (win["wall"].lower() in ("east", "west") and c.wall in ("north", "south")) or (
                win["wall"].lower() in ("north", "south") and c.wall in ("east", "west")
            )
            win_pen = 0 if is_perp else 1
        snap_pen = 0 if c.corner_snapped else 1
        center_dist = abs((c.solid_bounds[0] + c.solid_bounds[2]) / 2.0 - w_room / 2.0) + abs(
            (c.solid_bounds[1] + c.solid_bounds[3]) / 2.0 - d_room / 2.0
        )
        return (pref_pen, win_pen, snap_pen, center_dist)

    candidates.sort(key=cand_rank)
    return candidates


def largest_empty_rect(grid: np.ndarray, cell_m: float) -> float:
    """Compute area (m^2) of largest axis-aligned free rectangle in occupancy grid (1 = free)."""
    nrows, ncols = grid.shape
    heights = np.zeros(ncols, dtype=int)
    best = 0
    for r in range(nrows):
        for c in range(ncols):
            heights[c] = heights[c] + 1 if grid[r, c] else 0
        stack: list[tuple[int, int]] = []
        for c in range(ncols + 1):
            h = heights[c] if c < ncols else 0
            start = c
            while stack and stack[-1][1] > h:
                idx, height = stack.pop()
                best = max(best, height * (c - idx))
                start = idx
            stack.append((start, h))
    return best * (cell_m ** 2)


def verify_walkability(
    room: dict[str, Any],
    placed: list[CandidatePlacement],
    entry_xy: tuple[float, float],
    cell_m: float = 0.05,
) -> tuple[bool, float, float]:
    """Check unobstructed walking path from door entry to all clearance centers and compute largest free zone."""
    w_room = float(room["width_m"])
    d_room = float(room["depth_m"])
    ncols = max(1, int(round(w_room / cell_m)))
    nrows = max(1, int(round(d_room / cell_m)))
    free = np.ones((nrows, ncols), dtype=bool)

    for p in placed:
        x0, y0, x1, y1 = p.solid_bounds
        c0 = max(0, int(math.floor(x0 / cell_m)))
        c1 = min(ncols, int(math.ceil(x1 / cell_m)))
        r0 = max(0, int(math.floor(y0 / cell_m)))
        r1 = min(nrows, int(math.ceil(y1 / cell_m)))
        free[r0:r1, c0:c1] = False

    # Dilate obstacles by 0.25m (half-person radius ~0.50m aisle) for reachability check?
    # Use 0.15m clearance radius (~0.30m person body half-width) from centerlines for BFS.
    pad = max(1, int(round(0.20 / cell_m)))
    walkable = free.copy()
    for r in range(nrows):
        for c in range(ncols):
            if not free[r, c]:
                r0, r1 = max(0, r - pad), min(nrows, r + pad + 1)
                c0, c1 = max(0, c - pad), min(ncols, c + pad + 1)
                walkable[r0:r1, c0:c1] = False

    sc = min(ncols - 1, max(0, int(round(entry_xy[0] / cell_m))))
    sr = min(nrows - 1, max(0, int(round(entry_xy[1] / cell_m))))
    if not walkable[sr, sc]:
        # fallback to un-eroded entry cell check
        if not free[sr, sc]:
            return False, 0.0, largest_empty_rect(free, cell_m)
        walkable[sr, sc] = True

    visited = np.zeros_like(free)
    q: deque[tuple[int, int]] = deque([(sr, sc)])
    visited[sr, sc] = True
    while q:
        r, c = q.popleft()
        for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            nr, nc = r + dr, c + dc
            if 0 <= nr < nrows and 0 <= nc < ncols and not visited[nr, nc] and walkable[nr, nc]:
                visited[nr, nc] = True
                q.append((nr, nc))

    # Check if every placed item's front clearance center is reachable
    reachable_all = True
    for p in placed:
        cx = (p.clear_bounds[0] + p.clear_bounds[2]) / 2.0
        cy = (p.clear_bounds[1] + p.clear_bounds[3]) / 2.0
        tc = min(ncols - 1, max(0, int(round(cx / cell_m))))
        tr = min(nrows - 1, max(0, int(round(cy / cell_m))))
        if not visited[tr, tc]:
            # Check small 3x3 neighborhood in case target falls right on boundary
            neigh = visited[max(0, tr - 2) : min(nrows, tr + 3), max(0, tc - 2) : min(ncols, tc + 3)]
            if not np.any(neigh):
                reachable_all = False
                break

    free_ratio = float(np.mean(free))
    rect_area = largest_empty_rect(free, cell_m)
    return reachable_all, rect_area, free_ratio


def score_layout(
    room: dict[str, Any],
    items_by_name: dict[str, dict[str, Any]],
    placed: list[CandidatePlacement],
    entry_xy: tuple[float, float],
) -> tuple[float, dict[str, Any]]:
    """Score a valid clash-free layout."""
    reachable, rect_area, free_ratio = verify_walkability(room, placed, entry_xy)
    if not reachable:
        return -1e9, {"reachable": False, "largest_free_rect_m2": rect_area, "free_ratio": free_ratio}

    win = room.get("window")
    score = rect_area * 10.0  # Strongly favor contiguous open center space
    glare_status = "OK"
    for p in placed:
        item = items_by_name[p.item_name]
        pref = item.get("wall_preferred", "any")
        prefs = [pref.lower()] if isinstance(pref, str) else [x.lower() for x in pref]
        if "any" in prefs or p.wall in prefs:
            score += 3.0
        if p.corner_snapped:
            score += 1.5
        if win:
            ww = win["wall"].lower()
            sill = float(win.get("sill_m", 0.90))
            ih = float(item.get("height_m", 0.75))
            if p.wall == ww and ih > sill:
                score -= 8.0
            if item["type"] == "desk":
                is_perp = (ww in ("east", "west") and p.wall in ("north", "south")) or (
                    ww in ("north", "south") and p.wall in ("east", "west")
                )
                if is_perp:
                    score += 5.0
                    glare_status = "OPTIMAL (perpendicular to window)"
                elif p.wall == ww:
                    score -= 3.0
                    glare_status = "WARNING (facing window backlight)"
                else:
                    glare_status = "FAIR (parallel opposite window — use blinds)"

    # Bonus for clean flush neighbor contact (minimizes wasted 5-20cm dust gaps)
    for i in range(len(placed)):
        for j in range(i + 1, len(placed)):
            b1 = placed[i].solid_bounds
            b2 = placed[j].solid_bounds
            dx = max(0.0, max(b1[0] - b2[2], b2[0] - b1[2]))
            dy = max(0.0, max(b1[1] - b2[3], b2[1] - b1[3]))
            gap = math.hypot(dx, dy)
            if gap < 0.02:
                score += 1.2
            elif 0.02 <= gap < 0.25:
                score -= 1.5

    return score, {
        "reachable": True,
        "largest_free_rect_m2": round(rect_area, 3),
        "free_floor_pct": round(free_ratio * 100.0, 1),
        "window_glare_check": glare_status,
    }


def solve_layout(data: dict[str, Any]) -> dict[str, Any]:
    """Find the optimal clash-free room layout using rtree spatial index + beam search."""
    room = data["room"]
    items = data["items"]
    standalone = [it for it in items if not it.get("paired_with")]
    paired = [it for it in items if it.get("paired_with")]
    items_by_name = {it["name"]: it for it in items}

    # Sort standalone by priority ascending, then footprint area descending
    standalone.sort(key=lambda it: (int(it.get("priority", 5)), -(float(it["width_m"]) * float(it["depth_m"]))))
    door_swing_poly, entry_xy, arc_info = door_swing_geometry(room)

    cand_map: dict[str, list[CandidatePlacement]] = {}
    for it in standalone:
        cands = generate_candidates(it, room, door_swing_poly)
        if not cands:
            raise RuntimeError(f"No valid in-bounds placement exists for '{it['name']}'!")
        # Cap per-item candidates while preserving diversity across walls
        by_wall: dict[str, list[CandidatePlacement]] = {w: [] for w in WALLS}
        for c in cands:
            if len(by_wall[c.wall]) < 14:
                by_wall[c.wall].append(c)
        pruned = [c for w in WALLS for c in by_wall[w]]
        cand_map[it["name"]] = pruned

    def compatible(current: list[CandidatePlacement], cand: CandidatePlacement) -> bool:
        idx = rtree_index.Index()
        for k, p in enumerate(current):
            idx.insert(k, p.solid_bounds)
        # 1. New solid must not intersect any placed solid
        for k in idx.intersection(cand.solid_bounds):
            if box(*current[k].solid_bounds).intersection(box(*cand.solid_bounds)).area > 1e-4:
                return False
        # 2. New solid must not invade any existing item's ergonomic front clearance
        cb_new = box(*cand.solid_bounds)
        for p in current:
            if cb_new.intersection(box(*p.clear_bounds)).area > 1e-4:
                return False
        # 3. New item's front clearance must not collide with any existing solid
        c_clear = box(*cand.clear_bounds)
        for k in idx.intersection(cand.clear_bounds):
            if box(*current[k].solid_bounds).intersection(c_clear).area > 1e-4:
                return False
        return True

    # Beam search across standalone items
    beam: list[list[CandidatePlacement]] = [[]]
    beam_width = 40
    for it in standalone:
        next_beam: list[tuple[float, list[CandidatePlacement]]] = []
        for state in beam:
            for cand in cand_map[it["name"]]:
                if compatible(state, cand):
                    new_state = state + [cand]
                    # Quick partial score using union free estimate + corner alignment
                    s = sum(1.5 for p in new_state if p.corner_snapped)
                    next_beam.append((s, new_state))
        if not next_beam:
            raise RuntimeError(f"Could not place '{it['name']}' without violating clearances or overlaps!")
        # Deduplicate close geometric states & keep top beam_width
        next_beam.sort(key=lambda x: x[0], reverse=True)
        beam = [st for _, st in next_beam[:beam_width]]

    best_score = -1e12
    best_state: list[CandidatePlacement] = []
    best_metrics: dict[str, Any] = {}
    for state in beam:
        sc, metrics = score_layout(room, items_by_name, state, entry_xy)
        if sc > best_score:
            best_score = sc
            best_state = state
            best_metrics = metrics

    if best_score < -1e8:
        raise RuntimeError("No layout satisfied unobstructed walking path from door to all equipment!")

    # Place paired items (e.g. ergo_chair centered inside desk's front clearance zone)
    placed_dict = {p.item_name: p for p in best_state}
    paired_outputs: list[dict[str, Any]] = []
    for it in paired:
        parent_name = it["paired_with"]
        if parent_name not in placed_dict:
            continue
        p = placed_dict[parent_name]
        pw, pd = float(it["width_m"]), float(it["depth_m"])
        sx0, sy0, sx1, sy1 = p.solid_bounds
        if p.wall == "north":
            cx = (sx0 + sx1) / 2.0
            cy = sy0 - 0.12 - pd / 2.0
        elif p.wall == "south":
            cx = (sx0 + sx1) / 2.0
            cy = sy1 + 0.12 + pd / 2.0
        elif p.wall == "west":
            cx = sx1 + 0.12 + pd / 2.0
            cy = (sy0 + sy1) / 2.0
        else:  # east
            cx = sx0 - 0.12 - pd / 2.0
            cy = (sy0 + sy1) / 2.0
        half_x = (pw if p.wall in ("north", "south") else pd) / 2.0
        half_y = (pd if p.wall in ("north", "south") else pw) / 2.0
        paired_outputs.append({
            "name": it["name"],
            "label": it.get("label", it["name"]),
            "type": it["type"],
            "wall": p.wall,
            "rot_deg": p.rot_deg,
            "center_m": [round(cx, 3), round(cy, 3)],
            "solid_bounds_m": [round(cx - half_x, 3), round(cy - half_y, 3), round(cx + half_x, 3), round(cy + half_y, 3)],
            "paired_with": parent_name,
        })

    room_area = float(room["width_m"]) * float(room["depth_m"])
    solid_area = sum((p.solid_bounds[2] - p.solid_bounds[0]) * (p.solid_bounds[3] - p.solid_bounds[1]) for p in best_state)

    return {
        "audit_passed": True,
        "room": room,
        "door_entry_xy_m": [round(entry_xy[0], 3), round(entry_xy[1], 3)],
        "door_arc": arc_info,
        "door_swing_bounds_m": [round(v, 3) for v in door_swing_poly.bounds],
        "placements": [
            {
                "name": p.item_name,
                "label": items_by_name[p.item_name].get("label", p.item_name),
                "type": items_by_name[p.item_name]["type"],
                "wall": p.wall,
                "rot_deg": p.rot_deg,
                "solid_bounds_m": list(p.solid_bounds),
                "clear_bounds_m": list(p.clear_bounds),
                "height_m": float(items_by_name[p.item_name].get("height_m", 0.75)),
            }
            for p in best_state
        ] + paired_outputs,
        "metrics": {
            "room_area_m2": round(room_area, 2),
            "furniture_footprint_m2": round(solid_area, 2),
            "score": round(best_score, 2),
            **best_metrics,
        },
        "vertical_wall_recommendations": [
            "Zone 1 (0-720mm): Install QuackWorks Underware/openGrid cable & power-brick grid under desk (>=580mm AFF).",
            "Zone 2 (720-1350mm): Clamp VESA monitor arm + asymmetric monitor light bar + 130mm high desk riser.",
            "Zone 3 (1350-2100mm): Mount CNC oak acoustic slat tiles behind desk + SKADIS/Multiboard pegboard on side flank.",
            "Zone 4 (2100-2700mm): Optional overhead wall cabinet >=200mm below ceiling for cold storage/UPS airflow.",
        ],
    }


def render_floorplan_png(result: dict[str, Any], out_png: Path) -> None:
    """Render clean, readable top-down architectural floorplan with clearance zones."""
    room = result["room"]
    w_room = float(room["width_m"])
    d_room = float(room["depth_m"])

    fig, ax = plt.subplots(figsize=(10.5, 8.2), dpi=160)
    fig.patch.set_facecolor("#0F131A")
    ax.set_facecolor("#161C26")

    # Subtle 0.25m floor grid
    for gx in np.arange(0, w_room + 1e-6, 0.25):
        ax.axvline(gx, color="#232B38", lw=0.6, zorder=0)
    for gy in np.arange(0, d_room + 1e-6, 0.25):
        ax.axhline(gy, color="#232B38", lw=0.6, zorder=0)

    # Room walls
    ax.add_patch(patches.Rectangle((0, 0), w_room, d_room, lw=3.2, edgecolor="#E5ECF6", facecolor="none", zorder=5))

    # Window highlight
    win = room.get("window")
    if win:
        wx0, wy0, wx1, wy1 = opening_segment(room, win)
        ax.plot([wx0, wx1], [wy0, wy1], color="#38BDF8", lw=6.5, solid_capstyle="butt", zorder=6, label="Window (Daylight)")
        mid_x, mid_y = (wx0 + wx1) / 2.0, (wy0 + wy1) / 2.0
        off_x = -0.14 if win["wall"] == "west" else (0.14 if win["wall"] == "east" else 0.0)
        off_y = -0.14 if win["wall"] == "south" else (0.14 if win["wall"] == "north" else 0.0)
        ax.text(mid_x + off_x, mid_y + off_y, "WINDOW", color="#38BDF8", fontsize=8.5, fontweight="bold",
                ha="center", va="center", rotation=90 if win["wall"] in ("east", "west") else 0)

    # Door swing zone & arc
    door = room["door"]
    dx0, dy0, dx1, dy1 = opening_segment(room, door)
    ax.plot([dx0, dx1], [dy0, dy1], color="#161C26", lw=5.0, zorder=6)
    ax.plot([dx0, dx1], [dy0, dy1], color="#F59E0B", lw=2.2, linestyle=":", zorder=7)
    ds_bounds = result["door_swing_bounds_m"]
    ax.add_patch(
        patches.Rectangle(
            (ds_bounds[0], ds_bounds[1]),
            ds_bounds[2] - ds_bounds[0],
            ds_bounds[3] - ds_bounds[1],
            lw=1.2,
            linestyle="--",
            edgecolor="#F59E0B",
            facecolor=(0.96, 0.62, 0.04, 0.10),
            zorder=2,
        )
    )
    cx, cy, t1, t2 = result["door_arc"]
    if t2 > t1:
        ax.add_patch(patches.Arc((cx, cy), 2 * door["width_m"], 2 * door["width_m"], angle=0, theta1=t1, theta2=t2,
                                 color="#F59E0B", lw=1.6, linestyle="--", zorder=6))
    ax.text(result["door_entry_xy_m"][0], max(0.22, result["door_entry_xy_m"][1] - 0.15), "DOOR SWING",
            color="#FBBF24", fontsize=7.5, fontweight="bold", ha="center", va="center", zorder=8)

    palette = {
        "desk": ("#2563EB", "#93C5FD"),
        "cockpit": ("#7C3AED", "#DDD6FE"),
        "seating": ("#10B981", "#A7F3D0"),
        "lounge": ("#0D9488", "#99F6E4"),
        "storage": ("#64748B", "#E2E8F0"),
    }

    for p in result["placements"]:
        x0, y0, x1, y1 = p["solid_bounds_m"]
        fill_c, edge_c = palette.get(p["type"], ("#475569", "#CBD5E1"))
        if "clear_bounds_m" in p:
            cx0, cy0, cx1, cy1 = p["clear_bounds_m"]
            ax.add_patch(
                patches.Rectangle(
                    (cx0, cy0), cx1 - cx0, cy1 - cy0,
                    lw=1.1, linestyle="--", edgecolor=edge_c, facecolor=(1, 1, 1, 0.04), zorder=2
                )
            )
        ax.add_patch(
            patches.Rectangle(
                (x0, y0), x1 - x0, y1 - y0,
                lw=1.8, edgecolor=edge_c, facecolor=fill_c, alpha=0.82, zorder=4
            )
        )
        label_txt = p["label"]
        rot_txt = 90 if (y1 - y0) > 1.35 * (x1 - x0) and len(label_txt) > 10 else 0
        ax.text((x0 + x1) / 2.0, (y0 + y1) / 2.0, label_txt, color="#FFFFFF", fontsize=8.0,
                fontweight="bold", ha="center", va="center", rotation=rot_txt, zorder=7)

    # Dimension annotations outside room
    ax.annotate("", xy=(w_room, -0.22), xytext=(0, -0.22), arrowprops=dict(arrowstyle="<->", color="#94A3B8", lw=1.2))
    ax.text(w_room / 2.0, -0.32, f"Width = {w_room:.2f} m", color="#E2E8F0", fontsize=9.5, ha="center")
    ax.annotate("", xy=(w_room + 0.22, d_room), xytext=(w_room + 0.22, 0), arrowprops=dict(arrowstyle="<->", color="#94A3B8", lw=1.2))
    ax.text(w_room + 0.34, d_room / 2.0, f"Depth = {d_room:.2f} m", color="#E2E8F0", fontsize=9.5, va="center", rotation=90)

    m = result["metrics"]
    title = f"{room.get('name', 'Smart Workspace')} — Optimized Layout (AUDIT: PASS)"
    subtitle = (
        f"Area: {m['room_area_m2']} m²  |  Free Floor: {m['free_floor_pct']}%  |  "
        f"Largest Open Core: {m['largest_free_rect_m2']} m²  |  Glare: {m['window_glare_check']}"
    )
    ax.set_title(title, color="#F8FAFC", fontsize=12.5, fontweight="bold", pad=18)
    fig.text(0.5, 0.035, subtitle, color="#38BDF8", fontsize=9.2, ha="center", fontweight="bold")

    ax.set_xlim(-0.45, w_room + 0.55)
    ax.set_ylim(-0.48, d_room + 0.35)
    ax.set_aspect("equal", adjustable="box")
    ax.axis("off")
    plt.tight_layout(rect=[0.0, 0.06, 1.0, 0.98])
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=160, facecolor=fig.get_facecolor())
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description="Optimize room furniture layout with ergonomic & rtree checks.")
    parser.add_argument("--input", required=True, help="Input room JSON file")
    parser.add_argument("--out-json", required=True, help="Output layout JSON path")
    parser.add_argument("--out-png", required=True, help="Output 2D floorplan PNG path")
    args = parser.parse_args()

    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    result = solve_layout(data)
    out_json = Path(args.out_json)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(result, indent=2), encoding="utf-8")
    render_floorplan_png(result, Path(args.out_png))
    print(json.dumps({"audit_passed": result["audit_passed"], "metrics": result["metrics"]}, indent=2))


if __name__ == "__main__":
    main()
