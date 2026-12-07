"""Headless Blender 5.2 Cycles OPTIX room & desk concept visualizer.

Builds the user's real bedroom (from dimensions & uploaded photos) and renders
HEXOGROVE Smart Desk v1 in two structural leg variants:
  - Variant A: H1-Slim 40mm CNC Sandwich Telescoping Plywood Legs + M8 Star Knobs
  - Variant B: Solid Beechwood (Zan) A-Frame Legs + CNC 8mm Upper Riser/Tilt Collar

Usage:
    blender --background --factory-startup --python designs/smart_desk_v1/render_room_concepts.py -- --variant A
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
OUT_DIR = PROJECT_ROOT / "exports" / "previews"


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    cli = argv[argv.index("--") + 1 :] if "--" in argv else []
    p = argparse.ArgumentParser(description="Render 3D room + HEXOGROVE desk concepts.")
    p.add_argument("--variant", choices=("A", "B"), required=True, help="Leg design variant.")
    p.add_argument("--samples", type=int, default=80, help="Cycles samples (default 80).")
    p.add_argument("--width", type=int, default=1600, help="Render width px.")
    p.add_argument("--height", type=int, default=1000, help="Render height px.")
    return p.parse_args(cli)


def clear_scene() -> None:
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for group in (bpy.data.meshes, bpy.data.materials, bpy.data.lights, bpy.data.cameras):
        for blk in list(group):
            if blk.users == 0:
                group.remove(blk)


def ensure_nodes(mat: bpy.types.Material):
    if mat.node_tree is None:
        mat.use_nodes = True
    return mat.node_tree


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
        bump.inputs["Distance"].default_value = 0.003
        links.new(tc.outputs["Object"], noise.inputs["Vector"])
        links.new(noise.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_wood(
    name: str,
    col_light: tuple[float, float, float],
    col_dark: tuple[float, float, float],
    roughness: float = 0.42,
    scale: float = 28.0,
    axis: str = "Y",
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    nt = ensure_nodes(mat)
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = roughness
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.28

    tc = nodes.new("ShaderNodeTexCoord")
    mp = nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1.2, 8.0, 1.5) if axis == "X" else (8.0, 1.2, 1.5)
    wave = nodes.new("ShaderNodeTexWave")
    wave.wave_type = "BANDS"
    wave.bands_direction = axis
    wave.inputs["Scale"].default_value = scale
    wave.inputs["Distortion"].default_value = 1.6
    wave.inputs["Detail"].default_value = 3.0

    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.15
    ramp.color_ramp.elements[0].color = (*col_dark, 1.0)
    ramp.color_ramp.elements[1].position = 0.85
    ramp.color_ramp.elements[1].color = (*col_light, 1.0)

    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.03
    bump.inputs["Distance"].default_value = 0.001

    links.new(tc.outputs["Object"], mp.inputs["Vector"])
    links.new(mp.outputs["Vector"], wave.inputs["Vector"])
    links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    links.new(wave.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_glass(name: str, tint: tuple[float, float, float] = (0.78, 0.84, 0.88)) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    nt = ensure_nodes(mat)
    nodes = nt.nodes
    links = nt.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = (*tint, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.04
    bsdf.inputs["IOR"].default_value = 1.51
    if "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = 0.88
    if "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = 0.45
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


def add_box(
    name: str,
    x0: float,
    x1: float,
    y0: float,
    y1: float,
    z0: float,
    z1: float,
    mat: bpy.types.Material,
    bevel: float = 0.0,
) -> bpy.types.Object:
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
        mod.segments = 2
    return obj


def add_cyl(
    name: str,
    loc: tuple[float, float, float],
    radius: float,
    depth: float,
    rot_deg: tuple[float, float, float],
    mat: bpy.types.Material,
    verts: int = 24,
) -> bpy.types.Object:
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=verts,
        radius=radius,
        depth=depth,
        location=loc,
        rotation=tuple(math.radians(a) for a in rot_deg),
    )
    obj = bpy.context.active_object
    obj.name = name
    obj.data.materials.append(mat)
    return obj


def build_materials() -> dict[str, bpy.types.Material]:
    return {
        "wall": make_pbr("WallMatte", (0.83, 0.82, 0.79), roughness=0.86, noise_scale=25.0, bump_strength=0.02),
        "floor_tile": make_pbr("FloorTile", (0.58, 0.52, 0.44), roughness=0.35, noise_scale=8.0, bump_strength=0.03),
        "rug": make_pbr("ShaggyRug", (0.11, 0.12, 0.13), roughness=0.96, sheen=0.45, noise_scale=160.0, bump_strength=0.35),
        "marble_black": make_pbr("BlackMarbleBaseboard", (0.06, 0.062, 0.068), roughness=0.22),
        "white_furniture": make_pbr("WhiteFurniture", (0.86, 0.86, 0.85), roughness=0.45),
        "bed_blue": make_pbr("BedSheetBlue", (0.18, 0.56, 0.78), roughness=0.88, sheen=0.25),
        "curtain": make_pbr("VelvetCurtain", (0.14, 0.15, 0.17), roughness=0.86, sheen=0.55),
        "ply_oak": make_wood("PlyNaturalOak", (0.56, 0.40, 0.24), (0.48, 0.33, 0.19), roughness=0.40, scale=24.0, axis="Y"),
        "ply_honey": make_wood("PlyHoneyStairs", (0.64, 0.46, 0.28), (0.54, 0.37, 0.21), roughness=0.44, scale=20.0, axis="X"),
        "zan_wood": make_wood("BeechwoodZan", (0.58, 0.39, 0.22), (0.48, 0.31, 0.16), roughness=0.34, scale=26.0, axis="Z"),
        "slat_oak": make_wood("AcousticSlatOak", (0.49, 0.33, 0.18), (0.37, 0.24, 0.12), roughness=0.44, scale=22.0, axis="Z"),
        "felt": make_pbr("CharcoalWoolFelt", (0.09, 0.095, 0.105), roughness=0.94, sheen=0.35, noise_scale=120.0, bump_strength=0.10),
        "black_metal": make_pbr("MatteBlackMetal", (0.06, 0.065, 0.072), roughness=0.36, metallic=0.85),
        "pc_gunmetal": make_pbr("TD500Gunmetal", (0.08, 0.085, 0.095), roughness=0.42, metallic=0.75),
        "steel": make_pbr("BrushedSteel", (0.72, 0.74, 0.76), roughness=0.28, metallic=0.95),
        "brass": make_pbr("BrushedBrass", (0.82, 0.59, 0.27), roughness=0.26, metallic=0.92),
        "knob_black": make_pbr("StarKnobBlack", (0.055, 0.058, 0.062), roughness=0.42),
        "pc_glass": make_glass("TD500TemperedGlass"),
        "screen": make_emission("UltrawideScreenGlow", (0.08, 0.11, 0.16), 1.6),
        "ipad_screen": make_emission("iPadScreenGlow", (0.12, 0.17, 0.24), 1.4),
        "wled_warm": make_emission("WLED3000K", (1.0, 0.68, 0.32), 14.0),
        "pc_led": make_emission("PCAmberGlow", (1.0, 0.55, 0.18), 5.5),
    }


def build_room_shell(mats: dict[str, bpy.types.Material]) -> None:
    # Room dimensions: X in [0.0, 3.10], Y in [0.0, 2.80], Z in [0.0, 2.85]
    # Leave South wall (Y=0) open for unobstructed Hero camera from doorway.
    # Leave West wall partial/behind bed so Detail & Hero cameras stay unobstructed.
    add_box("Floor", -0.2, 3.15, -0.4, 2.85, -0.05, 0.0, mats["floor_tile"])
    add_box("Ceiling", -0.2, 3.15, -0.4, 2.85, 2.85, 2.95, mats["wall"])

    # East Wall (target wall at X=3.10) + North Wall (window wall at Y=2.80) + West wall (X=0.0)
    add_box("WallEast", 3.10, 3.22, -0.20, 2.95, 0.0, 2.85, mats["wall"])
    add_box("WallWest", -0.12, 0.0, -0.20, 2.95, 0.0, 2.85, mats["wall"])

    # North wall split around window recess (window: X in [0.55, 2.20], Z in [0.85, 2.30])
    add_box("WallNorth_Bottom", 0.0, 3.10, 2.80, 2.95, 0.0, 0.85, mats["wall"])
    add_box("WallNorth_Top", 0.0, 3.10, 2.80, 2.95, 2.30, 2.85, mats["wall"])
    add_box("WallNorth_Left", 0.0, 0.55, 2.80, 2.95, 0.85, 2.30, mats["wall"])
    add_box("WallNorth_Right", 2.20, 3.10, 2.80, 2.95, 0.85, 2.30, mats["wall"])

    # Framing concrete columns & overhead beam on East wall (outside 2.80m clear span)
    add_box("Col_NE", 2.95, 3.10, 2.80, 2.95, 0.0, 2.85, mats["wall"])
    add_box("Col_SE", 2.95, 3.10, -0.18, 0.0, 0.0, 2.85, mats["wall"])
    add_box("Beam_East", 2.92, 3.10, 0.0, 2.80, 2.62, 2.85, mats["wall"])
    add_box("Beam_North", 0.0, 3.10, 2.66, 2.80, 2.62, 2.85, mats["wall"])

    # Black Marble Baseboard along East & North walls (10cm H x 1.5cm T)
    add_box("Baseboard_East", 3.085, 3.10, 0.0, 2.80, 0.0, 0.10, mats["marble_black"])
    add_box("Baseboard_North", 0.0, 3.085, 2.785, 2.80, 0.0, 0.10, mats["marble_black"])

    # Charcoal Shaggy Rug in center/right of room
    add_box("CharcoalRug", 1.12, 2.96, 0.12, 2.52, 0.001, 0.014, mats["rug"], bevel=0.006)

    # Pleated Grey Velvet Curtain along North wall (Z in [0.05, 2.40])
    add_cyl("CurtainRod", (1.38, 2.73, 2.43), 0.012, 1.95, (0, 90, 0), mats["steel"])
    num_pleats = 26
    for i in range(num_pleats):
        px = 0.45 + i * (1.85 / num_pleats)
        offset_y = 0.025 * math.sin(i * 1.4)
        add_box(f"CurtainFold_{i}", px, px + 0.068, 2.67 + offset_y, 2.75 + offset_y, 0.06, 2.40, mats["curtain"], bevel=0.008)

    # Existing Loft Bunk Bed + Wardrobe + Honey-Oak Staircase on West side (X in [0.0, 1.08], Y in [0.30, 2.58])
    add_box("BunkLowerBase", 0.02, 1.05, 0.30, 2.10, 0.0, 0.36, mats["white_furniture"])
    add_box("BunkLowerMattress", 0.04, 1.03, 0.32, 2.08, 0.36, 0.54, mats["bed_blue"], bevel=0.02)
    add_box("BunkUpperFascia", 0.02, 1.06, 0.30, 2.08, 1.48, 1.74, mats["ply_honey"])
    add_box("BunkUpperGuard", 0.99, 1.05, 0.45, 1.90, 1.74, 2.04, mats["white_furniture"], bevel=0.008)
    add_box("BunkWardrobe", 0.02, 1.05, 1.28, 2.08, 0.54, 1.48, mats["white_furniture"], bevel=0.004)
    # 5-step staircase at North end of bunk (Y in [2.08, 2.56])
    for step in range(5):
        z_top = 0.32 * (step + 1)
        x_end = 1.05 - step * 0.18
        add_box(f"StairStep_{step}", 0.02, max(0.30, x_end), 2.08, 2.56, max(0.0, z_top - 0.30), z_top, mats["ply_honey"], bevel=0.003)
        add_box(f"StairTread_{step}", 0.02, max(0.32, x_end + 0.02), 2.07, 2.57, z_top - 0.02, z_top + 0.005, mats["white_furniture"])

    # Ready-Made Acoustic Wood Slat Cladding behind Desk on East Wall (1.80m W x 2.38m H)
    # Centered on desk Y_center = 1.62 -> Y in [0.72, 2.52], Z in [0.14, 2.52]
    slat_y0, slat_y1 = 0.72, 2.52
    slat_z0, slat_z1 = 0.14, 2.52
    add_box("AcousticFeltBack", 3.088, 3.099, slat_y0, slat_y1, slat_z0, slat_z1, mats["felt"])

    # Build all vertical oak slats in a single fast bmesh object
    mesh = bpy.data.meshes.new("AcousticSlatsMesh")
    bm = bmesh.new()
    pitch = 0.044  # 28mm slat + 16mm gap
    slat_w = 0.028
    y = slat_y0 + 0.012
    while y + slat_w <= slat_y1 - 0.005:
        bmesh.ops.create_cube(
            bm,
            size=1.0,
            matrix=(
                Vector((1.0, 0, 0)).to_track_quat("X", "Z").to_matrix().to_4x4()
            ),
        )
        # Simpler: scale and translate last 8 verts
        verts = bm.verts[-8:]
        for v in verts:
            v.co.x = 3.076 if v.co.x < 0 else 3.088
            v.co.y = y if v.co.y < 0 else y + slat_w
            v.co.z = slat_z0 if v.co.z < 0 else slat_z1
        y += pitch
    bm.to_mesh(mesh)
    bm.free()
    slats_obj = bpy.data.objects.new("AcousticOakSlats", mesh)
    bpy.context.collection.objects.link(slats_obj)
    slats_obj.data.materials.append(mats["slat_oak"])


def add_star_knob(name: str, cx: float, cy: float, cz: float, axis: str, mats: dict[str, bpy.types.Material]) -> None:
    rot = (90, 0, 0) if axis == "Y" else (0, 90, 0)
    # Steel washer + M8 stud collar
    add_cyl(f"{name}_Washer", (cx, cy, cz), 0.011, 0.003, rot, mats["steel"], verts=20)
    # Star knob body (6-lobe look using 6-sided beveled grip + center cap)
    off = 0.009 if cy > 1.7 or axis == "X" else -0.009
    kx, ky, kz = (cx, cy + off, cz) if axis == "Y" else (cx + off, cy, cz)
    add_cyl(f"{name}_Knob", (kx, ky, kz), 0.018, 0.014, rot, mats["knob_black"], verts=8)


def build_desk_and_gear(variant: str, mats: dict[str, bpy.types.Material]) -> tuple[bpy.types.Object, bpy.types.Object]:
    """Build HEXOGROVE Smart Desk v1 + Cooler Master TD500 MAX + 34" UW + Laptop + iPad."""
    # Main desktop: 1300mm W (Y in [1.08, 2.38]), 750mm D (X in [2.335, 3.085]), Z_top = 0.740
    # 15mm gap to East wall (X=3.10) allows hidden 3000K WLED upward wall wash!
    y_min, y_max = 1.08, 2.38
    x_front, x_back = 2.335, 3.085
    z_top = 0.740
    z_bot = 0.706  # 34mm Torsion-Box thickness

    # Torsion-box desktop: upper skin (8mm), recessed dark middle core (18mm, shows ply/rib detail), lower skin (8mm)
    add_box("DeskTop_Upper", x_front, x_back, y_min, y_max, z_top - 0.008, z_top, mats["ply_oak"], bevel=0.0015)
    add_box("DeskTop_Core", x_front + 0.003, x_back - 0.003, y_min + 0.003, y_max - 0.003, z_bot + 0.008, z_top - 0.008, mats["ply_honey"])
    add_box("DeskTop_Lower", x_front, x_back, y_min, y_max, z_bot, z_bot + 0.008, mats["ply_oak"], bevel=0.001)

    # Hidden Rear WLED Aluminum Diffuser Channel + 3000K Emissive Strip along rear edge (X=3.07..3.09)
    add_box("WLED_Channel", 3.065, 3.085, y_min + 0.04, y_max - 0.04, z_top - 0.009, z_top + 0.001, mats["black_metal"])
    add_box("WLED_Emitter", 3.070, 3.084, y_min + 0.05, y_max - 0.05, z_top + 0.001, z_top + 0.004, mats["wled_warm"])

    # Hinged Rear Cable Management Bay (100x90mm underside trough) + Comb-Notched Rear Strip
    add_box("CableBay_Rear", 2.91, 3.01, y_min + 0.12, y_max - 0.12, z_bot - 0.095, z_bot, mats["ply_oak"], bevel=0.002)
    add_box("CableBay_HingeLip", 2.90, 2.91, y_min + 0.14, y_max - 0.14, z_bot - 0.095, z_bot - 0.075, mats["black_metal"])

    # Low-Profile Grovemade Drawer (Y in [1.18, 2.28], X in [2.36, 2.74], Z in [0.652, 0.706])
    # Grouped under a parent Empty or returned drawer object so we can slide it open for Detail render!
    drawer_grp = bpy.data.objects.new("GrovemadeDrawerGroup", None)
    bpy.context.collection.objects.link(drawer_grp)
    drawer_grp.location = (0.0, 0.0, 0.0)

    def d_box(nm, x0, x1, y0, y1, z0, z1, m, bev=0.001):
        o = add_box(nm, x0, x1, y0, y1, z0, z1, m, bevel=bev)
        o.parent = drawer_grp
        return o

    # Fixed side slide rails under desktop
    add_box("DrawerRail_L", 2.36, 2.78, 2.285, 2.305, 0.654, z_bot, mats["ply_oak"])
    add_box("DrawerRail_R", 2.36, 2.78, 1.155, 1.175, 0.654, z_bot, mats["ply_oak"])

    # Sliding drawer box
    d_box("DrawerFront", 2.345, 2.365, 1.175, 2.285, 0.654, z_bot - 0.002, mats["ply_oak"], 0.0015)
    d_box("DrawerPullTrim", 2.342, 2.348, 1.58, 1.88, 0.654, 0.668, mats["black_metal"])
    d_box("DrawerBase", 2.365, 2.74, 1.18, 2.28, 0.654, 0.660, mats["ply_oak"])
    d_box("DrawerFeltLiner", 2.368, 2.735, 1.185, 2.275, 0.660, 0.664, mats["felt"])
    d_box("DrawerSide_L", 2.365, 2.74, 2.268, 2.280, 0.660, 0.700, mats["ply_oak"])
    d_box("DrawerSide_R", 2.365, 2.74, 1.180, 1.192, 0.660, 0.700, mats["ply_oak"])
    d_box("DrawerBack", 2.728, 2.740, 1.180, 2.280, 0.660, 0.700, mats["ply_oak"])
    # Drop-In Trays + small organizer props inside drawer (visible when pulled open!)
    d_box("DropInTray_Pen", 2.39, 2.66, 1.98, 2.24, 0.664, 0.684, mats["black_metal"])
    for p_idx in range(3):
        py_pos = 2.04 + p_idx * 0.065
        d_box(f"PenRib_{p_idx}", 2.41, 2.62, py_pos, py_pos + 0.012, 0.684, 0.692, mats["ply_oak"])
    d_box("DropInTray_Mid", 2.39, 2.66, 1.56, 1.95, 0.664, 0.680, mats["felt"])
    d_box("DrawerNotebook", 2.42, 2.60, 1.62, 1.88, 0.680, 0.690, mats["black_metal"])
    d_box("DropInTray_Right", 2.39, 2.66, 1.22, 1.53, 0.664, 0.683, mats["black_metal"])
    d_box("DrawerAccessory", 2.44, 2.54, 1.30, 1.44, 0.683, 0.694, mats["brass"])

    # --- LEG VARIANTS (A vs B), positioned 55mm clear of East wall (X_back_leg = 3.030) ---
    x_leg_front = 2.410
    x_leg_back = 3.025
    y_leg_L = 2.320  # North leg
    y_leg_R = 1.115  # South leg (carries main desk + PC pod cantilever)

    if variant == "A":
        # H1-Slim 40mm CNC Sandwich Telescoping Legs (2x 8mm outer + 24mm inner sliding core = 40mm total)
        for tag, yc in (("L", y_leg_L), ("R", y_leg_R)):
            # Upper fixed sandwich cheeks (Z in [0.36, 0.706])
            add_box(f"LegA_Outer1_{tag}", x_leg_front, x_leg_front + 0.085, yc - 0.020, yc - 0.012, 0.34, z_bot, mats["ply_oak"], 0.001)
            add_box(f"LegA_Outer2_{tag}", x_leg_front, x_leg_front + 0.085, yc + 0.012, yc + 0.020, 0.34, z_bot, mats["ply_oak"], 0.001)
            add_box(f"LegA_OuterBack1_{tag}", x_leg_back - 0.085, x_leg_back, yc - 0.020, yc - 0.012, 0.34, z_bot, mats["ply_oak"], 0.001)
            add_box(f"LegA_OuterBack2_{tag}", x_leg_back - 0.085, x_leg_back, yc + 0.012, yc + 0.020, 0.34, z_bot, mats["ply_oak"], 0.001)
            # Upper gusset beam connecting front & rear posts under desk
            add_box(f"LegA_TopBeam_{tag}", x_leg_front, x_leg_back, yc - 0.020, yc + 0.020, 0.58, z_bot, mats["ply_oak"], 0.001)
            # Inner telescoping 24mm core sliding down to floor (Z in [0.014, 0.56])
            add_box(f"LegA_InnerF_{tag}", x_leg_front + 0.008, x_leg_front + 0.077, yc - 0.012, yc + 0.012, 0.015, 0.57, mats["ply_honey"], 0.001)
            add_box(f"LegA_InnerB_{tag}", x_leg_back - 0.077, x_leg_back - 0.008, yc - 0.012, yc + 0.012, 0.015, 0.57, mats["ply_honey"], 0.001)
            add_box(f"LegA_FootBridge_{tag}", x_leg_front + 0.01, x_leg_back - 0.01, yc - 0.014, yc + 0.014, 0.015, 0.075, mats["ply_oak"], 0.001)
            # Star Knobs (M8) for +/- 10cm height adjustment
            side_y = yc + 0.022 if tag == "L" else yc - 0.022
            add_star_knob(f"KnobA_F1_{tag}", x_leg_front + 0.042, side_y, 0.46, "Y", mats)
            add_star_knob(f"KnobA_F2_{tag}", x_leg_front + 0.042, side_y, 0.39, "Y", mats)
            add_star_knob(f"KnobA_B1_{tag}", x_leg_back - 0.042, side_y, 0.46, "Y", mats)
            add_star_knob(f"KnobA_B2_{tag}", x_leg_back - 0.042, side_y, 0.39, "Y", mats)

        # Lower & Rear Lateral Cross-Stretcher preventing wobble
        add_box("StretcherA_Low", x_leg_back - 0.065, x_leg_back - 0.025, y_leg_R + 0.012, y_leg_L - 0.012, 0.14, 0.22, mats["ply_oak"], 0.001)
        add_box("StretcherA_Mid", x_leg_back - 0.055, x_leg_back - 0.035, y_leg_R + 0.012, y_leg_L - 0.012, 0.50, 0.62, mats["ply_oak"], 0.001)

    else:
        # Variant B: Solid Beechwood (Zan) A-Frame Legs (42x42mm) + CNC 8mm Upper Riser/Tilt Collar
        for tag, yc in (("L", y_leg_L), ("R", y_leg_R)):
            # CNC 8mm Upper Riser & Arc-Slot Collar (Z in [0.58, 0.706])
            add_box(f"CollarB_1_{tag}", x_leg_front - 0.01, x_leg_back + 0.01, yc - 0.024, yc - 0.016, 0.57, z_bot, mats["ply_oak"], 0.0015)
            add_box(f"CollarB_2_{tag}", x_leg_front - 0.01, x_leg_back + 0.01, yc + 0.016, yc + 0.024, 0.57, z_bot, mats["ply_oak"], 0.0015)
            add_box(f"CollarB_TiltPlate_{tag}", x_leg_front, x_leg_front + 0.14, yc - 0.028, yc + 0.028, 0.64, z_bot, mats["black_metal"])
            # Solid Beechwood (Zan) front & rear legs (42x42mm) slightly splayed outward along X
            for post_nm, px, tilt_dir in ((f"ZanLegF_{tag}", x_leg_front + 0.04, 1.0), (f"ZanLegB_{tag}", x_leg_back - 0.04, -1.0)):
                bpy.ops.mesh.primitive_cube_add(size=1.0, location=(px, yc, 0.325))
                leg_obj = bpy.context.active_object
                leg_obj.name = post_nm
                leg_obj.scale = (0.042, 0.042, 0.635)
                leg_obj.rotation_euler = Euler((0.0, math.radians(3.5 * tilt_dir), 0.0), "XYZ")
                bpy.ops.object.transform_apply(scale=True)
                leg_obj.data.materials.append(mats["zan_wood"])
            # Beechwood side rail
            add_box(f"ZanSideRail_{tag}", x_leg_front + 0.03, x_leg_back - 0.03, yc - 0.018, yc + 0.018, 0.16, 0.21, mats["zan_wood"], 0.002)
            side_y = yc + 0.026 if tag == "L" else yc - 0.026
            add_star_knob(f"KnobB_F_{tag}", x_leg_front + 0.055, side_y, 0.62, "Y", mats)
            add_star_knob(f"KnobB_B_{tag}", x_leg_back - 0.055, side_y, 0.62, "Y", mats)

        add_box("StretcherB_Zan", x_leg_back - 0.065, x_leg_back - 0.025, y_leg_R, y_leg_L, 0.16, 0.22, mats["zan_wood"], 0.002)

    # --- CREATIVE TOP-RIGHT SHOWCASE POD (+280mm right wing: Y in [0.80, 1.08], X in [2.46, 3.06]) ---
    # Stepped slightly (Z_top=0.715) with slotted plywood plinth + 3 curved rear exoskeleton ribs + diagonal brace
    pod_y0, pod_y1 = 0.80, 1.08
    pod_x0, pod_x1 = 2.46, 3.065
    pod_z = 0.715
    # Slotted ventilated base plinth (cut into ribs so TD500 PSU intake breathes freely!)
    for ix in range(5):
        sx0 = pod_x0 + ix * 0.12
        add_box(f"PodPlinthSlat_{ix}", sx0, sx0 + 0.085, pod_y0, pod_y1, pod_z - 0.024, pod_z, mats["ply_oak"], 0.0015)
    add_box("PodRim_Outer", pod_x0, pod_x1, pod_y0, pod_y0 + 0.022, pod_z - 0.024, pod_z, mats["ply_oak"], 0.0015)
    add_box("PodRim_Inner", pod_x0, pod_x1, pod_y1 - 0.022, pod_y1, pod_z - 0.024, pod_z, mats["ply_oak"], 0.0015)
    # Angled cantilever support brackets (front & rear) from Right Leg up to PC Pod
    for b_idx, bx in enumerate((2.54, 2.94)):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(bx, 0.975, 0.575))
        br = bpy.context.active_object
        br.name = f"PodCantileverBrace_{b_idx}"
        br.scale = (0.024, 0.36, 0.034)
        br.rotation_euler = Euler((math.radians(-42.0), 0.0, 0.0), "XYZ")
        bpy.ops.object.transform_apply(scale=True)
        br.data.materials.append(mats["ply_oak"])

    # 3 Hexosim-style rear/outer curved exoskeleton ribs framing the rear corner (leaving glass & front 100% open!)
    for r_i, rz in enumerate((0.82, 0.96, 1.10)):
        add_box(f"PodExoRib_Back_{r_i}", 3.035, 3.065, pod_y0, pod_y1 - 0.04, rz, rz + 0.018, mats["ply_oak"], 0.001)
        add_box(f"PodExoRib_Side_{r_i}", 2.84, 3.065, pod_y0, pod_y0 + 0.018, rz, rz + 0.018, mats["ply_oak"], 0.001)
    add_box("PodExoSpine_1", 3.040, 3.065, pod_y0, pod_y0 + 0.024, pod_z, 1.18, mats["ply_oak"], 0.001)
    add_box("PodExoSpine_2", 3.040, 3.065, pod_y0 + 0.14, pod_y0 + 0.164, pod_z, 1.18, mats["ply_oak"], 0.001)

    # --- COOLER MASTER TD500 MAX (210W x 499D x 500H mm) ---
    # Front (-X) faces room; Left Glass Side (+Y) faces user & Detail camera!
    pc_x0, pc_x1 = 2.495, 2.994
    pc_y0, pc_y1 = 0.835, 1.045
    pc_z0, pc_z1 = pod_z + 0.015, pod_z + 0.515  # 15mm rubber feet + 500mm tower
    # Feet
    for fx in (pc_x0 + 0.03, pc_x1 - 0.03):
        for fy in (pc_y0 + 0.025, pc_y1 - 0.025):
            add_cyl(f"PCFoot_{fx:.2f}_{fy:.2f}", (fx, fy, pod_z + 0.008), 0.014, 0.016, (0, 0, 0), mats["black_metal"])
    # Chassis frame (right solid panel, bottom PSU shroud, top mesh frame, rear I/O)
    add_box("PC_RightWall", pc_x0, pc_x1, pc_y0, pc_y0 + 0.012, pc_z0, pc_z1, mats["pc_gunmetal"], 0.002)
    add_box("PC_PSU_Shroud", pc_x0, pc_x1, pc_y0 + 0.012, pc_y1 - 0.005, pc_z0, pc_z0 + 0.11, mats["pc_gunmetal"])
    add_box("PC_TopFrame", pc_x0, pc_x1, pc_y0, pc_y1, pc_z1 - 0.018, pc_z1, mats["pc_gunmetal"], 0.002)
    add_box("PC_RearWall", pc_x1 - 0.012, pc_x1, pc_y0, pc_y1, pc_z0, pc_z1, mats["pc_gunmetal"])
    # Front polygonal mesh panel + 3 glowing intake fans
    add_box("PC_FrontBezel", pc_x0, pc_x0 + 0.022, pc_y0, pc_y1, pc_z0, pc_z1, mats["pc_gunmetal"], 0.004)
    for fi, fz in enumerate((pc_z0 + 0.14, pc_z0 + 0.275, pc_z0 + 0.41)):
        add_cyl(f"PCFrontFan_{fi}", (pc_x0 - 0.001, 0.5 * (pc_y0 + pc_y1), fz), 0.054, 0.006, (0, 90, 0), mats["pc_led"], verts=28)
        add_cyl(f"PCFrontFanHub_{fi}", (pc_x0 - 0.002, 0.5 * (pc_y0 + pc_y1), fz), 0.044, 0.007, (0, 90, 0), mats["pc_gunmetal"], verts=28)
    # Internal Motherboard + RTX GPU + AIO Cooler visible through Left Glass (+Y)
    add_box("PC_Mobo", pc_x0 + 0.12, pc_x1 - 0.04, pc_y0 + 0.03, pc_y0 + 0.045, pc_z0 + 0.14, pc_z1 - 0.05, mats["black_metal"])
    add_box("PC_GPU", pc_x0 + 0.08, pc_x1 - 0.06, pc_y0 + 0.045, pc_y0 + 0.145, pc_z0 + 0.21, pc_z0 + 0.255, mats["pc_gunmetal"], 0.003)
    add_box("PC_GPU_Accent", pc_x0 + 0.10, pc_x1 - 0.08, pc_y0 + 0.142, pc_y0 + 0.148, pc_z0 + 0.228, pc_z0 + 0.236, mats["pc_led"])
    add_cyl("PC_AIO_Pump", (pc_x0 + 0.25, pc_y0 + 0.065, pc_z0 + 0.34), 0.032, 0.025, (90, 0, 0), mats["pc_led"], verts=24)
    # Tempered Glass Left Side Panel (+Y)
    add_box("PC_TemperedGlass", pc_x0 + 0.02, pc_x1 - 0.015, pc_y1 - 0.005, pc_y1, pc_z0 + 0.01, pc_z1 - 0.01, mats["pc_glass"])

    # --- DESKTOP ECOSYSTEM: SHELF + 34" ULTRAWIDE + TILTED iPAD + KEYBOARD + LAPTOP ---
    # Grovemade Desk Shelf (1120x230x115mm)
    add_box("DeskShelf_Top", 2.82, 3.05, 1.17, 2.29, 0.845, 0.862, mats["ply_oak"], 0.002)
    add_box("DeskShelf_FootL", 2.83, 3.04, 2.15, 2.17, z_top, 0.845, mats["black_metal"])
    add_box("DeskShelf_FootR", 2.83, 3.04, 1.29, 1.31, z_top, 0.845, mats["black_metal"])

    # 34" Curved Ultrawide Monitor (~810mm W along Y, ~360mm H, centered Y=1.73) built as smooth curved mesh
    add_box("VESA_Post", 3.01, 3.045, 1.71, 1.75, z_top, 1.10, mats["black_metal"])
    add_box("VESA_Arm", 2.91, 3.02, 1.71, 1.75, 1.08, 1.12, mats["black_metal"])

    def build_curved_panel(obj_name: str, x_center: float, y_center: float, z_center: float, arc_w: float, height: float, thick: float, radius_c: float, mat: bpy.types.Material) -> None:
        bm_m = bmesh.new()
        segs = 20
        half_ang = (arc_w / 2.0) / radius_c
        verts_f0, verts_f1, verts_b0, verts_b1 = [], [], [], []
        for i in range(segs + 1):
            ang = -half_ang + (2.0 * half_ang) * (i / segs)
            # Concave toward -X: center at (x_center - radius_c, y_center)
            dy = radius_c * math.sin(ang)
            dx = radius_c * (1.0 - math.cos(ang))
            xf = x_center - dx
            xb = xf + thick * math.cos(ang)
            yf = y_center + dy
            yb = yf - thick * math.sin(ang)
            verts_f0.append(bm_m.verts.new((xf, yf, z_center - height * 0.5)))
            verts_f1.append(bm_m.verts.new((xf, yf, z_center + height * 0.5)))
            verts_b0.append(bm_m.verts.new((xb, yb, z_center - height * 0.5)))
            verts_b1.append(bm_m.verts.new((xb, yb, z_center + height * 0.5)))
        for i in range(segs):
            bm_m.faces.new((verts_f0[i], verts_f0[i + 1], verts_f1[i + 1], verts_f1[i]))
            bm_m.faces.new((verts_b1[i], verts_b1[i + 1], verts_b0[i + 1], verts_b0[i]))
            bm_m.faces.new((verts_f1[i], verts_f1[i + 1], verts_b1[i + 1], verts_b1[i]))
            bm_m.faces.new((verts_b0[i], verts_b0[i + 1], verts_f0[i + 1], verts_f0[i]))
        bm_m.faces.new((verts_b0[0], verts_f0[0], verts_f1[0], verts_b1[0]))
        bm_m.faces.new((verts_f0[-1], verts_b0[-1], verts_b1[-1], verts_f1[-1]))
        bmesh.ops.recalc_face_normals(bm_m, faces=bm_m.faces)
        m_data = bpy.data.meshes.new(f"{obj_name}Mesh")
        bm_m.to_mesh(m_data)
        bm_m.free()
        m_obj = bpy.data.objects.new(obj_name, m_data)
        bpy.context.collection.objects.link(m_obj)
        m_obj.data.materials.append(mat)

    build_curved_panel("Monitor34_Body", 2.905, 1.73, 1.11, 0.82, 0.365, 0.020, 1.80, mats["black_metal"])
    build_curved_panel("Monitor34_Screen", 2.900, 1.73, 1.11, 0.80, 0.345, 0.004, 1.80, mats["screen"])

    # Asymmetric Monitor Light Bar on center top bezel
    add_cyl("MonitorLightBar", (2.885, 1.73, 1.305), 0.011, 0.44, (90, 0, 0), mats["black_metal"], verts=16)

    # Charcoal Wool Felt Desk Mat + Compact Mechanical Keyboard + Mouse
    add_box("DeskMat", 2.365, 2.66, 1.34, 2.08, z_top, z_top + 0.004, mats["felt"], 0.002)
    add_box("Keyboard", 2.41, 2.53, 1.56, 1.88, z_top + 0.004, z_top + 0.026, mats["black_metal"], 0.002)
    add_box("Mouse", 2.43, 2.53, 1.38, 1.445, z_top + 0.004, z_top + 0.032, mats["black_metal"], 0.010)

    # Split-Zone Three-D Tilted iPad / Drafting Bridge (behind keyboard, angled -18 deg -> faces seated user!)
    tilt_parent = bpy.data.objects.new("TiltedBridgeGroup", None)
    bpy.context.collection.objects.link(tilt_parent)
    tilt_parent.location = (2.71, 1.72, z_top + 0.050)
    tilt_parent.rotation_euler = Euler((0.0, math.radians(-18.0), 0.0), "XYZ")

    def t_box(nm, x0, x1, y0, y1, z0, z1, m, bev=0.001):
        o = add_box(nm, x0, x1, y0, y1, z0, z1, m, bevel=bev)
        o.parent = tilt_parent
        return o

    t_box("TiltedDraftingBridge", -0.115, 0.115, -0.21, 0.21, -0.006, 0.006, mats["ply_oak"], 0.0015)
    t_box("TiltedBrassLip", -0.118, -0.104, -0.21, 0.21, 0.004, 0.016, mats["brass"], 0.001)
    t_box("iPadBody", -0.095, 0.095, -0.135, 0.135, 0.006, 0.013, mats["black_metal"], 0.002)
    t_box("iPadScreen", -0.088, 0.088, -0.128, 0.128, 0.0125, 0.014, mats["ipad_screen"], 0.0)
    # Two small laser-cut side support wedges beneath tilted bridge
    add_box("TiltSupport_L", 2.66, 2.80, 1.90, 1.915, z_top, z_top + 0.055, mats["ply_oak"])
    add_box("TiltSupport_R", 2.66, 2.80, 1.525, 1.54, z_top, z_top + 0.055, mats["ply_oak"])

    # Laptop on Angled Birch Stand (Left Wing Y ~ 2.22, built in local group then angled cleanly!)
    lap_grp = bpy.data.objects.new("LaptopGroup", None)
    bpy.context.collection.objects.link(lap_grp)
    lap_grp.location = (2.63, 2.22, z_top)
    lap_grp.rotation_euler = Euler((0.0, 0.0, math.radians(-22.0)), "XYZ")

    for lnm, lx0, lx1, ly0, ly1, lz0, lz1, lmat in (
        ("LaptopStandSide_L", -0.10, 0.10, 0.09, 0.102, 0.0, 0.065, mats["ply_oak"]),
        ("LaptopStandSide_R", -0.10, 0.10, -0.102, -0.09, 0.0, 0.065, mats["ply_oak"]),
        ("LaptopStandCross", 0.02, 0.04, -0.095, 0.095, 0.015, 0.045, mats["ply_oak"]),
    ):
        o = add_box(lnm, lx0, lx1, ly0, ly1, lz0, lz1, lmat, 0.001)
        o.parent = lap_grp

    lap_tilt = bpy.data.objects.new("LaptopTilt", None)
    bpy.context.collection.objects.link(lap_tilt)
    lap_tilt.parent = lap_grp
    lap_tilt.location = (0.0, 0.0, 0.052)
    lap_tilt.rotation_euler = Euler((0.0, math.radians(-14.0), 0.0), "XYZ")
    o_base = add_box("LaptopBase", -0.11, 0.11, -0.155, 0.155, 0.0, 0.010, mats["steel"], 0.002)
    o_base.parent = lap_tilt

    lap_lid = bpy.data.objects.new("LaptopLidPivot", None)
    bpy.context.collection.objects.link(lap_lid)
    lap_lid.parent = lap_tilt
    lap_lid.location = (0.108, 0.0, 0.010)
    lap_lid.rotation_euler = Euler((0.0, math.radians(18.0), 0.0), "XYZ")
    o_lid = add_box("LaptopLid", -0.006, 0.0, -0.155, 0.155, 0.0, 0.21, mats["steel"], 0.002)
    o_lid.parent = lap_lid
    o_lscr = add_box("LaptopScreen", -0.007, -0.005, -0.148, 0.148, 0.010, 0.202, mats["screen"], 0.0)
    o_lscr.parent = lap_lid

    # Ergonomic Mesh Task Chair facing the desk (+X) at X=1.92, Y=1.72 (grouped so Detail view can slide it aside)
    chair_grp = bpy.data.objects.new("ErgoChairGroup", None)
    bpy.context.collection.objects.link(chair_grp)
    chair_grp.location = (1.92, 1.72, 0.0)

    def c_box(nm, x0, x1, y0, y1, z0, z1, m, bev=0.02):
        o = add_box(nm, x0, x1, y0, y1, z0, z1, m, bevel=bev)
        o.parent = chair_grp
        return o

    col = add_cyl("ChairColumn", (0.0, 0.0, 0.24), 0.025, 0.34, (0, 0, 0), mats["black_metal"])
    col.parent = chair_grp
    for a in range(5):
        ang = math.radians(a * 72.0)
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.15 * math.cos(ang), 0.15 * math.sin(ang), 0.05))
        sp = bpy.context.active_object
        sp.name = f"ChairLeg_{a}"
        sp.scale = (0.30, 0.032, 0.024)
        sp.rotation_euler = Euler((0.0, 0.0, ang), "XYZ")
        bpy.ops.object.transform_apply(scale=True)
        sp.data.materials.append(mats["black_metal"])
        sp.parent = chair_grp
    c_box("ChairSeat", -0.22, 0.22, -0.24, 0.24, 0.42, 0.48, mats["felt"])
    c_box("ChairBack", -0.25, -0.20, -0.22, 0.22, 0.50, 1.06, mats["black_metal"])
    c_box("ChairHeadrest", -0.24, -0.18, -0.13, 0.13, 1.08, 1.21, mats["felt"])
    c_box("ChairArm_L", -0.12, 0.12, 0.24, 0.30, 0.62, 0.65, mats["black_metal"], 0.008)
    c_box("ChairArm_R", -0.12, 0.12, -0.30, -0.24, 0.62, 0.65, mats["black_metal"], 0.008)

    return drawer_grp, chair_grp


def setup_lighting() -> None:
    world = bpy.data.worlds.new("RoomWorld")
    bpy.context.scene.world = world
    nt = ensure_nodes(world)
    bg = nt.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.72, 0.78, 0.88, 1.0)
        bg.inputs["Strength"].default_value = 0.22

    def add_area(name: str, loc: tuple[float, float, float], target: tuple[float, float, float], energy: float, size: float, col: tuple[float, float, float]) -> None:
        ld = bpy.data.lights.new(name=name, type="AREA")
        ld.energy = energy
        ld.size = size
        ld.color = col
        lo = bpy.data.objects.new(name, ld)
        bpy.context.collection.objects.link(lo)
        lo.location = Vector(loc)
        d = (Vector(target) - Vector(loc)).normalized()
        lo.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

    # 1. Soft North Window Daylight (5500K, parallel to North wall at Y=2.60 pointing -Y so curtain has zero shadow-plane clip!)
    add_area("NorthWindowDaylight", (1.38, 2.60, 1.65), (1.45, 0.50, 1.20), energy=45.0, size=1.35, col=(0.88, 0.94, 1.0))
    # 2. Gentle Ceiling Ambient (3800K, avoids monitor glare)
    add_area("CeilingAmbient", (1.55, 1.35, 2.75), (1.70, 1.40, 0.50), energy=60.0, size=1.6, col=(1.0, 0.95, 0.88))
    # 3. Monitor Light Bar Task Fill (4000K, downward onto desk mat & iPad)
    add_area("TaskLightBar", (2.78, 1.73, 1.24), (2.56, 1.72, 0.74), energy=14.0, size=0.45, col=(1.0, 0.96, 0.90))
    # 4. Warm 3000K WLED Grazing Upward onto Acoustic Wood Slats
    add_area("WLED_WallWash", (3.04, 1.73, 0.77), (3.06, 1.73, 2.00), energy=24.0, size=1.10, col=(1.0, 0.70, 0.35))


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

    # Blender 5.2 AgX look rule
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.view_settings.exposure = 0.0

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


def render_cam(name: str, loc: tuple[float, float, float], target: tuple[float, float, float], lens: float, out_path: Path) -> None:
    cd = bpy.data.cameras.new(name)
    cd.lens = lens
    co = bpy.data.objects.new(name, cd)
    bpy.context.collection.objects.link(co)
    co.location = Vector(loc)
    co.rotation_euler = (Vector(target) - Vector(loc)).normalized().to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.camera = co
    bpy.context.scene.render.filepath = str(out_path)
    bpy.ops.render.render(write_still=True)


def main() -> int:
    t0 = time.perf_counter()
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    clear_scene()
    mats = build_materials()
    build_room_shell(mats)
    drawer_grp, chair_grp = build_desk_and_gear(args.variant, mats)
    setup_lighting()
    gpu_info = configure_cycles_optix(args.samples, args.width, args.height)

    # 1. Room Hero shot from South doorway looking into the room (drawer closed, chair at desk)
    drawer_grp.location = (0.0, 0.0, 0.0)
    chair_grp.location = (1.92, 1.72, 0.0)
    hero_path = OUT_DIR / f"smart_desk_v1_concept_{args.variant}_room_hero.png"
    render_cam(
        "CamHero",
        loc=(1.42, -0.35, 1.52),
        target=(2.25, 1.62, 0.92),
        lens=24.0,
        out_path=hero_path,
    )

    # 2. Detail 3/4 shot from North-West looking South-East: roll chair out to South clearing
    #    Lower & wider lens (26mm) so FULL legs down to floor, baseboard clearance, Star Knobs,
    #    open charcoal-felt drawer, tilted iPad, 34" curved monitor, and TD500 MAX glass are all visible!
    drawer_grp.location = (-0.17, 0.0, 0.0)
    chair_grp.location = (1.42, 0.42, 0.0)
    chair_grp.rotation_euler = Euler((0.0, 0.0, math.radians(25.0)), "XYZ")
    detail_path = OUT_DIR / f"smart_desk_v1_concept_{args.variant}_detail.png"
    render_cam(
        "CamDetail",
        loc=(1.28, 2.46, 0.92),
        target=(2.68, 1.38, 0.58),
        lens=26.0,
        out_path=detail_path,
    )

    elapsed = round(time.perf_counter() - t0, 2)
    print(
        "CONCEPT_RENDER_RESULT:",
        json.dumps(
            {
                "variant": args.variant,
                "gpu": gpu_info,
                "seconds": elapsed,
                "hero": str(hero_path),
                "detail": str(detail_path),
            }
        ),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
