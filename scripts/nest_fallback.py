"""Pure-Python 2D rectangular nesting fallback using Shapely + rectpack.

Groups each outer part contour (LAYER_CUT_OUTER) with its enclosed inner cuts,
labels, and engravings so every part moves and rotates rigidly as one unit onto
the configured 1400x1400mm machine bed.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import ezdxf
from rectpack import MaxRectsBssf, newPacker
from shapely.geometry import LineString, Polygon

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MACHINE_CFG_PATH = PROJECT_ROOT / "config" / "machine.json"


def load_machine_config() -> dict:
    with MACHINE_CFG_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def entity_to_points(entity) -> list[tuple[float, float]]:
    dt = entity.dxftype()
    if dt == "LINE":
        return [(float(entity.dxf.start.x), float(entity.dxf.start.y)), (float(entity.dxf.end.x), float(entity.dxf.end.y))]
    if dt == "LWPOLYLINE":
        pts = [(float(p[0]), float(p[1])) for p in entity.get_points("xy")]
        if entity.closed and pts and pts[0] != pts[-1]:
            pts.append(pts[0])
        return pts
    return []


def transform_points(
    pts: list[tuple[float, float]],
    src_x0: float,
    src_y0: float,
    src_w: float,
    src_h: float,
    dst_x: float,
    dst_y: float,
    rotated_90: bool,
) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for x, y in pts:
        lx = x - src_x0
        ly = y - src_y0
        if rotated_90:
            # 90 deg CCW inside bbox: (lx, ly) -> (src_h - ly, lx)
            nx, ny = (src_h - ly), lx
        else:
            nx, ny = lx, ly
        out.append((round(dst_x + nx, 4), round(dst_y + ny, 4)))
    return out


def nest_dxf(
    input_path: Path,
    output_path: Path,
    spacing: float,
    sheet_w: float,
    sheet_h: float,
    split_sheets: bool = False,
) -> dict:
    machine_cfg = load_machine_config()
    doc = ezdxf.readfile(str(input_path))
    msp = doc.modelspace()

    outer_parts: list[dict] = []
    other_items: list[tuple[str, list[tuple[float, float]]]] = []

    for ent in msp:
        pts = entity_to_points(ent)
        if len(pts) < 2:
            continue
        layer = getattr(ent.dxf, "layer", "LAYER_CUT_OUTER")
        if layer == "LAYER_CUT_OUTER" and len(pts) >= 4:
            poly = Polygon(pts)
            if not poly.is_valid:
                poly = poly.buffer(0)
            minx, miny, maxx, maxy = poly.bounds
            outer_parts.append(
                {
                    "poly": poly,
                    "bbox": (minx, miny, maxx - minx, maxy - miny),
                    "entities": [(layer, pts)],
                }
            )
        else:
            other_items.append((layer, pts))

    if not outer_parts:
        raise SystemExit("No closed outer contours found on LAYER_CUT_OUTER to nest.")

    # Sort outer parts by area ascending so nested labels/inner cuts attach to innermost outer contour
    outer_parts.sort(key=lambda part: part["poly"].area)

    # Attach inner cuts, labels, and engravings to their containing outer part
    unassigned: list[tuple[str, list[tuple[float, float]]]] = []
    for layer, pts in other_items:
        rep = LineString(pts).representative_point()
        assigned = False
        for part in outer_parts:
            if part["poly"].buffer(0.5).contains(rep):
                part["entities"].append((layer, pts))
                assigned = True
                break
        if not assigned:
            unassigned.append((layer, pts))

    # Scale by 1000 for integer rectpack precision (micrometers)
    scale = 1000
    pad = spacing
    packer = newPacker(pack_algo=MaxRectsBssf, rotation=True)
    for idx, part in enumerate(outer_parts):
        _, _, w, h = part["bbox"]
        packer.add_rect(int(round((w + pad) * scale)), int(round((h + pad) * scale)), rid=idx)

    packer.add_bin(int(round((sheet_w + pad) * scale)), int(round((sheet_h + pad) * scale)), count=20)
    packer.pack()

    def _new_rdworks_doc() -> ezdxf.document.Drawing:
        d = ezdxf.new(machine_cfg.get("dxf_version", "R2000"))
        d.header["$INSUNITS"] = machine_cfg.get("dxf_insunits", 4)
        d.header["$MEASUREMENT"] = machine_cfg.get("dxf_measurement", 1)
        for layer_name, spec in machine_cfg["layers"].items():
            if layer_name in d.layers:
                d.layers.get(layer_name).color = spec["aci"]
            else:
                d.layers.add(layer_name, color=spec["aci"])
        return d

    rects = packer.rect_list()
    used_sheets: set[int] = set()
    placed_count = 0
    max_x_used = 0.0
    max_y_used = 0.0
    sheet_files: list[str] = []
    sheet_bounds_mm: list[dict] = []

    output_path.parent.mkdir(parents=True, exist_ok=True)

    if split_sheets:
        by_bin: dict[int, list[tuple[int, int, int, int, int, int]]] = {}
        for rect in rects:
            by_bin.setdefault(rect[0], []).append(rect)

        for sheet_num, bin_idx in enumerate(sorted(by_bin.keys()), start=1):
            used_sheets.add(bin_idx)
            s_doc = _new_rdworks_doc()
            s_msp = s_doc.modelspace()
            sx_max = 0.0
            sy_max = 0.0
            for _, x_i, y_i, w_i, h_i, rid in by_bin[bin_idx]:
                part = outer_parts[rid]
                src_x0, src_y0, src_w, src_h = part["bbox"]
                expected_w = int(round((src_w + pad) * scale))
                rotated_90 = abs(w_i - expected_w) > 2
                dst_x = x_i / scale
                dst_y = y_i / scale
                for layer, pts in part["entities"]:
                    npts = transform_points(pts, src_x0, src_y0, src_w, src_h, dst_x, dst_y, rotated_90)
                    closed = len(npts) >= 4 and npts[0] == npts[-1]
                    s_msp.add_lwpolyline(npts[:-1] if closed else npts, close=closed, dxfattribs={"layer": layer, "color": 256})
                    for px, py in npts:
                        sx_max = max(sx_max, px)
                        sy_max = max(sy_max, py)
                        max_x_used = max(max_x_used, px)
                        max_y_used = max(max_y_used, py)
                placed_count += 1
            sheet_out = output_path.with_name(f"{output_path.stem}_sheet{sheet_num}{output_path.suffix}")
            s_doc.saveas(str(sheet_out))
            sheet_files.append(str(sheet_out))
            sheet_bounds_mm.append({"sheet": sheet_num, "width": round(sx_max, 2), "height": round(sy_max, 2), "file": str(sheet_out)})
    else:
        out_doc = _new_rdworks_doc()
        out_msp = out_doc.modelspace()
        for bin_idx, x_i, y_i, w_i, h_i, rid in rects:
            used_sheets.add(bin_idx)
            part = outer_parts[rid]
            src_x0, src_y0, src_w, src_h = part["bbox"]
            expected_w = int(round((src_w + pad) * scale))
            rotated_90 = abs(w_i - expected_w) > 2

            dst_x = (x_i / scale) + bin_idx * (sheet_w + 50.0)
            dst_y = y_i / scale

            for layer, pts in part["entities"]:
                npts = transform_points(pts, src_x0, src_y0, src_w, src_h, dst_x, dst_y, rotated_90)
                closed = len(npts) >= 4 and npts[0] == npts[-1]
                out_msp.add_lwpolyline(npts[:-1] if closed else npts, close=closed, dxfattribs={"layer": layer, "color": 256})
                for px, py in npts:
                    max_x_used = max(max_x_used, px)
                    max_y_used = max(max_y_used, py)
            placed_count += 1
        out_doc.saveas(str(output_path))
        sheet_files.append(str(output_path))
        sheet_bounds_mm.append({"sheet": 1, "width": round(max_x_used, 2), "height": round(max_y_used, 2), "file": str(output_path)})

    return {
        "input": str(input_path),
        "output": str(output_path),
        "parts_total": len(outer_parts),
        "parts_placed": placed_count,
        "sheets_used": len(used_sheets),
        "unassigned_entities": len(unassigned),
        "packed_bounds_mm": {"width": round(max_x_used, 2), "height": round(max_y_used, 2)},
        "sheet_files": sheet_files,
        "sheet_bounds_mm": sheet_bounds_mm,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="2D bounding-box DXF nesting fallback.")
    parser.add_argument("input", type=str, help="Input DXF file (clean RDWorks layers).")
    parser.add_argument("-o", "--output", type=str, required=True, help="Output nested DXF path.")
    parser.add_argument("--spacing", type=float, default=4.0, help="Part-to-part spacing in mm (default 4.0).")
    parser.add_argument("--sheet-width", type=float, default=None, help="Sheet width in mm.")
    parser.add_argument("--sheet-height", type=float, default=None, help="Sheet height in mm.")
    parser.add_argument("--split-sheets", action="store_true", help="Write each sheet to its own <stem>_sheetN.dxf file.")
    args = parser.parse_args()

    cfg = load_machine_config()
    sw = args.sheet_width if args.sheet_width is not None else float(cfg["bed_width_mm"])
    sh = args.sheet_height if args.sheet_height is not None else float(cfg["bed_height_mm"])

    res = nest_dxf(
        Path(args.input).resolve(),
        Path(args.output).resolve(),
        args.spacing,
        sw,
        sh,
        split_sheets=args.split_sheets,
    )
    print(json.dumps(res, indent=2))
    if res["parts_placed"] < res["parts_total"] or res["unassigned_entities"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
