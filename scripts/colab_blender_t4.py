"""Google Colab Tesla T4 helper for remote Blender 5.2.3 LTS Cycles OPTIX rendering.

Automates headless Blender 5.2.3 setup on Ubuntu Colab, shallow CNC repo sync
(skipping Git LFS previews) + ambientCG 2K PBR texture downloads, Cycles OPTIX
rendering, and safe <= 80 KB JPEG preview export for colab-mcp WebSocket display.

Usage on Colab:
    python3 scripts/colab_blender_t4.py --setup-blender --sync-repo
    python3 scripts/colab_blender_t4.py --quick-workstation --samples 64
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
import urllib.request
import zipfile
from pathlib import Path

BLENDER_URL = "https://download.blender.org/release/Blender5.2/blender-5.2.3-linux-x64.tar.xz"
CNC_REPO_URL = "https://github.com/khalid2033/CNC.git"
TEXTURE_PACKS = ("Carpet016", "Fabric061", "Wood049", "Wood051")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Remote Blender 5.2.3 Cycles OPTIX render helper on Colab Tesla T4.")
    p.add_argument("--setup-blender", action="store_true", help="Install headless GL libs & Blender 5.2.3 Linux x64.")
    p.add_argument("--sync-repo", action="store_true", help="Clone/pull CNC repo (skip LFS) and fetch 2K textures.")
    p.add_argument("--render", action="store_true", help="Execute Blender render.")
    p.add_argument("--quick-workstation", action="store_true", help="Render Cam_02_Workstation benchmark shot.")
    p.add_argument("--glb-studio", default=None, help="Render any CAD/AI .glb in a 3-point Cycles OPTIX/CUDA studio scene.")
    p.add_argument("--camera-loc", default="1.55,-2.15,1.38", help="Studio camera location x,y,z for --glb-studio.")
    p.add_argument("--lens", type=float, default=45.0, help="Studio camera lens mm for --glb-studio (default: 45.0).")
    p.add_argument("--blender-dir", default="/content/blender", help="Install folder for Blender 5.2.3.")
    p.add_argument("--repo-dir", default="/content/CNC", help="Local CNC clone path in Colab.")
    p.add_argument(
        "--script",
        default=None,
        help="Custom Blender Python script path (default: CNC/designs/smart_desk_v1/render_luxury_v2.py).",
    )
    p.add_argument("--samples", type=int, default=64, help="Cycles samples (default: 64).")
    p.add_argument("--width", type=int, default=1280, help="Render width px (default: 1280).")
    p.add_argument("--height", type=int, default=800, help="Render height px (default: 800).")
    p.add_argument("--output", default="/content/t4_render.png", help="Output PNG path for quick workstation shot.")
    p.add_argument(
        "--jpeg-preview",
        default="/content/t4_preview.jpg",
        help="Lightweight <= 960px JPEG (<80 KB) safe for colab-mcp WebSocket display.",
    )
    return p.parse_args(argv)


def setup_blender(blender_dir: str) -> str:
    t0 = time.perf_counter()
    blender_bin = os.path.join(blender_dir, "blender")
    subprocess.run(
        [
            "bash",
            "-lc",
            "apt-get -qq update && apt-get -qq install -y libxi6 libxkbcommon0 libsm6 libxrender1 libgl1 libglu1-mesa",
        ],
        check=True,
    )

    if not os.path.exists(blender_bin):
        tar_path = "/tmp/blender-5.2.3-linux-x64.tar.xz"
        os.makedirs(blender_dir, exist_ok=True)
        print(f"[Blender] Downloading {BLENDER_URL} ...")
        subprocess.run(["curl", "-fSL", "-o", tar_path, BLENDER_URL], check=True)
        print(f"[Blender] Extracting into {blender_dir} ...")
        subprocess.run(["tar", "-xf", tar_path, "-C", blender_dir, "--strip-components=1"], check=True)
        os.remove(tar_path)

    ver = subprocess.run(
        [blender_bin, "--background", "--factory-startup", "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    first_line = ver.stdout.splitlines()[0].strip() if ver.stdout else "Blender"
    print(f"[Blender] Ready: {first_line} ({time.perf_counter() - t0:.2f}s)")
    return blender_bin


def sync_repo_and_textures(repo_dir: str) -> None:
    t0 = time.perf_counter()
    env = os.environ.copy()
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    if not os.path.exists(repo_dir):
        subprocess.run(["git", "clone", "--depth", "1", CNC_REPO_URL, repo_dir], env=env, check=True)
    else:
        subprocess.run(["git", "-C", repo_dir, "pull", "--rebase"], env=env, check=True)

    tex_root = os.path.join(repo_dir, "designs", "smart_desk_v1", "textures")
    os.makedirs(tex_root, exist_ok=True)

    for pid in TEXTURE_PACKS:
        dest = os.path.join(tex_root, pid)
        marker = os.path.join(dest, f"{pid}_2K-JPG_Color.jpg")
        if os.path.exists(marker):
            continue
        os.makedirs(dest, exist_ok=True)
        url = f"https://ambientcg.com/get?file={pid}_2K-JPG.zip"
        zip_path = f"/tmp/{pid}_2K-JPG.zip"
        req = urllib.request.Request(url, headers={"User-Agent": "CNC-Colab-Render/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp, open(zip_path, "wb") as out:
            out.write(resp.read())
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(dest)
        os.remove(zip_path)

    print(f"[Repo+Textures] Ready at {repo_dir} ({time.perf_counter() - t0:.2f}s)")


def make_safe_jpeg_preview(src_png: str, dst_jpg: str, max_width: int = 960, max_kb: float = 80.0) -> float:
    from PIL import Image

    if not os.path.exists(src_png):
        return 0.0
    im = Image.open(src_png).convert("RGB")
    if im.width > max_width:
        new_h = max(1, int(round(im.height * (max_width / float(im.width)))))
        im = im.resize((max_width, new_h), Image.Resampling.LANCZOS)

    Path(dst_jpg).parent.mkdir(parents=True, exist_ok=True)
    for q in (82, 72, 60, 48):
        im.save(dst_jpg, format="JPEG", quality=q, optimize=True)
        kb = os.path.getsize(dst_jpg) / 1024.0
        if kb <= max_kb:
            return round(kb, 1)
    return round(os.path.getsize(dst_jpg) / 1024.0, 1)


def run_quick_workstation(blender_bin: str, args: argparse.Namespace) -> None:
    runner_path = "/tmp/colab_t4_quick_workstation.py"
    desk_dir = os.path.join(args.repo_dir, "designs", "smart_desk_v1")
    out_png = args.output
    Path(out_png).parent.mkdir(parents=True, exist_ok=True)

    runner_code = f'''import json, math, os, sys, time
import bpy
from mathutils import Euler

sys.path.insert(0, {desk_dir!r})
import render_luxury_v2 as rlv

t0 = time.perf_counter()
rlv.clear_scene()
mats = rlv.build_materials()
rlv.build_room_shell(mats)
drawer_grp, chair_grp = rlv.build_luxury_desk_and_gear(mats)
rlv.setup_atelier_lighting()
gpu_info = rlv.configure_cycles_optix(samples={args.samples}, width={args.width}, height={args.height})

chair_grp.location = (1.42, 0.42, 0.0)
chair_grp.rotation_euler = Euler((0.0, 0.0, math.radians(22.0)), "XYZ")
cam_work = rlv.make_cam("Cam_02_Workstation", loc=(1.32, 2.66, 1.24), target=(2.68, 1.56, 0.89), lens=28.0)

rlv.organize_collections_and_anim(drawer_grp)
scene = bpy.context.scene
scene.frame_set(1)
scene.camera = cam_work
scene.render.filepath = {out_png!r}

t_build = time.perf_counter()
bpy.ops.render.render(write_still=True)
t_end = time.perf_counter()

result = {{
    "gpu": gpu_info,
    "resolution": "{args.width}x{args.height}",
    "samples": {args.samples},
    "build_s": round(t_build - t0, 2),
    "render_s": round(t_end - t_build, 2),
    "total_s": round(t_end - t0, 2),
    "size_kb": round(os.path.getsize({out_png!r}) / 1024.0, 1),
    "output_path": {out_png!r},
}}
print("T4_BENCH_JSON:" + json.dumps(result))
'''
    with open(runner_path, "w", encoding="utf-8") as f:
        f.write(runner_code)

    proc = subprocess.run(
        [blender_bin, "--background", "--factory-startup", "--python", runner_path],
        capture_output=True,
        text=True,
    )
    for line in proc.stdout.splitlines():
        if "T4_BENCH_JSON:" in line or "Error" in line:
            print(line)
    if proc.returncode != 0:
        print(proc.stderr[-2000:])
        raise RuntimeError(f"Blender failed with exit code {proc.returncode}")

    if args.jpeg_preview:
        prev_kb = make_safe_jpeg_preview(out_png, args.jpeg_preview)
        print(f"[Preview] Safe WebSocket JPEG saved: {args.jpeg_preview} ({prev_kb} KB)")


def run_glb_studio(blender_bin: str, args: argparse.Namespace) -> None:
    runner_path = "/tmp/colab_t4_glb_studio.py"
    glb_path = os.path.abspath(args.glb_studio)
    if not os.path.exists(glb_path):
        raise FileNotFoundError(f"GLB file not found: {glb_path}")
    out_png = args.output
    Path(out_png).parent.mkdir(parents=True, exist_ok=True)
    cam_xyz = tuple(float(v.strip()) for v in args.camera_loc.split(","))
    if len(cam_xyz) != 3:
        raise ValueError(f"--camera-loc must be x,y,z (got {args.camera_loc!r})")

    runner_code = f'''import json, os, time
import bpy
from mathutils import Vector

t0 = time.perf_counter()
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath={glb_path!r})

mesh_objs = [o for o in bpy.data.objects if o.type == "MESH"]
if not mesh_objs:
    raise RuntimeError("No mesh objects imported from GLB")

bpy.context.view_layer.update()
corners = [o.matrix_world @ Vector(c) for o in mesh_objs for c in o.bound_box]
xs = [c.x for c in corners]; ys = [c.y for c in corners]; zs = [c.z for c in corners]
cx, cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
extent = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
scale = 1.4 / (extent if extent > 0 else 1.0)

root = bpy.data.objects.new("StudioRoot", None)
bpy.context.collection.objects.link(root)
for o in mesh_objs:
    if o.parent is None:
        o.parent = root
root.scale = (scale, scale, scale)
root.location = (-cx * scale, -cy * scale, -min(zs) * scale)
bpy.context.view_layer.update()

for mat in bpy.data.materials:
    if mat.node_tree:
        for n in mat.node_tree.nodes:
            if n.type == "BSDF_PRINCIPLED":
                n.inputs["Roughness"].default_value = 0.62
                if "Specular IOR Level" in n.inputs:
                    n.inputs["Specular IOR Level"].default_value = 0.35

bpy.ops.mesh.primitive_plane_add(size=18.0, location=(0.0, 0.0, 0.0))
floor = bpy.context.active_object
fmat = bpy.data.materials.new("StudioFloor")
bsdf = fmat.node_tree.nodes.get("Principled BSDF")
bsdf.inputs["Base Color"].default_value = (0.045, 0.048, 0.056, 1.0)
bsdf.inputs["Roughness"].default_value = 0.42
if "Specular IOR Level" in bsdf.inputs:
    bsdf.inputs["Specular IOR Level"].default_value = 0.5
floor.data.materials.append(fmat)

world = bpy.data.worlds.new("StudioWorld")
bpy.context.scene.world = world
bg = world.node_tree.nodes.get("Background")
bg.inputs["Color"].default_value = (0.032, 0.034, 0.042, 1.0)
bg.inputs["Strength"].default_value = 0.55

def add_area(name, loc, target, energy, size, color):
    ld = bpy.data.lights.new(name, type="AREA")
    ld.energy = energy; ld.size = size; ld.color = color
    lo = bpy.data.objects.new(name, ld)
    bpy.context.collection.objects.link(lo)
    lo.location = loc
    lo.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()

z_mid = (max(zs) - min(zs)) * scale * 0.48
add_area("Key", (2.4, -2.1, 2.8), (0.0, 0.0, z_mid), 165.0, 1.8, (1.0, 0.93, 0.85))
add_area("Fill", (-2.6, -1.6, 1.9), (0.0, 0.0, z_mid), 55.0, 2.4, (0.82, 0.90, 1.0))
add_area("Rim", (-0.8, 2.6, 2.3), (0.0, 0.0, z_mid), 110.0, 1.6, (1.0, 0.88, 0.72))

cam_data = bpy.data.cameras.new("HeroCam")
cam_data.lens = {args.lens}
cam_obj = bpy.data.objects.new("HeroCam", cam_data)
bpy.context.collection.objects.link(cam_obj)
cam_loc = {cam_xyz!r}
cam_tgt = (0.0, 0.0, z_mid * 0.92)
cam_obj.location = cam_loc
cam_obj.rotation_euler = (Vector(cam_tgt) - Vector(cam_loc)).to_track_quat("-Z", "Y").to_euler()
bpy.context.scene.camera = cam_obj

scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "GPU"
scene.cycles.samples = {args.samples}
scene.cycles.use_denoising = True
try:
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
except Exception:
    pass

prefs = bpy.context.preferences.addons["cycles"].preferences
chosen_backend = "CPU"
active_devices = []
for backend in ("OPTIX", "CUDA"):
    try:
        prefs.compute_device_type = backend
        prefs.get_devices()
        gpus = [d for d in prefs.devices if d.type == backend]
        if gpus:
            for d in prefs.devices:
                d.use = (d.type == backend)
            chosen_backend = backend
            active_devices = [d.name for d in gpus]
            break
    except Exception:
        pass
if chosen_backend == "CPU":
    scene.cycles.device = "CPU"

scene.view_settings.view_transform = "AgX"
try:
    scene.view_settings.look = "AgX - Medium High Contrast"
except Exception:
    pass
scene.render.resolution_x = {args.width}
scene.render.resolution_y = {args.height}
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = {out_png!r}

t_build = time.perf_counter()
bpy.ops.render.render(write_still=True)
t_end = time.perf_counter()

result = {{
    "gpu": {{"backend": chosen_backend, "devices": active_devices}},
    "glb_studio": {glb_path!r},
    "resolution": "{args.width}x{args.height}",
    "samples": {args.samples},
    "build_s": round(t_build - t0, 2),
    "render_s": round(t_end - t_build, 2),
    "total_s": round(t_end - t0, 2),
    "size_kb": round(os.path.getsize({out_png!r}) / 1024.0, 1),
    "output_path": {out_png!r},
}}
print("T4_STUDIO_JSON:" + json.dumps(result))
'''
    with open(runner_path, "w", encoding="utf-8") as f:
        f.write(runner_code)

    proc = subprocess.run(
        [blender_bin, "--background", "--factory-startup", "--python", runner_path],
        capture_output=True,
        text=True,
    )
    for line in proc.stdout.splitlines():
        if "T4_STUDIO_JSON:" in line or "Error" in line:
            print(line)
    if proc.returncode != 0:
        print(proc.stderr[-2000:])
        raise RuntimeError(f"Blender failed with exit code {proc.returncode}")

    # Compress JPEG strictly in Colab host Python (PIL is not bundled in Blender's Python)
    if args.jpeg_preview:
        prev_kb = make_safe_jpeg_preview(out_png, args.jpeg_preview, max_width=1280, max_kb=180.0)
        print(f"[Preview] Safe WebSocket JPEG saved: {args.jpeg_preview} ({prev_kb} KB)")


def run_custom_script(blender_bin: str, args: argparse.Namespace) -> None:
    script_path = args.script or os.path.join(args.repo_dir, "designs", "smart_desk_v1", "render_luxury_v2.py")
    cmd = [
        blender_bin,
        "--background",
        "--factory-startup",
        "--python",
        script_path,
        "--",
        "--samples",
        str(args.samples),
        "--width",
        str(args.width),
        "--height",
        str(args.height),
    ]
    subprocess.run(cmd, check=True)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    do_render = args.render or args.quick_workstation or (args.glb_studio is not None) or (args.script is not None) or (
        not args.setup_blender and not args.sync_repo
    )

    blender_bin = os.path.join(args.blender_dir, "blender")
    if args.setup_blender:
        blender_bin = setup_blender(args.blender_dir)
    if args.sync_repo:
        sync_repo_and_textures(args.repo_dir)

    if do_render:
        if not os.path.exists(blender_bin):
            raise FileNotFoundError(f"Blender binary not found at {blender_bin}. Run with --setup-blender first.")
        if args.quick_workstation:
            run_quick_workstation(blender_bin, args)
        elif args.glb_studio is not None:
            run_glb_studio(blender_bin, args)
        else:
            run_custom_script(blender_bin, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
