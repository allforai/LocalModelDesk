"""Process-local adapter bridge for the pinned mlx-h3 runner.

The worker receives only a verified local file and a catalog recipe. Ordinary
H3 and Larry use the upstream command unchanged. Style adapters leave the
base schedule alone. Pika uses its published paired re-noise schedule.
"""
from __future__ import annotations

import math
import re
import sys
from functools import partial
from pathlib import Path


_META = {"base_model": "MiniMax-H3", "dtype": "bfloat16",
         "application": "W_eff = W + lora_B @ lora_A"}
_KOHYA = re.compile(r"lora_unet_blocks_(\d+)_(attn_out_proj|attn_qkv_proj|mlp_fc1|mlp_fc2)")
_MODULES = {"attn_out_proj": "attn.out_proj", "attn_qkv_proj": "attn.qkv_proj",
            "mlp_fc1": "mlp.fc1", "mlp_fc2": "mlp.fc2"}


def normalized_pairs(weights, encoding, mx):
    """Consume every source tensor, with explicit layout and alpha handling."""
    used = set()

    def take(key):
        value = weights[key]
        used.add(key)
        return value

    def pair(module, a_suffix, b_suffix):
        a, b = take(module + a_suffix), take(module + b_suffix)
        if (a.ndim != 2 or b.ndim != 2 or a.shape[0] == 0 or a.shape[0] != b.shape[1]
                or any(x.dtype not in (mx.float32, mx.float16, mx.bfloat16) for x in (a, b))):
            raise ValueError(f"Invalid H3 LoRA pair: {module}")
        return a, b

    def scaled(module, a, b):
        name = module + ".alpha"
        if name not in weights:
            return b
        alpha = float(take(name).item())
        if not math.isfinite(alpha) or alpha <= 0:
            raise ValueError(f"Invalid LoRA alpha: {module}")
        return b * (alpha / a.shape[0])

    if encoding == "pika_peft":
        a_suffix, b_suffix = ".lora_A.default.weight", ".lora_B.default.weight"
        blocks = [(f"transformer_blocks.{i}", f"blocks.{i}") for i in range(50)]
        blocks += [(f"token_refiner.refiner_blocks.{i}", f"token_refiner.blocks.{i}") for i in range(2)]
        for source, target in blocks:
            triplet = [pair(f"{source}.attn.to_{p}", a_suffix, b_suffix) for p in "qkv"]
            if len({(a.shape, b.shape) for a, b in triplet}) != 1 or triplet[0][0].shape[0] != 128:
                raise ValueError(f"Invalid split QKV LoRA: {source}")
            q, k, v = (b.astype(mx.bfloat16) for _, b in triplet)
            zero = mx.zeros_like(q)
            # mlx-h3 stores all Q rows, then all K, then all V.
            b = mx.concatenate([mx.concatenate(row, axis=1)
                                for row in ((q, zero, zero), (zero, k, zero), (zero, zero, v))])
            yield target + ".attn.qkv_proj", mx.concatenate([a for a, _ in triplet]), b
            for original, renamed in (("attn.to_out.0", "attn.out_proj"),
                                      ("ff.net.0.proj", "mlp.fc1"), ("ff.net.2", "mlp.fc2")):
                a, b = pair(f"{source}.{original}", a_suffix, b_suffix)
                if a.shape[0] != 128:
                    raise ValueError(f"Invalid Pika LoRA rank: {source}.{original}")
                if renamed == "mlp.fc1":
                    value, gate = mx.split(b, 2, axis=0)
                    b = mx.concatenate((gate, value), axis=0)
                yield f"{target}.{renamed}", a, b
    elif encoding == "kohya":
        suffix = ".lora_down.weight"
        for key in sorted(weights):
            source = key.removesuffix(suffix)
            if source == key:
                continue
            match = _KOHYA.fullmatch(source)
            if not match:
                raise ValueError(f"Unknown Kohya H3 module: {source}")
            a, b = pair(source, suffix, ".lora_up.weight")
            if source + ".alpha" not in weights:
                raise ValueError(f"Missing Kohya LoRA alpha: {source}")
            yield f"blocks.{match[1]}.{_MODULES[match[2]]}", a, scaled(source, a, b)
    elif encoding in {"comfy", "fused_peft"}:
        a_suffix, b_suffix = (".lora_A.weight", ".lora_B.weight") if encoding == "comfy" else (
            ".lora_A.default.weight", ".lora_B.default.weight")
        for key in sorted(weights):
            source = key.removesuffix(a_suffix)
            if source != key:
                a, b = pair(source, a_suffix, b_suffix)
                yield source.removeprefix("diffusion_model."), a, scaled(source, a, b)
    else:
        raise ValueError(f"Unsupported H3 LoRA format: {encoding}")
    if not used or used != set(weights):
        raise ValueError(f"Unrecognized H3 LoRA tensors: {sorted(set(weights) - used)[:4]}")


def attach_adapter(model, path, encoding, strength):
    import mlx.core as mx
    from mlx_h3 import lora

    output, header = {}, {}
    for module, a, b in normalized_pairs(mx.load(str(path)), encoding, mx):
        for suffix, weight in ((lora.A_SUFFIX, a), (lora.B_SUFFIX, b)):
            key = module + suffix
            if key in output:
                raise ValueError(f"Duplicate LoRA target: {module}")
            output[key] = weight.astype(mx.bfloat16)
            header[key] = {"shape": weight.shape, "dtype": "BF16"}
    pairs = lora.attach(model, header, _META, output, strength=strength)
    mx.eval(output)
    print(f"H3 LoRA attached: {len(pairs)} layers ({encoding}, strength {strength:g})", flush=True)


def flex_schedule(steps):
    from mlx_h3 import sampler

    if steps != 6:
        raise ValueError("Pika Flex requires six steps")
    knots = (1., .75, .50, .25, .10, .04, 0.)
    def shifted(shift):
        return tuple(shift * t / (1 + (shift - 1) * t) for t in knots)
    return sampler.SigmaSchedule(shifted(12.), shifted(3.), 12., 3.)


def flex_denoise(model, video, audio, text, packed, sigmas, *, seed, guard=None,
                 on_step=None, **conditioning):
    import mlx.core as mx
    from mlx_h3 import sampler

    conditioning = {k: v for k, v in conditioning.items() if v is not None}
    key = mx.random.key((seed + 1) % (2**32))
    for i in range(sigmas.steps):
        v, a = sigmas.video[i], sigmas.audio[i]
        velocity_v, velocity_a = model(video, audio, text, packed, sigma_video=v,
                                       sigma_audio=a, step_index=i, **conditioning)
        video, audio = sampler._denoised(video, velocity_v, v), sampler._denoised(audio, velocity_a, a)
        if i + 1 < sigmas.steps:
            key, vk, ak = mx.random.split(key, 3)
            nv, na = sigmas.video[i + 1], sigmas.audio[i + 1]
            video = video * (1 - nv) + mx.random.normal(video.shape, key=vk) * nv
            audio = audio * (1 - na) + mx.random.normal(audio.shape, key=ak) * na
        mx.eval(video, audio)
        if guard is not None:
            guard.check(f"Pika step {i + 1}/{sigmas.steps}")
        if on_step is not None:
            on_step(i + 1, sigmas.steps, v, a)
    return video, audio


def main():
    from mlx_h3 import loading, sampler
    from mlx_h3.cli import main as upstream

    if sys.argv[1:] == ["--check"]:
        from mlx_h3 import lora
        assert callable(loading.load_dit) and callable(lora.attach) and callable(sampler.denoiser)
        assert callable(sampler._denoised)
        return 0
    # These are internal argv positions prepended by the desk, not user options.
    path, encoding, strength, profile, seed, trigger, *args = sys.argv[1:]
    if not Path(path).is_file() or not math.isfinite(float(strength)) or profile not in {"base", "pika", "lightx"}:
        raise ValueError("Invalid H3 adapter recipe")
    if trigger and not args[0].lstrip().casefold().startswith(trigger.casefold()):
        args[0] = f"{trigger}\n{args[0]}"
    sys.argv[1:] = args
    base_load, base_schedule, base_denoiser = loading.load_dit, sampler.schedule, sampler.denoiser

    def load(*pos, **kw):
        # Attach after loading. Alpha / rank is applied exactly once; the base stays quantized.
        model = base_load(*pos, **kw)
        attach_adapter(model, path, encoding, float(strength))
        return model

    loading.load_dit = load
    if profile == "pika":
        sampler.schedule = flex_schedule
        sampler.denoiser = lambda _: partial(flex_denoise, seed=int(seed))
    elif profile == "lightx":
        sampler.schedule = partial(base_schedule, video_shift=6.0, audio_shift=3.0)
        sampler.denoiser = lambda _: sampler.denoise_euler
    try:
        return upstream()
    finally:
        loading.load_dit, sampler.schedule, sampler.denoiser = base_load, base_schedule, base_denoiser


if __name__ == "__main__":
    main()
