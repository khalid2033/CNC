"""Build multi-material interactive CAD Assembly .blend + HQ renders in Blender 5.2 Cycles OPTIX.

Imports all 90 exact build123d STLs (both assembled and exploded sets) into toggleable
Outliner collections, applies real 2K PBR wood/felt/black-metal shaders from textures/,
renders 1920x1200 HQ inspection views, packs all textures, and saves:
    designs/smart_desk_v1/HEXOGROVE_v25_CAD_Assembly.blend

Usage:
    blender --background --factory-startup --python designs/smart_desk_v1/build_cad_blend.py -- --samples 128
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import bpy
from mathutils import Vector

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
BASE_DIR = Path(__file__).resolve().parent
STL_ASM_DIR = BASE_DIR / "stl" / "assembled"
STL_EXP_DIR = BASE_DIR / "stl" / "exploded"
TEX_DIR = BASE_DIR / "textures"
OUT_DIR = PROJECT_ROOT / "exports" / "previews"


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    cli = argv[argv.index("--") + 1 :] if "--" in argv else []
    p = argparse.ArgumentParser(description="Build interactive CAD Assembly .blend and HQ renders.")
    p.add_argument("--samples", type=int, default=128, help="Cycles samples (default 128).")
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
    sheen: float = 0.0,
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
    if sheen > 0.0 and "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = sheen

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


def make_matte_black() -> bpy.types.Material:
    mat = bpy.data.materials.new("CAD_MatteSatinBlack")
    nt = ensure_nodes(mat)
    bsdf = nt.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.055, 0.058, 0.064, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.36
        bsdf.inputs["Metallic"].default_value = 0.65
    return mat


def choose_material(part_name: str, mats: dict[str, bpy.types.Material]) -> bpy.types.Material:
    if part_name.startswith("WORKSHOP_"):
        return mats["walnut"]
    if part_name.startswith("FLT-"):
        return mats["felt"]
    if part_name.startswith(("SHF-DIV-", "TR-", "DRW-RAIL-")):
        return mats["black_satin"]
    if part_name.startswith(("SKN-TOP-", "SHF-TOP-", "SHF-LOWER-", "IPAD-")):
        return mats["walnut"]
    return mats["plywood"]


def import_stl_collection(stl_dir: Path, col_name: str, mats: dict[str, bpy.types.Material], prefix: str) -> bpy.types.Collection:
    col = bpy.data.collections.new(col_name)
    bpy.context.scene.collection.children.link(col)

    for stl_path in sorted(stl_dir.glob("*.stl")):
        before = set(bpy.data.objects)
        bpy.ops.wm.stl_import(filepath=str(stl_path))
        new_objs = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
        for obj in new_objs:
            part_id = stl_path.stem
            obj.name = f"{prefix}{part_id}"
            # Scale mm -> meters & center desk (X=0..1.600, Y=0..0.760) around origin (0, 0, Z)
            obj.scale = (0.001, 0.001, 0.001)
            obj.location = (-0.800, -0.380, 0.0)
            bpy.context.view_layer.objects.active = obj
            obj.select_set(True)
            bpy.ops.object.transform_apply(location=True, rotation=False, scale=True)
            obj.select_set(False)

            obj.data.materials.clear()
            obj.data.materials.append(choose_material(part_id, mats))
            for old_c in list(obj.users_collection):
                old_c.objects.unlink(obj)
            col.objects.link(obj)
    return col


def setup_studio(cam_col: bpy.types.Collection) -> dict[str, bpy.types.Object]:
    scene = bpy.context.scene
    # Cyclorama studio floor at Z = -0.0003
    bpy.ops.mesh.primitive_plane_add(size=14.0, location=(0.0, 0.0, -0.0003))
    floor = bpy.context.active_object
    floor.name = "CAD_StudioFloor"
    fmat = bpy.data.materials.new("CAD_FloorMat")
    ensure_nodes(fmat)
    bsdf = fmat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.80, 0.81, 0.83, 1.0)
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
        bg.inputs["Color"].default_value = (0.88, 0.90, 0.93, 1.0)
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

    add_area("KeyLight", (2.8, -2.5, 3.0), (0.0, 0.0, 0.45), 320.0, 2.4, (1.0, 0.96, 0.91))
    add_area("FillLight", (-2.8, -1.8, 2.0), (0.0, 0.0, 0.40), 140.0, 3.0, (0.88, 0.94, 1.0))
    add_area("RimLight", (-1.0, 3.0, 2.4), (0.0, 0.0, 0.45), 220.0, 2.0, (1.0, 1.0, 1.0))

    def add_cam_az_el(name: str, az_deg: float, el_deg: float, dist: float, target: tuple[float, float, float], lens: float = 55.0) -> bpy.types.Object:
        az = math.radians(az_deg)
        el = math.radians(el_deg)
        v = Vector((math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el))).normalized()
        cd = bpy.data.cameras.new(name)
        cd.lens = lens
        co = bpy.data.objects.new(name, cd)
        cam_col.objects.link(co)
        co.location = Vector(target) + v * dist
        co.rotation_euler = (Vector(target) - co.location).normalized().to_track_quat("-Z", "Y").to_euler()
        return co

    return {
        "front": add_cam_az_el("Cam_CAD_Front34", -48.0, 22.0, 2.45, (0.0, 0.0, 0.42), lens=55.0),
        "exploded": add_cam_az_el("Cam_CAD_Exploded", -42.0, 24.0, 2.85, (0.02, -0.02, 0.48), lens=50.0),
        "rear": add_cam_az_el("Cam_CAD_RearCableBay", 136.0, 20.0, 2.45, (0.0, 0.0, 0.42), lens=55.0),
        "top": add_cam_az_el("Cam_CAD_TopDown", -90.0, 88.0, 2.40, (0.0, 0.0, 0.74), lens=50.0),
    }


def configure_optix(samples: int, width: int, height: int) -> dict:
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
    scene.render.image_settings.color_depth = "8"
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"

    cp = bpy.context.preferences.addons["cycles"].preferences
    backend_used = None
    devs = []
    for backend in ("OPTIX", "CUDA"):
        try:
            cp.compute_device_type = backend
            cp.get_devices()
            devs = [d for d in cp.devices if d.type == backend]
            if devs:
                for d in cp.devices:
                    d.use = d.type == backend
                backend_used = backend
                break
        except Exception:
            continue
    scene.cycles.device = "GPU" if backend_used else "CPU"
    return {"backend": backend_used or "CPU", "devices": [d.name for d in devs]}


def main() -> int:
    t0 = time.perf_counter()
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    clear_scene()

    mats = {
        "walnut": make_tex_pbr("CAD_AmericanWalnut", "Wood051", "Wood051", (1.35, 1.35, 1.35), (0.56, 0.39, 0.25), 0.45, 0.26, 0.42, normal_strength=0.25, coat=0.12),
        "plywood": make_tex_pbr("CAD_NaturalPlywood", "Wood049", "Wood049", (1.45, 1.45, 1.45), (0.86, 0.68, 0.46), 0.28, 0.40, 0.56, normal_strength=0.22),
        "felt": make_tex_pbr("CAD_CharcoalFelt", "Fabric061", "Fabric061", (4.0, 4.0, 4.0), (0.14, 0.145, 0.155), 0.85, 0.86, 0.96, normal_strength=0.35, sheen=0.35),
        "black_satin": make_matte_black(),
    }

    asm_col = import_stl_collection(STL_ASM_DIR, "01_Assembled_CAD", mats, prefix="ASM_")
    exp_col = import_stl_collection(STL_EXP_DIR, "02_Exploded_CAD", mats, prefix="EXP_")

    cam_col = bpy.data.collections.new("03_Studio_Cameras")
    bpy.context.scene.collection.children.link(cam_col)
    cams = setup_studio(cam_col)
    gpu_info = configure_optix(args.samples, args.width, args.height)

    scene = bpy.context.scene

    # 1. Assembled Front 3/4 + Rear 3/4
    asm_col.hide_viewport = False
    asm_col.hide_render = False
    exp_col.hide_viewport = True
    exp_col.hide_render = True

    p_asm = OUT_DIR / "smart_desk_v25_cad_assembled_3d.png"
    scene.camera = cams["front"]
    scene.render.filepath = str(p_asm)
    bpy.ops.render.render(write_still=True)

    p_rear = OUT_DIR / "smart_desk_v25_cad_rear_3d.png"
    scene.camera = cams["rear"]
    scene.render.filepath = str(p_rear)
    bpy.ops.render.render(write_still=True)

    # 2. Exploded Assembly
    asm_col.hide_viewport = True
    asm_col.hide_render = True
    exp_col.hide_viewport = False
    exp_col.hide_render = False

    p_exp = OUT_DIR / "smart_desk_v25_cad_exploded_3d.png"
    scene.camera = cams["exploded"]
    scene.render.filepath = str(p_exp)
    bpy.ops.render.render(write_still=True)

    # Restore Assembled view as default on open & pack all 2K textures inside .blend
    asm_col.hide_viewport = False
    asm_col.hide_render = False
    exp_col.hide_viewport = True
    exp_col.hide_render = True
    scene.camera = cams["front"]

    bpy.ops.file.pack_all()
    blend_path = BASE_DIR / "HEXOGROVE_v25_CAD_Assembly.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

    elapsed = round(time.perf_counter() - t0, 2)
    print(
        "CAD_BLEND_RESULT:",
        json.dumps(
            {
                "gpu": gpu_info,
                "samples": args.samples,
                "resolution": f"{args.width}x{args.height}",
                "seconds": elapsed,
                "blend_file": str(blend_path),
                "assembled": str(p_asm),
                "exploded": str(p_exp),
                "rear": str(p_rear),
            }
        ),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
