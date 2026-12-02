"""H3 / Music 3 命令行构造的唯一定义点。"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Sequence


H3_BUDGET_GB = 40


def h3_adapter_worker(roots):
    """Use the bundled H3 Python, not the desk's dependency environment."""
    env = dict(roots.mlx_h3_env)
    python = roots.mlx_h3_cmd[0] if roots.mode == "bundle" else (
        os.environ.get("LOCALMODELDESK_MLX_H3_PYTHON") or str(roots.venv_python))
    return [str(python), "-s", str(roots.media_cli_dir / "h3_adapter_cli.py")], env


def build_image_command(image_python: Path, image_cli: Path, model_root: Path, *,
                        prompt: str, width: int, height: int, steps: int, seed: int,
                        output: Path, init_image: Path | None = None,
                        image_strength: float | None = None) -> list[str]:
    command = [str(image_python), "-s", str(image_cli), "--root", str(model_root),
               "--prompt", prompt, "--width", str(width), "--height", str(height),
               "--steps", str(steps), "--seed", str(seed), "--output", str(output)]
    if init_image is not None:
        command += ["--init-image", str(init_image), "--image-strength", str(image_strength)]
    return command


def build_h3_command(
    mlx_h3_cmd: Sequence[str],
    h3_root: Path,
    *,
    prompt: str,
    width: int,
    height: int,
    frames: int,
    steps: int,
    output: Path,
    first_frame: Path | None = None,
    last_frame: Path | None = None,
    ref_video: Path | None = None,
    ref_image: Path | None = None,
    ref_audio: Path | None = None,
    use_audio: bool = True,
    seed: int | None = None,
    turbo_lora: Path | None = None,
) -> list[str]:
    """Build the complete argv for an H3 video-generation invocation."""
    command = [
        *mlx_h3_cmd,
        prompt,
        "--tokenizer", str(h3_root / "tokenizer" / "tokenizer.json"),
        "--text-encoder", str(h3_root / "mlx-8bit" / "te_qwen3vl_a8g32.safetensors"),
        "--dit", str(h3_root / "mlx-8bit" / "dit_fl2va_a8g32.safetensors"),
        "--ref-dit", str(h3_root / "mlx-8bit" / "dit_ref2va_a8g32.safetensors"),
        "--video-vae", str(h3_root / "bf16" / "vae" / "minimax_h3_video_vae_fp16.safetensors"),
        "--audio-vae", str(h3_root / "bf16" / "vae" / "minimax_h3_audio_vae_fp32.safetensors"),
        "--width", str(width),
        "--height", str(height),
        "--frames", str(frames),
        "--steps", str(steps),
        "--budget", str(H3_BUDGET_GB),
        "--output", str(output),
    ]
    if seed is not None:
        command.extend(("--seed", str(seed)))
    if turbo_lora is not None:
        command.extend(("--turbo-lora", str(turbo_lora)))
    for flag, path in (("--first-frame", first_frame), ("--last-frame", last_frame),
                       ("--ref-video" if use_audio else "--ref-video-silent", ref_video),
                       ("--ref-image", ref_image), ("--ref-audio", ref_audio)):
        if path is not None:
            command.extend((flag, str(path)))
    return command


def build_music_command(
    music_python: Path,
    music3_cli: Path,
    music3_root: Path,
    *,
    caption: str,
    lyrics: str,
    duration: float,
    output: Path,
    seed: int | None = None,
) -> list[str]:
    """Build the complete argv for a Music 3 generation invocation."""
    command = [
        str(music_python),
        str(music3_cli),
        "--root", str(music3_root),
        "--caption", caption,
        "--lyrics", lyrics,
        "--duration", str(duration),
        "--output", str(output),
    ]
    if seed is not None:
        command += ["--seed", str(seed)]
    return command
