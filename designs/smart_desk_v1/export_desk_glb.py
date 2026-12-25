"""Export the complete 90-part HEXOGROVE Smart Desk v2.5 STL assembly to multi-material GLB.

Reads assembled (or exploded) STL parts from designs/smart_desk_v1/stl/,
assigns 4 PBR materials matching build_cad_blend.py, preserves every part ID
as a named glTF node/geometry for interactive CAD Viewport inspection, and writes
a binary .glb file.

Usage:
    .venv\\Scripts\\python.exe designs\\smart_desk_v1\\export_desk_glb.py
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import trimesh
from trimesh.visual.material import PBRMaterial

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
BASE_DIR = Path(__file__).resolve().parent


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Export full HEXOGROVE v2.5 3D desk assembly to GLB.")
    p.add_argument(
        "--mode",
        choices=("assembled", "exploded"),
        default="assembled",
        help="STL source folder mode (default: assembled).",
    )
    p.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "exports" / "previews" / "smart_desk_v25_assembled.glb",
        help="Output .glb path.",
    )
    p.add_argument(
        "--up",
        choices=("y", "z"),
        default="y",
        help="Target up axis: 'y' (glTF standard, rotates -90 deg around X) or 'z' (raw CAD Z-up).",
    )
    p.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="Uniform scale factor applied after centering (1.0 = mm, 0.001 = meters).",
    )
    return p.parse_args()


def build_materials() -> dict[str, PBRMaterial]:
    return {
        "walnut": PBRMaterial(
            name="AmericanWalnut",
            baseColorFactor=[118, 78, 48, 255],
            roughnessFactor=0.40,
            metallicFactor=0.0,
            doubleSided=True,
        ),
        "felt": PBRMaterial(
            name="CharcoalWoolFelt",
            baseColorFactor=[44, 46, 50, 255],
            roughnessFactor=0.92,
            metallicFactor=0.0,
            doubleSided=True,
        ),
        "black_satin": PBRMaterial(
            name="MatteSatinBlack",
            baseColorFactor=[28, 30, 34, 255],
            roughnessFactor=0.35,
            metallicFactor=0.45,
            doubleSided=True,
        ),
        "plywood": PBRMaterial(
            name="NaturalPlywood",
            baseColorFactor=[210, 172, 122, 255],
            roughnessFactor=0.52,
            metallicFactor=0.0,
            doubleSided=True,
        ),
    }


def choose_material_key(part_name: str) -> str:
    if part_name.startswith("WORKSHOP_"):
        return "walnut"
    if part_name.startswith("FLT-"):
        return "felt"
    if part_name.startswith(("SHF-DIV-", "TR-", "DRW-RAIL-")):
        return "black_satin"
    if part_name.startswith(("SKN-TOP-", "SHF-TOP-", "SHF-LOWER-", "IPAD-")):
        return "walnut"
    return "plywood"


def build_transform(dx: float, dy: float, dz: float, scale: float, up_axis: str) -> np.ndarray:
    t_center = trimesh.transformations.translation_matrix([dx, dy, dz])
    t_scale = trimesh.transformations.scale_matrix(scale)
    xform = t_scale @ t_center
    if up_axis == "y":
        t_rot = trimesh.transformations.rotation_matrix(-math.pi / 2.0, [1.0, 0.0, 0.0])
        xform = t_rot @ xform
    return xform


def main() -> int:
    args = parse_args()
    stl_dir = BASE_DIR / "stl" / args.mode
    if not stl_dir.is_dir():
        raise FileNotFoundError(f"STL directory not found: {stl_dir}")

    stl_files = sorted(stl_dir.glob("*.stl"))
    if not stl_files:
        raise RuntimeError(f"No .stl files found in {stl_dir}")

    loaded: list[tuple[str, trimesh.Trimesh]] = []
    mins = []
    maxs = []
    for stl_path in stl_files:
        mesh = trimesh.load(str(stl_path), force="mesh")
        if not isinstance(mesh, trimesh.Trimesh) or len(mesh.faces) == 0:
            continue
        loaded.append((stl_path.stem, mesh))
        mins.append(mesh.bounds[0])
        maxs.append(mesh.bounds[1])

    global_min = np.min(mins, axis=0)
    global_max = np.max(maxs, axis=0)
    dx = -0.5 * float(global_min[0] + global_max[0])
    dy = -0.5 * float(global_min[1] + global_max[1])
    dz = -float(global_min[2])

    xform = build_transform(dx, dy, dz, args.scale, args.up)
    mats = build_materials()

    scene = trimesh.Scene()
    for part_id, mesh in loaded:
        mesh.apply_transform(xform)
        if not mesh.is_winding_consistent:
            trimesh.repair.fix_normals(mesh)
        mat = mats[choose_material_key(part_id)]
        mesh.visual = trimesh.visual.TextureVisuals(material=mat)
        scene.add_geometry(mesh, node_name=part_id, geom_name=part_id)

    out_path = args.output
    if not out_path.is_absolute():
        out_path = PROJECT_ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    scene.export(str(out_path))

    bounds = scene.bounds
    size_mb = round(out_path.stat().st_size / (1024 * 1024), 3)
    summary = {
        "mode": args.mode,
        "part_count": len(loaded),
        "size_mb": size_mb,
        "up_axis": args.up,
        "scale": args.scale,
        "bounds_min": [round(float(v), 2) for v in bounds[0]],
        "bounds_max": [round(float(v), 2) for v in bounds[1]],
        "extents": [round(float(v), 2) for v in (bounds[1] - bounds[0])],
        "output_path": str(out_path),
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
