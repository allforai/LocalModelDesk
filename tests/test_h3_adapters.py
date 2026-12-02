import hashlib
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from desk.resources import h3_adapters
from desk.resources.downloader import DownloadProgress
from desk.resources.errors import DownloadBusyError
from desk.resources.h3_adapters import AdapterIncompatible, AdapterUnavailable, H3Adapters


class SharedDownload:
    def __init__(self):
        self.current = DownloadProgress()
        self.calls = []
        self.busy = False

    def progress(self):
        return self.current

    def start(self, key, *, artifact, manifest, models_root):
        if self.busy:
            raise DownloadBusyError("another model")
        self.calls.append((artifact, manifest, models_root))
        self.current = DownloadProgress(key=key, state="running")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(h3_adapters, "_APPROVED", ())
    payload = b"x" * 128
    preset = replace(h3_adapters.LARRY, size=len(payload), sha256=hashlib.sha256(payload).hexdigest())
    monkeypatch.setattr(h3_adapters, "LARRY", preset)
    fake_cli = tmp_path / "mlx-h3"
    fake_cli.touch()
    roots = SimpleNamespace(data_root=tmp_path / "data", models_root=tmp_path / "models",
                            mlx_h3_cmd=(str(fake_cli),), mlx_h3_env={})
    downloader = SharedDownload()
    adapter = H3Adapters(lambda: roots, downloader, turbo_flag=lambda _roots: True,
                         hf_info=lambda *_args: (preset.revision, preset.size, preset.sha256))
    yield adapter, downloader, roots, preset, payload
    adapter.close()


def eventually(predicate):
    deadline = time.monotonic() + 5
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(.025)


def test_save_pins_source_without_downloading_and_scan_matches_hash(setup, monkeypatch):
    adapter, downloader, roots, preset, payload = setup
    custom = adapter.save({"name": "Mirror", "repo": "test/model", "file": "folder/first.safetensors",
                           "purpose": "更快预览"})
    assert custom["revision"] == preset.revision
    assert custom["state"] == "missing"
    assert next(p for p in adapter.list() if p["id"] == custom["id"])["purpose"] == "更快预览"
    external = Path(roots.models_root).parent / "external"
    external.mkdir()
    monkeypatch.setenv("LOCALMODELDESK_H3_LORA_SCAN_ROOTS", str(external))
    file = external / preset.file
    file.write_bytes(b"y" * preset.size)
    assert all(p["state"] == "missing" for p in adapter.scan())
    file.write_bytes(payload)
    assert all(p["state"] == "present" for p in adapter.scan())
    assert adapter.ensure(custom["id"])["state"] == "present"
    local, recipe = adapter.resolve(custom["id"], custom["sha256"], "image")
    assert local == file
    assert recipe["steps"] == 8 and recipe["file"] == "folder/first.safetensors"
    with pytest.raises(AdapterUnavailable):
        adapter.resolve(custom["id"], "wrong", "image")
    with pytest.raises(AdapterIncompatible):
        adapter.resolve(custom["id"], custom["sha256"], "reference")
    assert downloader.calls == []


def test_shared_transfer_waits_deduplicates_and_requires_verified_bytes(setup):
    adapter, dl, roots, preset, payload = setup
    dl.busy = True
    assert adapter.ensure(preset.id)["state"] == "queued"
    assert adapter.ensure(preset.id)["state"] == "queued"
    with pytest.raises(AdapterUnavailable):
        adapter.resolve(preset.id, None, "text")
    dl.busy = False
    eventually(lambda: len(dl.calls) == 1)
    eventually(lambda: adapter.list()[0]["state"] == "downloading")
    adapter.ensure(preset.id)
    artifact, manifest, bound_root = dl.calls[0]
    assert bound_root == roots.models_root
    (entry,) = manifest.files
    assert (entry.source_path, entry.revision, entry.sha256) == (preset.file, preset.revision, preset.sha256)
    final = roots.models_root / artifact.relpath / entry.path
    final.parent.mkdir(parents=True)
    final.write_bytes(b"!" * preset.size)
    dl.current.state = "finished"
    eventually(lambda: adapter.list()[0]["state"] == "failed")
    adapter.ensure(preset.id)
    eventually(lambda: len(dl.calls) == 2)
    final.write_bytes(payload)
    dl.current.state = "finished"
    eventually(lambda: adapter.list()[0]["state"] == "present")
    assert adapter.resolve(preset.id, preset.sha256, "text")[0] == final


def test_catalog_preserves_mode_and_sampling_contracts(setup, monkeypatch):
    from dataclasses import replace

    adapter, dl, roots, larry, _ = setup
    ref = replace(larry, id="ref", sha256="4" * 64, purpose="参考适配")
    style = replace(larry, id="style", sha256="5" * 64, purpose="可变步数")
    monkeypatch.setattr(h3_adapters, "_APPROVED", (
        (ref, h3_adapters.Recipe(modes=("reference",), steps=6, sampler="pika_renoise", encoding="pika_peft")),
        (style, h3_adapters.Recipe(modes=("image",), trigger="style", strength=.8)),
    ))
    monkeypatch.setattr(adapter, "_bridge_capable", lambda _roots: True)
    # Only catalog identity is in scope here. Download verification has separate coverage.
    monkeypatch.setattr(adapter, "_find", lambda _root, preset: roots.models_root / preset.id)
    current = {p["id"]: p for p in adapter.list()}
    assert current["ref"]["builtin"] and current["ref"]["modes"] == ("reference",)
    assert current["ref"]["steps"] == 6 and current["style"]["steps"] is None
    _, recipe = adapter.resolve("ref", ref.sha256, "reference")
    assert recipe["mode"] == "ref2va" and recipe["sampler"] == "pika_renoise"
    _, recipe = adapter.resolve("style", style.sha256, "image")
    assert recipe["mode"] == "fl2va" and recipe["steps"] is None and recipe["strength"] == .8
    with pytest.raises(AdapterIncompatible, match="视频参考"):
        adapter.resolve("ref", ref.sha256, "text")
    assert dl.calls == []
