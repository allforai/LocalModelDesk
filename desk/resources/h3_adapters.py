"""Managed H3 adapters: pinned presets, offline inventory and shared downloads."""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import urllib.parse
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath

from ..foundation.paths import normalize_user_path
from ..media.commands import h3_adapter_worker
from .catalog import ModelEntry
from .errors import DownloadBusyError, MediaBusyError, ResourceError
from .fetch_cli import file_sha256
from .manifest import Manifest, ManifestFile


class AdapterInvalid(ResourceError):
    code = "invalid_lora"
    http_status = 400


class AdapterUnavailable(ResourceError):
    code = "lora_unavailable"
    http_status = 409


class AdapterIncompatible(ResourceError):
    code = "lora_incompatible"
    http_status = 409


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    repo: str
    revision: str
    file: str
    size: int
    sha256: str
    purpose: str = ""

    @property
    def supported(self) -> bool:
        return _recipe(self.sha256) is not None


LARRY = Preset(
    "larry-turbo-v4", "Larry Turbo v4 · 8 步", "larryvrh/MiniMax-H3-Turbo-Lora",
    "43a74557ac3f6539db8e0f2a959d03feb7a81480", "minimax_h3_turbo_v4_step600_ema.safetensors",
    779849816, "5f3a626cd72c93a8b9318d6760c510bc5092d2ab13aaba1f932c5bab07a416d3",
    "加速出草稿。适合文生、首帧图生和续写，会改用 8 步，不保证画质提升。",
)


@dataclass(frozen=True)
class Recipe:
    modes: tuple[str, ...] = ("text", "image")
    steps: int | None = None
    sampler: str = "paired_res_multistep"
    encoding: str = "comfy"
    strength: float = 1.0
    trigger: str = ""
    mirror_first_frame: bool = False


_LARRY = Recipe(steps=8, sampler="paired_euler", encoding="turbo")
_PIKA_REPO = "Pika-Labs/Pika-H3-Flex"
_PIKA_REVISION = "0ddf55ad7067ca1e76812253bd7b4600df87f759"
_PIKA = Recipe(steps=6, sampler="pika_renoise", encoding="pika_peft")
_APPROVED: tuple[tuple[Preset, Recipe], ...] = (
    (Preset("lightx2v-turbo-4", "LightX2V Turbo v1.3 · 4 步快档", "lightx2v/Minimax-h3-Turbo",
            "ff0edf44b7a96e1b1b4a0c84287dfe9f6a7d133e", "minimax_h3_fl2v_turbo_4step_v1.3_768p_comfyui_bf16.safetensors",
            1956193000, "70103fd0d80a947ed4e7fe6f88915863d54ef22c5cab03bd5d2fd649385ffe1e",
            "4 步极快草稿，适用于文生、首帧图生和续写。要核对镜头和动作时可用，细节和背景色不一定稳定。"),
     Recipe(steps=4, sampler="paired_euler_shift6")),
    (Preset("pika-flex-fl2va", "Pika H3 Flex · 文生／图生 · 6 步", _PIKA_REPO, _PIKA_REVISION,
            "fl2va/adapter.safetensors", 2767274120, "8ed6115d647ab11c1b38d04e63c4c6e1594128ae312f7b5635cd50563b7b9327",
            "6 步快速预览。用于文生、首帧图生和续写，使用 Pika 再加噪采样。小样出片快，复杂镜头不保证胜过原版或 Larry。"),
     _PIKA),
    (Preset("pika-flex-ref2va", "Pika H3 Flex · 参考／配乐 · 6 步", _PIKA_REPO, _PIKA_REVISION,
            "ref2va/adapter.safetensors", 2767274120, "eef684ba1258f0cdbbbda6128188ad2688417f2eb17ff875375e74a32b6d61b5",
            "用独立的 Ref2VA 权重，支持视频参考和配乐参考，固定 6 步。参考素材的构图和缺陷也可能被保留。"),
     Recipe(modes=("reference", "music_ref"), steps=6, sampler="pika_renoise", encoding="pika_peft")),
    (Preset("fal-realism-people", "fal Realism People · 人物写实", "fal/MiniMax-H3-Realism-People-LoRA",
            "039cc8579d7aa357a882d7f4111b25da4f72dccc", "h3-realism-people-t2v-i2v-r2v.safetensors",
            131229656, "acc529601d2da117fb81179e76c56e488a3beab1171659d305f04fa3655b787e",
            "用于首帧图生或续写，强调肤质和表情。按本机较稳的小样设置使用 0.6 强度，自动补触发词，保留可调步数。"),
     Recipe(modes=("image",), strength=.6, trigger="r34l1sm")),
    (Preset("licon-vbvr-v2", "Licon VBVR V2 · 物体与动作", "LiconStudio/Minimax-H3-VBVR",
            "a66990d2edd1dbb5861b0ef7be1ba7ab9d2529cb", "H3-Licon-VBVR-I2V-V2.safetensors",
            149233992, "671d37fe3cdf3f18ff863c51b843627347991a9fde49c4ffbf93cbaf2e48ca24",
            "用于首帧图生或续写，着重减少物体复制和穿模。保留可调步数，不保证所有动作都更自然。"),
     Recipe(modes=("image",), encoding="kohya")),
    (Preset("looping-sketch-anime", "Looping Sketch Anime · 手绘线稿", "Inner-Reflections/MiniMax-H3-Looping-Sketch-Anime",
            "9c88fbc800ea87d745137f1b637c08aa1a5e3bd6", "minimax_h3_looping_sketch_anime_v1.safetensors",
            596449768, "f540335dd712d431f8e424b50e8bb371eecbe867eaab5e43dabd3ba95c81c132",
            "用于文生。偏粗糙铅笔线条、平涂色块和短循环动画；提示词可描述手绘风格，不保证首尾无缝。"),
     Recipe(modes=("text",), encoding="kohya")),
    (Preset("orbit-360", "360° Orbit · 冻结时间环绕", "pablodawson/MiniMax-H3-360-Orbit-LoRA",
            "5ddbc2dbbe95edbbdaf5017c3e934b1d01791697", "minimax_h3_flf2v_lora_v1.safetensors",
            155111424, "14f13e3effaf3e729fdc0c97680344aa63f473be0c55963f963d718b3db2a4d4",
            "用于首帧图生。主体保持姿态，只让镜头环绕。留空尾帧会复用首帧，建议约 3 秒，提示词明确写镜头绕行、主体不动。"),
     Recipe(modes=("image",), mirror_first_frame=True)),
    (Preset("anime-to-real-lumireal", "LumiReal · 动画转实拍（实验）", "LiseTY/Minimax-H3-ref2v_Anime_2_Realism",
            "33ee6502c125eea847aac14c49fecca43737ee40", "Anime2Realsim__H3.safetensors", 310168760,
            "bce58949e0983115bb9b7f2cf79f7474119ce2cedd845e4c565666fabfde2a3e",
            "用于参考视频，把动画线稿往实拍材质方向转换。自动补 LumiReal 触发词，快速动作可能变形。"),
     Recipe(modes=("reference",), trigger="LumiReal")),
)


def _builtins():
    # Built-in IDs and recipes cannot be changed by saved custom aliases.
    return {p.id: p for p in (LARRY, *(p for p, _ in _APPROVED))}


def _recipe(digest):
    if digest == LARRY.sha256:
        return _LARRY
    return next((r for p, r in _APPROVED if p.sha256 == digest), None)


def _canonical(digest):
    return next((p for p in _builtins().values() if p.sha256 == digest), None)


def _family(recipe):
    fl2va = any(mode in recipe.modes for mode in ("text", "image"))
    ref2va = any(mode in recipe.modes for mode in ("reference", "music_ref"))
    return "fl2va+ref2va" if fl2va and ref2va else "fl2va" if fl2va else "ref2va"


_CACHE_DIR = "h3-loras"
_CACHE_FILENAME = "adapter.safetensors"


def _hf_info(repo, revision, filename):
    quoted_repo = urllib.parse.quote(repo, safe="/")
    rev = urllib.parse.quote(revision, safe="")
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        base = f"https://huggingface.co/api/models/{quoted_repo}"
        with urllib.request.urlopen(urllib.request.Request(f"{base}/revision/{rev}", headers=headers), timeout=12) as response:
            commit = json.load(response)["sha"]
        if not re.fullmatch(r"[a-f0-9]{40}", commit):
            raise ValueError("invalid commit")
        req = urllib.request.Request(f"{base}/paths-info/{commit}",
                                     data=json.dumps({"paths": [filename]}).encode(),
                                     headers={**headers, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=12) as response:
            entries = json.load(response)
        found = next(item for item in entries if item["path"] == filename)
        return commit, found["size"], found["lfs"]["oid"]
    except (OSError, KeyError, StopIteration, TypeError, ValueError) as exc:
        raise AdapterInvalid("找不到指定的 Hugging Face 权重文件，或该文件没有可校验的版本") from exc


def _turbo_flag(roots):
    try:
        result = subprocess.run([*roots.mlx_h3_cmd, "--help"], capture_output=True, text=True,
                                env={**os.environ, **roots.mlx_h3_env}, timeout=8)
        return result.returncode == 0 and "--turbo-lora" in result.stdout
    except (OSError, subprocess.SubprocessError):
        return False


class H3Adapters:
    def __init__(self, resolve_paths, downloader, *, hf_info=_hf_info, turbo_flag=_turbo_flag):
        self._resolve_paths = resolve_paths
        self._downloader = downloader
        self._hf_info = hf_info
        self._turbo_flag = turbo_flag
        self._lock = threading.RLock()
        self._verified = {}
        self._scan_hits = {}
        self._jobs = {}
        self._active = None
        self._worker = None
        self._stop = threading.Event()
        self._cap = None
        self._bridge_cap = None

    def close(self):
        self._stop.set()
        if self._worker is not None:
            self._worker.join(timeout=2)

    def _presets(self, roots):
        try:
            raw = json.loads((roots.data_root / "h3-lora-presets.json").read_text())
            saved = {item["id"]: Preset(**item) for item in raw}
        except FileNotFoundError:
            saved = {}
        except (ValueError, TypeError, KeyError, OSError) as exc:
            raise AdapterUnavailable("LoRA 预设无法读取") from exc
        builtins = _builtins()
        return {**builtins, **{key: p for key, p in saved.items() if key not in builtins}}

    def save(self, body):
        fields = {key: body.get(key, "") for key in ("id", "name", "repo", "revision", "file")}
        if not all(isinstance(value, str) for value in fields.values()):
            raise AdapterInvalid("LoRA 预设字段必须为文本")
        key, name, repo, revision, filename = (v.strip() for v in fields.values())
        purpose = body.get("purpose", "")
        if not isinstance(purpose, str) or len(purpose.strip()) > 240:
            raise AdapterInvalid("LoRA 用途说明不能超过 240 个字")
        if (not name or len(name) > 100 or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo, re.ASCII)
                or any(part in {".", ".."} for part in repo.split("/"))):
            raise AdapterInvalid("请填写名称和 Hugging Face 仓库（作者/仓库）")
        path = PurePosixPath(filename)
        if (not filename.endswith(".safetensors") or len(filename) > 512 or path.is_absolute()
                or ".." in path.parts or path.as_posix() != filename or "\\" in filename):
            raise AdapterInvalid("请填写仓库内的 .safetensors 文件路径")
        if (not re.fullmatch(r"[\w./-]{1,128}", revision or "main", re.ASCII)
                or (revision and any(part in {"", ".", ".."} for part in revision.split("/")))):
            raise AdapterInvalid("Hugging Face 版本格式无效")
        commit, size, digest = self._hf_info(repo, revision or "main", filename)
        if (not re.fullmatch(r"[a-f0-9]{40}", commit) or type(size) is not int or size <= 0
                or not re.fullmatch(r"[a-f0-9]{64}", digest)):
            raise AdapterInvalid("权重的版本或校验信息无效")
        roots = self._resolve_paths()
        with self._lock:
            presets = self._presets(roots)
            builtins = _builtins()
            if key and (key in builtins or key not in presets):
                raise AdapterInvalid("该预设不存在或为内置预设")
            preset = Preset(key or uuid.uuid4().hex, name, repo, commit, filename, size, digest, purpose.strip())
            presets[preset.id] = preset
            path = roots.data_root / "h3-lora-presets.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps([asdict(p) for p in presets.values() if p.id not in builtins],
                                      indent=2, ensure_ascii=False) + "\n")
            os.replace(temp, path)
            return self._view(roots, preset)

    def _capable(self, roots):
        try:
            identity = (roots.mlx_h3_cmd, tuple(sorted(roots.mlx_h3_env.items())),
                        Path(roots.mlx_h3_cmd[0]).stat().st_mtime_ns)
        except (OSError, IndexError):
            return False
        if self._cap is None or self._cap[0] != identity:
            self._cap = identity, self._turbo_flag(roots)
        return self._cap[1]

    def _bridge_capable(self, roots):
        command, env = h3_adapter_worker(roots)
        try:
            identity = (*command, tuple(sorted(env.items())), Path(command[0]).stat().st_mtime_ns,
                        (roots.media_cli_dir / "h3_adapter_cli.py").stat().st_mtime_ns)
        except OSError:
            return False
        if self._bridge_cap is None or self._bridge_cap[0] != identity:
            try:
                result = subprocess.run([*command, "--check"], capture_output=True,
                                        env={**os.environ, **env}, timeout=8)
                supported = result.returncode == 0
            except (OSError, subprocess.SubprocessError):
                supported = False
            self._bridge_cap = identity, supported
        return self._bridge_cap[1]

    def _can_run(self, roots, recipe):
        return recipe is not None and (self._capable(roots) if recipe.encoding == "turbo"
                                       else self._bridge_capable(roots))

    def _match(self, path, preset):
        try:
            stat = path.stat()
            if stat.st_size != preset.size or not path.is_file():
                return False
            fingerprint = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
            key = path, preset.sha256
            if key not in self._verified or self._verified[key][0] != fingerprint:
                self._verified[key] = fingerprint, file_sha256(path) == preset.sha256
            return self._verified[key][1]
        except OSError:
            return False

    def _find(self, root, preset):
        managed = root / _CACHE_DIR / preset.sha256 / _CACHE_FILENAME
        candidates = (managed, self._scan_hits.get((root, preset.sha256)))
        return next((p for p in candidates if p is not None and self._match(p, preset)), None)

    def _view(self, roots, preset):
        root = Path(roots.models_root)
        job = self._jobs.get((root, preset.sha256), {})
        progress = self._downloader.progress()
        key = f"h3-lora-{preset.sha256}"
        recipe, canonical = _recipe(preset.sha256), _canonical(preset.sha256)
        view = {**asdict(preset), "supported": self._can_run(roots, recipe),
                "builtin": preset.id in _builtins(), "modes": recipe.modes if recipe else (),
                "mode": _family(recipe) if recipe else None, "steps": recipe.steps if recipe else None,
                "purpose": preset.purpose or (canonical.purpose if canonical else "未填写用途。")}
        if job.get("state") == "running" and progress.key == key and self._active == (root, preset.sha256):
            return {**view, "state": "downloading", "percent": progress.percent}
        if self._find(root, preset):
            return {**view, "state": "present"}
        return {**view, "state": job.get("state", "missing"), "message": job.get("message")}

    def list(self):
        roots = self._resolve_paths()
        with self._lock:
            return [self._view(roots, preset) for preset in self._presets(roots).values()]

    def scan(self):
        roots = self._resolve_paths()
        root = Path(roots.models_root)
        with self._lock:
            presets = tuple(self._presets(roots).values())
            for key in list(self._scan_hits):
                if key[0] == root:
                    self._scan_hits.pop(key)
            folders = [root / _CACHE_DIR, root / "minimax-h3" / "adapters"]
            folders.extend(normalize_user_path(p) for p in os.environ.get("LOCALMODELDESK_H3_LORA_SCAN_ROOTS", "").split(os.pathsep) if p)
            for folder in folders:
                for path in folder.rglob("*.safetensors"):
                    for preset in presets:
                        key = root, preset.sha256
                        if key not in self._scan_hits and self._match(path, preset):
                            self._scan_hits[key] = path
            return [self._view(roots, preset) for preset in presets]

    def ensure(self, key, digest=None):
        roots = self._resolve_paths()
        root = Path(roots.models_root)
        with self._lock:
            preset = self._select(roots, key, digest)
            if not self._find(root, preset):
                job_key = root, preset.sha256
                job = self._jobs.get(job_key)
                if not job or job["state"] not in {"queued", "running"}:
                    self._jobs[job_key] = {"state": "queued", "preset": preset}
                if self._worker is None and not self._stop.is_set():
                    self._worker = threading.Thread(target=self._work, daemon=True, name="h3-lora-downloads")
                    self._worker.start()
            return self._view(roots, preset)

    def _select(self, roots, key, digest=None):
        preset = self._presets(roots).get(key) if isinstance(key, str) else None
        if preset is None or (digest is not None and digest != preset.sha256):
            raise AdapterUnavailable("该 LoRA 预设或历史版本已不可用，请重新选择")
        if not self._can_run(roots, _recipe(preset.sha256)):
            raise AdapterIncompatible("当前 H3 运行时未验证此 LoRA")
        return preset

    def resolve(self, key, digest, mode):
        roots = self._resolve_paths()
        with self._lock:
            preset = self._select(roots, key, digest)
            recipe = _recipe(preset.sha256)
            if mode not in recipe.modes:
                modes = {"text": "文生", "image": "首帧图生或续写", "reference": "视频参考", "music_ref": "配乐参考"}
                raise AdapterIncompatible("此 LoRA 仅支持" + "、".join(modes[m] for m in recipe.modes))
            path = self._find(Path(roots.models_root), preset)
            if not path:
                raise AdapterUnavailable("LoRA 尚未就绪，请等待下载或重新扫描")
            return path, {**asdict(preset), **asdict(recipe), "mode": _family(recipe)}

    def _tick(self):
        with self._lock:
            if self._active is not None:
                job = self._jobs[self._active]
                progress = self._downloader.progress()
                if progress.key == f"h3-lora-{self._active[1]}" and progress.state == "running":
                    return
                root, _ = self._active
                if self._find(root, job["preset"]):
                    self._jobs.pop(self._active)
                else:
                    error = progress.error if progress.key == f"h3-lora-{self._active[1]}" else None
                    job.update(state="failed", message=(error or {}).get("message") or "LoRA 下载已中止或未通过校验")
                self._active = None
            for job_key, job in list(self._jobs.items()):
                if job["state"] != "queued":
                    continue
                root, digest = job_key
                try:
                    current_root = Path(self._resolve_paths().models_root)
                except ResourceError as exc:
                    job.update(state="failed", message=exc.message)
                    continue
                if root != current_root:
                    job.update(state="failed", message="模型目录已更改，请重新选择")
                    continue
                preset = job["preset"]
                if self._find(root, preset):
                    self._jobs.pop(job_key)
                    continue
                key = f"h3-lora-{digest}"
                artifact = ModelEntry(key, preset.name, "lora", preset.repo, f"{_CACHE_DIR}/{digest}",
                                      preset.size / 1024**3)
                manifest = Manifest(preset.repo, (ManifestFile(_CACHE_FILENAME, preset.size, preset.repo,
                                    preset.revision, preset.file, digest),), "", "pinned")
                try:
                    self._downloader.start(key, artifact=artifact, manifest=manifest, models_root=root)
                except (DownloadBusyError, MediaBusyError):
                    return
                except (ResourceError, OSError) as exc:
                    job.update(state="failed", message=str(exc))
                    continue
                self._active = job_key
                job.update(state="running")
                return

    def _work(self):
        try:
            while not self._stop.is_set():
                self._tick()
                with self._lock:
                    if not self._active and not any(j["state"] == "queued" for j in self._jobs.values()):
                        self._worker = None
                        return
                self._stop.wait(0.75)
        finally:
            with self._lock:
                if self._worker is threading.current_thread():
                    self._worker = None
