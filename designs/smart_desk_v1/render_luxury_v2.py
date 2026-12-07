"""Headless Blender 5.2 Cycles OPTIX renderer for HEXOGROVE v2.5 (Sculpted Wing-Blade + Exact Hardware).

Models:
  - 1600x760x32mm R42mm 45-deg Shark-Nose Knife-Edge American Walnut slab
  - Recessed beveled apron + 4 sculpted Wing-Blade splayed solid Zan legs (from user photos)
  - AULA A200 Pro 2.1 Speakers (subwoofer housed in dedicated under-shelf bay + 2 shelf satellites)
  - Lisen 2E590 360-deg Rotating Aluminum Laptop Stand on left flat wing + open 14" laptop
  - Cooler Master TD500 MAX on flush right zone + 34" Curved Monitor + iPad + Trapezoidal Drawer

Usage:
    blender --background --factory-startup --python designs/smart_desk_v1/render_luxury_v2.py -- --samples 100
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
TEX_DIR = Path(__file__).resolve().parent / "textures"
OUT_DIR = PROJECT_ROOT / "exports" / "previews"


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    cli = argv[argv.index("--") + 1 :] if "--" in argv else []
    p = argparse.ArgumentParser(description="Render HEXOGROVE v2.5 Luxury Desk.")
    p.add_argument("--samples", type=int, default=160, help="Cycles samples (default 160).")
    p.add_argument("--width", type=int, default=1920, help="Render width px.")
    p.add_argument("--height", type=int, default=1200, help="Render height px.")
    return p.parse_args(cli)


def clear_scene() -> None:
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for grp in (bpy.data.meshes, bpy.data.materials, bpy.data.lights, bpy.data.cameras, bpy.data.images):
        for blk in list(grp):
            if blk.users == 0:
                grp.remove(blk)


def ensure_nodes(mat: bpy.types.Material):
    if mat.node_tree is None:
        mat.use_nodes = True
    return mat.node_tree


def load_img(path: Path, colorspace: str = "sRGB") -> bpy.types.Image:
    img = bpy.data.images.load(str(path), check_existing=True)
    img.colorspace_settings.name = colorspace
    return img


def make_image_pbr(
    name: str,
    folder: str,
    prefix: str,
    box_scale: tuple[float, float, float] = (1.0, 1.0, 1.0),
    rot_deg: tuple[float, float, float] = (0.0, 0.0, 0.0),
    tint: tuple[float, float, float] | None = None,
    tint_fac: float = 0.0,
    rough_min: float = 0.25,
    rough_max: float = 0.65,
    normal_strength: float = 0.35,
    specular: float = 0.35,
    sheen: float = 0.0,
    coat_weight: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    nt = ensure_nodes(mat)
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = specular
    if sheen > 0.0 and "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = sheen
    if coat_weight > 0.0 and "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat_weight
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.24

    tc = nodes.new("ShaderNodeTexCoord")
    mp = nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = box_scale
    mp.inputs["Rotation"].default_value = tuple(math.radians(a) for a in rot_deg)
    links.new(tc.outputs["Object"], mp.inputs["Vector"])

    col_path = TEX_DIR / folder / f"{prefix}_2K-JPG_Color.jpg"
    tex_col = nodes.new("ShaderNodeTexImage")
    tex_col.image = load_img(col_path, "sRGB")
    tex_col.projection = "BOX"
    tex_col.projection_blend = 0.25
    links.new(mp.outputs["Vector"], tex_col.inputs["Vector"])

    if tint is not None and tint_fac > 0.0:
        mix = nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        mix.inputs["Factor"].default_value = tint_fac
        mix.inputs[7].default_value = (*tint, 1.0)
        links.new(tex_col.outputs["Color"], mix.inputs[6])
        links.new(mix.outputs[2], bsdf.inputs["Base Color"])
    else:
        links.new(tex_col.outputs["Color"], bsdf.inputs["Base Color"])

    rgh_path = TEX_DIR / folder / f"{prefix}_2K-JPG_Roughness.jpg"
    tex_rgh = nodes.new("ShaderNodeTexImage")
    tex_rgh.image = load_img(rgh_path, "Non-Color")
    tex_rgh.projection = "BOX"
    tex_rgh.projection_blend = 0.25
    links.new(mp.outputs["Vector"], tex_rgh.inputs["Vector"])

    mr = nodes.new("ShaderNodeMapRange")
    mr.inputs["To Min"].default_value = rough_min
    mr.inputs["To Max"].default_value = rough_max
    links.new(tex_rgh.outputs["Color"], mr.inputs["Value"])
    links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])

    nrm_path = TEX_DIR / folder / f"{prefix}_2K-JPG_NormalGL.jpg"
    if nrm_path.exists() and normal_strength > 0.0:
        tex_nrm = nodes.new("ShaderNodeTexImage")
        tex_nrm.image = load_img(nrm_path, "Non-Color")
        tex_nrm.projection = "BOX"
        tex_nrm.projection_blend = 0.25
        nrm_map = nodes.new("ShaderNodeNormalMap")
        nrm_map.inputs["Strength"].default_value = normal_strength
        links.new(mp.outputs["Vector"], tex_nrm.inputs["Vector"])
        links.new(tex_nrm.outputs["Color"], nrm_map.inputs["Color"])
        links.new(nrm_map.outputs["Normal"], bsdf.inputs["Normal"])

    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_pbr(
    name: str,
    color: tuple[float, float, float],
    roughness: float = 0.5,
    metallic: float = 0.0,
    specular: float = 0.35,
    sheen: float = 0.0,
    noise_scale: float = 0.0,
    bump_strength: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    nt = ensure_nodes(mat)
    nodes = nt.nodes
    links = nt.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = specular
    if sheen > 0.0 and "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = sheen

    if noise_scale > 0.0 and bump_strength > 0.0:
        tc = nodes.new("ShaderNodeTexCoord")
        noise = nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = noise_scale
        noise.inputs["Detail"].default_value = 6.0
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = bump_strength
        bump.inputs["Distance"].default_value = 0.002
        links.new(tc.outputs["Object"], noise.inputs["Vector"])
        links.new(noise.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_screen_mat(name: str, img_name: str, strength: float = 1.6) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    nt = ensure_nodes(mat)
    nodes = nt.nodes
    links = nt.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (0.04, 0.04, 0.05, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.14
    if "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Strength"].default_value = strength
    tc = nodes.new("ShaderNodeTexCoord")
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = load_img(TEX_DIR / img_name, "sRGB")
    tex.extension = "CLIP"
    links.new(tc.outputs["UV"], tex.inputs["Vector"])
    if "Emission Color" in bsdf.inputs:
        links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
    links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_glass(name: str) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    nt = ensure_nodes(mat)
    nodes = nt.nodes
    links = nt.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (0.76, 0.80, 0.84, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.03
    bsdf.inputs["IOR"].default_value = 1.52
    if "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = 0.90
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_emission(name: str, color: tuple[float, float, float], strength: float) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    nt = ensure_nodes(mat)
    nodes = nt.nodes
    links = nt.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    em = nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (*color, 1.0)
    em.inputs["Strength"].default_value = strength
    links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def build_materials() -> dict[str, bpy.types.Material]:
    return {
        "wall": make_pbr("WallMatte", (0.83, 0.81, 0.77), roughness=0.88, noise_scale=30.0, bump_strength=0.015),
        "floor_tile": make_pbr("FloorTile", (0.56, 0.50, 0.42), roughness=0.34, noise_scale=8.0, bump_strength=0.025),
        "rug": make_image_pbr("ShaggyRug", "Carpet016", "Carpet016", box_scale=(2.2, 2.2, 2.2), tint=(0.14, 0.145, 0.155), tint_fac=0.88, rough_min=0.86, rough_max=0.98, normal_strength=0.65, sheen=0.45),
        "marble_black": make_pbr("BlackMarbleBaseboard", (0.055, 0.058, 0.064), roughness=0.22),
        "white_furniture": make_pbr("WhiteFurniture", (0.86, 0.85, 0.83), roughness=0.45),
        "bed_blue": make_pbr("BedSheetBlue", (0.18, 0.54, 0.74), roughness=0.88, sheen=0.25),
        "curtain": make_pbr("VelvetCurtain", (0.13, 0.14, 0.16), roughness=0.86, sheen=0.60),
        "walnut": make_image_pbr("AmericanWalnut", "Wood051", "Wood051", box_scale=(1.35, 1.35, 1.35), tint=(0.56, 0.39, 0.25), tint_fac=0.45, rough_min=0.26, rough_max=0.42, normal_strength=0.28, specular=0.35, coat_weight=0.14),
        "walnut_shelf": make_image_pbr("WalnutShelf", "Wood051", "Wood051", box_scale=(1.6, 1.6, 1.6), tint=(0.52, 0.36, 0.23), tint_fac=0.48, rough_min=0.26, rough_max=0.40, normal_strength=0.25, specular=0.35, coat_weight=0.14),
        "slat_oak": make_image_pbr("AcousticSlatOak", "Wood049", "Wood049", box_scale=(1.5, 1.5, 1.5), rot_deg=(0, 90, 0), tint=(0.76, 0.56, 0.36), tint_fac=0.35, rough_min=0.38, rough_max=0.58, normal_strength=0.30),
        "ply_honey": make_image_pbr("HoneyStairs", "Wood049", "Wood049", box_scale=(1.4, 1.4, 1.4), tint=(0.82, 0.62, 0.40), tint_fac=0.30, rough_min=0.40, rough_max=0.55, normal_strength=0.22),
        "felt": make_image_pbr("CharcoalWoolFelt", "Fabric061", "Fabric061", box_scale=(4.0, 4.0, 4.0), tint=(0.13, 0.138, 0.148), tint_fac=0.85, rough_min=0.86, rough_max=0.96, normal_strength=0.40, sheen=0.35),
        "black_satin": make_pbr("MatteSatinBlack", (0.06, 0.063, 0.070), roughness=0.34, metallic=0.72),
        "pc_gunmetal": make_pbr("TD500Gunmetal", (0.075, 0.080, 0.090), roughness=0.38, metallic=0.78),
        "aula_silver": make_pbr("AulaMetallicSilver", (0.34, 0.36, 0.39), roughness=0.28, metallic=0.82),
        "aula_orange": make_pbr("AulaOrangeCone", (0.90, 0.32, 0.06), roughness=0.36, metallic=0.15),
        "lisen_alu": make_pbr("LisenAnodizedSilver", (0.72, 0.74, 0.77), roughness=0.26, metallic=0.90),
        "silicone_grey": make_pbr("SiliconeLightGrey", (0.58, 0.60, 0.62), roughness=0.72),
        "steel": make_pbr("AnodizedSilver", (0.68, 0.70, 0.73), roughness=0.28, metallic=0.92),
        "brass": make_pbr("BrushedBrass", (0.80, 0.58, 0.27), roughness=0.26, metallic=0.92),
        "ceramic": make_pbr("CeramicWarm", (0.84, 0.80, 0.74), roughness=0.32),
        "pc_glass": make_glass("TD500TemperedGlass"),
        "screen_uw": make_screen_mat("UltrawideScreenUI", "screen_ultrawide.png", strength=1.55),
        "screen_ipad": make_screen_mat("iPadScreenUI", "screen_ipad.png", strength=1.35),
        "wled_warm": make_emission("WLED2700K", (1.0, 0.65, 0.28), 16.0),
        "pc_led": make_emission("PCAmberGlow", (1.0, 0.55, 0.18), 5.0),
    }


def add_box(name: str, x0: float, x1: float, y0: float, y1: float, z0: float, z1: float, mat: bpy.types.Material, bevel: float = 0.0, parent: bpy.types.Object | None = None) -> bpy.types.Object:
    cx, cy, cz = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)
    sx, sy, sz = x1 - x0, y1 - y0, z1 - z0
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(cx, cy, cz))
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = (sx, sy, sz)
    bpy.ops.object.transform_apply(scale=True)
    obj.data.materials.append(mat)
    if bevel > 0.0:
        mod = obj.modifiers.new("Bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 3
    if parent is not None:
        obj.parent = parent
    return obj


def add_cyl(name: str, loc: tuple[float, float, float], radius: float, depth: float, rot_deg: tuple[float, float, float], mat: bpy.types.Material, verts: int = 32, parent: bpy.types.Object | None = None) -> bpy.types.Object:
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=radius, depth=depth, location=loc, rotation=tuple(math.radians(a) for a in rot_deg))
    obj = bpy.context.active_object
    obj.name = name
    obj.data.materials.append(mat)
    if parent is not None:
        obj.parent = parent
    return obj


def rounded_rect_pts(x0: float, x1: float, y0: float, y1: float, r: float, segs: int = 10) -> list[tuple[float, float]]:
    r = min(r, 0.45 * (x1 - x0), 0.45 * (y1 - y0))
    corners = [
        (x1 - r, y1 - r, 0.0, 0.5 * math.pi),
        (x0 + r, y1 - r, 0.5 * math.pi, math.pi),
        (x0 + r, y0 + r, math.pi, 1.5 * math.pi),
        (x1 - r, y0 + r, 1.5 * math.pi, 2.0 * math.pi),
    ]
    pts: list[tuple[float, float]] = []
    for cx, cy, a0, a1 in corners:
        for i in range(segs + 1):
            ang = a0 + (a1 - a0) * (i / segs)
            pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


def create_knife_edge_slab(
    name: str,
    x0: float,
    x1: float,
    y0: float,
    y1: float,
    z_bot: float,
    z_top: float,
    r_outer: float,
    lip_h: float,
    taper_in: float,
    mat: bpy.types.Material,
    bevel_w: float = 0.0014,
    parent: bpy.types.Object | None = None,
) -> bpy.types.Object:
    """Create a sculpted rounded-corner slab with 45-deg shark-nose underside chamfer."""
    top_pts = rounded_rect_pts(x0, x1, y0, y1, r_outer, segs=12)
    r_in = max(0.004, r_outer - taper_in)
    bot_pts = rounded_rect_pts(x0 + taper_in, x1 - taper_in, y0 + taper_in, y1 - taper_in, r_in, segs=12)

    bm = bmesh.new()
    z_mid = z_top - lip_h
    ring_top = [bm.verts.new((px, py, z_top)) for px, py in top_pts]
    ring_mid = [bm.verts.new((px, py, z_mid)) for px, py in top_pts]
    ring_bot = [bm.verts.new((px, py, z_bot)) for px, py in bot_pts]

    n = len(ring_top)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((ring_top[i], ring_mid[i], ring_mid[j], ring_top[j]))
        bm.faces.new((ring_mid[i], ring_bot[i], ring_bot[j], ring_mid[j]))

    bm.faces.new(ring_top)
    bm.faces.new(list(reversed(ring_bot)))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mat)
    if bevel_w > 0.0:
        mod = obj.modifiers.new("Bevel", "BEVEL")
        mod.width = bevel_w
        mod.segments = 3
        mod.limit_method = "ANGLE"
        mod.angle_limit = math.radians(22.0)
    if parent is not None:
        obj.parent = parent
    return obj


def _teardrop_section(nose_x: float, nose_y: float, nose_r: float, fin_dir_x: float, chord_len: float, tail_r: float, segs: int = 32) -> list[tuple[float, float]]:
    """Generate smooth convex teardrop/wing-blade 2D cross-section around (nose_x, nose_y).

    Outer rounded nose has radius nose_r; inner blade sweeps along fin_dir_x (+1 or -1)
    to a rounded tail of radius tail_r at nose_x + fin_dir_x * (chord_len - nose_r - tail_r).
    """
    pts: list[tuple[float, float]] = []
    tail_cx = nose_x + fin_dir_x * max(0.0, chord_len - nose_r - tail_r)
    tail_cy = nose_y
    half_segs = segs // 2

    if fin_dir_x > 0:
        # Nose faces -X (pi/2 -> 3*pi/2), tail faces +X (-pi/2 -> pi/2)
        for i in range(half_segs + 1):
            a = 0.5 * math.pi + math.pi * (i / half_segs)
            pts.append((nose_x + nose_r * math.cos(a), nose_y + nose_r * math.sin(a)))
        for i in range(half_segs + 1):
            a = -0.5 * math.pi + math.pi * (i / half_segs)
            pts.append((tail_cx + tail_r * math.cos(a), tail_cy + tail_r * math.sin(a)))
    else:
        # Nose faces +X (-pi/2 -> pi/2), tail faces -X (pi/2 -> 3*pi/2)
        for i in range(half_segs + 1):
            a = -0.5 * math.pi + math.pi * (i / half_segs)
            pts.append((nose_x + nose_r * math.cos(a), nose_y + nose_r * math.sin(a)))
        for i in range(half_segs + 1):
            a = 0.5 * math.pi + math.pi * (i / half_segs)
            pts.append((tail_cx + tail_r * math.cos(a), tail_cy + tail_r * math.sin(a)))
    return pts


def create_wing_blade_leg(
    name: str,
    top_nose_xy: tuple[float, float],
    bot_nose_xy: tuple[float, float],
    z_top: float,
    z_bot: float,
    fin_dir_x: float,
    mat: bpy.types.Material,
    pad_mat: bpy.types.Material,
) -> None:
    """Create sculpted Wing-Blade / Teardrop Splayed Leg inspired by user's uploaded photos."""
    n_rings = 10
    segs = 32
    bm = bmesh.new()
    rings = []

    for ri in range(n_rings + 1):
        t = ri / n_rings  # 0 at bottom (floor), 1 at top (apron)
        # Gentle organic concave sweep of chord fin up into the apron
        z = z_bot + 0.004 + (z_top - (z_bot + 0.004)) * t
        nx = bot_nose_xy[0] + (top_nose_xy[0] - bot_nose_xy[0]) * t
        ny = bot_nose_xy[1] + (top_nose_xy[1] - bot_nose_xy[1]) * t
        nose_r = 0.017 + 0.005 * t        # 34mm foot -> 44mm top nose
        chord_len = 0.034 + 0.092 * (t ** 1.25)  # 34mm round foot -> 126mm sweeping wing chord at top!
        tail_r = 0.017 - 0.009 * (t ** 0.9)      # 17mm round -> 8mm crisp trailing edge at top
        sec = _teardrop_section(nx, ny, nose_r, fin_dir_x, chord_len, tail_r, segs=segs)
        rings.append([bm.verts.new((px, py, z)) for px, py in sec])

    m = len(rings[0])
    for ri in range(n_rings):
        r0, r1 = rings[ri], rings[ri + 1]
        for i in range(m):
            j = (i + 1) % m
            bm.faces.new((r0[i], r0[j], r1[j], r1[i]))

    bm.faces.new(rings[-1])
    bm.faces.new(list(reversed(rings[0])))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    for f in bm.faces:
        f.smooth = True

    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mat)

    # Subtle 4mm dark felt/rubber floor glide pad
    add_cyl(f"{name}_FloorGlide", (bot_nose_xy[0], bot_nose_xy[1], z_bot + 0.002), 0.0155, 0.004, (0, 0, 0), pad_mat, verts=28)


def create_trapezoidal_drawer_front(
    name: str,
    x_front: float,
    y0: float,
    y1: float,
    z_top: float,
    lip_h: float,
    z_bot: float,
    wedge_dx: float,
    mat: bpy.types.Material,
    parent: bpy.types.Object,
) -> None:
    """Create sleek Photo-3 style chamfered trapezoidal drawer face."""
    bm = bmesh.new()
    prof = [
        (x_front, z_top),
        (x_front + 0.022, z_top),
        (x_front + 0.022 + wedge_dx, z_bot),
        (x_front + wedge_dx, z_bot),
        (x_front, z_top - lip_h),
    ]
    v_r = [bm.verts.new((px, y0, pz)) for px, pz in prof]
    v_l = [bm.verts.new((px, y1, pz)) for px, pz in prof]
    m = len(prof)
    for i in range(m):
        j = (i + 1) % m
        bm.faces.new((v_r[i], v_l[i], v_l[j], v_r[j]))
    bm.faces.new(list(reversed(v_r)))
    bm.faces.new(v_l)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mat)
    obj.parent = parent
    mod = obj.modifiers.new("Bevel", "BEVEL")
    mod.width = 0.0012
    mod.segments = 2
    mod.limit_method = "ANGLE"
    mod.angle_limit = math.radians(22.0)


def create_smooth_curtain(mats: dict[str, bpy.types.Material]) -> None:
    add_cyl("CurtainRod", (1.38, 2.73, 2.43), 0.011, 1.98, (0, 90, 0), mats["black_satin"], verts=24)
    bm = bmesh.new()
    nx = 180
    x0, x1 = 0.44, 2.30
    z0, z1 = 0.04, 2.40
    bot_row, top_row = [], []
    for ix in range(nx + 1):
        t = ix / nx
        vx = x0 + (x1 - x0) * t
        vy = 2.71 + 0.036 * math.sin(t * 22.0 * math.pi)
        bot_row.append(bm.verts.new((vx, vy, z0)))
        top_row.append(bm.verts.new((vx, vy, z1)))
    for ix in range(nx):
        bm.faces.new((bot_row[ix], bot_row[ix + 1], top_row[ix + 1], top_row[ix]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    for f in bm.faces:
        f.smooth = True
    mesh = bpy.data.meshes.new("CurtainMesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("VelvetCurtain", mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mats["curtain"])
    sol = obj.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.004


def build_room_shell(mats: dict[str, bpy.types.Material]) -> None:
    add_box("Floor", -0.2, 3.15, -0.4, 2.85, -0.05, 0.0, mats["floor_tile"])
    add_box("Ceiling", -0.2, 3.15, -0.4, 2.85, 2.85, 2.95, mats["wall"])
    add_box("WallEast", 3.10, 3.22, -0.25, 2.95, 0.0, 2.85, mats["wall"])
    add_box("WallWest", -0.12, 0.0, -0.25, 2.95, 0.0, 2.85, mats["wall"])

    add_box("WallNorth_Bottom", 0.0, 3.10, 2.80, 2.95, 0.0, 0.85, mats["wall"])
    add_box("WallNorth_Top", 0.0, 3.10, 2.80, 2.95, 2.30, 2.85, mats["wall"])
    add_box("WallNorth_Left", 0.0, 0.55, 2.80, 2.95, 0.85, 2.30, mats["wall"])
    add_box("WallNorth_Right", 2.20, 3.10, 2.80, 2.95, 0.85, 2.30, mats["wall"])

    add_box("Col_NE", 2.95, 3.10, 2.80, 2.95, 0.0, 2.85, mats["wall"])
    add_box("Col_SE", 2.95, 3.10, -0.18, 0.0, 0.0, 2.85, mats["wall"])
    add_box("Beam_East", 2.92, 3.10, 0.0, 2.80, 2.62, 2.85, mats["wall"])
    add_box("Beam_North", 0.0, 3.10, 2.66, 2.80, 2.62, 2.85, mats["wall"])

    add_box("Baseboard_East", 3.085, 3.10, 0.0, 2.80, 0.0, 0.10, mats["marble_black"])
    add_box("Baseboard_North", 0.0, 3.085, 2.785, 2.80, 0.0, 0.10, mats["marble_black"])

    add_box("CharcoalRug", 1.12, 2.96, 0.12, 2.52, 0.001, 0.014, mats["rug"], bevel=0.008)
    create_smooth_curtain(mats)

    add_box("BunkLowerBase", 0.02, 1.05, 0.30, 2.10, 0.0, 0.36, mats["white_furniture"])
    add_box("BunkLowerMattress", 0.04, 1.03, 0.32, 2.08, 0.36, 0.54, mats["bed_blue"], bevel=0.02)
    add_box("BunkUpperFascia", 0.02, 1.06, 0.30, 2.08, 1.48, 1.74, mats["ply_honey"])
    add_box("BunkUpperGuard", 0.99, 1.05, 0.45, 1.90, 1.74, 2.04, mats["white_furniture"], bevel=0.008)
    add_box("BunkWardrobe", 0.02, 1.05, 1.28, 2.08, 0.54, 1.48, mats["white_furniture"], bevel=0.004)
    for step in range(5):
        z_top = 0.32 * (step + 1)
        x_end = 1.05 - step * 0.18
        add_box(f"StairStep_{step}", 0.02, max(0.30, x_end), 2.08, 2.56, max(0.0, z_top - 0.30), z_top, mats["ply_honey"], bevel=0.003)
        add_box(f"StairTread_{step}", 0.02, max(0.32, x_end + 0.02), 2.07, 2.57, z_top - 0.02, z_top + 0.005, mats["white_furniture"])

    # Ready-made Acoustic Oak Slat Wall centered behind 1600mm desk (Y in [0.70, 2.54])
    slat_y0, slat_y1 = 0.70, 2.54
    slat_z0, slat_z1 = 0.14, 2.52
    add_box("AcousticFeltBack", 3.088, 3.099, slat_y0, slat_y1, slat_z0, slat_z1, mats["felt"])
    mesh = bpy.data.meshes.new("AcousticSlatsMesh")
    bm = bmesh.new()
    pitch = 0.044
    slat_w = 0.028
    y = slat_y0 + 0.012
    while y + slat_w <= slat_y1 - 0.005:
        bmesh.ops.create_cube(bm, size=1.0)
        for v in bm.verts[-8:]:
            v.co.x = 3.076 if v.co.x < 0 else 3.088
            v.co.y = y if v.co.y < 0 else y + slat_w
            v.co.z = slat_z0 if v.co.z < 0 else slat_z1
        y += pitch
    bm.to_mesh(mesh)
    bm.free()
    slats_obj = bpy.data.objects.new("AcousticOakSlats", mesh)
    bpy.context.collection.objects.link(slats_obj)
    slats_obj.data.materials.append(mats["slat_oak"])


def build_curved_uv_panel(
    name: str,
    x_center: float,
    y_center: float,
    z_center: float,
    arc_w: float,
    height: float,
    thick: float,
    radius_c: float,
    mat: bpy.types.Material,
    map_uv: bool = False,
) -> bpy.types.Object:
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap") if map_uv else None
    segs = 28
    half_ang = (arc_w / 2.0) / radius_c
    vf0, vf1, vb0, vb1 = [], [], [], []
    for i in range(segs + 1):
        ang = -half_ang + (2.0 * half_ang) * (i / segs)
        dy = radius_c * math.sin(ang)
        dx = radius_c * (1.0 - math.cos(ang))
        xf = x_center - dx
        xb = xf + thick * math.cos(ang)
        yf = y_center + dy
        yb = yf - thick * math.sin(ang)
        vf0.append(bm.verts.new((xf, yf, z_center - height * 0.5)))
        vf1.append(bm.verts.new((xf, yf, z_center + height * 0.5)))
        vb0.append(bm.verts.new((xb, yb, z_center - height * 0.5)))
        vb1.append(bm.verts.new((xb, yb, z_center + height * 0.5)))

    for i in range(segs):
        f_front = bm.faces.new((vf0[i], vf0[i + 1], vf1[i + 1], vf1[i]))
        if uv_layer is not None:
            u0, u1 = 1.0 - (i / segs), 1.0 - ((i + 1) / segs)
            f_front.loops[0][uv_layer].uv = (u0, 0.0)
            f_front.loops[1][uv_layer].uv = (u1, 0.0)
            f_front.loops[2][uv_layer].uv = (u1, 1.0)
            f_front.loops[3][uv_layer].uv = (u0, 1.0)
        bm.faces.new((vb1[i], vb1[i + 1], vb0[i + 1], vb0[i]))
        bm.faces.new((vf1[i], vf1[i + 1], vb1[i + 1], vb1[i]))
        bm.faces.new((vb0[i], vb0[i + 1], vf0[i + 1], vf0[i]))

    bm.faces.new((vb0[0], vf0[0], vf1[0], vb1[0]))
    bm.faces.new((vf0[-1], vb0[-1], vb1[-1], vf1[-1]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    for f in bm.faces:
        f.smooth = True
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mat)
    return obj


def build_uv_quad(name: str, width: float, height: float, mat: bpy.types.Material, parent: bpy.types.Object, loc: tuple[float, float, float]) -> bpy.types.Object:
    bm = bmesh.new()
    uv = bm.loops.layers.uv.new("UVMap")
    hw, hh = width * 0.5, height * 0.5
    v0 = bm.verts.new((-hw, -hh, 0.0))
    v1 = bm.verts.new((hw, -hh, 0.0))
    v2 = bm.verts.new((hw, hh, 0.0))
    v3 = bm.verts.new((-hw, hh, 0.0))
    f = bm.faces.new((v0, v1, v2, v3))
    f.loops[0][uv].uv = (0.0, 0.0)
    f.loops[1][uv].uv = (1.0, 0.0)
    f.loops[2][uv].uv = (1.0, 1.0)
    f.loops[3][uv].uv = (0.0, 1.0)
    mesh = bpy.data.meshes.new(f"{name}Mesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mat)
    obj.parent = parent
    obj.location = loc
    return obj


def build_aula_a200_pro(mats: dict[str, bpy.types.Material], z_top: float) -> None:
    """Build exact AULA A200 Pro 2.1 speaker set (Subwoofer 150x122x108mm + 2x Satellites 70x75x70mm)."""
    # 1. Main Subwoofer inside dedicated right bay under Desk Shelf (Y in [1.21, 1.39], Z=0.740..0.848)
    sub_cx, sub_cy = 2.915, 1.295
    sx0, sx1 = sub_cx - 0.061, sub_cx + 0.061  # 122mm D
    sy0, sy1 = sub_cy - 0.075, sub_cy + 0.075  # 150mm W
    sz0, sz1 = z_top + 0.004, z_top + 0.112    # 108mm H
    add_box("AULA_Sub_Feet", sx0 + 0.01, sx1 - 0.01, sy0 + 0.01, sy1 - 0.01, z_top, sz0, mats["black_satin"])
    add_box("AULA_Sub_Shell", sx0, sx1, sy0, sy1, sz0, sz1, mats["aula_silver"], bevel=0.010)
    add_box("AULA_Sub_Face", sx0 - 0.002, sx0 + 0.004, sy0 + 0.007, sy1 - 0.007, sz0 + 0.007, sz1 - 0.007, mats["black_satin"], bevel=0.005)
    # Front-left rotary volume knob + RGB/warm glow ring (facing -X)
    knob_y = sub_cy + 0.036
    knob_z = sz0 + 0.054
    add_cyl("AULA_VolGlowRing", (sx0 - 0.003, knob_y, knob_z), 0.018, 0.003, (0, 90, 0), mats["pc_led"], verts=28)
    add_cyl("AULA_VolKnob", (sx0 - 0.009, knob_y, knob_z), 0.014, 0.014, (0, 90, 0), mats["steel"], verts=28)

    # 2. Two Satellites (70x75x70mm) on top of Desk Shelf (Z=0.884) flanking 34" monitor
    z_shelf = 0.884
    for tag, cy in (("L", 2.01), ("R", 1.28)):
        cx = 2.885
        ax0, ax1 = cx - 0.0375, cx + 0.0375  # 75mm D
        ay0, ay1 = cy - 0.035, cy + 0.035    # 70mm W
        az0, az1 = z_shelf, z_shelf + 0.070  # 70mm H
        add_box(f"AULA_Sat_{tag}_Shell", ax0, ax1, ay0, ay1, az0, az1, mats["aula_silver"], bevel=0.007)
        add_box(f"AULA_Sat_{tag}_Face", ax0 - 0.002, ax0 + 0.004, ay0 + 0.006, ay1 - 0.006, az0 + 0.006, az1 - 0.006, mats["black_satin"], bevel=0.003)
        add_cyl(f"AULA_Sat_{tag}_Cone", (ax0 - 0.0025, cy, az0 + 0.035), 0.021, 0.003, (0, 90, 0), mats["aula_orange"], verts=28)
        add_cyl(f"AULA_Sat_{tag}_Cap", (ax0 - 0.0035, cy, az0 + 0.035), 0.008, 0.003, (0, 90, 0), mats["black_satin"], verts=20)


def build_lisen_360_laptop(mats: dict[str, bpy.types.Material], z_top: float) -> None:
    """Build exact Lisen 2E590 360-deg Rotating Aluminum Stand (240x220x180mm) + Open Laptop on Left Wing."""
    root = bpy.data.objects.new("Lisen360LaptopGroup", None)
    bpy.context.collection.objects.link(root)
    root.location = (2.68, 2.25, z_top)
    root.rotation_euler = Euler((0.0, 0.0, math.radians(-24.0)), "XYZ")

    # 1. Square rounded baseplate (220W x 240D x 5mm) + central 360 turntable disc (R=52mm)
    create_knife_edge_slab("Lisen_Base", -0.115, 0.115, -0.108, 0.108, 0.0, 0.005, r_outer=0.016, lip_h=0.005, taper_in=0.0, mat=mats["lisen_alu"], bevel_w=0.0008, parent=root)
    add_cyl("Lisen_Turntable", (0.0, 0.0, 0.011), 0.052, 0.012, (0, 0, 0), mats["steel"], verts=36, parent=root)

    # 2. Dual parallel slotted silver support arms rising from turntable hub to upper tray
    for sy in (-0.056, 0.056):
        arm = add_box(f"Lisen_Arm_{sy:.2f}", -0.013, 0.013, -0.007, 0.007, -0.068, 0.068, mats["lisen_alu"], bevel=0.002)
        arm.parent = root
        arm.location = (0.012, sy, 0.078)
        arm.rotation_euler = Euler((0.0, math.radians(22.0), 0.0), "XYZ")
        # Pivot hinges at bottom & top
        add_cyl(f"Lisen_HingeBot_{sy:.2f}", (-0.012, sy, 0.018), 0.011, 0.018, (90, 0, 0), mats["steel"], verts=20, parent=root)
        add_cyl(f"Lisen_HingeTop_{sy:.2f}", (0.036, sy, 0.138), 0.011, 0.018, (90, 0, 0), mats["steel"], verts=20, parent=root)

    # 3. Tilted Upper Tray (220W x 240D x 4mm) + grey silicone anti-slip pads + front hooks
    tray_grp = bpy.data.objects.new("LisenUpperTray", None)
    bpy.context.collection.objects.link(tray_grp)
    tray_grp.parent = root
    tray_grp.location = (0.010, 0.0, 0.146)
    tray_grp.rotation_euler = Euler((0.0, math.radians(-22.0), 0.0), "XYZ")

    create_knife_edge_slab("Lisen_TrayPlate", -0.112, 0.112, -0.108, 0.108, 0.0, 0.004, r_outer=0.014, lip_h=0.004, taper_in=0.0, mat=mats["lisen_alu"], bevel_w=0.0008, parent=tray_grp)
    # Two light-grey silicone pads (top & bottom edges) + 2 upturned retention hooks
    add_box("Lisen_PadBot", -0.104, -0.068, -0.095, 0.095, 0.004, 0.007, mats["silicone_grey"], bevel=0.001, parent=tray_grp)
    add_box("Lisen_PadTop", 0.074, 0.102, -0.095, 0.095, 0.004, 0.007, mats["silicone_grey"], bevel=0.001, parent=tray_grp)
    for hy in (-0.068, 0.068):
        add_box(f"Lisen_Hook_{hy:.2f}", -0.114, -0.106, hy - 0.012, hy + 0.012, 0.002, 0.019, mats["lisen_alu"], bevel=0.001, parent=tray_grp)

    # 4. Sleek 14" Aluminum Laptop resting cleanly on Lisen upper tray
    add_box("Laptop_Base", -0.105, 0.105, -0.155, 0.155, 0.007, 0.018, mats["steel"], bevel=0.002, parent=tray_grp)
    add_box("Laptop_Keyboard", -0.055, 0.082, -0.128, 0.128, 0.0175, 0.0195, mats["black_satin"], parent=tray_grp)
    add_box("Laptop_Trackpad", -0.098, -0.062, -0.055, 0.055, 0.0175, 0.019, mats["lisen_alu"], parent=tray_grp)

    lid_pivot = bpy.data.objects.new("LaptopLidPivot", None)
    bpy.context.collection.objects.link(lid_pivot)
    lid_pivot.parent = tray_grp
    lid_pivot.location = (0.103, 0.0, 0.018)
    lid_pivot.rotation_euler = Euler((0.0, math.radians(18.0), 0.0), "XYZ")
    add_box("Laptop_Lid", -0.006, 0.0, -0.155, 0.155, 0.0, 0.210, mats["steel"], bevel=0.002, parent=lid_pivot)
    # Screen quad facing -X inside lid
    scr_q = build_uv_quad("Laptop_Screen", 0.296, 0.194, mats["screen_uw"], lid_pivot, (-0.0065, 0.0, 0.106))
    scr_q.rotation_euler = Euler((math.radians(90.0), 0.0, math.radians(-90.0)), "XYZ")


def build_luxury_desk_and_gear(mats: dict[str, bpy.types.Material]) -> tuple[bpy.types.Object, bpy.types.Object]:
    """Build HEXOGROVE v2.5 Unified 1600x760mm Knife-Edge Desk + Wing-Blade Legs + Exact User Gear."""
    y_min, y_max = 0.82, 2.42  # 1600mm unified width centered on East wall
    x_front, x_back = 2.325, 3.085  # 760mm depth, 15mm WLED gap to East wall
    z_top, z_bot = 0.740, 0.708

    create_knife_edge_slab(
        "Desktop_KnifeEdge_Walnut",
        x0=x_front,
        x1=x_back,
        y0=y_min,
        y1=y_max,
        z_bot=z_bot,
        z_top=z_top,
        r_outer=0.042,
        lip_h=0.011,
        taper_in=0.025,
        mat=mats["walnut"],
        bevel_w=0.0014,
    )

    # Flush Rear Milled Cable Slot (solid uninterrupted walnut under Cooler Master TD500 MAX!)
    add_box("RearCablePassSlot", 3.018, 3.036, 1.24, 1.98, z_top - 0.001, z_top + 0.0012, mats["black_satin"], bevel=0.0008)

    # Concealed 2700K WLED Channel along rear slab edge
    add_box("WLED_RearChannel", 3.062, 3.082, y_min + 0.08, y_max - 0.08, z_top - 0.009, z_top + 0.001, mats["black_satin"])
    add_box("WLED_RearEmitter", 3.067, 3.080, y_min + 0.09, y_max - 0.09, z_top + 0.001, z_top + 0.004, mats["wled_warm"])

    # --- RECESSED BEVELED APRON FRAME + 4 SCULPTED WING-BLADE SPLAYED LEGS (from user photos!) ---
    ap_x0, ap_x1 = 2.385, 3.015  # 85mm clear of East wall / black baseboard
    ap_y0, ap_y1 = 0.905, 2.335
    ap_z0, ap_z1 = 0.664, z_bot  # 44mm tall clean recessed apron
    # Split apron cleanly into side/rear perimeter leaving front center open for trapezoidal drawer
    create_knife_edge_slab("Apron_Left", ap_x0, ap_x1, 2.08, ap_y1, ap_z0, ap_z1, r_outer=0.030, lip_h=0.034, taper_in=0.008, mat=mats["walnut"], bevel_w=0.0015)
    create_knife_edge_slab("Apron_Right", ap_x0, ap_x1, ap_y0, 1.20, ap_z0, ap_z1, r_outer=0.030, lip_h=0.034, taper_in=0.008, mat=mats["walnut"], bevel_w=0.0015)
    create_knife_edge_slab("Apron_Rear", 2.94, ap_x1, 1.18, 2.10, ap_z0, ap_z1, r_outer=0.012, lip_h=0.034, taper_in=0.006, mat=mats["walnut"], bevel_w=0.0012)

    # Twin Hinged Rear Walnut Cable-Bay Doors tucked neatly behind recessed rear apron (Photo 3!)
    add_box("CableDoor_L", 2.915, 2.932, 1.625, 2.22, 0.515, 0.680, mats["walnut"], bevel=0.002)
    add_box("CableDoor_R", 2.915, 2.932, 1.02, 1.605, 0.515, 0.680, mats["walnut"], bevel=0.002)
    add_box("CableTrayInside", 2.932, 3.005, 1.04, 2.20, 0.525, 0.542, mats["black_satin"])

    # 4 Sculpted Wing-Blade Splayed Legs (sweeping inner blade chord up into beveled apron, zero bottom bars!)
    legs_spec = [
        ("WingLeg_LF", (2.435, 2.275), (2.365, 2.335), +1.0),
        ("WingLeg_LB", (2.965, 2.275), (3.020, 2.335), -1.0),
        ("WingLeg_RF", (2.435, 0.965), (2.365, 0.905), +1.0),
        ("WingLeg_RB", (2.965, 0.965), (3.020, 0.905), -1.0),
    ]
    for lnm, top_xy, bot_xy, fdir in legs_spec:
        create_wing_blade_leg(lnm, top_xy, bot_xy, z_top=ap_z0 + 0.003, z_bot=0.0, fin_dir_x=fdir, mat=mats["walnut"], pad_mat=mats["black_satin"])

    # --- TRAPEZOIDAL INVISIBLE FLOATING DRAWER (Y in [1.21, 2.07]) ---
    drawer_grp = bpy.data.objects.new("TrapezoidalDrawerGroup", None)
    bpy.context.collection.objects.link(drawer_grp)
    drawer_grp.location = (0.0, 0.0, 0.0)

    d_y0, d_y1 = 1.21, 2.07  # 860mm wide centered under main work zone
    add_box("DrawerRail_L", 2.38, 2.82, d_y1 + 0.002, d_y1 + 0.015, 0.660, z_bot, mats["black_satin"])
    add_box("DrawerRail_R", 2.38, 2.82, d_y0 - 0.015, d_y0 - 0.002, 0.660, z_bot, mats["black_satin"])

    create_trapezoidal_drawer_front(
        "DrawerFace_Chamfered",
        x_front=2.362,
        y0=d_y0,
        y1=d_y1,
        z_top=z_bot - 0.002,
        lip_h=0.011,
        z_bot=0.660,
        wedge_dx=0.036,
        mat=mats["walnut"],
        parent=drawer_grp,
    )

    def d_box(nm, x0, x1, y0, y1, z0, z1, m, bev=0.001):
        return add_box(nm, x0, x1, y0, y1, z0, z1, m, bevel=bev, parent=drawer_grp)

    d_box("DrawerBase", 2.40, 2.78, d_y0 + 0.004, d_y1 - 0.004, 0.660, 0.666, mats["walnut"])
    d_box("DrawerFeltLiner", 2.405, 2.775, d_y0 + 0.008, d_y1 - 0.008, 0.666, 0.670, mats["felt"])
    d_box("DrawerSide_L", 2.40, 2.78, d_y1 - 0.014, d_y1 - 0.004, 0.666, 0.698, mats["walnut"])
    d_box("DrawerSide_R", 2.40, 2.78, d_y0 + 0.004, d_y0 + 0.014, 0.666, 0.698, mats["walnut"])
    d_box("DrawerBack", 2.768, 2.78, d_y0 + 0.004, d_y1 - 0.004, 0.666, 0.698, mats["walnut"])
    d_box("DrawerDiv_1", 2.405, 2.768, 1.50, 1.512, 0.670, 0.696, mats["walnut"])
    d_box("DrawerDiv_2", 2.405, 2.768, 1.80, 1.812, 0.670, 0.696, mats["walnut"])
    d_box("DropIn_PenTray", 2.42, 2.74, 1.83, 2.04, 0.670, 0.688, mats["black_satin"], 0.002)
    for pr in range(4):
        py_r = 1.86 + pr * 0.044
        d_box(f"PenGroove_{pr}", 2.44, 2.72, py_r, py_r + 0.008, 0.688, 0.694, mats["felt"])
    d_box("DropIn_MidTray", 2.42, 2.74, 1.53, 1.78, 0.670, 0.682, mats["felt"], 0.001)
    d_box("DropIn_Accessory", 2.42, 2.74, 1.24, 1.48, 0.670, 0.686, mats["black_satin"], 0.002)

    # --- DUAL-TIER SCULPTED WALNUT DESK SHELF (940mm W: Y in [1.18, 2.12], 124mm clear height) ---
    sh_y0, sh_y1 = 1.18, 2.12
    sh_x0, sh_x1 = 2.785, 3.015
    create_knife_edge_slab("DeskShelf_Upper", sh_x0, sh_x1, sh_y0, sh_y1, 0.864, 0.884, r_outer=0.022, lip_h=0.008, taper_in=0.010, mat=mats["walnut_shelf"], bevel_w=0.0012)
    # Lower shadow-gap cubby tray spans left & center (Y in [1.41, 2.06]), leaving right bay [1.20, 1.39] open for AULA Subwoofer!
    create_knife_edge_slab("DeskShelf_LowerTray", sh_x0 + 0.012, sh_x1 - 0.008, 1.41, 2.06, 0.798, 0.808, r_outer=0.012, lip_h=0.005, taper_in=0.004, mat=mats["walnut_shelf"], bevel_w=0.0008)
    for sy_sup in (1.20, 1.40, 1.73, 2.07):
        add_box(f"ShelfSup_{sy_sup:.2f}", sh_x0 + 0.024, sh_x1 - 0.020, sy_sup - 0.006, sy_sup + 0.006, z_top, 0.864, mats["black_satin"], bevel=0.001)
    add_box("Shelf_LED_Strip", sh_x1 - 0.020, sh_x1 - 0.010, sh_y0 + 0.08, sh_y1 - 0.08, 0.860, 0.864, mats["wled_warm"])

    # --- AULA A200 PRO 2.1 SPEAKERS + LISEN 360 LAPTOP STAND + 34" ULTRAWIDE + iPAD ---
    build_aula_a200_pro(mats, z_top)
    build_lisen_360_laptop(mats, z_top)

    # Integrated Milled Front Walnut Groove Cradle + iPad Pro centered at Y=1.64
    create_knife_edge_slab("iPad_WalnutCradle", 2.700, 2.765, 1.49, 1.79, z_top, z_top + 0.014, r_outer=0.012, lip_h=0.006, taper_in=0.004, mat=mats["walnut"], bevel_w=0.0015)
    ipad_grp = bpy.data.objects.new("iPadDockGroup", None)
    bpy.context.collection.objects.link(ipad_grp)
    ipad_grp.location = (2.752, 1.64, z_top + 0.090)
    ip_tilt = bpy.data.objects.new("iPadTilt", None)
    bpy.context.collection.objects.link(ip_tilt)
    ip_tilt.parent = ipad_grp
    ip_tilt.rotation_euler = Euler((math.radians(64.0), 0.0, math.radians(-90.0)), "XYZ")
    add_box("iPadBody", -0.130, 0.130, -0.092, 0.092, -0.004, 0.003, mats["black_satin"], bevel=0.003, parent=ip_tilt)
    build_uv_quad("iPadScreenQuad", 0.246, 0.172, mats["screen_ipad"], ip_tilt, (0.0, 0.0, 0.0036))

    # 34" Curved Ultrawide Monitor centered at Y=1.64 (Z_center=1.20 clears AULA satellites cleanly!)
    add_box("VESA_Post", 2.975, 3.010, 1.62, 1.66, z_top, 1.19, mats["black_satin"], bevel=0.003)
    add_box("VESA_Arm", 2.89, 2.98, 1.625, 1.655, 1.17, 1.20, mats["black_satin"])
    build_curved_uv_panel("Monitor34_Shell", 2.885, 1.64, 1.205, 0.82, 0.362, 0.018, 1.75, mats["black_satin"], map_uv=False)
    build_curved_uv_panel("Monitor34_Screen", 2.881, 1.64, 1.205, 0.802, 0.344, 0.003, 1.75, mats["screen_uw"], map_uv=True)
    add_cyl("ScreenBarTube", (2.86, 1.64, 1.398), 0.011, 0.48, (90, 0, 0), mats["black_satin"], verts=24)
    add_box("ScreenBarClamp", 2.86, 2.90, 1.625, 1.655, 1.375, 1.405, mats["black_satin"], bevel=0.002)

    # Charcoal Wool Felt Desk Mat + Walnut-Framed Keyboard + Walnut Wrist Rest + Mouse
    create_knife_edge_slab("WoolFeltDeskMat", 2.355, 2.685, 1.26, 2.02, z_top, z_top + 0.004, r_outer=0.016, lip_h=0.002, taper_in=0.0, mat=mats["felt"], bevel_w=0.001)
    create_knife_edge_slab("WalnutWristRest", 2.395, 2.465, 1.48, 1.80, z_top + 0.004, z_top + 0.019, r_outer=0.008, lip_h=0.004, taper_in=0.002, mat=mats["walnut"], bevel_w=0.0015)
    add_box("MechKeyboard_Frame", 2.475, 2.595, 1.48, 1.80, z_top + 0.004, z_top + 0.024, mats["walnut"], bevel=0.002)
    add_box("MechKeyboard_Keys", 2.482, 2.588, 1.488, 1.792, z_top + 0.022, z_top + 0.032, mats["black_satin"], bevel=0.001)
    add_box("MXMasterMouse", 2.49, 2.59, 1.32, 1.385, z_top + 0.004, z_top + 0.034, mats["black_satin"], bevel=0.012)

    # --- SEAMLESS COOLER MASTER TD500 MAX ON RIGHT ZONE (Y in [0.89, 1.10]) ---
    pc_x0, pc_x1 = 2.465, 2.964
    pc_y0, pc_y1 = 0.890, 1.100
    pc_z0, pc_z1 = z_top + 0.014, z_top + 0.514
    for fx in (pc_x0 + 0.035, pc_x1 - 0.035):
        for fy in (pc_y0 + 0.025, pc_y1 - 0.025):
            add_cyl(f"PCFoot_{fx:.2f}_{fy:.2f}", (fx, fy, z_top + 0.007), 0.014, 0.014, (0, 0, 0), mats["black_satin"])
    add_box("PC_RightWall", pc_x0, pc_x1, pc_y0, pc_y0 + 0.012, pc_z0, pc_z1, mats["pc_gunmetal"], bevel=0.003)
    add_box("PC_PSU_Shroud", pc_x0, pc_x1, pc_y0 + 0.012, pc_y1 - 0.005, pc_z0, pc_z0 + 0.11, mats["pc_gunmetal"])
    add_box("PC_TopPanel", pc_x0, pc_x1, pc_y0, pc_y1, pc_z1 - 0.018, pc_z1, mats["pc_gunmetal"], bevel=0.003)
    add_box("PC_RearWall", pc_x1 - 0.012, pc_x1, pc_y0, pc_y1, pc_z0, pc_z1, mats["pc_gunmetal"], bevel=0.002)
    add_box("PC_FrontBezel", pc_x0, pc_x0 + 0.022, pc_y0, pc_y1, pc_z0, pc_z1, mats["pc_gunmetal"], bevel=0.005)
    for fi, fz in enumerate((pc_z0 + 0.145, pc_z0 + 0.275, pc_z0 + 0.405)):
        add_cyl(f"PCFanRing_{fi}", (pc_x0 - 0.001, 0.5 * (pc_y0 + pc_y1), fz), 0.052, 0.005, (0, 90, 0), mats["pc_led"], verts=32)
        add_cyl(f"PCFanHub_{fi}", (pc_x0 - 0.002, 0.5 * (pc_y0 + pc_y1), fz), 0.044, 0.006, (0, 90, 0), mats["pc_gunmetal"], verts=32)
    add_box("PC_Mobo", pc_x0 + 0.12, pc_x1 - 0.04, pc_y0 + 0.03, pc_y0 + 0.045, pc_z0 + 0.14, pc_z1 - 0.05, mats["black_satin"])
    add_box("PC_GPU", pc_x0 + 0.08, pc_x1 - 0.06, pc_y0 + 0.045, pc_y0 + 0.145, pc_z0 + 0.21, pc_z0 + 0.255, mats["pc_gunmetal"], bevel=0.003)
    add_box("PC_GPU_Glow", pc_x0 + 0.10, pc_x1 - 0.08, pc_y0 + 0.142, pc_y0 + 0.148, pc_z0 + 0.228, pc_z0 + 0.236, mats["pc_led"])
    add_cyl("PC_AIO_Block", (pc_x0 + 0.25, pc_y0 + 0.065, pc_z0 + 0.34), 0.032, 0.024, (90, 0, 0), mats["pc_led"], verts=28)
    add_box("PC_TemperedGlass", pc_x0 + 0.02, pc_x1 - 0.014, pc_y1 - 0.005, pc_y1, pc_z0 + 0.01, pc_z1 - 0.01, mats["pc_glass"])

    # --- ERGONOMIC MESH TASK CHAIR ---
    chair_grp = bpy.data.objects.new("ErgoChairGroup", None)
    bpy.context.collection.objects.link(chair_grp)
    chair_grp.location = (1.88, 1.64, 0.0)
    add_cyl("ChairColumn", (0.0, 0.0, 0.24), 0.024, 0.34, (0, 0, 0), mats["black_satin"], parent=chair_grp)
    for a in range(5):
        ang = math.radians(a * 72.0)
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.15 * math.cos(ang), 0.15 * math.sin(ang), 0.05))
        sp = bpy.context.active_object
        sp.name = f"ChairLeg_{a}"
        sp.scale = (0.30, 0.030, 0.022)
        sp.rotation_euler = Euler((0.0, 0.0, ang), "XYZ")
        bpy.ops.object.transform_apply(scale=True)
        sp.data.materials.append(mats["black_satin"])
        sp.parent = chair_grp
    add_box("ChairSeat", -0.22, 0.22, -0.24, 0.24, 0.42, 0.48, mats["felt"], bevel=0.025, parent=chair_grp)
    add_box("ChairBack", -0.25, -0.20, -0.22, 0.22, 0.50, 1.05, mats["black_satin"], bevel=0.025, parent=chair_grp)
    add_box("ChairHeadrest", -0.24, -0.18, -0.13, 0.13, 1.07, 1.20, mats["felt"], bevel=0.025, parent=chair_grp)
    add_box("ChairArm_L", -0.12, 0.12, 0.24, 0.295, 0.62, 0.65, mats["black_satin"], bevel=0.01, parent=chair_grp)
    add_box("ChairArm_R", -0.12, 0.12, -0.295, -0.24, 0.62, 0.65, mats["black_satin"], bevel=0.01, parent=chair_grp)

    return drawer_grp, chair_grp


def setup_atelier_lighting() -> None:
    world = bpy.data.worlds.new("QuietLuxuryWorld")
    bpy.context.scene.world = world
    nt = ensure_nodes(world)
    bg = nt.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.68, 0.74, 0.84, 1.0)
        bg.inputs["Strength"].default_value = 0.18

    def add_area(name: str, loc: tuple[float, float, float], target: tuple[float, float, float], energy: float, size: float, col: tuple[float, float, float]) -> None:
        ld = bpy.data.lights.new(name=name, type="AREA")
        ld.energy = energy
        ld.size = size
        ld.color = col
        lo = bpy.data.objects.new(name, ld)
        bpy.context.collection.objects.link(lo)
        lo.location = Vector(loc)
        lo.rotation_euler = (Vector(target) - Vector(loc)).normalized().to_track_quat("-Z", "Y").to_euler()

    add_area("NorthDaylight", (1.38, 2.46, 1.65), (1.45, 0.50, 1.45), energy=34.0, size=1.30, col=(0.88, 0.93, 1.0))
    add_area("CeilingSoftFill", (1.60, 1.40, 2.75), (1.80, 1.45, 0.50), energy=42.0, size=1.60, col=(1.0, 0.94, 0.86))
    add_area("ScreenBarTask", (2.78, 1.64, 1.28), (2.52, 1.64, 0.74), energy=15.0, size=0.45, col=(1.0, 0.94, 0.86))
    add_area("CoveWash_Rear", (3.04, 1.62, 0.76), (3.07, 1.62, 2.00), energy=28.0, size=1.35, col=(1.0, 0.66, 0.30))
    add_area("CoveWash_Shelf", (2.94, 1.64, 0.84), (3.04, 1.64, 0.74), energy=9.0, size=0.80, col=(1.0, 0.68, 0.32))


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
    scene.render.image_settings.color_depth = "8"

    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.view_settings.exposure = 0.15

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


def make_cam(name: str, loc: tuple[float, float, float], target: tuple[float, float, float], lens: float) -> bpy.types.Object:
    cd = bpy.data.cameras.new(name)
    cd.lens = lens
    co = bpy.data.objects.new(name, cd)
    bpy.context.collection.objects.link(co)
    co.location = Vector(loc)
    co.rotation_euler = (Vector(target) - Vector(loc)).normalized().to_track_quat("-Z", "Y").to_euler()
    return co


def organize_collections_and_anim(drawer_grp: bpy.types.Object) -> None:
    scene = bpy.context.scene
    col_names = [
        "01_Room_Shell",
        "02_HEXOGROVE_Desk",
        "03_Drawer_Animated",
        "04_Hardware_Gear",
        "05_Lighting_Cameras",
    ]
    cols = {}
    for cn in col_names:
        c = bpy.data.collections.new(cn)
        scene.collection.children.link(c)
        cols[cn] = c

    room_prefixes = ("Floor", "Ceiling", "Wall", "Col_", "Beam_", "Baseboard_", "CharcoalRug", "Curtain", "VelvetCurtain", "Bunk", "Stair", "Acoustic")
    gear_prefixes = ("AULA_", "Lisen", "Laptop", "iPad", "VESA_", "Monitor34", "ScreenBar", "WoolFelt", "WalnutWrist", "MechKeyboard", "MXMaster", "PC", "Chair", "ErgoChair")
    drawer_prefixes = ("TrapezoidalDrawerGroup", "Drawer", "DropIn_", "PenGroove")

    def target_col(obj: bpy.types.Object) -> str:
        nm = obj.name
        if obj.type in ("LIGHT", "CAMERA"):
            return "05_Lighting_Cameras"
        if obj == drawer_grp or obj.parent == drawer_grp or nm.startswith(drawer_prefixes):
            return "03_Drawer_Animated"
        cur = obj
        while cur is not None:
            if cur.name.startswith(gear_prefixes):
                return "04_Hardware_Gear"
            cur = cur.parent
        if nm.startswith(room_prefixes):
            return "01_Room_Shell"
        return "02_HEXOGROVE_Desk"

    for obj in list(bpy.data.objects):
        tc = cols[target_col(obj)]
        for old_c in list(obj.users_collection):
            old_c.objects.unlink(obj)
        tc.objects.link(obj)

    # 60-frame smooth drawer open/close animation
    scene.frame_start = 1
    scene.frame_end = 60
    drawer_grp.location = (0.0, 0.0, 0.0)
    drawer_grp.keyframe_insert(data_path="location", frame=1)
    drawer_grp.location = (-0.22, 0.0, 0.0)
    drawer_grp.keyframe_insert(data_path="location", frame=30)
    drawer_grp.location = (0.0, 0.0, 0.0)
    drawer_grp.keyframe_insert(data_path="location", frame=60)
    scene.frame_set(1)


def main() -> int:
    t0 = time.perf_counter()
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    clear_scene()
    mats = build_materials()
    build_room_shell(mats)
    drawer_grp, chair_grp = build_luxury_desk_and_gear(mats)
    setup_atelier_lighting()
    gpu_info = configure_cycles_optix(args.samples, args.width, args.height)

    # Create 6 persistent named cameras for interactive Blender exploration
    cam_hero = make_cam("Cam_01_HeroRoom", loc=(1.42, -0.32, 1.48), target=(2.32, 1.56, 0.90), lens=26.0)
    cam_work = make_cam("Cam_02_Workstation", loc=(1.32, 2.66, 1.24), target=(2.68, 1.56, 0.89), lens=28.0)
    cam_drawer = make_cam("Cam_03_DrawerOpen", loc=(1.32, 2.38, 0.88), target=(2.66, 1.38, 0.56), lens=28.0)
    cam_leg = make_cam("Cam_04_WingLegCloseup", loc=(1.82, 0.25, 0.56), target=(2.58, 1.05, 0.42), lens=35.0)
    cam_pc = make_cam("Cam_05_SolidWalnutPC", loc=(1.90, 1.52, 1.22), target=(2.70, 1.02, 0.86), lens=32.0)
    make_cam("Cam_06_TopOverview", loc=(1.60, 1.50, 2.55), target=(2.68, 1.56, 0.74), lens=26.0)

    organize_collections_and_anim(drawer_grp)
    scene = bpy.context.scene

    # 1. Room Hero (Frame 1 closed drawer)
    scene.frame_set(1)
    chair_grp.location = (1.88, 1.64, 0.0)
    chair_grp.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    scene.camera = cam_hero
    p_hero = OUT_DIR / "smart_desk_v25_hq_room_hero.png"
    scene.render.filepath = str(p_hero)
    bpy.ops.render.render(write_still=True)

    # 2. Workstation Beauty Shot
    chair_grp.location = (1.42, 0.42, 0.0)
    chair_grp.rotation_euler = Euler((0.0, 0.0, math.radians(22.0)), "XYZ")
    scene.camera = cam_work
    p_work = OUT_DIR / "smart_desk_v25_hq_workstation.png"
    scene.render.filepath = str(p_work)
    bpy.ops.render.render(write_still=True)

    # 3. Drawer Open Profile (Frame 30: animated -22cm open)
    scene.frame_set(30)
    scene.camera = cam_drawer
    p_drawer = OUT_DIR / "smart_desk_v25_hq_drawer_open.png"
    scene.render.filepath = str(p_drawer)
    bpy.ops.render.render(write_still=True)

    # 4. Solid Walnut PC Zone Inspection (no PSU slots under TD500 MAX!)
    scene.frame_set(1)
    chair_grp.location = (1.35, 2.30, 0.0)
    scene.camera = cam_pc
    p_pc = OUT_DIR / "smart_desk_v25_hq_pc_solid_walnut.png"
    scene.render.filepath = str(p_pc)
    bpy.ops.render.render(write_still=True)

    # Restore Hero default pose & pack all PBR textures inside interactive .blend file
    chair_grp.location = (1.88, 1.64, 0.0)
    chair_grp.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    scene.frame_set(1)
    scene.camera = cam_hero
    bpy.ops.file.pack_all()
    blend_path = Path(__file__).resolve().parent / "HEXOGROVE_v25_Luxury_Room.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

    elapsed = round(time.perf_counter() - t0, 2)
    print(
        "LUXURY_V26_RESULT:",
        json.dumps(
            {
                "gpu": gpu_info,
                "samples": args.samples,
                "resolution": f"{args.width}x{args.height}",
                "seconds": elapsed,
                "blend_file": str(blend_path),
                "hero": str(p_hero),
                "workstation": str(p_work),
                "drawer_open": str(p_drawer),
                "pc_solid_walnut": str(p_pc),
            }
        ),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
