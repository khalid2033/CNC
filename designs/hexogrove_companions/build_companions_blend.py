"""Build multi-material studio CAD Assembly .blend + HQ renders in Blender 5.2 Cycles OPTIX.

Imports all 88 exact build123d STLs (assembled and exploded) for HEXOGROVE Room Companions v1
(Wall Organizer, Under-Desk Grid, Rocking Footrest) with 2K PBR Walnut/Birch wood shaders
(ZERO wool felt), renders 3 inspection views (1920x1200), packs textures, and saves:
    designs/hexogrove_companions/HEXOGROVE_Companions_CAD.blend

Usage:
    blender --background --factory-startup --python designs/hexogrove_companions/build_companions_blend.py -- --samples 112
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import bpy
from mathutils import Euler, Vector

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
BASE_DIR = Path(__file__).resolve().parent
STL_ASM_DIR = BASE_DIR / "stl" / "assembled"
STL_EXP_DIR = BASE_DIR / "stl" / "exploded"
TEX_DIR = PROJECT_ROOT / "designs" / "smart_desk_v1" / "textures"
OUT_DIR = PROJECT_ROOT / "exports" / "previews"


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    cli = argv[argv.index("--") + 1 :] if "--" in argv else []
    p = argparse.ArgumentParser(description="Build interactive Companions CAD .blend and studio renders.")
    p.add_argument("--samples", type=int, default=112, help="Cycles samples (default 112).")
    p.add_argument("--width", type=int, default=1920, help="Render width px.")
    p.add_argument("--height", type=int, default=1200, help="Render height px.")
    return p.parse_args(cli)


def ensure_nodes(mat: bpy.types.Material):
    if mat.node_tree is None:
        mat.use_nodes = True
    return mat.node_tree


def load_img(path: Path, colorspace: str = "sRGB") -> bpy.types.Image:
    img = bpy.data.images.load(str(path), check_existing=True)
    img.colorspace_settings.name = colorspace
    return img


def clear_scene() -> None:
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for grp in (bpy.data.meshes, bpy.data.materials, bpy.data.lights, bpy.data.cameras, bpy.data.images, bpy.data.collections):
        for blk in list(grp):
            if blk.users == 0:
                grp.remove(blk)


def make_tex_pbr(
    name: str,
    folder: str,
    prefix: str,
    box_scale: tuple[float, float, float],
    tint: tuple[float, float, float],
    tint_fac: float,
    rough_min: float,
    rough_max: float,
    normal_strength: float = 0.25,
    coat: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    nt = ensure_nodes(mat)
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.34
    if coat > 0.0 and "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.24

    tc = nodes.new("ShaderNodeTexCoord")
    mp = nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = box_scale
    links.new(tc.outputs["Object"], mp.inputs["Vector"])

    tex_c = nodes.new("ShaderNodeTexImage")
    tex_c.image = load_img(TEX_DIR / folder / f"{prefix}_2K-JPG_Color.jpg", "sRGB")
    tex_c.projection = "BOX"
    tex_c.projection_blend = 0.25
    links.new(mp.outputs["Vector"], tex_c.inputs["Vector"])

    mix = nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.inputs["Factor"].default_value = tint_fac
    mix.inputs[7].default_value = (*tint, 1.0)
    links.new(tex_c.outputs["Color"], mix.inputs[6])
    links.new(mix.outputs[2], bsdf.inputs["Base Color"])

    tex_r = nodes.new("ShaderNodeTexImage")
    tex_r.image = load_img(TEX_DIR / folder / f"{prefix}_2K-JPG_Roughness.jpg", "Non-Color")
    tex_r.projection = "BOX"
    tex_r.projection_blend = 0.25
    links.new(mp.outputs["Vector"], tex_r.inputs["Vector"])

    mr = nodes.new("ShaderNodeMapRange")
    mr.inputs["To Min"].default_value = rough_min
    mr.inputs["To Max"].default_value = rough_max
    links.new(tex_r.outputs["Color"], mr.inputs["Value"])
    links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])

    nrm_p = TEX_DIR / folder / f"{prefix}_2K-JPG_NormalGL.jpg"
    if nrm_p.exists() and normal_strength > 0.0:
        tex_n = nodes.new("ShaderNodeTexImage")
        tex_n.image = load_img(nrm_p, "Non-Color")
        tex_n.projection = "BOX"
        tex_n.projection_blend = 0.25
        nm = nodes.new("ShaderNodeNormalMap")
        nm.inputs["Strength"].default_value = normal_strength
        links.new(mp.outputs["Vector"], tex_n.inputs["Vector"])
        links.new(tex_n.outputs["Color"], nm.inputs["Color"])
        links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])

    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def choose_material(part_id: str, mats: dict[str, bpy.types.Material]) -> bpy.types.Material:
    if part_id.startswith(("WO-BOARD", "WO-HP-ARM", "WO-SSD-SIDE", "WO-CARD-SIDE", "WO-BRICK-SIDE", "WO-BOOK-SIDE")):
        return mats["walnut_dark"]
    if part_id.startswith(("FR-RIB", "FR-SLAT")):
        return mats["walnut_dark"]
    if part_id.startswith(("FR-KEY", "WO-HP-FIN", "WO-BOOK-PEN", "UD-CLIP")):
        return mats["ply_contrast"]
    return mats["walnut_warm"]


def import_subasm_group(
    stl_dir: Path,
    col: bpy.types.Collection,
    mats: dict[str, bpy.types.Material],
    prefix: str,
    local_offset_m: tuple[float, float, float],
    world_loc_m: tuple[float, float, float],
    world_rot_deg: tuple[float, float, float],
) -> None:
    anchor = bpy.data.objects.new(f"{prefix}Anchor", None)
    col.objects.link(anchor)
    anchor.location = Vector(world_loc_m)
    anchor.rotation_euler = Euler(tuple(math.radians(a) for a in world_rot_deg), "XYZ")

    for stl_path in sorted(stl_dir.glob("*.stl")):
        before = set(bpy.data.objects)
        bpy.ops.wm.stl_import(filepath=str(stl_path))
        new_objs = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
        for obj in new_objs:
            part_id = stl_path.stem
            obj.name = f"{prefix}{part_id}"
            obj.scale = (0.001, 0.001, 0.001)
            obj.location = Vector(local_offset_m)
            bpy.context.view_layer.objects.active = obj
            obj.select_set(True)
            bpy.ops.object.transform_apply(location=True, rotation=False, scale=True)
            obj.select_set(False)

            obj.data.materials.clear()
            obj.data.materials.append(choose_material(part_id, mats))
            for old_c in list(obj.users_collection):
                old_c.objects.unlink(obj)
            col.objects.link(obj)
            obj.parent = anchor


def import_state_collection(base_dir: Path, col_name: str, mats: dict[str, bpy.types.Material], prefix: str) -> bpy.types.Collection:
    col = bpy.data.collections.new(col_name)
    bpy.context.scene.collection.children.link(col)

    # 1. Wall Organizer upright on Left facing front (-Y) toward camera
    import_subasm_group(
        base_dir / "wall_organizer",
        col,
        mats,
        f"{prefix}WO_",
        local_offset_m=(0.0, -0.016, 0.0),
        world_loc_m=(-0.62, 0.22, 0.0),
        world_rot_deg=(0.0, 0.0, 196.0),
    )

    # 2. Rocking Footrest front-center on studio floor (clear gap from Under-Desk Grid)
    import_subasm_group(
        base_dir / "rocking_footrest",
        col,
        mats,
        f"{prefix}FR_",
        local_offset_m=(0.0, 0.0, 0.0),
        world_loc_m=(-0.06, -0.44, 0.0),
        world_rot_deg=(0.0, 0.0, -24.0),
    )

    # 3. Under-Desk Grid inverted on Right so slots, spacers & hanging cradles are 100% legible
    import_subasm_group(
        base_dir / "underdesk_grid",
        col,
        mats,
        f"{prefix}UD_",
        local_offset_m=(-0.800, -0.380, -0.708),
        world_loc_m=(0.94, 0.20, 0.0),
        world_rot_deg=(180.0, 0.0, 38.0),
    )
    return col


def setup_studio(cam_col: bpy.types.Collection) -> dict[str, bpy.types.Object]:
    scene = bpy.context.scene
    bpy.ops.mesh.primitive_plane_add(size=14.0, location=(0.0, 0.0, -0.0003))
    floor = bpy.context.active_object
    floor.name = "CAD_StudioFloor"
    fmat = bpy.data.materials.new("CAD_FloorMat")
    ensure_nodes(fmat)
    bsdf = fmat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.82, 0.82, 0.83, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.90
    floor.data.materials.append(fmat)
    for c in list(floor.users_collection):
        c.objects.unlink(floor)
    cam_col.objects.link(floor)

    world = bpy.data.worlds.new("CAD_StudioWorld")
    scene.world = world
    ensure_nodes(world)
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.90, 0.91, 0.94, 1.0)
        bg.inputs["Strength"].default_value = 0.28

    def add_area(name: str, loc: tuple[float, float, float], target: tuple[float, float, float], energy: float, size: float, col: tuple[float, float, float]) -> None:
        ld = bpy.data.lights.new(name=name, type="AREA")
        ld.energy = energy
        ld.size = size
        ld.color = col
        lo = bpy.data.objects.new(name, ld)
        cam_col.objects.link(lo)
        lo.location = Vector(loc)
        lo.rotation_euler = (Vector(target) - Vector(loc)).normalized().to_track_quat("-Z", "Y").to_euler()

    add_area("KeyLight", (2.6, -2.8, 2.9), (0.05, 0.0, 0.35), 340.0, 2.4, (1.0, 0.96, 0.91))
    add_area("FillLight", (-2.6, -2.0, 2.0), (0.05, 0.0, 0.35), 160.0, 3.0, (0.88, 0.94, 1.0))
    add_area("RimLight", (-0.6, 3.0, 2.4), (0.05, 0.0, 0.35), 240.0, 2.2, (1.0, 1.0, 1.0))

    def make_cam(name: str, loc: tuple[float, float, float], target: tuple[float, float, float], lens: float) -> bpy.types.Object:
        cd = bpy.data.cameras.new(name)
        cd.lens = lens
        co = bpy.data.objects.new(name, cd)
        cam_col.objects.link(co)
        co.location = Vector(loc)
        co.rotation_euler = (Vector(target) - co.location).normalized().to_track_quat("-Z", "Y").to_euler()
        return co

    return {
        "hero": make_cam("Cam_Studio_Hero", (0.28, -2.70, 1.42), (0.14, 0.04, 0.34), lens=35.0),
        "exploded": make_cam("Cam_Studio_Exploded", (0.30, -3.05, 1.58), (0.14, 0.04, 0.36), lens=33.0),
        "footrest": make_cam("Cam_Footrest_Closeup", (0.30, -1.04, 0.28), (-0.06, -0.44, 0.06), lens=46.0),
    }


def configure_cycles_optix(samples: int, width: int, height: int) -> dict:
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    try:
        scene.cycles.denoiser = "OPENIMAGEDENOISE"
    except Exception:
        pass
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.view_settings.exposure = 0.05

    cp = bpy.context.preferences.addons["cycles"].preferences
    backend_used = None
    devs = []
    for backend in ("OPTIX", "CUDA"):
        try:
            cp.compute_device_type = backend
            cp.get_devices()
            matching = [d for d in cp.devices if d.type == backend]
            if matching:
                for d in cp.devices:
                    d.use = d.type == backend
                backend_used = backend
                devs = [f"{d.name} ({d.type})" for d in matching]
                break
        except Exception:
            continue
    scene.cycles.device = "GPU" if backend_used else "CPU"
    return {"backend": backend_used or "CPU", "devices": devs}


def set_collection_visible(col: bpy.types.Collection, visible: bool) -> None:
    col.hide_render = not visible
    col.hide_viewport = not visible


def main() -> int:
    t0 = time.perf_counter()
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    clear_scene()

    mats = {
        "walnut_dark": make_tex_pbr("CAD_AmericanWalnut", "Wood051", "Wood051", (1.4, 1.4, 1.4), (0.54, 0.37, 0.24), 0.45, 0.26, 0.42, 0.28, coat=0.14),
        "walnut_warm": make_tex_pbr("CAD_WarmWalnut", "Wood049", "Wood049", (1.6, 1.6, 1.6), (0.64, 0.45, 0.29), 0.42, 0.34, 0.50, 0.26),
        "ply_contrast": make_tex_pbr("CAD_HoneyBirch", "Wood049", "Wood049", (1.8, 1.8, 1.8), (0.85, 0.68, 0.48), 0.26, 0.38, 0.54, 0.22),
    }

    col_asm = import_state_collection(STL_ASM_DIR, "01_Assembled", mats, "ASM_")
    col_exp = import_state_collection(STL_EXP_DIR, "02_Exploded", mats, "EXP_")

    cam_col = bpy.data.collections.new("03_Studio_Lights_Cameras")
    bpy.context.scene.collection.children.link(cam_col)
    cams = setup_studio(cam_col)
    gpu_info = configure_cycles_optix(args.samples, args.width, args.height)
    scene = bpy.context.scene

    # 1. Assembled Hero Studio
    set_collection_visible(col_asm, True)
    set_collection_visible(col_exp, False)
    scene.camera = cams["hero"]
    p_asm = OUT_DIR / "hexogrove_companions_cad_assembled_3d.png"
    scene.render.filepath = str(p_asm)
    bpy.ops.render.render(write_still=True)

    # 2. Footrest Close-Up
    scene.camera = cams["footrest"]
    p_foot = OUT_DIR / "hexogrove_companions_footrest_closeup_3d.png"
    scene.render.filepath = str(p_foot)
    bpy.ops.render.render(write_still=True)

    # 3. Exploded Studio
    set_collection_visible(col_asm, False)
    set_collection_visible(col_exp, True)
    scene.camera = cams["exploded"]
    p_exp = OUT_DIR / "hexogrove_companions_cad_exploded_3d.png"
    scene.render.filepath = str(p_exp)
    bpy.ops.render.render(write_still=True)

    # Restore assembled visibility & pack textures
    set_collection_visible(col_asm, True)
    set_collection_visible(col_exp, False)
    scene.camera = cams["hero"]
    bpy.ops.file.pack_all()
    blend_path = BASE_DIR / "HEXOGROVE_Companions_CAD.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

    print(
        "COMPANIONS_CAD_BLEND_RESULT:",
        json.dumps({
            "gpu": gpu_info,
            "samples": args.samples,
            "seconds": round(time.perf_counter() - t0, 2),
            "blend_file": str(blend_path),
            "assembled": str(p_asm),
            "exploded": str(p_exp),
            "footrest": str(p_foot),
        }),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
