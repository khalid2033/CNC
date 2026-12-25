"""Google Colab Tesla T4 pipeline for free AI Image-to-3D via Hunyuan3D-2mini-Turbo.

Designed specifically for Colab Free constraints (12.7 GB System RAM, 15 GB Tesla T4
VRAM, Python 3.13, transformers 5.x):
  - Clones Tencent-Hunyuan/Hunyuan3D-2 and installs only missing runtime deps
    without downgrading Colab's preinstalled transformers/diffusers stack.
  - Downloads only config.yaml + model.fp16.safetensors (3.65 GB) via hf_transfer.
  - Streams each submodule (model -> vae -> conditioner) in FP16 directly onto CUDA
    using safetensors.safe_open(assign=True) + gc.collect() (~6.4 GB peak CPU RAM).
  - Remaps transformers 5.x Dinov2Model attention/SwiGLU keys cleanly (strict=True).

Usage on Colab:
    python3 scripts/colab_hunyuan3d_t4.py --setup
    python3 scripts/colab_hunyuan3d_t4.py --download
    python3 scripts/colab_hunyuan3d_t4.py --input photo.png --output-glb /content/out.glb
"""

from __future__ import annotations

import argparse
import base64
import gc
import gzip
import json
import math
import os
import shutil
import subprocess
import sys
import time
import types
from pathlib import Path

HY3D_REPO_URL = "https://github.com/Tencent-Hunyuan/Hunyuan3D-2.git"
HY3D_MODEL_REPO = "tencent/Hunyuan3D-2mini"
HY3D_SUBFOLDER = "hunyuan3d-dit-v2-mini-turbo"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run Hunyuan3D-2mini-Turbo Image-to-3D on Colab Tesla T4.")
    p.add_argument("--setup", action="store_true", help="Clone Hunyuan3D-2 and install missing packages.")
    p.add_argument("--download", action="store_true", help="Download fp16 safetensors model weights only.")
    p.add_argument("--infer", action="store_true", help="Run Image-to-3D inference.")
    p.add_argument("--repo-dir", default="/content/Hunyuan3D-2", help="Hunyuan3D-2 clone directory.")
    p.add_argument("--cache-dir", default="/content/hy3d_cache", help="HY3DGEN_MODELS root cache directory.")
    p.add_argument("--input", default=None, help="Input image path (RGB or RGBA).")
    p.add_argument("--output-glb", default="/content/hunyuan3d_t4_out.glb", help="Output GLB path.")
    p.add_argument("--output-stl", default="/content/hunyuan3d_t4_out.stl", help="Output full-res STL path.")
    p.add_argument("--steps", type=int, default=5, help="Diffusion inference steps (default: 5).")
    p.add_argument("--octree", type=int, default=256, help="Octree resolution (default: 256).")
    p.add_argument("--num-chunks", type=int, default=20000, help="Volume decoding chunks (default: 20000).")
    p.add_argument("--seed", type=int, default=12345, help="Random seed.")
    p.add_argument(
        "--target-faces",
        type=int,
        default=40000,
        help="Target face count for GLB export (0 keeps raw mesh; STL always stays full-res).",
    )
    p.add_argument(
        "--prepare-chunks",
        default=None,
        help="Optional output path for gzip+base64 text file (for <=250KB WebSocket transfer).",
    )
    return p.parse_args(argv)


def setup_environment(repo_dir: str) -> None:
    t0 = time.perf_counter()
    if not os.path.exists(repo_dir):
        subprocess.run(["git", "clone", "--depth", "1", HY3D_REPO_URL, repo_dir], check=True)
    pkgs = ["hf_transfer", "trimesh", "omegaconf", "pygltflib", "rembg", "onnxruntime"]
    subprocess.run(["pip", "install", "-q", *pkgs], check=True)
    pm = subprocess.run(["pip", "install", "-q", "pymeshlab"], capture_output=True, text=True)
    print(f"[Setup] Hunyuan3D-2 ready at {repo_dir} | pymeshlab rc={pm.returncode} | {time.perf_counter() - t0:.2f}s")


def download_weights(cache_dir: str) -> None:
    from huggingface_hub import hf_hub_download

    local_dir = os.path.join(cache_dir, HY3D_MODEL_REPO)
    os.makedirs(local_dir, exist_ok=True)
    target_files = (f"{HY3D_SUBFOLDER}/config.yaml", f"{HY3D_SUBFOLDER}/model.fp16.safetensors")

    def _run_dl(use_fast: bool) -> None:
        if use_fast:
            os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
        else:
            os.environ.pop("HF_HUB_ENABLE_HF_TRANSFER", None)
        for fn in target_files:
            hf_hub_download(repo_id=HY3D_MODEL_REPO, filename=fn, local_dir=local_dir)

    t0 = time.perf_counter()
    try:
        _run_dl(True)
    except Exception as exc:
        print(f"[Download] hf_transfer fallback ({exc!r}); retrying standard downloader...")
        _run_dl(False)

    ckpt = os.path.join(local_dir, HY3D_SUBFOLDER, "model.fp16.safetensors")
    size_mb = round(os.path.getsize(ckpt) / (1024 * 1024), 1)
    print(f"[Download] Ready: {ckpt} ({size_mb} MB) in {time.perf_counter() - t0:.2f}s")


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


def _get_ram_used_gb() -> float:
    info: dict[str, int] = {}
    with open("/proc/meminfo", "r", encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            key = parts[0].rstrip(":")
            if key in ("MemTotal", "MemAvailable"):
                info[key] = int(parts[1])
    return round((info["MemTotal"] - info["MemAvailable"]) / (1024 * 1024), 2)


def run_inference(args: argparse.Namespace) -> dict:
    import torch
    import trimesh
    import yaml
    from PIL import Image

    if args.repo_dir not in sys.path:
        sys.path.insert(0, args.repo_dir)
    try:
        import pymeshlab  # noqa: F401
        has_pymeshlab = True
    except Exception:
        sys.modules["pymeshlab"] = types.SimpleNamespace()
        has_pymeshlab = False

    from hy3dgen.shapegen.pipelines import Hunyuan3DDiTFlowMatchingPipeline, instantiate_from_config

    model_dir = os.path.join(args.cache_dir, HY3D_MODEL_REPO, HY3D_SUBFOLDER)
    ckpt_path = os.path.join(model_dir, "model.fp16.safetensors")
    cfg_path = os.path.join(model_dir, "config.yaml")
    if not os.path.exists(ckpt_path) or not os.path.exists(cfg_path):
        raise FileNotFoundError(f"Missing weights/config in {model_dir}. Run with --download first.")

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
    try:
        pipeline.enable_flashvdm(topk_mode="merge")
    except Exception:
        pass
    load_s = round(time.perf_counter() - t_load0, 2)

    input_path = args.input or os.path.join(args.repo_dir, "assets", "demo.png")
    image = Image.open(input_path)
    if image.mode != "RGBA":
        try:
            from hy3dgen.rembg import BackgroundRemover

            image = BackgroundRemover()(image.convert("RGB"))
        except Exception:
            image = image.convert("RGBA")

    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()

    t_gen0 = time.perf_counter()
    mesh = pipeline(
        image=image,
        num_inference_steps=args.steps,
        octree_resolution=args.octree,
        num_chunks=args.num_chunks,
        generator=torch.manual_seed(args.seed),
        output_type="trimesh",
    )[0]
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

    if args.prepare_chunks:
        gz_path = str(out_glb) + ".gz"
        with open(out_glb, "rb") as fin, gzip.open(gz_path, "wb", compresslevel=9) as fout:
            shutil.copyfileobj(fin, fout)
        with open(gz_path, "rb") as f:
            b64_str = base64.b64encode(f.read()).decode("ascii")
        chunk_path = Path(args.prepare_chunks)
        chunk_path.parent.mkdir(parents=True, exist_ok=True)
        chunk_path.write_text(b64_str, encoding="ascii")
        metrics["gz_kb"] = round(os.path.getsize(gz_path) / 1024.0, 1)
        metrics["b64_len"] = len(b64_str)
        metrics["chunks_250k"] = int(math.ceil(len(b64_str) / 250000))

    print("HY3D_T4_JSON:" + json.dumps(metrics))
    return metrics


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    do_infer = args.infer or (args.input is not None) or (not args.setup and not args.download)

    if args.setup:
        setup_environment(args.repo_dir)
    if args.download:
        download_weights(args.cache_dir)
    if do_infer:
        run_inference(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
