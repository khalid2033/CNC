"""Render HEXOGROVE Room Companion Suite v1 in-situ alongside HEXOGROVE Smart Desk v2.5.

Reuses the exact room shell, lighting, materials, and HEXOGROVE Smart Desk v2.5 from
designs/smart_desk_v1/render_luxury_v2.py (without modifying it), imports all 88 build123d
STLs from designs/hexogrove_companions/stl/assembled/, places stylized hardware props
(headphones, SSDs, SD cards, laptop brick, notebook+pens, power strip), renders 3
1920x1200 OPTIX views, packs textures, and saves:
    designs/hexogrove_companions/HEXOGROVE_Room_With_Companions.blend

Usage:
    blender --background --factory-startup --python designs/hexogrove_companions/render_room_companions.py -- --samples 120
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Vector

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
BASE_DIR = Path(__file__).resolve().parent
STL_ASM_DIR = BASE_DIR / "stl" / "assembled"
OUT_DIR = PROJECT_ROOT / "exports" / "previews"

DESK_SCRIPT_DIR = PROJECT_ROOT / "designs" / "smart_desk_v1"
if str(DESK_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(DESK_SCRIPT_DIR))

import render_luxury_v2 as desk_scene  # noqa: E402


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    cli = argv[argv.index("--") + 1 :] if "--" in argv else []
    p = argparse.ArgumentParser(description="Render Room + HEXOGROVE Desk + Companions.")
    p.add_argument("--samples", type=int, default=120, help="Cycles samples (default 120).")
    p.add_argument("--width", type=int, default=1920, help="Render width px.")
    p.add_argument("--height", type=int, default=1200, help="Render height px.")
    return p.parse_args(cli)


def choose_companion_mat(part_id: str, mats: dict[str, bpy.types.Material]) -> bpy.types.Material:
    if part_id.startswith(("WO-BOARD", "WO-HP-ARM", "WO-SSD-SIDE", "WO-CARD-SIDE", "WO-BRICK-SIDE", "WO-BOOK-SIDE")):
        return mats["walnut"]
    if part_id.startswith(("FR-RIB", "FR-SLAT")):
        return mats["walnut"]
    if part_id.startswith(("FR-KEY", "WO-HP-FIN", "WO-BOOK-PEN", "UD-CLIP")):
        return mats["ply_honey"]
    return mats["walnut_shelf"]


def import_companion_subasm(
    subasm: str,
    col: bpy.types.Collection,
    mats: dict[str, bpy.types.Material],
    loc_m: tuple[float, float, float],
    rot_deg: tuple[float, float, float],
) -> bpy.types.Object:
    anchor = bpy.data.objects.new(f"Companion_{subasm}_Anchor", None)
    col.objects.link(anchor)
    anchor.location = Vector(loc_m)
    anchor.rotation_euler = Euler(tuple(math.radians(a) for a in rot_deg), "XYZ")

    stl_dir = STL_ASM_DIR / subasm
    for stl_path in sorted(stl_dir.glob("*.stl")):
        before = set(bpy.data.objects)
        bpy.ops.wm.stl_import(filepath=str(stl_path))
        new_objs = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
        for obj in new_objs:
            part_id = stl_path.stem
            obj.name = f"COMP_{part_id}"
            obj.scale = (0.001, 0.001, 0.001)
            bpy.context.view_layer.objects.active = obj
            obj.select_set(True)
            bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
            obj.select_set(False)

            obj.data.materials.clear()
            obj.data.materials.append(choose_companion_mat(part_id, mats))
            for old_c in list(obj.users_collection):
                old_c.objects.unlink(obj)
            col.objects.link(obj)
            obj.parent = anchor
    return anchor


def link_prop(obj: bpy.types.Object, col: bpy.types.Collection, parent: bpy.types.Object) -> bpy.types.Object:
    for old_c in list(obj.users_collection):
        old_c.objects.unlink(obj)
    col.objects.link(obj)
    obj.parent = parent
    return obj


def add_wall_organizer_props(wo_anchor: bpy.types.Object, col: bpy.types.Collection, mats: dict[str, bpy.types.Material]) -> None:
    """Add realistic stylized tech props seated cleanly in the 5 Wall Organizer holders."""
    # 1. Over-Ear Headphones cleanly arched over WO-HP-FIN-1..3 (X=-0.180, Y=0.054..0.098, saddle top Z=0.240)
    bm_hb = bmesh.new()
    cx_h, cy_h, cz_h = -0.180, 0.076, 0.186
    r_in, r_out, half_w = 0.055, 0.064, 0.015
    segs = 24
    rings_hb = []
    for i in range(segs + 1):
        ang = -0.52 * math.pi + 1.04 * math.pi * (i / segs)
        sn, cs = math.sin(ang), math.cos(ang)
        v0 = bm_hb.verts.new((cx_h + r_in * sn, cy_h - half_w, cz_h + r_in * cs))
        v1 = bm_hb.verts.new((cx_h + r_out * sn, cy_h - half_w, cz_h + r_out * cs))
        v2 = bm_hb.verts.new((cx_h + r_out * sn, cy_h + half_w, cz_h + r_out * cs))
        v3 = bm_hb.verts.new((cx_h + r_in * sn, cy_h + half_w, cz_h + r_in * cs))
        rings_hb.append((v0, v1, v2, v3))
    for i in range(segs):
        a0, a1, a2, a3 = rings_hb[i]
        b0, b1, b2, b3 = rings_hb[i + 1]
        bm_hb.faces.new((a0, a1, b1, b0))
        bm_hb.faces.new((a1, a2, b2, b1))
        bm_hb.faces.new((a2, a3, b3, b2))
        bm_hb.faces.new((a3, a0, b0, b3))
    bm_hb.faces.new(rings_hb[0][::-1])
    bm_hb.faces.new(rings_hb[-1])
    bmesh.ops.recalc_face_normals(bm_hb, faces=bm_hb.faces)
    hb_mesh = bpy.data.meshes.new("Prop_HP_HeadbandMesh")
    bm_hb.to_mesh(hb_mesh)
    bm_hb.free()
    hb_obj = bpy.data.objects.new("Prop_HP_Headband", hb_mesh)
    bpy.context.collection.objects.link(hb_obj)
    hb_obj.data.materials.append(mats["black_satin"])
    bev = hb_obj.modifiers.new("Bevel", "BEVEL")
    bev.width = 0.0025
    bev.segments = 2
    link_prop(hb_obj, col, wo_anchor)

    for tag, ex in (("L", -0.180 - 0.060), ("R", -0.180 + 0.060)):
        yoke = desk_scene.add_cyl(f"Prop_HP_Yoke_{tag}", (ex, cy_h, 0.160), 0.004, 0.056, (0, 0, 0), mats["lisen_alu"], verts=16)
        link_prop(yoke, col, wo_anchor)
        cup = desk_scene.add_cyl(f"Prop_HP_Cup_{tag}", (ex + (-0.003 if tag == "L" else 0.003), cy_h, 0.130), 0.038, 0.026, (0, 90, 0), mats["black_satin"], verts=28)
        link_prop(cup, col, wo_anchor)
        ring = desk_scene.add_cyl(f"Prop_HP_Trim_{tag}", (ex + (-0.017 if tag == "L" else 0.017), cy_h, 0.130), 0.025, 0.003, (0, 90, 0), mats["lisen_alu"], verts=28)
        link_prop(ring, col, wo_anchor)

    # 2. Twin External SSDs docked inside WO-SSD (X in [-0.236, -0.124], base top Z=0.356)
    ssd1 = desk_scene.add_box("Prop_SSD_Rear", -0.220, -0.140, 0.032, 0.052, 0.356, 0.456, mats["lisen_alu"], bevel=0.003)
    link_prop(ssd1, col, wo_anchor)
    ssd2 = desk_scene.add_box("Prop_SSD_Front", -0.214, -0.146, 0.070, 0.088, 0.356, 0.444, mats["pc_gunmetal"], bevel=0.003)
    link_prop(ssd2, col, wo_anchor)

    # 3. SD Cards, microSDs, and USB Drives in WO-CARD (X_c=0.060, Y_c=0.060, Z_bot=0.414 -> Z_top=0.434)
    for cx in (0.026, 0.060, 0.094):
        sd = desk_scene.add_box(f"Prop_SD_{cx:.3f}", cx - 0.012, cx + 0.012, 0.078, 0.0802, 0.414, 0.448, mats["black_satin"], bevel=0.0005)
        link_prop(sd, col, wo_anchor)
        lbl = desk_scene.add_box(f"Prop_SD_Lbl_{cx:.3f}", cx - 0.009, cx + 0.009, 0.0775, 0.0805, 0.436, 0.446, mats["aula_orange"])
        link_prop(lbl, col, wo_anchor)
    for cx in (0.026, 0.094):
        usb = desk_scene.add_box(f"Prop_USB_{cx:.3f}", cx - 0.006, cx + 0.006, 0.0455, 0.0505, 0.414, 0.458, mats["steel"], bevel=0.001)
        link_prop(usb, col, wo_anchor)

    # 4. Laptop Power Brick seated in WO-BRICK (X in [0.064, 0.176], base top Z=0.132)
    brick = desk_scene.add_box("Prop_LaptopBrick", 0.080, 0.160, 0.036, 0.072, 0.132, 0.232, mats["black_satin"], bevel=0.004)
    link_prop(brick, col, wo_anchor)

    # 5. Hardcover Notebook + 2 Brass/Black Pens in WO-BOOK (Z_base_top=0.578, Pen base Z=0.598)
    book = desk_scene.add_box("Prop_Notebook_Cover", -0.084, 0.084, 0.042, 0.066, 0.578, 0.798, mats["pc_gunmetal"], bevel=0.003)
    link_prop(book, col, wo_anchor)
    pages = desk_scene.add_box("Prop_Notebook_Pages", -0.080, 0.080, 0.045, 0.063, 0.582, 0.795, mats["ceramic"])
    link_prop(pages, col, wo_anchor)
    for pi, py in enumerate((0.040, 0.070), start=1):
        pen = desk_scene.add_cyl(f"Prop_Pen_{pi}", (0.146, py, 0.668), 0.005, 0.140, (0.0, 0.0, 0.0), mats["brass"] if pi == 1 else mats["black_satin"], verts=20)
        link_prop(pen, col, wo_anchor)


def add_underdesk_props(ud_anchor: bpy.types.Object, col: bpy.types.Collection, mats: dict[str, bpy.types.Material]) -> None:
    """Add surge protector & 2 power bricks nested cleanly inside the under-desk wood cradles."""
    strip = desk_scene.add_box("Prop_SurgeProtector", 1.340, 1.420, 0.276, 0.484, 0.585, 0.625, mats["black_satin"], bevel=0.004)
    link_prop(strip, col, ud_anchor)
    sw = desk_scene.add_box("Prop_SurgeSwitch", 1.368, 1.392, 0.285, 0.305, 0.623, 0.628, mats["pc_led"])
    link_prop(sw, col, ud_anchor)

    for bi, (y0, y1) in enumerate(((0.256, 0.358), (0.400, 0.502)), start=1):
        pb = desk_scene.add_box(f"Prop_UnderBrick_{bi}", 0.184, 0.256, y0, y1, 0.591, 0.628, mats["black_satin"], bevel=0.004)
        link_prop(pb, col, ud_anchor)


def main() -> int:
    t0 = time.perf_counter()
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    desk_scene.clear_scene()
    mats = desk_scene.build_materials()
    desk_scene.build_room_shell(mats)
    drawer_grp, chair_grp = desk_scene.build_luxury_desk_and_gear(mats)
    desk_scene.setup_atelier_lighting()
    gpu_info = desk_scene.configure_cycles_optix(args.samples, args.width, args.height)

    # Create room cameras matching render_luxury_v2 setup + companion showcase cams
    cam_hero = desk_scene.make_cam("Cam_01_HeroRoom", loc=(1.32, -0.26, 1.50), target=(2.48, 1.88, 0.94), lens=25.0)
    cam_wall = desk_scene.make_cam("Cam_02_WallOrganizerCloseup", loc=(2.02, 1.72, 1.44), target=(2.70, 2.74, 1.36), lens=34.0)
    cam_under = desk_scene.make_cam("Cam_03_UnderDeskFootrest", loc=(1.48, 1.56, 0.36), target=(2.72, 1.62, 0.44), lens=25.0)

    desk_scene.organize_collections_and_anim(drawer_grp)

    # Soft fill lights dedicated for clear wall-organizer & under-desk inspection
    light_col = bpy.data.collections.get("05_Lighting_Cameras") or bpy.context.scene.collection

    def add_spot_fill(name: str, loc: tuple[float, float, float], target: tuple[float, float, float], energy: float, size: float, col_rgb: tuple[float, float, float]) -> bpy.types.Object:
        ld = bpy.data.lights.new(name=name, type="AREA")
        ld.energy = energy
        ld.size = size
        ld.color = col_rgb
        lo = bpy.data.objects.new(name, ld)
        light_col.objects.link(lo)
        lo.location = Vector(loc)
        lo.rotation_euler = (Vector(target) - Vector(loc)).normalized().to_track_quat("-Z", "Y").to_euler()
        return lo

    add_spot_fill("WallOrganizerSoftFill", (2.35, 2.15, 1.92), (2.70, 2.78, 1.36), energy=14.0, size=0.85, col_rgb=(1.0, 0.95, 0.88))
    under_fill = add_spot_fill("UnderDeskInspectionFill", (1.85, 1.64, 0.36), (2.75, 1.64, 0.56), energy=22.0, size=0.90, col_rgb=(1.0, 0.94, 0.86))

    comp_col = bpy.data.collections.new("06_HEXOGROVE_Companions")
    bpy.context.scene.collection.children.link(comp_col)

    # 1. Side-Flank Wood Wall Organizer on North wall beside curtain
    wo_anchor = import_companion_subasm("wall_organizer", comp_col, mats, loc_m=(2.70, 2.80, 0.92), rot_deg=(0.0, 0.0, 180.0))
    add_wall_organizer_props(wo_anchor, comp_col, mats)

    # 2. All-Wood Under-Desk Cable & Power Grid aligned identically to HEXOGROVE v2.5 desk
    ud_anchor = import_companion_subasm("underdesk_grid", comp_col, mats, loc_m=(2.325, 2.420, 0.0), rot_deg=(0.0, 0.0, -90.0))
    add_underdesk_props(ud_anchor, comp_col, mats)

    # 3. Ergonomic All-Wood Rocking Footrest resting on CharcoalRug beneath desk
    import_companion_subasm("rocking_footrest", comp_col, mats, loc_m=(2.54, 1.64, 0.014), rot_deg=(0.0, 0.0, -90.0))

    scene = bpy.context.scene
    scene.frame_set(1)

    # Shot 1: Hero Room View (chair angled out of direct footrest/wall sightline)
    under_fill.data.energy = 6.0
    chair_grp.location = (1.68, 1.24, 0.0)
    chair_grp.rotation_euler = Euler((0.0, 0.0, math.radians(24.0)), "XYZ")
    scene.camera = cam_hero
    p_hero = OUT_DIR / "hexogrove_companions_room_hero.png"
    scene.render.filepath = str(p_hero)
    bpy.ops.render.render(write_still=True)

    # Shot 2: North-Wall Organizer Close-Up
    scene.camera = cam_wall
    p_wall = OUT_DIR / "hexogrove_companions_wall_closeup.png"
    scene.render.filepath = str(p_wall)
    bpy.ops.render.render(write_still=True)

    # Shot 3: Low-Angle Under-Desk Grid + Rocking Footrest View (chair parked aside)
    under_fill.data.energy = 24.0
    chair_grp.location = (1.25, 0.25, 0.0)
    chair_grp.rotation_euler = Euler((0.0, 0.0, math.radians(-35.0)), "XYZ")
    scene.camera = cam_under
    p_under = OUT_DIR / "hexogrove_companions_underdesk_footrest.png"
    scene.render.filepath = str(p_under)
    bpy.ops.render.render(write_still=True)

    # Restore clean Hero state & pack all PBR textures
    under_fill.data.energy = 6.0
    chair_grp.location = (1.68, 1.24, 0.0)
    chair_grp.rotation_euler = Euler((0.0, 0.0, math.radians(24.0)), "XYZ")
    scene.camera = cam_hero
    bpy.ops.file.pack_all()
    blend_path = BASE_DIR / "HEXOGROVE_Room_With_Companions.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

    print(
        "ROOM_COMPANIONS_RESULT:",
        json.dumps({
            "gpu": gpu_info,
            "samples": args.samples,
            "seconds": round(time.perf_counter() - t0, 2),
            "blend_file": str(blend_path),
            "room_hero": str(p_hero),
            "wall_closeup": str(p_wall),
            "underdesk_footrest": str(p_under),
        }),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
