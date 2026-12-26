"""Google Colab Tesla T4 pipeline for AI Image-to-3D via Hunyuan3D-2.

Supports two tiers tailored for Colab Free constraints (12.7 GB System RAM,
15 GB Tesla T4 VRAM, Python 3.13, transformers 5.x, diffusers >= 0.3x):
  - --tier full (default, Gold Standard):
      tencent/Hunyuan3D-2 (hunyuan3d-dit-v2-0, 1.1B non-turbo) at steps=35,
      guidance_scale=5.5, octree=384 -> watertight geometry (~5.7 GB VRAM, ~6.3 GB RAM).
  - --tier mini (fast preview):
      tencent/Hunyuan3D-2mini (hunyuan3d-dit-v2-mini-turbo, 0.6B) at steps=5,
      octree=256 (~4.4 GB VRAM, ~5.1 GB RAM).

Optional full-color texture painting (--paint) uses non-turbo hunyuan3d-paint-v2-0
(EulerAncestralDiscreteScheduler, 30 steps) in an isolated Python subprocess so
shape VRAM/RAM is completely freed before painting (~9.3 GB VRAM, ~5.2 GB RAM).
By default, delight is skipped (--use-delight disabled) because clean RGBA-on-white
references preserve crisp dark/wood/screen details better on realistic scenes.

Usage on Colab:
    python3 scripts/colab_hunyuan3d_t4.py --setup [--setup-paint]
    python3 scripts/colab_hunyuan3d_t4.py --download [--tier full|mini] [--download-paint]
    python3 scripts/colab_hunyuan3d_t4.py --infer --input photo.jpg --tier full --paint \\
        --output-glb /content/out.glb --output-textured-glb /content/out_textured.glb
"""

from __future__ import annotations

import argparse
import base64
import gc
import gzip
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import types
from pathlib import Path

HY3D_REPO_URL = "https://github.com/Tencent-Hunyuan/Hunyuan3D-2.git"
SHAPE_TIERS = {
    "full": {
        "repo": "tencent/Hunyuan3D-2",
        "subfolder": "hunyuan3d-dit-v2-0",
        "steps": 35,
        "guidance_scale": 5.5,
        "octree": 384,
        "flashvdm": False,
    },
    "mini": {
        "repo": "tencent/Hunyuan3D-2mini",
        "subfolder": "hunyuan3d-dit-v2-mini-turbo",
        "steps": 5,
        "guidance_scale": None,
        "octree": 256,
        "flashvdm": True,
    },
}
PAINT_REPO = "tencent/Hunyuan3D-2"
PAINT_SUBFOLDER = "hunyuan3d-paint-v2-0"
DELIGHT_SUBFOLDER = "hunyuan3d-delight-v2-0"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run Hunyuan3D-2 Image-to-3D (and optional Paint v2.0) on Colab Tesla T4.")
    p.add_argument("--setup", action="store_true", help="Clone Hunyuan3D-2 and install missing shape packages.")
    p.add_argument("--setup-paint", action="store_true", help="Install paint deps and compile custom_rasterizer & differentiable_renderer.")
    p.add_argument("--download", action="store_true", help="Download FP16 safetensors shape weights for --tier.")
    p.add_argument("--download-paint", action="store_true", help="Download non-turbo hunyuan3d-paint-v2-0 weights (safetensors only where available).")
    p.add_argument("--infer", action="store_true", help="Run Image-to-3D shape inference.")
    p.add_argument("--paint", action="store_true", help="Run non-turbo hunyuan3d-paint-v2-0 texture painting (isolated subprocess if paired with --infer).")
    p.add_argument("--tier", choices=tuple(SHAPE_TIERS.keys()), default="full", help="Shape model tier: full (1.1B, default) or mini (0.6B turbo).")
    p.add_argument("--repo-dir", default="/content/Hunyuan3D-2", help="Hunyuan3D-2 clone directory.")
    p.add_argument("--cache-dir", default="/content/hy3d_cache", help="HY3DGEN_MODELS root cache directory.")
    p.add_argument("--input", default=None, help="Input image path (RGB or RGBA).")
    p.add_argument("--mesh-in", default=None, help="Input mesh path for standalone --paint stage (defaults to --output-glb).")
    p.add_argument("--output-glb", default="/content/hunyuan3d_t4_out.glb", help="Output shape GLB path.")
    p.add_argument("--output-stl", default="/content/hunyuan3d_t4_out.stl", help="Output full-res STL path.")
    p.add_argument("--output-textured-glb", default=None, help="Output textured GLB path for --paint (defaults to overwriting --output-glb).")
    p.add_argument("--steps", type=int, default=None, help="Diffusion inference steps (defaults: full=35, mini=5).")
    p.add_argument("--guidance-scale", type=float, default=None, help="Classifier-free guidance scale (default: full=5.5).")
    p.add_argument("--octree", type=int, default=None, help="Octree resolution (defaults: full=384, mini=256).")
    p.add_argument("--num-chunks", type=int, default=20000, help="Volume decoding chunks (default: 20000).")
    p.add_argument("--seed", type=int, default=12345, help="Random seed.")
    p.add_argument("--pad-ratio", type=float, default=0.06, help="Transparent border padding ratio after rembg (default: 0.06).")
    p.add_argument("--rembg-preview", default=None, help="Optional output path for <=60KB magenta-checkerboard rembg cutout JPEG.")
    p.add_argument(
        "--target-faces",
        type=int,
        default=40000,
        help="Target face count for GLB export (0 keeps raw mesh; STL always stays full-res).",
    )
    p.add_argument("--use-delight", action="store_true", help="Enable hunyuan3d-delight-v2-0 before painting (off by default to preserve dark/sharp detail).")
    p.add_argument("--texture-size", type=int, default=1024, help="UV render/texture atlas resolution for --paint (default: 1024).")
    p.add_argument("--sheet-preview", default="/content/multiviews_sheet.jpg", help="Compact <=80KB 6-view contact sheet JPEG for Quality Gate inspection.")
    p.add_argument(
        "--prepare-chunks",
        default=None,
        help="Optional output path for gzip+base64 text file (for <=250KB WebSocket transfer).",
    )
    return p.parse_args(argv)


def _get_ram_used_gb() -> float:
    info: dict[str, int] = {}
    with open("/proc/meminfo", "r", encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            key = parts[0].rstrip(":")
            if key in ("MemTotal", "MemAvailable"):
                info[key] = int(parts[1])
    return round((info["MemTotal"] - info["MemAvailable"]) / (1024 * 1024), 2)


def _save_safe_jpeg(im, dst_path: str, max_size: tuple[int, int] = (960, 640), max_kb: float = 80.0) -> float:
    out_im = im.convert("RGB").copy()
    out_im.thumbnail(max_size)
    Path(dst_path).parent.mkdir(parents=True, exist_ok=True)
    for q in (82, 72, 62, 50):
        out_im.save(dst_path, format="JPEG", quality=q, optimize=True)
        kb = os.path.getsize(dst_path) / 1024.0
        if kb <= max_kb:
            return round(kb, 1)
    return round(os.path.getsize(dst_path) / 1024.0, 1)


def _write_gz_b64(src_path: str, chunk_path: str) -> dict:
    gz_path = str(src_path) + ".gz"
    with open(src_path, "rb") as fin, gzip.open(gz_path, "wb", compresslevel=9) as fout:
        shutil.copyfileobj(fin, fout)
    with open(gz_path, "rb") as f:
        b64_str = base64.b64encode(f.read()).decode("ascii")
    out = Path(chunk_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(b64_str, encoding="ascii")
    return {
        "gz_kb": round(os.path.getsize(gz_path) / 1024.0, 1),
        "b64_len": len(b64_str),
        "chunks_250k": int(math.ceil(len(b64_str) / 250000)),
    }


def _recenter_rgba(image, border_ratio: float = 0.15):
    from PIL import Image

    if image.mode != "RGBA":
        return image.convert("RGBA")
    bbox = image.split()[-1].getbbox()
    if bbox is None:
        return image
    crop = image.crop(bbox)
    w, h = crop.size
    sq = int(max(w, h) / max(0.2, 1.0 - border_ratio))
    canvas = Image.new("RGBA", (sq, sq), (255, 255, 255, 0))
    canvas.paste(crop, ((sq - w) // 2, (sq - h) // 2))
    return canvas


def _prepare_cutout(input_path: str, repo_dir: str, pad_ratio: float, rembg_preview: str | None = None):
    import numpy as np
    from PIL import Image

    if repo_dir not in sys.path:
        sys.path.insert(0, repo_dir)

    image = Image.open(input_path)
    if image.mode != "RGBA":
        try:
            from hy3dgen.rembg import BackgroundRemover

            rgba = BackgroundRemover()(image.convert("RGB"))
        except Exception:
            rgba = image.convert("RGBA")
    else:
        rgba = image

    if rembg_preview:
        arr = np.array(rgba)
        alpha = arr[:, :, 3]
        h, w = arr.shape[:2]
        ys, xs = np.indices((h, w))
        checker = ((xs // 16 + ys // 16) % 2 == 0)
        bg = np.where(checker[:, :, None], np.array([255, 0, 255]), np.array([120, 0, 120])).astype(np.float32)
        a = (alpha.astype(np.float32) / 255.0)[:, :, None]
        comp = (arr[:, :, :3].astype(np.float32) * a + bg * (1.0 - a)).clip(0, 255).astype(np.uint8)
        kb = _save_safe_jpeg(Image.fromarray(comp), rembg_preview, max_size=(512, 512), max_kb=60.0)
        cov = round(float((alpha > 128).mean() * 100.0), 1)
        print(f"[Rembg] preview={rembg_preview} ({kb} KB) alpha_coverage={cov}%")

    if pad_ratio > 0:
        pad = int(max(rgba.size) * pad_ratio)
        canvas = Image.new("RGBA", (rgba.width + 2 * pad, rgba.height + 2 * pad), (0, 0, 0, 0))
        canvas.paste(rgba, (pad, pad))
        return canvas
    return rgba


def setup_environment(repo_dir: str) -> None:
    t0 = time.perf_counter()
    if not os.path.exists(repo_dir):
        subprocess.run(["git", "clone", "--depth", "1", HY3D_REPO_URL, repo_dir], check=True)
    pkgs = ["hf_transfer", "trimesh", "omegaconf", "pygltflib", "rembg", "onnxruntime"]
    subprocess.run(["pip", "install", "-q", *pkgs], check=True)
    pm = subprocess.run(["pip", "install", "-q", "pymeshlab"], capture_output=True, text=True)
    print(f"[Setup] Hunyuan3D-2 ready at {repo_dir} | pymeshlab rc={pm.returncode} | {time.perf_counter() - t0:.2f}s")


def setup_paint_environment(repo_dir: str) -> None:
    t0 = time.perf_counter()
    if not os.path.exists(repo_dir):
        subprocess.run(["git", "clone", "--depth", "1", HY3D_REPO_URL, repo_dir], check=True)
    subprocess.run(["pip", "install", "-q", "xatlas", "pybind11", "opencv-python-headless", "ninja"], check=True)

    env = os.environ.copy()
    env["MAX_JOBS"] = "2"
    cr_dir = os.path.join(repo_dir, "hy3dgen", "texgen", "custom_rasterizer")
    dr_dir = os.path.join(repo_dir, "hy3dgen", "texgen", "differentiable_renderer")
    subprocess.run([sys.executable, "setup.py", "install"], cwd=cr_dir, env=env, check=True)
    subprocess.run([sys.executable, "setup.py", "install"], cwd=dr_dir, env=env, check=True)
    print(f"[Setup-Paint] custom_rasterizer & differentiable_renderer ready in {time.perf_counter() - t0:.2f}s")


def _download_with_fallback(fn) -> None:
    try:
        os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
        fn()
    except Exception as exc:
        print(f"[Download] hf_transfer fallback ({exc!r}); retrying standard downloader...")
        os.environ.pop("HF_HUB_ENABLE_HF_TRANSFER", None)
        fn()


def download_weights(cache_dir: str, tier: str) -> None:
    from huggingface_hub import hf_hub_download

    spec = SHAPE_TIERS[tier]
    local_dir = os.path.join(cache_dir, spec["repo"])
    os.makedirs(local_dir, exist_ok=True)
    target_files = (f"{spec['subfolder']}/config.yaml", f"{spec['subfolder']}/model.fp16.safetensors")

    t0 = time.perf_counter()
    _download_with_fallback(
        lambda: [hf_hub_download(repo_id=spec["repo"], filename=fn, local_dir=local_dir) for fn in target_files]
    )
    ckpt = os.path.join(local_dir, spec["subfolder"], "model.fp16.safetensors")
    size_mb = round(os.path.getsize(ckpt) / (1024 * 1024), 1)
    print(f"[Download] tier={tier} ready: {ckpt} ({size_mb} MB) in {time.perf_counter() - t0:.2f}s")


def download_paint_weights(cache_dir: str, use_delight: bool = False) -> None:
    from huggingface_hub import snapshot_download

    local_dir = os.path.join(cache_dir, PAINT_REPO)
    os.makedirs(local_dir, exist_ok=True)
    t0 = time.perf_counter()

    def _run() -> None:
        snapshot_download(
            repo_id=PAINT_REPO,
            local_dir=local_dir,
            allow_patterns=[f"{PAINT_SUBFOLDER}/*"],
            ignore_patterns=["*/unet/diffusion_pytorch_model.bin", "*/vae/diffusion_pytorch_model.bin"],
        )
        if use_delight:
            snapshot_download(
                repo_id=PAINT_REPO,
                local_dir=local_dir,
                allow_patterns=[f"{DELIGHT_SUBFOLDER}/*"],
            )

    _download_with_fallback(_run)
    print(f"[Download-Paint] {PAINT_SUBFOLDER} (delight={use_delight}) ready in {time.perf_counter() - t0:.2f}s")


def _load_sub_sd(ckpt_path: str, prefix: str, dtype) -> dict:
    import safetensors

    sd = {}
    dot = prefix + "."
    with safetensors.safe_open(ckpt_path, framework="pt", device="cpu") as sf:
        for key in sf.keys():
            if key.startswith(dot):
                sd[key[len(dot):]] = sf.get_tensor(key).to(dtype=dtype)
    return sd


def _remap_conditioner_sd_v5(sd: dict, target_keys: set[str]) -> dict:
    """Map transformers 4.x Dinov2Model weights to transformers 5.x naming."""
    if not any(".attention.q_proj." in k for k in target_keys):
        return sd

    out = {}
    for key, val in sd.items():
        if ".mlp.weights_in." in key:
            half = val.shape[0] // 2
            out[key.replace(".mlp.weights_in.", ".mlp.gate_proj.")] = val[:half].clone()
            out[key.replace(".mlp.weights_in.", ".mlp.up_proj.")] = val[half:].clone()
        elif ".mlp.weights_out." in key:
            out[key.replace(".mlp.weights_out.", ".mlp.down_proj.")] = val
        elif ".attention.attention.query." in key:
            out[key.replace(".attention.attention.query.", ".attention.q_proj.")] = val
        elif ".attention.attention.key." in key:
            out[key.replace(".attention.attention.key.", ".attention.k_proj.")] = val
        elif ".attention.attention.value." in key:
            out[key.replace(".attention.attention.value.", ".attention.v_proj.")] = val
        elif ".attention.output.dense." in key:
            out[key.replace(".attention.output.dense.", ".attention.o_proj.")] = val
        else:
            out[key] = val
    return out


def _patch_paint_runtime(repo_dir: str, mv_dir: str) -> None:
    """Patch diffusers trust_remote_code and FP16 safetensors UNet loader cleanly."""
    mv_utils = os.path.join(repo_dir, "hy3dgen", "texgen", "utils", "multiview_utils.py")
    if os.path.exists(mv_utils):
        txt = Path(mv_utils).read_text(encoding="utf-8")
        if "trust_remote_code=True" not in txt:
            new_txt = txt.replace(
                "custom_pipeline=custom_pipeline_path, torch_dtype=torch.float16)",
                "custom_pipeline=custom_pipeline_path, torch_dtype=torch.float16, trust_remote_code=True)",
            )
            Path(mv_utils).write_text(new_txt, encoding="utf-8")

    mod_path = os.path.join(mv_dir, "unet", "modules.py")
    if os.path.exists(mod_path):
        txt = Path(mod_path).read_text(encoding="utf-8")
        if "diffusion_pytorch_model.safetensors" not in txt:
            pattern = r"    @staticmethod\n    def from_pretrained\(.*?\n        return unet"
            replacement = """    @staticmethod
    def from_pretrained(pretrained_model_name_or_path, **kwargs):
        import gc
        torch_dtype = kwargs.pop('torch_dtype', torch.float32)
        config_path = os.path.join(pretrained_model_name_or_path, 'config.json')
        st_path = os.path.join(pretrained_model_name_or_path, 'diffusion_pytorch_model.safetensors')
        bin_path = os.path.join(pretrained_model_name_or_path, 'diffusion_pytorch_model.bin')
        with open(config_path, 'r', encoding='utf-8') as file:
            config = json.load(file)
        prev_dtype = torch.get_default_dtype()
        torch.set_default_dtype(torch_dtype)
        try:
            unet = UNet2DConditionModel(**config)
            unet = UNet2p5DConditionModel(unet)
            if os.path.exists(st_path):
                from safetensors.torch import load_file
                unet_ckpt = load_file(st_path, device='cpu')
            else:
                unet_ckpt = torch.load(bin_path, map_location='cpu', weights_only=True)
            for k in list(unet_ckpt.keys()):
                unet_ckpt[k] = unet_ckpt[k].to(dtype=torch_dtype)
            res = unet.load_state_dict(unet_ckpt, strict=False, assign=True)
            assert len(res.missing_keys) == 0, f'Missing keys: {res.missing_keys}'
            print(f'[UNet] Loaded clean | missing=0 | unexpected={len(res.unexpected_keys)}')
            del unet_ckpt
            gc.collect()
        finally:
            torch.set_default_dtype(prev_dtype)
        unet = unet.to(torch_dtype)
        return unet"""
            new_txt, count = re.subn(pattern, replacement, txt, count=1, flags=re.S)
            if count == 1:
                Path(mod_path).write_text(new_txt, encoding="utf-8")

    # Clear cached dynamic diffusers module so patches take effect immediately
    cache_mod = os.path.expanduser("~/.cache/huggingface/modules/diffusers_modules/local/modules.py")
    if os.path.exists(cache_mod):
        os.remove(cache_mod)
    cache_py = os.path.expanduser("~/.cache/huggingface/modules/diffusers_modules/local/__pycache__")
    if os.path.exists(cache_py):
        shutil.rmtree(cache_py, ignore_errors=True)


def run_shape_inference(args: argparse.Namespace, prepare_chunks: str | None) -> dict:
    import torch
    import trimesh
    import yaml

    spec = SHAPE_TIERS[args.tier]
    steps = args.steps if args.steps is not None else spec["steps"]
    octree = args.octree if args.octree is not None else spec["octree"]
    guidance = args.guidance_scale if args.guidance_scale is not None else spec["guidance_scale"]

    if args.repo_dir not in sys.path:
        sys.path.insert(0, args.repo_dir)
    try:
        import pymeshlab  # noqa: F401
        has_pymeshlab = True
    except Exception:
        sys.modules["pymeshlab"] = types.SimpleNamespace()
        has_pymeshlab = False

    from hy3dgen.shapegen.pipelines import Hunyuan3DDiTFlowMatchingPipeline, instantiate_from_config

    model_dir = os.path.join(args.cache_dir, spec["repo"], spec["subfolder"])
    ckpt_path = os.path.join(model_dir, "model.fp16.safetensors")
    cfg_path = os.path.join(model_dir, "config.yaml")
    if not os.path.exists(ckpt_path) or not os.path.exists(cfg_path):
        raise FileNotFoundError(f"Missing weights/config in {model_dir}. Run with --download --tier {args.tier} first.")

    with open(cfg_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    t_load0 = time.perf_counter()
    prev_dtype = torch.get_default_dtype()
    torch.set_default_dtype(torch.float16)
    try:
        model = instantiate_from_config(config["model"])
        sd = _load_sub_sd(ckpt_path, "model", torch.float16)
        model.load_state_dict(sd, strict=True, assign=True)
        del sd
        model = model.to("cuda", dtype=torch.float16).eval()
        gc.collect()

        vae = instantiate_from_config(config["vae"])
        sd = _load_sub_sd(ckpt_path, "vae", torch.float16)
        vae.load_state_dict(sd, strict=False, assign=True)
        del sd
        vae = vae.to("cuda", dtype=torch.float16).eval()
        gc.collect()

        cond_cfg = config["conditioner"]
        cond_cfg["params"]["main_image_encoder"]["kwargs"]["config"]["torch_dtype"] = "float16"
        conditioner = instantiate_from_config(cond_cfg)
        sd = _load_sub_sd(ckpt_path, "conditioner", torch.float16)
        sd = _remap_conditioner_sd_v5(sd, set(conditioner.state_dict().keys()))
        conditioner.load_state_dict(sd, strict=True, assign=True)
        del sd
        conditioner = conditioner.to("cuda", dtype=torch.float16).eval()
        gc.collect()

        image_processor = instantiate_from_config(config["image_processor"])
        scheduler = instantiate_from_config(config["scheduler"])
    finally:
        torch.set_default_dtype(prev_dtype)

    pipeline = Hunyuan3DDiTFlowMatchingPipeline(
        vae=vae,
        model=model,
        scheduler=scheduler,
        conditioner=conditioner,
        image_processor=image_processor,
        device="cuda",
        dtype=torch.float16,
    )
    if spec["flashvdm"]:
        try:
            pipeline.enable_flashvdm(topk_mode="merge")
        except Exception:
            pass
    load_s = round(time.perf_counter() - t_load0, 2)

    input_path = args.input or os.path.join(args.repo_dir, "assets", "demo.png")
    image = _prepare_cutout(input_path, args.repo_dir, args.pad_ratio, args.rembg_preview)

    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()

    infer_kwargs: dict = {
        "image": image,
        "num_inference_steps": steps,
        "octree_resolution": octree,
        "num_chunks": args.num_chunks,
        "generator": torch.manual_seed(args.seed),
        "output_type": "trimesh",
    }
    if guidance is not None:
        infer_kwargs["guidance_scale"] = guidance

    t_gen0 = time.perf_counter()
    mesh = pipeline(**infer_kwargs)[0]
    torch.cuda.synchronize()
    gen_s = round(time.perf_counter() - t_gen0, 2)
    vram_peak_gb = round(torch.cuda.max_memory_allocated() / (1024**3), 2)
    ram_used_gb = _get_ram_used_gb()

    out_glb = Path(args.output_glb)
    out_stl = Path(args.output_stl)
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    out_stl.parent.mkdir(parents=True, exist_ok=True)

    raw_vertices = int(len(mesh.vertices))
    raw_faces = int(len(mesh.faces))
    mesh.export(str(out_stl))

    glb_mesh = mesh
    if args.target_faces > 0 and raw_faces > args.target_faces and has_pymeshlab:
        import pymeshlab

        tmp_ply = str(out_glb.with_suffix(".decim.ply"))
        ms = pymeshlab.MeshSet()
        ms.load_new_mesh(str(out_stl))
        ms.meshing_decimation_quadric_edge_collapse(
            targetfacenum=args.target_faces,
            preserveboundary=True,
            preservenormal=True,
        )
        ms.save_current_mesh(tmp_ply)
        glb_mesh = trimesh.load(tmp_ply, force="mesh")
        if os.path.exists(tmp_ply):
            os.remove(tmp_ply)

    glb_mesh.export(str(out_glb))

    metrics: dict = {
        "tier": args.tier,
        "steps": steps,
        "octree": octree,
        "guidance_scale": guidance,
        "load_s": load_s,
        "gen_s": gen_s,
        "vram_peak_gb": vram_peak_gb,
        "ram_used_gb": ram_used_gb,
        "raw_vertices": raw_vertices,
        "raw_faces": raw_faces,
        "vertices": int(len(glb_mesh.vertices)),
        "faces": int(len(glb_mesh.faces)),
        "is_watertight": bool(glb_mesh.is_watertight),
        "glb_kb": round(out_glb.stat().st_size / 1024.0, 1),
        "stl_kb": round(out_stl.stat().st_size / 1024.0, 1),
        "output_glb": str(out_glb),
        "output_stl": str(out_stl),
    }

    if prepare_chunks:
        metrics.update(_write_gz_b64(str(out_glb), prepare_chunks))

    print("HY3D_T4_JSON:" + json.dumps(metrics))
    return metrics


def _run_delight_only(input_rgb_or_rgba: str, out_png: str, cache_dir: str, repo_dir: str) -> None:
    import torch
    from PIL import Image

    if repo_dir not in sys.path:
        sys.path.insert(0, repo_dir)
    from hy3dgen.texgen.utils.dehighlight_utils import Light_Shadow_Remover

    class _Cfg:
        device = "cuda"
        light_remover_ckpt_path = os.path.join(cache_dir, PAINT_REPO, DELIGHT_SUBFOLDER)

    if not os.path.exists(_Cfg.light_remover_ckpt_path):
        raise FileNotFoundError(f"Missing delight weights at {_Cfg.light_remover_ckpt_path}. Run --download-paint --use-delight first.")

    delight = Light_Shadow_Remover(_Cfg())
    im = Image.open(input_rgb_or_rgba).convert("RGBA")
    out = delight(_recenter_rgba(im, border_ratio=0.15))
    out.convert("RGB").save(out_png)
    print(f"[Delight] Saved {out_png}")


def run_paint(args: argparse.Namespace) -> dict:
    import numpy as np
    import torch
    import trimesh
    from PIL import Image

    if args.repo_dir not in sys.path:
        sys.path.insert(0, args.repo_dir)

    mesh_in = args.mesh_in or args.output_glb
    if not os.path.exists(mesh_in):
        raise FileNotFoundError(f"Input mesh for --paint not found: {mesh_in}")
    input_path = args.input or os.path.join(args.repo_dir, "assets", "demo.png")
    out_glb = args.output_textured_glb or args.output_glb

    mv_dir = os.path.join(args.cache_dir, PAINT_REPO, PAINT_SUBFOLDER)
    if not os.path.exists(mv_dir):
        raise FileNotFoundError(f"Missing paint weights in {mv_dir}. Run with --download-paint first.")

    _patch_paint_runtime(args.repo_dir, mv_dir)

    # Prepare clean square white-background RGB reference (or optional isolated delight pass)
    t0 = time.perf_counter()
    rgba = _prepare_cutout(input_path, args.repo_dir, args.pad_ratio, args.rembg_preview)
    tmp_rgba = str(Path(out_glb).with_suffix(".paint_rgba.png"))
    tmp_ref = str(Path(out_glb).with_suffix(".paint_ref.png"))
    rgba.save(tmp_rgba)

    if args.use_delight:
        subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    f"import sys; sys.path.insert(0, {str(Path(__file__).parent)!r}); "
                    f"import colab_hunyuan3d_t4 as m; "
                    f"m._run_delight_only({tmp_rgba!r}, {tmp_ref!r}, {args.cache_dir!r}, {args.repo_dir!r})"
                ),
            ],
            check=True,
        )
        ref_im = Image.open(tmp_ref).convert("RGB")
    else:
        centered = _recenter_rgba(rgba, border_ratio=0.15)
        bg = Image.new("RGB", centered.size, (255, 255, 255))
        bg.paste(centered, mask=centered.split()[-1])
        ref_im = bg.resize((512, 512), Image.Resampling.LANCZOS)
        ref_im.save(tmp_ref)

    from hy3dgen.texgen.differentiable_renderer.mesh_render import MeshRender
    from hy3dgen.texgen.pipelines import Hunyuan3DPaintPipeline, Hunyuan3DTexGenConfig
    from hy3dgen.texgen.utils.multiview_utils import Multiview_Diffusion_Net
    from hy3dgen.texgen.utils.uv_warp_utils import mesh_uv_wrap

    class _LitePaintCfg(Hunyuan3DTexGenConfig):
        def __init__(self, multiview_ckpt_path: str, texture_size: int):
            self.device = "cuda"
            self.light_remover_ckpt_path = ""
            self.multiview_ckpt_path = multiview_ckpt_path
            self.candidate_camera_azims = [0, 90, 180, 270, 0, 180]
            self.candidate_camera_elevs = [0, 0, 0, 0, 90, -90]
            self.candidate_view_weights = [1.0, 0.1, 0.5, 0.1, 0.05, 0.05]
            self.render_size = texture_size
            self.texture_size = texture_size
            self.bake_exp = 4
            self.merge_method = "fast"
            self.pipe_dict = {"hunyuan3d-paint-v2-0": "hunyuanpaint"}
            self.pipe_name = "hunyuanpaint"

    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()

    cfg = _LitePaintCfg(mv_dir, args.texture_size)
    pipe = object.__new__(Hunyuan3DPaintPipeline)
    pipe.config = cfg
    pipe.models = {}
    pipe.render = MeshRender(default_resolution=cfg.render_size, texture_size=cfg.texture_size)

    mesh = trimesh.load(mesh_in, force="mesh")
    mesh = mesh_uv_wrap(mesh)
    pipe.render.load_mesh(mesh)

    azims, elevs, weights = cfg.candidate_camera_azims, cfg.candidate_camera_elevs, cfg.candidate_view_weights
    normal_maps = pipe.render_normal_multiview(elevs, azims, use_abs_coor=True)
    position_maps = pipe.render_position_multiview(elevs, azims)
    camera_info = [
        (((a // 30) + 9) % 12) // {-20: 1, 0: 1, 20: 1, -90: 3, 90: 3}[e]
        + {-20: 0, 0: 12, 20: 24, -90: 36, 90: 40}[e]
        for a, e in zip(azims, elevs)
    ]

    mv_net = Multiview_Diffusion_Net(cfg)
    for fn_name in ("enable_vae_slicing", "enable_attention_slicing"):
        fn = getattr(mv_net.pipeline, fn_name, None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass

    t_mv = time.perf_counter()
    multiviews = mv_net([ref_im], normal_maps + position_maps, camera_info)
    mv_s = round(time.perf_counter() - t_mv, 2)
    vram_peak_gb = round(torch.cuda.max_memory_allocated() / (1024**3), 2)
    ram_peak_gb = _get_ram_used_gb()

    del mv_net
    torch.cuda.empty_cache()
    gc.collect()

    sheet_kb = 0.0
    if args.sheet_preview:
        sheet = Image.new("RGB", (512 * 3, 512 * 2), (24, 24, 28))
        for i, v in enumerate(multiviews):
            sheet.paste(v.resize((512, 512)), ((i % 3) * 512, (i // 3) * 512))
        sheet_kb = _save_safe_jpeg(sheet, args.sheet_preview, max_size=(960, 640), max_kb=80.0)

    multiviews = [v.resize((cfg.render_size, cfg.render_size)) for v in multiviews]
    texture, mask = pipe.bake_from_multiview(multiviews, elevs, azims, weights, method=cfg.merge_method)
    mask_np = (mask.squeeze(-1).cpu().numpy() * 255).astype(np.uint8)
    texture = pipe.texture_inpaint(texture, mask_np)
    pipe.render.set_texture(texture)
    textured_mesh = pipe.render.save_mesh()

    out_path = Path(out_glb)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    textured_mesh.export(str(out_path))

    for tmp in (tmp_rgba, tmp_ref):
        if os.path.exists(tmp):
            os.remove(tmp)

    metrics: dict = {
        "mesh_in": mesh_in,
        "output_textured_glb": str(out_path),
        "texture_size": args.texture_size,
        "use_delight": args.use_delight,
        "mv_s": mv_s,
        "total_s": round(time.perf_counter() - t0, 2),
        "vram_peak_gb": vram_peak_gb,
        "ram_peak_gb": ram_peak_gb,
        "glb_kb": round(out_path.stat().st_size / 1024.0, 1),
        "sheet_preview": args.sheet_preview,
        "sheet_kb": sheet_kb,
    }
    if args.prepare_chunks:
        metrics.update(_write_gz_b64(str(out_path), args.prepare_chunks))

    print("HY3D_T4_PAINT_JSON:" + json.dumps(metrics))
    return metrics


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    explicit_mode = args.setup or args.setup_paint or args.download or args.download_paint or args.infer or args.paint
    do_infer = args.infer or (args.input is not None and not args.paint) or (not explicit_mode)

    if args.setup:
        setup_environment(args.repo_dir)
    if args.setup_paint:
        setup_paint_environment(args.repo_dir)
    if args.download:
        download_weights(args.cache_dir, args.tier)
    if args.download_paint:
        download_paint_weights(args.cache_dir, use_delight=args.use_delight)

    if do_infer and args.paint:
        # Strict subprocess isolation: free 100% of shape VRAM/RAM before running paint
        run_shape_inference(args, prepare_chunks=None)
        paint_cmd = [
            sys.executable,
            "-u",
            os.path.abspath(__file__),
            "--paint",
            "--mesh-in",
            args.output_glb,
            "--output-textured-glb",
            args.output_textured_glb or args.output_glb,
            "--repo-dir",
            args.repo_dir,
            "--cache-dir",
            args.cache_dir,
            "--pad-ratio",
            str(args.pad_ratio),
            "--texture-size",
            str(args.texture_size),
        ]
        if args.input:
            paint_cmd.extend(["--input", args.input])
        if args.use_delight:
            paint_cmd.append("--use-delight")
        if args.sheet_preview:
            paint_cmd.extend(["--sheet-preview", args.sheet_preview])
        if args.prepare_chunks:
            paint_cmd.extend(["--prepare-chunks", args.prepare_chunks])
        subprocess.run(paint_cmd, check=True)
    elif do_infer:
        run_shape_inference(args, prepare_chunks=args.prepare_chunks)
    elif args.paint:
        run_paint(args)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
