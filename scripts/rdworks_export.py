"""RDWorks-compatible DXF cleaner, validator, and 2D preview exporter.

Reads SVG or DXF, normalizes units to mm, flattens splines/inserts/text,
maps geometry to standard RDWorks ACI layers, cleans duplicates/merges/sorts
via vpype + deduplicate, validates against the 1400x1400mm machine bed,
writes a clean R2000/R12 DXF + audits it with ezdxf, and renders a 2D PNG preview.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Iterable

import ezdxf
from ezdxf import path as ezpath
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
import numpy as np
from shapely.geometry import Polygon
import vpype as vp
import vpype_cli

from vector_font import render_text

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MACHINE_CFG_PATH = PROJECT_ROOT / "config" / "machine.json"

PX_PER_MM = 96.0 / 25.4
MM_PER_PX = 25.4 / 96.0

CANONICAL_LAYERS = [
    "LAYER_ENGRAVE",
    "LAYER_LABELS",
    "LAYER_CUT_INNER",
    "LAYER_CUT_OUTER",
]
LAYER_TO_ID = {name: idx + 1 for idx, name in enumerate(CANONICAL_LAYERS)}
ID_TO_LAYER = {idx + 1: name for idx, name in enumerate(CANONICAL_LAYERS)}

INSUNITS_TO_MM = {
    0: 1.0,      # Unitless -> assume mm
    1: 25.4,     # Inches
    2: 304.8,    # Feet
    4: 1.0,      # Millimeters
    5: 10.0,     # Centimeters
    6: 1000.0,   # Meters
}


def load_machine_config() -> dict:
    with MACHINE_CFG_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def classify_layer_name(layer_name: str, aci: int | None = None) -> str:
    upper = (layer_name or "").upper()
    if "LABEL" in upper or "TEXT" in upper or "MARK" in upper:
        return "LAYER_LABELS"
    if "ENGRAV" in upper or "ETCH" in upper or "SCORE" in upper or "SCAN" in upper:
        return "LAYER_ENGRAVE"
    if "INNER" in upper or "HOLE" in upper or "SLOT" in upper or "POCKET" in upper:
        return "LAYER_CUT_INNER"
    if "OUTER" in upper or "CUT" in upper or "EXT" in upper:
        return "LAYER_CUT_OUTER"

    if aci == 3:
        return "LAYER_ENGRAVE"
    if aci == 5:
        return "LAYER_LABELS"
    if aci in (4, 6):
        return "LAYER_CUT_INNER"
    return "LAYER_CUT_OUTER"


def _flatten_entity_to_polylines(entity, scale_to_mm: float, layer_map: dict[str, int]) -> list[tuple[str, list[tuple[float, float]]]]:
    dxftype = entity.dxftype()
    layer_name = getattr(entity.dxf, "layer", "0")
    aci = getattr(entity.dxf, "color", 256)
    if aci == 256:
        aci = layer_map.get(layer_name, 7)

    if dxftype == "INSERT":
        out: list[tuple[str, list[tuple[float, float]]]] = []
        for sub in entity.virtual_entities():
            out.extend(_flatten_entity_to_polylines(sub, scale_to_mm, layer_map))
        return out

    if dxftype in ("TEXT", "MTEXT"):
        text_val = entity.dxf.text if dxftype == "TEXT" else entity.plain_text()
        insert = entity.dxf.insert
        height = float(getattr(entity.dxf, "height", getattr(entity.dxf, "char_height", 3.0))) * scale_to_mm
        rot = float(getattr(entity.dxf, "rotation", 0.0))
        strokes = render_text(
            text=text_val,
            x=float(insert.x) * scale_to_mm,
            y=float(insert.y) * scale_to_mm,
            height=max(height, 1.5),
            angle_deg=rot,
        )
        return [("LAYER_LABELS", pts) for pts in strokes]

    if dxftype in ("LINE", "LWPOLYLINE", "POLYLINE", "CIRCLE", "ARC", "ELLIPSE", "SPLINE"):
        target_layer = classify_layer_name(layer_name, aci)
        p = ezpath.make_path(entity)
        pts = [(float(v.x) * scale_to_mm, float(v.y) * scale_to_mm) for v in p.flattening(0.05 / max(scale_to_mm, 1e-6))]
        if len(pts) >= 2:
            return [(target_layer, pts)]
    return []


def load_dxf_polylines(path: Path) -> dict[str, list[list[tuple[float, float]]]]:
    doc = ezdxf.readfile(str(path))
    insunits = int(doc.header.get("$INSUNITS", 4))
    scale_to_mm = INSUNITS_TO_MM.get(insunits, 1.0)
    layer_colors = {layer.dxf.name: int(layer.color) for layer in doc.layers}

    grouped: dict[str, list[list[tuple[float, float]]]] = {name: [] for name in CANONICAL_LAYERS}
    for entity in doc.modelspace():
        for target_layer, pts in _flatten_entity_to_polylines(entity, scale_to_mm, layer_colors):
            grouped[target_layer].append(pts)
    return grouped


def load_svg_polylines(path: Path) -> dict[str, list[list[tuple[float, float]]]]:
    doc = vp.read_multilayer_svg(str(path), quantization=0.05)
    grouped: dict[str, list[list[tuple[float, float]]]] = {name: [] for name in CANONICAL_LAYERS}

    # Gather all Y coords to flip Y upward (+Y up in CAD/DXF)
    all_y: list[float] = []
    for lc in doc.layers.values():
        for line in lc:
            all_y.extend(float(pt.imag) * MM_PER_PX for pt in line)
    max_y = max(all_y) if all_y else 0.0

    for lid, lc in doc.layers.items():
        name = lc.property("vp_name") or f"layer_{lid}"
        target_layer = classify_layer_name(str(name), None)
        for line in lc:
            pts = [(float(pt.real) * MM_PER_PX, max_y - float(pt.imag) * MM_PER_PX) for pt in line]
            if len(pts) >= 2:
                grouped[target_layer].append(pts)
    return grouped


def auto_classify_inner_outer(grouped: dict[str, list[list[tuple[float, float]]]]) -> dict[str, list[list[tuple[float, float]]]]:
    """Use Shapely containment on closed cut loops to separate inner holes vs outer contours."""
    cut_polys = grouped["LAYER_CUT_INNER"] + grouped["LAYER_CUT_OUTER"]
    if not cut_polys:
        return grouped

    closed_shapes: list[tuple[int, Polygon]] = []
    open_indices: set[int] = set()
    for idx, pts in enumerate(cut_polys):
        if len(pts) >= 4 and np.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 0.25:
            poly = Polygon(pts)
            if poly.is_valid and poly.area > 1e-4:
                closed_shapes.append((idx, poly))
                continue
        open_indices.add(idx)

    inner_indices: set[int] = set()
    for i, poly_i in closed_shapes:
        pt = poly_i.representative_point()
        containing = 0
        for j, poly_j in closed_shapes:
            if i != j and poly_j.area > poly_i.area and poly_j.contains(pt):
                containing += 1
        if containing % 2 == 1:
            inner_indices.add(i)

    new_inner: list[list[tuple[float, float]]] = []
    new_outer: list[list[tuple[float, float]]] = []
    for idx, pts in enumerate(cut_polys):
        if idx in inner_indices:
            new_inner.append(pts)
        else:
            new_outer.append(pts)

    grouped["LAYER_CUT_INNER"] = new_inner
    grouped["LAYER_CUT_OUTER"] = new_outer
    return grouped


def clean_with_vpype(
    grouped: dict[str, list[list[tuple[float, float]]]],
    dedup_tol: float,
    merge_tol: float,
) -> dict[str, list[list[tuple[float, float]]]]:
    doc = vp.Document()
    for layer_name in CANONICAL_LAYERS:
        lid = LAYER_TO_ID[layer_name]
        lines = grouped.get(layer_name, [])
        if not lines:
            continue
        lc = vp.LineCollection()
        for pts in lines:
            arr = np.array([complex(x * PX_PER_MM, y * PX_PER_MM) for x, y in pts], dtype=complex)
            if len(arr) >= 2:
                lc.append(arr)
        if len(lc) > 0:
            doc.add(lc, layer_id=lid)

    if doc.is_empty():
        return {name: [] for name in CANONICAL_LAYERS}

    # Deduplicate cut layers (3,4) and engrave/label layers (1,2) separately
    # Note: never pass -p to LoicGoulefert/deduplicate because its flag is inverted.
    cut_lids = [lid for lid in (3, 4) if lid in doc.layers and len(doc.layers[lid]) > 0]
    if cut_lids:
        layer_flags = " ".join(f"-l {lid}" for lid in cut_lids)
        doc = vpype_cli.execute(f"deduplicate -t {dedup_tol}mm {layer_flags}", document=doc)

    eng_lids = [lid for lid in (1, 2) if lid in doc.layers and len(doc.layers[lid]) > 0]
    if eng_lids:
        layer_flags = " ".join(f"-l {lid}" for lid in eng_lids)
        doc = vpype_cli.execute(f"deduplicate -t {min(dedup_tol, 0.02)}mm {layer_flags}", document=doc)

    doc = vpype_cli.execute(f"linemerge -t {merge_tol}mm linesort", document=doc)

    cleaned: dict[str, list[list[tuple[float, float]]]] = {name: [] for name in CANONICAL_LAYERS}
    for lid, lc in doc.layers.items():
        layer_name = ID_TO_LAYER.get(lid, "LAYER_CUT_OUTER")
        for line in lc:
            pts = [(round(float(pt.real) * MM_PER_PX, 4), round(float(pt.imag) * MM_PER_PX, 4)) for pt in line]
            if len(pts) >= 2:
                cleaned[layer_name].append(pts)
    return cleaned


def compute_bounds(grouped: dict[str, list[list[tuple[float, float]]]]) -> tuple[float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []
    for lines in grouped.values():
        for pts in lines:
            for x, y in pts:
                xs.append(x)
                ys.append(y)
    if not xs:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(xs), min(ys), max(xs), max(ys))


def shift_to_origin(grouped: dict[str, list[list[tuple[float, float]]]]) -> dict[str, list[list[tuple[float, float]]]]:
    min_x, min_y, _, _ = compute_bounds(grouped)
    if min_x == 0.0 and min_y == 0.0:
        return grouped
    shifted: dict[str, list[list[tuple[float, float]]]] = {}
    for layer_name, lines in grouped.items():
        shifted[layer_name] = [
            [(round(x - min_x, 4), round(y - min_y, 4)) for x, y in pts]
            for pts in lines
        ]
    return shifted


def write_rdworks_dxf(
    grouped: dict[str, list[list[tuple[float, float]]]],
    output_path: Path,
    machine_cfg: dict,
    dxf_version: str,
) -> list[str]:
    doc = ezdxf.new(dxf_version)
    doc.header["$INSUNITS"] = machine_cfg.get("dxf_insunits", 4)
    doc.header["$MEASUREMENT"] = machine_cfg.get("dxf_measurement", 1)

    for layer_name in CANONICAL_LAYERS:
        aci = int(machine_cfg["layers"][layer_name]["aci"])
        if layer_name in doc.layers:
            doc.layers.get(layer_name).color = aci
        else:
            doc.layers.add(layer_name, color=aci)

    msp = doc.modelspace()
    for layer_name in CANONICAL_LAYERS:
        for pts in grouped.get(layer_name, []):
            if len(pts) < 2:
                continue
            closed = np.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-3 and len(pts) >= 4
            clean_pts = pts[:-1] if closed else pts
            msp.add_lwpolyline(
                clean_pts,
                close=closed,
                dxfattribs={"layer": layer_name, "color": 256},
            )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(str(output_path))

    # Re-open and run ezdxf audit to guarantee structural integrity
    reloaded = ezdxf.readfile(str(output_path))
    auditor = reloaded.audit()
    return [str(err) for err in auditor.errors]


def render_2d_preview(
    grouped: dict[str, list[list[tuple[float, float]]]],
    preview_path: Path,
    machine_cfg: dict,
    width_mm: float,
    height_mm: float,
    bed_ok: bool,
    title_stem: str,
) -> None:
    fig, ax = plt.subplots(figsize=(11, 7.5), dpi=180)
    fig.patch.set_facecolor("#F8FAFC")
    ax.set_facecolor("#FFFFFF")

    legend_handles: list[Line2D] = []
    for layer_name in CANONICAL_LAYERS:
        spec = machine_cfg["layers"][layer_name]
        color = spec["hex"]
        lw = 1.4 if "CUT" in layer_name else 1.0
        lines = grouped.get(layer_name, [])
        for pts in lines:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            ax.plot(xs, ys, color=color, linewidth=lw, solid_capstyle="round")
        legend_handles.append(
            Line2D([0], [0], color=color, lw=2.0, label=f"{layer_name} (ACI {spec['aci']}): {len(lines)}")
        )

    ax.set_aspect("equal", adjustable="box")
    pad_x = max(width_mm * 0.06, 5.0)
    pad_y_bot = max(height_mm * 0.08, 5.0)
    pad_y_top = max(height_mm * 0.20, 14.0)
    min_x, min_y, max_x, max_y = compute_bounds(grouped)
    ax.set_xlim(min_x - pad_x, max_x + pad_x)
    ax.set_ylim(min_y - pad_y_bot, max_y + pad_y_top)
    ax.grid(True, linestyle="--", linewidth=0.5, color="#CBD5E1", alpha=0.8)
    ax.set_xlabel("X (mm)")
    ax.set_ylabel("Y (mm)")

    bed_w = machine_cfg["bed_width_mm"]
    bed_h = machine_cfg["bed_height_mm"]
    status = "PASS" if bed_ok else "OVERSIZE FAIL"
    ax.set_title(
        f"RDWorks 2D Preview: {title_stem}  |  {width_mm:.2f} x {height_mm:.2f} mm  |  "
        f"Bed {bed_w:.0f}x{bed_h:.0f} mm [{status}]",
        fontsize=11,
        fontweight="bold",
        color="#0F172A" if bed_ok else "#B91C1C",
        pad=26,
    )
    ax.legend(handles=legend_handles, loc="lower center", bbox_to_anchor=(0.5, 1.01), ncol=4, fontsize=8.0, framealpha=0.94)
    plt.tight_layout()

    preview_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(preview_path), dpi=180)
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean, validate, and export DXF/SVG for RDWorks.")
    parser.add_argument("input", type=str, help="Input .dxf or .svg file path.")
    parser.add_argument("-o", "--output", type=str, default=None, help="Output DXF path.")
    parser.add_argument("-p", "--preview", type=str, default=None, help="Output 2D PNG preview path.")
    parser.add_argument("--dxf-version", choices=("R2000", "R12"), default=None, help="DXF version (default R2000).")
    parser.add_argument("--dedup-tol", type=float, default=0.05, help="Duplicate line tolerance in mm.")
    parser.add_argument("--merge-tol", type=float, default=0.05, help="Line merge tolerance in mm.")
    parser.add_argument("--keep-origin", action="store_true", help="Do not shift min X/Y to (0, 0).")
    parser.add_argument("--auto-classify", action="store_true", help="Auto-classify inner holes vs outer cuts.")
    parser.add_argument("--bed-width", type=float, default=None, help="Override bed width in mm.")
    parser.add_argument("--bed-height", type=float, default=None, help="Override bed height in mm.")
    parser.add_argument("--allow-oversize", action="store_true", help="Warn instead of failing if design exceeds bed.")
    args = parser.parse_args()

    machine_cfg = load_machine_config()
    in_path = Path(args.input).resolve()
    if not in_path.exists():
        raise SystemExit(f"Input file not found: {in_path}")

    stem = in_path.stem.removesuffix("_raw")
    out_dxf = Path(args.output) if args.output else PROJECT_ROOT / "exports" / "dxf" / f"{stem}_rdworks.dxf"
    out_png = Path(args.preview) if args.preview else PROJECT_ROOT / "exports" / "previews" / f"{stem}_2d.png"
    dxf_version = args.dxf_version or machine_cfg.get("dxf_version", "R2000")
    bed_w = args.bed_width if args.bed_width is not None else float(machine_cfg["bed_width_mm"])
    bed_h = args.bed_height if args.bed_height is not None else float(machine_cfg["bed_height_mm"])

    ext = in_path.suffix.lower()
    if ext == ".dxf":
        raw_grouped = load_dxf_polylines(in_path)
    elif ext == ".svg":
        raw_grouped = load_svg_polylines(in_path)
    else:
        raise SystemExit(f"Unsupported input extension '{ext}'. Expected .dxf or .svg.")

    if args.auto_classify or ext == ".svg":
        raw_grouped = auto_classify_inner_outer(raw_grouped)

    input_counts = {k: len(v) for k, v in raw_grouped.items()}
    cleaned = clean_with_vpype(raw_grouped, dedup_tol=args.dedup_tol, merge_tol=args.merge_tol)
    if not args.keep_origin:
        cleaned = shift_to_origin(cleaned)

    min_x, min_y, max_x, max_y = compute_bounds(cleaned)
    width_mm = round(max_x - min_x, 3)
    height_mm = round(max_y - min_y, 3)
    bed_ok = (width_mm <= bed_w + 1e-6) and (height_mm <= bed_h + 1e-6)

    audit_errors = write_rdworks_dxf(cleaned, out_dxf, machine_cfg, dxf_version=dxf_version)
    render_2d_preview(cleaned, out_png, machine_cfg, width_mm, height_mm, bed_ok, title_stem=stem)

    cleaned_counts = {k: len(v) for k, v in cleaned.items()}
    report = {
        "input": str(in_path),
        "output_dxf": str(out_dxf.resolve()),
        "preview_png": str(out_png.resolve()),
        "dxf_version": dxf_version,
        "bounds_mm": {"min_x": round(min_x, 3), "min_y": round(min_y, 3), "width": width_mm, "height": height_mm},
        "bed_mm": {"width": bed_w, "height": bed_h, "fits_bed": bed_ok},
        "input_paths": input_counts,
        "cleaned_paths": cleaned_counts,
        "audit_errors": audit_errors,
    }
    print(json.dumps(report, indent=2))

    if audit_errors:
        print(f"ERROR: DXF audit reported {len(audit_errors)} issue(s).")
        return 1
    if not bed_ok and not args.allow_oversize:
        print(f"ERROR: Design {width_mm}x{height_mm}mm exceeds bed {bed_w}x{bed_h}mm.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
