"""The single, zero-I/O model catalog for resources."""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .errors import UnknownModelError
from ..media.image_model import BASE, BASE_REVISION, ENCODER, ENCODER_REVISION


GROUP_CHAT = "chat"
GROUP_VIDEO = "video"
GROUP_MUSIC = "music"
GROUP_IMAGE = "image"


@dataclass(frozen=True)
class ModelEntry:
    key: str
    name: str
    group: str
    hf_repo: str
    relpath: str
    gb: float
    vision: bool = False
    quant: str | None = None
    params: str | None = None
    sources: tuple[dict, ...] = ()
    backend: str = "mlx-lm"
    abliterated: bool = False
    tools: bool = False
    context_window: int | None = None
    disk_bytes: int | None = None
    runtime_note: str | None = None
    # Speculative drafter shipped inside the model directory (e.g. a grafted MTP
    # head under ``draft/``). mlx-vlm serves these with ``--draft-model/--draft-kind``;
    # only set them for models whose drafter has actually been verified here.
    draft_kind: str | None = None
    draft_relpath: str | None = None

    def to_json(self) -> dict:
        return asdict(self)


CATALOG: tuple[ModelEntry, ...] = (
    ModelEntry("qwen38-flash-next", "Qwen3.8 Flash Next 越狱 · oQ5e MTP", GROUP_CHAT,
               "mlx-community/Qwen3.8-Flash-Next-Uncensored-oQ5e-mtp",
               "llms/mlx-community/Qwen3.8-Flash-Next-Uncensored-oQ5e-mtp",
               128.54 * 10**9 / 1024**3, vision=True, quant="oQ5e", params="180B-A6B",
               sources=({"repo": "mlx-community/Qwen3.8-Flash-Next-Uncensored-oQ5e-mtp", "revision": "c7d915c693e37fa11810d600b617adb4c36ff596", "target": "."},),
               backend="omlx", abliterated=True, tools=True, context_window=262144,
               disk_bytes=128540000000,
               runtime_note="独立 oMLX · SSD n-gram offload · M5 Max 128GB 短请求实测约84 GiB，调度预留100 GiB · 完整窗口未实测"),
    ModelEntry("deepseek-v41-flash-1214", "DeepSeek V4.1 Flash 1214 越狱 · MLX 4bit MTP", GROUP_CHAT,
               "hletrd/DeepSeek-V4.1-Flash-1214-Uncensored-MLX-4bit",
               "llms/hletrd/DeepSeek-V4.1-Flash-1214-Uncensored-MLX-4bit",
               432041024282 / 1024**3, vision=True, quant="4bit", params="763B",
               sources=({"repo": "hletrd/DeepSeek-V4.1-Flash-1214-Uncensored-MLX-4bit", "revision": "87f8458df6bf2355dcc8f2c1274da877a1b423eb", "target": "."},),
               backend="omlx", abliterated=True, tools=True, context_window=131072,
               disk_bytes=432041024282,
               runtime_note="oMLX 0.8.6rc2 · 512 GB 机型 · Engram 与专家常驻内存 · 预留 420 GiB（估算）"),
    ModelEntry("qwen-image", "Qwen-Image 2.1 + Heretic · MLX BF16", GROUP_IMAGE,
               BASE, "image-models/qwen-image-2.1-heretic", 30.9,
               quant="BF16", sources=(
                   {"repo": BASE, "revision": BASE_REVISION, "target": "."},
                   {"repo": ENCODER, "revision": ENCODER_REVISION, "target": "text_encoder"})),
    ModelEntry("h3", "MiniMax H3 视频 8bit", GROUP_VIDEO,
               "appautomaton/minimax-h3-base-8bit-mlx", "minimax-h3", 103.0),
    ModelEntry("music3", "MiniMax Music 3", GROUP_MUSIC,
               "appautomaton/MiniMax-Music3-MLX", "minimax-music3", 27.0),
    # The 8-bit conversion of the Huihui abliterated GLM 4.7 Flash replaces the 4-bit build,
    # which fell into repetition loops on the real app (2026-09-15: 1 loop in 5 runs vs 0 in 5).
    # The key stays "glm" so existing sessions keep their model.
    ModelEntry("glm", "GLM 4.7 Flash 越狱 8bit", GROUP_CHAT,
               "mlx-community/glm-4.7-flash-abliterated-8bit",
               "llms/mlx-community/glm-4.7-flash-abliterated-8bit",
               29.7, quant="8bit", params="30B-A3B"),
    ModelEntry("superqwen", "SuperQwen3.8 27B 越狱 4bit", GROUP_CHAT,
               "Jiunsong/SuperQwen3.8-27b-abliterated-MLX-4bit",
               "llms/Jiunsong/SuperQwen3.8-27b-abliterated-MLX-4bit",
               16.1, vision=True, quant="4bit", params="27B"),
    ModelEntry("gemma", "Gemma 4 31B 越狱 8bit 视觉", GROUP_CHAT,
               "thdekerk/Huihui-gemma-4-31B-it-v2-MLX-8bit",
               "llms/thdekerk/Huihui-gemma-4-31B-it-v2-MLX-8bit",
               33.8, vision=True, quant="8bit", params="31B"),
    ModelEntry("qwen35", "Qwen3.6 35B-A3B 越狱 8bit", GROUP_CHAT,
               "mlx-community/Huihui-Qwen3.6-35B-A3B-Claude-4.7-Opus-abliterated-mlx-8bit",
               "llms/mlx-community/Huihui-Qwen3.6-35B-A3B-Claude-4.7-Opus-abliterated-mlx-8bit",
               36.8, quant="8bit", params="35B-A3B"),
    # NousResearch Arete-27B is a values-alignment SFT of Qwen3.8-27B, not an
    # abliteration; vision tower is kept, only the LM weights were retrained.
    # Bundled as the official mlx-community mixed-precision (OptiQ 4/8-bit) build,
    # plus the grafted Qwen3.8 MTP head that mlx-vlm runs as a lossless draft.
    # Measured on this machine (2026-11-27): 1.42x decode vs the retired 4-bit build,
    # and the draft never changes the target model's tokens. The head lives in a
    # separate repo and lands under ``draft/`` (see arete-manifest.json).
    ModelEntry("arete", "Arete-27B 价值观对齐 OptiQ 4/8bit", GROUP_CHAT,
               "mlx-community/Arete-27B-OptiQ-4bit",
               "llms/mlx-community/Arete-27B-OptiQ-4bit",
               20.61, vision=True, quant="4bit", params="27B",
               sources=(
                   {"repo": "mlx-community/Arete-27B-OptiQ-4bit",
                    "revision": "4ee56b7c1f491f7621237aa836ff1a5cba303529", "target": "."},
                   {"repo": "netprojects/Arete-27B-MTP-MLX-4bit",
                    "revision": "bf0bcb0210b119a681e61e497feb5cae47680696", "target": "draft"}),
               tools=True, draft_kind="mtp", draft_relpath="draft"),
)


def list_catalog() -> list[ModelEntry]:
    return list(CATALOG)


def entry(key: str) -> ModelEntry:
    for model in CATALOG:
        if model.key == key:
            return model
    raise UnknownModelError(f"unknown model key: {key!r}")
