"""Headless Blender 5.2+ 3D assembly preview renderer for interlocking wood parts.

Usage:
    blender --background --factory-startup --python scripts/blender_preview.py -- \
        --input designs/smoke_test/stl/*.stl --output exports/previews/smoke_test_3d.png
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import sys
import time
from pathlib import Path

import bpy
from mathutils import Vector


WOOD_PRESETS = {
    "mdf": {
        "base_a": (0.48, 0.34, 0.21, 1.0),
        "base_b": (0.39, 0.27, 0.16, 1.0),
        "roughness": 0.68,
        "grain_scale": 14.0,
        "ring_distortion": 2.0,
    },
    "plywood": {
        "base_a": (0.76, 0.59, 0.38, 1.0),
        "base_b": (0.58, 0.42, 0.24, 1.0),
        "roughness": 0.56,
        "grain_scale": 18.0,
        "ring_distortion": 6.5,
    },
    "walnut": {
        "base_a": (0.28, 0.16, 0.09, 1.0),
        "base_b": (0.16, 0.09, 0.05, 1.0),
        "roughness": 0.48,
        "grain_scale": 16.0,
        "ring_distortion": 5.5,
    },
}


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    cli_args = argv[argv.index("--") + 1 :] if "--" in argv else []
    parser = argparse.ArgumentParser(description="Render STL/OBJ wood assembly in Blender.")
    parser.add_argument(
        "--input",
        "-i",
        nargs="+",
        required=True,
        help="Input .stl or .obj file paths (supports globs).",
    )
    parser.add_argument(
        "--output",
        "-o",
        required=True,
        help="Output PNG file path.",
    )
    parser.add_argument("--resolution", default="1600x1200", help="WxH in pixels (default 1600x1200).")
    parser.add_argument("--samples", type=int, default=64, help="Cycles samples (default 64).")
    parser.add_argument(
        "--engine",
        choices=("AUTO", "CYCLES", "EEVEE"),
        default="AUTO",
        help="Render engine preference (default AUTO -> Cycles GPU).",
    )
    parser.add_argument(
        "--wood",
        choices=tuple(WOOD_PRESETS.keys()),
        default="plywood",
        help="Procedural wood preset (default plywood).",
    )
    parser.add_argument("--azimuth", type=float, default=42.0, help="Camera azimuth deg.")
    parser.add_argument("--elevation", type=float, default=30.0, help="Camera elevation deg.")
    parser.add_argument("--ortho", action="store_true", help="Use orthographic isometric camera.")
    return parser.parse_args(cli_args)


def clear_scene() -> None:
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for block_group in (bpy.data.meshes, bpy.data.materials, bpy.data.lights, bpy.data.cameras):
        for block in list(block_group):
            if block.users == 0:
                block_group.remove(block)


def expand_inputs(raw_inputs: list[str]) -> list[Path]:
    paths: list[Path] = []
    for item in raw_inputs:
        matched = sorted(glob.glob(item))
        if matched:
            paths.extend(Path(p).resolve() for p in matched)
        else:
            p = Path(item).resolve()
            if p.exists():
                paths.append(p)
    if not paths:
        raise FileNotFoundError(f"No matching input mesh files found for: {raw_inputs}")
    return paths


def import_mesh(filepath: Path) -> list[bpy.types.Object]:
    before = set(bpy.data.objects)
    ext = filepath.suffix.lower()
    if ext == ".stl":
        bpy.ops.wm.stl_import(filepath=str(filepath))
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=str(filepath))
    else:
        raise ValueError(f"Unsupported mesh format '{ext}': {filepath}")
    return [obj for obj in bpy.data.objects if obj not in before and obj.type == "MESH"]


def combined_world_bounds(objects: list[bpy.types.Object]) -> tuple[Vector, Vector]:
    bpy.context.view_layer.update()
    mins = Vector((float("inf"), float("inf"), float("inf")))
    maxs = Vector((float("-inf"), float("-inf"), float("-inf")))
    for obj in objects:
        for corner in obj.bound_box:
            wc = obj.matrix_world @ Vector(corner)
            mins.x = min(mins.x, wc.x)
            mins.y = min(mins.y, wc.y)
            mins.z = min(mins.z, wc.z)
            maxs.x = max(maxs.x, wc.x)
            maxs.y = max(maxs.y, wc.y)
            maxs.z = max(maxs.z, wc.z)
    return mins, maxs


def normalize_assembly_scale_and_origin(objects: list[bpy.types.Object]) -> tuple[Vector, Vector]:
    mins, maxs = combined_world_bounds(objects)
    dims = maxs - mins
    scale_factor = 0.001 if max(dims.x, dims.y, dims.z) > 10.0 else 1.0
    if scale_factor != 1.0:
        for obj in objects:
            obj.scale *= scale_factor
            obj.location *= scale_factor
        bpy.context.view_layer.update()
        mins, maxs = combined_world_bounds(objects)

    center_xy = Vector(((mins.x + maxs.x) * 0.5, (mins.y + maxs.y) * 0.5, mins.z))
    for obj in objects:
        obj.location -= center_xy
    bpy.context.view_layer.update()
    return combined_world_bounds(objects)


def make_wood_material(name: str, preset_name: str, part_index: int) -> bpy.types.Material:
    preset = WOOD_PRESETS[preset_name]
    mat = bpy.data.materials.new(name=name)
    if not mat.use_nodes:
        mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()

    out_node = nodes.new("ShaderNodeOutputMaterial")
    out_node.location = (650, 0)

    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (350, 0)
    bsdf.inputs["Roughness"].default_value = preset["roughness"]
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.25

    tex_coord = nodes.new("ShaderNodeTexCoord")
    tex_coord.location = (-700, 0)

    mapping = nodes.new("ShaderNodeMapping")
    mapping.location = (-500, 0)
    mapping.inputs["Scale"].default_value = (1.0, 1.0, 5.5)
    mapping.inputs["Location"].default_value = (part_index * 0.37, part_index * 0.19, 0.0)

    wave = nodes.new("ShaderNodeTexWave")
    wave.location = (-260, 80)
    wave.wave_type = "RINGS"
    wave.rings_direction = "Z"
    wave.inputs["Scale"].default_value = preset["grain_scale"]
    wave.inputs["Distortion"].default_value = preset["ring_distortion"]
    wave.inputs["Detail"].default_value = 4.0

    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.location = (30, 80)
    # Slight per-part brightness tint so interlocking fingers & slots read clearly.
    tint = 1.0 + ((part_index % 3) - 1) * 0.10
    col_a = tuple(min(1.0, c * tint) if idx < 3 else c for idx, c in enumerate(preset["base_a"]))
    col_b = tuple(min(1.0, c * tint) if idx < 3 else c for idx, c in enumerate(preset["base_b"]))
    ramp.color_ramp.elements[0].position = 0.2
    ramp.color_ramp.elements[0].color = col_b
    ramp.color_ramp.elements[1].position = 0.85
    ramp.color_ramp.elements[1].color = col_a

    noise = nodes.new("ShaderNodeTexNoise")
    noise.location = (-260, -160)
    noise.inputs["Scale"].default_value = 80.0
    noise.inputs["Detail"].default_value = 8.0

    bump = nodes.new("ShaderNodeBump")
    bump.location = (90, -160)
    bump.inputs["Strength"].default_value = 0.08
    bump.inputs["Distance"].default_value = 0.002

    links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])
    links.new(mapping.outputs["Vector"], wave.inputs["Vector"])
    links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])
    return mat


def setup_studio_environment(mins: Vector, maxs: Vector) -> None:
    dims = maxs - mins
    span = max(dims.x, dims.y, dims.z, 0.05)

    # Matte neutral studio floor just beneath Z=0
    bpy.ops.mesh.primitive_plane_add(size=span * 12.0, location=(0.0, 0.0, -0.0002))
    floor = bpy.context.active_object
    floor.name = "StudioFloor"
    floor_mat = bpy.data.materials.new("StudioFloorMat")
    if not floor_mat.use_nodes:
        floor_mat.use_nodes = True
    bsdf = floor_mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.78, 0.80, 0.83, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.92
    floor.data.materials.append(floor_mat)

    # Neutral soft studio world background
    world = bpy.data.worlds.new("StudioWorld")
    bpy.context.scene.world = world
    if not world.use_nodes:
        world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.88, 0.90, 0.93, 1.0)
        bg.inputs["Strength"].default_value = 0.25

    # 3-point studio area lighting scaled properly for ~0.15-1.4m assemblies
    def add_area_light(name: str, loc: Vector, energy: float, size: float, color: tuple[float, float, float]) -> None:
        light_data = bpy.data.lights.new(name=name, type="AREA")
        light_data.energy = energy
        light_data.size = size
        light_data.color = color
        light_obj = bpy.data.objects.new(name=name, object_data=light_data)
        bpy.context.collection.objects.link(light_obj)
        light_obj.location = loc
        target = Vector((0.0, 0.0, dims.z * 0.45))
        direction = (target - loc).normalized()
        light_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()

    scale_energy = (span / 0.15) ** 2
    add_area_light("KeyLight", Vector((span * 2.5, -span * 2.2, span * 2.8)), 2.8 * scale_energy, span * 1.6, (1.0, 0.96, 0.90))
    add_area_light("FillLight", Vector((-span * 2.6, -span * 1.5, span * 1.8)), 1.0 * scale_energy, span * 2.2, (0.88, 0.94, 1.0))
    add_area_light("RimLight", Vector((-span * 1.2, span * 2.6, span * 2.3)), 1.5 * scale_energy, span * 1.4, (1.0, 1.0, 1.0))


def setup_camera(mins: Vector, maxs: Vector, azimuth_deg: float, elevation_deg: float, ortho: bool) -> None:
    center = (mins + maxs) * 0.5
    dims = maxs - mins
    radius = max(dims.length * 0.5, 0.02)

    cam_data = bpy.data.cameras.new("PreviewCamera")
    cam_obj = bpy.data.objects.new("PreviewCamera", cam_data)
    bpy.context.collection.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj

    az = math.radians(azimuth_deg)
    el = math.radians(elevation_deg)
    view_dir = Vector((math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el))).normalized()

    if ortho:
        cam_data.type = "ORTHO"
        cam_data.ortho_scale = radius * 2.45
        dist = radius * 5.0
    else:
        cam_data.type = "PERSP"
        cam_data.lens = 85.0
        fov = cam_data.angle
        dist = (radius / math.sin(fov * 0.5)) * 1.30

    cam_obj.location = center + view_dir * dist
    cam_obj.rotation_euler = (-view_dir).to_track_quat("-Z", "Y").to_euler()
    cam_data.clip_start = max(0.001, dist * 0.01)
    cam_data.clip_end = dist * 20.0


def configure_render(engine_pref: str, width: int, height: int, samples: int) -> tuple[str, str, str | None, list[str]]:
    scene = bpy.context.scene
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 15

    # Standard color management for faithful wood tones
    scene.view_settings.view_transform = "AgX" if "AgX" in [i.identifier for i in scene.view_settings.bl_rna.properties["view_transform"].enum_items] else "Standard"

    active_devices: list[str] = []
    gpu_backend: str | None = None

    if engine_pref in ("AUTO", "CYCLES"):
        scene.render.engine = "CYCLES"
        scene.cycles.samples = samples
        scene.cycles.use_denoising = True
        try:
            scene.cycles.denoiser = "OPENIMAGEDENOISE"
        except Exception:
            pass

        cp = bpy.context.preferences.addons["cycles"].preferences
        chosen_backend = None
        for backend in ("OPTIX", "CUDA", "HIP", "ONEAPI"):
            try:
                cp.compute_device_type = backend
                cp.get_devices()
                gpu_devs = [d for d in cp.devices if d.type == backend]
                if gpu_devs:
                    for d in cp.devices:
                        d.use = d.type == backend
                    chosen_backend = backend
                    active_devices = [f"{d.name} ({d.type})" for d in gpu_devs]
                    break
            except Exception:
                continue

        if chosen_backend:
            scene.cycles.device = "GPU"
            gpu_backend = chosen_backend
            return "CYCLES", "GPU", gpu_backend, active_devices

        scene.cycles.device = "CPU"
        return "CYCLES", "CPU", None, ["CPU"]

    scene.render.engine = "BLENDER_EEVEE"
    return "BLENDER_EEVEE", "GPU", "EEVEE", ["EEVEE"]


def main() -> int:
    t0 = time.perf_counter()
    args = parse_args()
    w_str, h_str = args.resolution.lower().split("x")
    width, height = int(w_str), int(h_str)

    out_path = Path(args.output).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    clear_scene()
    input_paths = expand_inputs(args.input)

    imported: list[bpy.types.Object] = []
    for p in input_paths:
        imported.extend(import_mesh(p))

    if not imported:
        raise RuntimeError("No mesh objects were imported.")

    # Ensure smooth-edged shading doesn't look blobby on sharp laser-cut wood edges
    for idx, obj in enumerate(imported):
        mat = make_wood_material(f"WoodMat_{idx}", args.wood, idx)
        obj.data.materials.clear()
        obj.data.materials.append(mat)

    mins, maxs = normalize_assembly_scale_and_origin(imported)
    setup_studio_environment(mins, maxs)
    setup_camera(mins, maxs, args.azimuth, args.elevation, args.ortho)
    engine, device, gpu_backend, active_devices = configure_render(args.engine, width, height, args.samples)

    bpy.context.scene.render.filepath = str(out_path)
    bpy.ops.render.render(write_still=True)

    elapsed = round(time.perf_counter() - t0, 2)
    result = {
        "blender_version": bpy.app.version_string,
        "engine": engine,
        "device": device,
        "gpu_backend": gpu_backend,
        "active_devices": active_devices,
        "samples": args.samples,
        "resolution": f"{width}x{height}",
        "render_seconds": elapsed,
        "parts_count": len(imported),
        "output": str(out_path),
    }
    print("BLENDER_PREVIEW_RESULT:", json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
