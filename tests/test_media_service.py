"""MediaService video success path."""
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from desk.media.service import MediaError
from media_fakes import FIXED_TIME, STAMP, FakeExecutor, finished_snapshot, make_service

VIDEO_NAME = re.compile(rf"^h3-{STAMP}-[0-9a-f]{{8}}\.mp4$")
MUSIC_NAME = re.compile(rf"^music3-{STAMP}-[0-9a-f]{{8}}\.wav$")


def video_session(deps) -> str:
    return deps.media_sessions["video"].create()["id"]


def start_video(service, deps):
    return service.start_video_job(prompt="rain on a quiet street", width=512,
        height=288, frames=73, steps=10, seed=7, session_id=video_session(deps))


@pytest.fixture
def service_factory(tmp_path):
    def factory(*, memory_warning=None, executor=None):
        return make_service(tmp_path, executor=executor, memory_warning=memory_warning)
    return factory


def wait_until(get_state, predicate, timeout=5.0):
    import time as _time
    deadline = _time.time() + timeout
    state = get_state()
    while not predicate(state):
        if _time.time() > deadline:
            pytest.fail("condition did not become true in time")
        _time.sleep(0.01)
        state = get_state()
    return state


def test_initial_job_state_shape(tmp_path):
    state = make_service(tmp_path)[0].job_status()
    assert state == {"job_id": 0, "status": "idle", "kind": None, "params": None,
        "output": None, "error": None, "started_at": None, "finished_at": None,
        "session_id": None, "attempt_id": None, "refs": None,
        "log": "", "next_log_from": 0, "log_len": 0, "log_truncated": False, "elapsed_s": None}


def test_missing_caption_and_prompt_have_chinese_codes(tmp_path):
    service = make_service(tmp_path)[0]
    with pytest.raises(MediaError) as exc:
        service.start_music_job(caption="  ", lyrics="la", duration=10)
    assert (exc.value.code, exc.value.message, exc.value.http_status) == ("caption_required", "请填写风格描述", 400)
    with pytest.raises(MediaError) as exc:
        service.start_video_job(prompt="", width=512, height=288, frames=49, steps=16)
    assert (exc.value.code, exc.value.message) == ("prompt_required", "请填写视频提示词")


def test_video_job_refuses_when_memory_warning_unless_forced(service_factory):
    warning = {"code": "insufficient_memory", "required_bytes": 10, "available_bytes": 1,
               "message": "model requires about 0.0 GB; 0.0 GB is currently available"}
    svc, deps = service_factory(memory_warning=warning)
    arbiter = deps.arbiter
    sid = video_session(deps)
    with pytest.raises(MediaError) as exc:
        svc.start_video_job(prompt="x", width=512, height=288, frames=49, steps=16, session_id=sid)
    assert exc.value.code == "insufficient_memory" and exc.value.http_status == 409
    from desk.media.memory_estimate import estimate_bytes
    expected = estimate_bytes("video", {"width": 512, "height": 288, "frames": 49, "steps": 16})
    assert arbiter.precheck_calls[-1][1] == expected   # 按作业参数估算，不再用 catalog 磁盘体积
    job = svc.start_video_job(prompt="x", width=512, height=288, frames=49, steps=16, session_id=sid, force=True)
    assert job["status"] == "running"


def test_start_video_job_success_path(tmp_path):
    service, deps = make_service(tmp_path)
    snap = finished_snapshot(service, lambda: start_video(service, deps))
    assert snap["status"] == "done"
    assert VIDEO_NAME.match(snap["output"])
    assert snap["params"] == {"prompt": "rain on a quiet street", "width": 512,
        "height": 288, "frames": 73, "steps": 10, "seed": 7}
    assert snap["started_at"] == snap["finished_at"] == FIXED_TIME
    assert "line-1" in snap["log"]
    assert deps.arbiter.acquired == [("video", "job-1", "permit-1")]
    assert deps.arbiter.released == ["permit-1"]
    assert deps.history.entries == [{"kind": "video", "status": "done", "params": snap["params"],
        "output": snap["output"], "duration_s": 0.0, "error": None,
        "session_id": snap["session_id"], "attempt_id": snap["attempt_id"]}]


def test_video_argv_and_running_state(tmp_path):
    from desk.media.commands import build_h3_command

    service, deps = make_service(tmp_path, executor=FakeExecutor("block"))
    completed = threading.Event()
    service.on_job_finished(lambda _: completed.set())
    state = start_video(service, deps)
    assert state["status"] == "running"
    cmd = deps.executor.spawned[0]["cmd"]
    output = Path(cmd[cmd.index("--output") + 1])
    assert VIDEO_NAME.match(output.name)
    assert deps.executor.spawned == [{"cmd": build_h3_command(
        ("/fake/bin/mlx-h3",), tmp_path / "models" / "minimax-h3",
        prompt="rain on a quiet street", width=512, height=288, frames=73,
        steps=10, seed=7, output=tmp_path / "outputs" / output.name),
        "extra_env": {"PYTHONPATH": "/fake/pylibs/h3"}}]
    service.cancel_job()
    assert completed.wait(5)


def test_orbit_uses_first_frame_for_missing_last_frame_and_keeps_steps(tmp_path, monkeypatch):
    from desk.media import service as video_module

    service, deps = make_service(tmp_path)
    asset = "a" * 32 + ".png"
    first = tmp_path / "outputs" / ".inputs" / asset
    first.parent.mkdir(parents=True)
    first.write_bytes(b"test image")
    recipe = {"steps": None, "sampler": "paired_res_multistep", "encoding": "comfy",
              "strength": 1.0, "trigger": "", "mirror_first_frame": True}
    monkeypatch.setattr(service, "_resolve_video_lora", lambda *_: (tmp_path / "orbit.safetensors", recipe))
    monkeypatch.setattr(video_module, "h3_adapter_worker", lambda _: (["/fake/python", "h3_adapter_cli.py"], {}))
    result = finished_snapshot(service, lambda: service.start_video_job(
        prompt="camera orbit", width=512, height=288, frames=73, steps=22, mode="image",
        first_frame=asset, session_id=video_session(deps), lora_id="orbit", lora_sha256="hash"))
    argv = deps.executor.spawned[0]["cmd"]
    assert argv[argv.index("--first-frame") + 1] == argv[argv.index("--last-frame") + 1] == str(first)
    assert argv[argv.index("--steps") + 1] == "22"
    assert result["params"]["lora"]["steps"] == 22


def test_concurrent_start_allows_one_running_job_and_releases_its_permit_once(tmp_path):
    service, deps = make_service(tmp_path, executor=FakeExecutor("block"))
    start = threading.Barrier(2)
    finished = threading.Event()
    results, errors = [], []
    lock = threading.Lock()
    service.on_job_finished(lambda _: finished.set())

    def attempt_start():
        start.wait(timeout=5)
        try:
            result = start_video(service, deps)
            with lock:
                results.append(result)
        except MediaError as exc:
            with lock:
                errors.append(exc)

    starters = [threading.Thread(target=attempt_start) for _ in range(2)]
    for starter in starters:
        starter.start()
    for starter in starters:
        starter.join(timeout=5)

    assert not any(starter.is_alive() for starter in starters)
    assert len(results) == 1
    assert results[0]["status"] == "running"
    assert len(errors) == 1
    assert errors[0].code == "media_busy"
    assert errors[0].http_status == 409
    assert len(deps.executor.spawned) == 1
    assert len(deps.arbiter.acquired) == 1

    service.cancel_job()

    assert finished.wait(5)
    assert deps.arbiter.released == ["permit-1"]


def test_start_music_job_argv_output_and_runtime_capability(tmp_path):
    """Music jobs use the dedicated runtime, argv, and WAV output convention."""
    from desk.media.commands import build_music_command

    service, deps = make_service(tmp_path)
    roots = SimpleNamespace(
        outputs_root=tmp_path / "outputs", models_root=tmp_path / "models",
        music_python=Path("/fake/bin/music-python"), media_cli_dir=Path("/fake/media"),
        music_env={"PYTHONPATH": "/fake/pylibs/music"},
    )
    service._resolve_paths = lambda: roots
    service._probe_capabilities = lambda: {
        "music_runtime": SimpleNamespace(present=True, detail=""),
    }
    service._list_catalog = lambda: [
        SimpleNamespace(key="music3", relpath="minimax-music3", gb=27.0),
    ]

    sid = deps.media_sessions["music"].create()["id"]
    snap = finished_snapshot(service, lambda: service.start_music_job(
        caption="ambient piano", lyrics="instrumental", duration=30.0, seed=7, session_id=sid))

    assert snap["status"] == "done"
    assert MUSIC_NAME.match(snap["output"])
    output = tmp_path / "outputs" / snap["output"]
    assert deps.executor.spawned == [{"cmd": build_music_command(
        roots.music_python, roots.media_cli_dir / "music3_cli.py",
        tmp_path / "models" / "minimax-music3", caption="ambient piano",
        lyrics="instrumental", duration=30.0, seed=7, output=output),
        "extra_env": roots.music_env}]

    service, deps = make_service(tmp_path)
    service._probe_capabilities = lambda: {}
    sid = deps.media_sessions["music"].create()["id"]
    with pytest.raises(MediaError) as err:
        service.start_music_job(caption="ambient piano", lyrics="instrumental", duration=30.0, session_id=sid)
    assert err.value.code == "capability_missing"
    assert err.value.http_status == 503
    assert deps.executor.spawned == []


class TestStartDiscipline:
    VALID = dict(prompt="p", width=512, height=288, frames=73, steps=10, seed=7)

    @pytest.mark.parametrize("bad", [
        dict(width=0), dict(width=-1), dict(width="512"), dict(width=True),
        dict(height=0), dict(frames=0), dict(steps=0),
        # H3 画布规则（视频画幅设计 Z-01/Z-03）：每边 32 的倍数且在 256–1344，面积不超过 768×1344。
        dict(width=500), dict(height=300), dict(width=224), dict(height=1376),
        dict(width=1344, height=1024),
    ])
    def test_invalid_video_params_never_touch_arbiter_or_spawn(self, tmp_path, bad):
        service, deps = make_service(tmp_path)
        with pytest.raises(MediaError) as err:
            service.start_video_job(**{**self.VALID, **bad})
        assert err.value.code == "invalid_params"
        assert err.value.http_status == 400
        assert deps.arbiter.acquired == []
        assert deps.executor.spawned == []
        assert service.job_status()["status"] == "idle"

    @pytest.mark.parametrize("bad", [dict(prompt=""), dict(prompt="   "), dict(prompt=None)])
    def test_empty_prompt_is_prompt_required_in_chinese(self, tmp_path, bad):
        service, deps = make_service(tmp_path)
        with pytest.raises(MediaError) as err:
            service.start_video_job(**{**self.VALID, **bad})
        assert err.value.code == "prompt_required"
        assert err.value.message == "请填写视频提示词"
        assert err.value.http_status == 400
        assert deps.arbiter.acquired == []
        assert deps.executor.spawned == []
        assert service.job_status()["status"] == "idle"

    def test_canvas_violation_message_is_the_shared_rule(self, tmp_path):
        service, deps = make_service(tmp_path)
        with pytest.raises(MediaError) as err:
            service.start_video_job(**{**self.VALID, "width": 500})
        assert str(err.value) == "画幅须为 32 的倍数，每边 256–1344，面积不超过 768×1344"

    @pytest.mark.parametrize("size", [dict(width=288, height=512), dict(width=448, height=800), dict(width=768, height=1344)])
    def test_portrait_and_custom_canvases_are_accepted(self, tmp_path, size):
        service, deps = make_service(tmp_path)
        sid = deps.media_sessions["video"].create()["id"]
        service.start_video_job(**{**self.VALID, "session_id": sid, **size})
        assert deps.executor.spawned

    @pytest.mark.parametrize("bad", [
        dict(lyrics=None),
        dict(duration=0), dict(duration=-3.0), dict(duration="30"),
    ])
    def test_invalid_music_params_never_spawns(self, tmp_path, bad):
        service, deps = make_service(tmp_path)
        valid = dict(caption="c", lyrics="l", duration=30.0)
        with pytest.raises(MediaError) as err:
            service.start_music_job(**{**valid, **bad})
        assert err.value.code == "invalid_params"
        assert err.value.http_status == 400
        assert deps.executor.spawned == []

    @pytest.mark.parametrize("bad", [dict(caption=""), dict(caption=None)])
    def test_empty_caption_is_caption_required_in_chinese(self, tmp_path, bad):
        service, deps = make_service(tmp_path)
        valid = dict(caption="c", lyrics="l", duration=30.0)
        with pytest.raises(MediaError) as err:
            service.start_music_job(**{**valid, **bad})
        assert err.value.code == "caption_required"
        assert err.value.message == "请填写风格描述"
        assert err.value.http_status == 400
        assert deps.executor.spawned == []

    def test_missing_capability_is_503_and_arbiter_untouched(self, tmp_path):
        service, deps = make_service(tmp_path)
        service._probe_capabilities = lambda: {}
        with pytest.raises(MediaError) as err:
            service.start_video_job(**self.VALID, session_id=video_session(deps))
        assert err.value.code == "capability_missing"
        assert err.value.http_status == 503
        assert deps.arbiter.acquired == []
        assert deps.executor.spawned == []

    def test_can_start_refusal_passes_code_and_holder_through(self, tmp_path):
        service, deps = make_service(tmp_path)
        reason = {"code": "transition_in_progress", "message": "evicting now", "holder": {"kind": "llm"}}
        deps.arbiter.can_start_heavy = lambda _kind, **_kw: {"ok": False, "reason": reason}
        with pytest.raises(MediaError) as err:
            service.start_video_job(**self.VALID, session_id=video_session(deps))
        assert err.value.code == "transition_in_progress"
        assert err.value.http_status == 409
        assert err.value.detail == reason
        assert deps.arbiter.acquired == []
        assert deps.executor.spawned == []

    def test_acquire_refusal_never_spawns_and_state_unchanged(self, tmp_path):
        service, deps = make_service(tmp_path)
        reason = {"code": "evict_failed", "message": "still listening", "holder": {"kind": "llm"}}
        deps.arbiter.acquire_heavy = lambda *_a, **_kw: {"ok": False, "reason": reason}
        with pytest.raises(MediaError) as err:
            service.start_video_job(**self.VALID, session_id=video_session(deps))
        assert err.value.code == "evict_failed"
        assert err.value.detail == reason
        assert deps.executor.spawned == []
        assert deps.arbiter.released == []
        assert service.job_status()["status"] == "idle"


def test_nonzero_exit_records_log_tail(service_factory):
    svc, deps = service_factory(executor=FakeExecutor("block", lines=()))
    svc.start_video_job(prompt="x", width=512, height=288, frames=49, steps=16, session_id=video_session(deps))
    handle = svc._handle
    handle.emit("step 1/16\n"); handle.emit("Traceback\n"); handle.emit("mlx_h3.memory.BudgetExceeded: SWAPPING\n")
    handle.exit(1)
    final = wait_until(lambda: svc.job_status(), lambda s: s["status"] == "error")
    assert final["error"]["code"] == "exit_nonzero"
    assert final["error"]["log_tail"].splitlines()[-1] == "mlx_h3.memory.BudgetExceeded: SWAPPING"


@pytest.mark.parametrize(("script", "code"), [("no_output", "no_output"), ("fail", "exit_nonzero")])
def test_failed_process_releases_permit_and_records_terminal_failure(tmp_path, script, code):
    service, deps = make_service(tmp_path, executor=FakeExecutor(script))

    snap = finished_snapshot(service, lambda: start_video(service, deps))

    assert snap["status"] == "error"
    assert snap["output"] is None
    assert snap["error"]["code"] == code
    assert deps.arbiter.released == ["permit-1"]
    assert deps.history.entries[0]["status"] == "failed"


def test_spawn_failure_is_terminal_and_releases_permit(tmp_path):
    class SpawnFailure:
        def spawn(self, *_args, **_kwargs):
            raise OSError("executor unavailable")

    service, deps = make_service(tmp_path, executor=SpawnFailure())

    with pytest.raises(MediaError) as err:
        start_video(service, deps)

    assert err.value.code == "spawn_failed"
    assert service.job_status()["status"] == "error"
    assert service.job_status()["error"]["code"] == "spawn_failed"
    assert deps.arbiter.released == ["permit-1"]


def test_history_failure_does_not_change_terminal_status_or_leak_permit(tmp_path):
    service, deps = make_service(tmp_path, executor=FakeExecutor("fail"))

    def fail_history(_entry):
        raise OSError("history disk full")

    service._append_history = fail_history
    snap = finished_snapshot(service, lambda: start_video(service, deps))

    assert snap["status"] == "error"
    assert snap["error"]["code"] == "exit_nonzero"
    assert service.job_status()["status"] == "error"
    assert deps.arbiter.released == ["permit-1"]


class TestCancel:
    VALID = dict(prompt="p", width=512, height=288, frames=73, steps=10)

    def _start_blocking(self, tmp_path, **executor_kwargs):
        class RecordingExecutor(FakeExecutor):
            def __init__(self):
                super().__init__("block", **executor_kwargs)
                self.handles = []
                self.signals = []

            def spawn(self, *args, **kwargs):
                handle = super().spawn(*args, **kwargs)
                terminate, kill = handle.terminate, handle.kill

                def record_terminate():
                    self.signals.append("terminate")
                    terminate()

                def record_kill():
                    self.signals.append("kill")
                    kill()

                handle.terminate, handle.kill = record_terminate, record_kill
                self.handles.append(handle)
                return handle

        executor = RecordingExecutor()
        service, deps = make_service(tmp_path, executor=executor)
        service._term_grace_s = 0.01
        done = threading.Event()
        service.on_job_finished(lambda _: done.set())
        service.start_video_job(**self.VALID, session_id=video_session(deps))
        return service, deps, done

    def test_cancel_running_job_exit_zero_stays_cancelled(self, tmp_path):
        service, deps, done = self._start_blocking(tmp_path)

        service.cancel_job()

        assert done.wait(5.0)
        assert deps.executor.handles[0].terminated
        snap = service.job_status()
        assert snap["status"] == "cancelled"
        assert snap["error"] is None
        assert deps.arbiter.released == ["permit-1"]
        assert deps.history.entries[0]["status"] == "cancelled"

    def test_cancel_escalates_to_kill_after_ignored_terminate(self, tmp_path):
        service, deps, done = self._start_blocking(tmp_path, ignore_term=True)

        service.cancel_job()

        assert done.wait(5.0)
        handle = deps.executor.handles[0]
        assert handle.terminated and handle.killed
        assert deps.executor.signals == ["terminate", "kill"]
        assert service.job_status()["status"] == "cancelled"

    @pytest.mark.parametrize("finish_first", [False, True])
    def test_cancel_without_running_job_is_409(self, tmp_path, finish_first):
        service, deps = make_service(tmp_path)
        if finish_first:
            finished_snapshot(service, lambda: service.start_video_job(**self.VALID, session_id=video_session(deps)))

        with pytest.raises(MediaError) as err:
            service.cancel_job()

        assert err.value.code == "no_running_job"
        assert err.value.http_status == 409


class TestLogCursor:
    VALID = dict(prompt="p", width=512, height=288, frames=73, steps=10)

    @staticmethod
    def _blocking_service(tmp_path, *, log_limit=1024 * 1024):
        class RecordingExecutor(FakeExecutor):
            def __init__(self):
                super().__init__("block", lines=())
                self.handles = []

            def spawn(self, *args, **kwargs):
                handle = super().spawn(*args, **kwargs)
                self.handles.append(handle)
                return handle

        executor = RecordingExecutor()
        service, deps = make_service(tmp_path, executor=executor)
        service._log_limit = log_limit
        done = threading.Event()
        service.on_job_finished(lambda _: done.set())
        service.start_video_job(**TestLogCursor.VALID, session_id=video_session(deps))
        return service, deps, done

    @staticmethod
    def _wait_for(predicate):
        for _ in range(100):
            if predicate():
                return
            threading.Event().wait(0.01)
        pytest.fail("condition did not become true")

    def test_incremental_cursor(self, tmp_path):
        service, deps, done = self._blocking_service(tmp_path)
        handle = deps.executor.handles[0]
        handle._queue.put("alpha")
        self._wait_for(lambda: "alpha" in service.job_status()["log"])

        first = service.job_status()
        assert first["log"] == "alpha\n"
        handle._queue.put("beta")
        self._wait_for(lambda: service.job_status()["next_log_from"] > first["next_log_from"])

        second = service.job_status(log_from=first["next_log_from"], job_id=first["job_id"])
        assert second["log"] == "beta\n"
        assert second["next_log_from"] == first["next_log_from"] + len("beta\n")
        service.cancel_job()
        assert done.wait(5.0)

    def test_stale_job_id_resends_full_log(self, tmp_path):
        service, deps = make_service(tmp_path)
        finished_snapshot(service, lambda: service.start_video_job(**self.VALID, session_id=video_session(deps)))
        full_log = service.job_status()["log"]

        replay = service.job_status(log_from=len(full_log), job_id=999)
        assert replay["log"] == full_log

    def test_truncation_keeps_absolute_cursor_and_marks_response(self, tmp_path):
        service, deps, done = self._blocking_service(tmp_path, log_limit=32)
        handle = deps.executor.handles[0]
        for index in range(10):
            handle._queue.put(f"line-{index:04d}")
        self._wait_for(lambda: service.job_status()["log_truncated"])

        state = service.job_status()
        assert state["log_truncated"] is True
        assert len(state["log"]) <= 32
        assert state["log_len"] > 32
        assert state["next_log_from"] == state["log_len"]
        assert service.job_status(log_from=state["next_log_from"])["log"] == ""
        service.cancel_job()
        assert done.wait(5.0)


class TestJobFinishedEvent:
    VALID = dict(prompt="p", width=512, height=288, frames=73, steps=10)

    def test_payload_is_terminal_snapshot(self, tmp_path):
        service, deps = make_service(tmp_path)
        events: list[dict] = []
        service.on_job_finished(events.append)

        finished_snapshot(service, lambda: service.start_video_job(**self.VALID, session_id=video_session(deps)))

        assert len(events) == 1
        snap = events[0]
        assert snap["status"] == "done"
        assert VIDEO_NAME.match(snap["output"])
        assert snap["params"]["prompt"] == "p"

    def test_broken_subscriber_does_not_break_others_or_job(self, tmp_path):
        service, deps = make_service(tmp_path)
        seen: list[dict] = []

        def bad(_snap):
            raise RuntimeError("subscriber bug")

        service.on_job_finished(bad)
        service.on_job_finished(seen.append)
        snap = finished_snapshot(service, lambda: service.start_video_job(**self.VALID, session_id=video_session(deps)))

        assert snap["status"] == "done"
        assert len(seen) == 1
        assert deps.history.entries[0]["status"] == "done"

    def test_unsubscribe_stops_delivery(self, tmp_path):
        service, deps = make_service(tmp_path)
        seen: list[dict] = []
        unsubscribe = service.on_job_finished(seen.append)
        unsubscribe()

        finished_snapshot(service, lambda: service.start_video_job(**self.VALID, session_id=video_session(deps)))

        assert seen == []

    @pytest.mark.parametrize(("script", "status"), [
        ("success", "done"), ("no_output", "error"), ("fail", "error"),
    ])
    def test_event_fires_for_every_terminal_state(self, tmp_path, script, status):
        service, deps = make_service(tmp_path / script, executor=FakeExecutor(script))

        snap = finished_snapshot(service, lambda: service.start_video_job(**self.VALID, session_id=video_session(deps)))

        assert snap["status"] == status


def test_close_cancels_running_job_and_waits_for_terminal_state(tmp_path):
    """应用退出时在跑的媒体作业不能变成孤儿（R-shell-04，cross-exam 2026-09-13 G12）。"""
    service, deps = make_service(tmp_path, executor=FakeExecutor("block"))
    service._term_grace_s = 0.01
    service.start_video_job(prompt="rain", width=512, height=288, frames=73, steps=10, session_id=video_session(deps))
    assert service.job_status()["status"] == "running"

    service.close()

    snap = service.job_status()
    assert snap["status"] == "cancelled"
    assert deps.arbiter.released == ["permit-1"]


def test_close_without_running_job_is_a_noop(tmp_path):
    service, deps = make_service(tmp_path)
    service.close()
    service.close()
    assert service.job_status()["status"] == "idle"
    assert deps.arbiter.released == []


def test_music_history_records_the_real_output_length(tmp_path, monkeypatch):
    """请求 300 秒、成品 29.7 秒时素材库不能写 300s（cross-exam 2026-09-13 G10）。"""
    import desk.media.service as service_mod

    monkeypatch.setattr(service_mod, "wav_seconds", lambda path: 29.71)
    service, deps = make_service(tmp_path)
    roots = SimpleNamespace(
        outputs_root=tmp_path / "outputs", models_root=tmp_path / "models",
        music_python=Path("/fake/bin/music-python"), media_cli_dir=Path("/fake/media"),
        music_env={},
    )
    service._resolve_paths = lambda: roots
    service._probe_capabilities = lambda: {"music_runtime": SimpleNamespace(present=True, detail="")}
    service._list_catalog = lambda: [SimpleNamespace(key="music3", relpath="minimax-music3", gb=27.0)]

    sid = deps.media_sessions["music"].create()["id"]
    finished_snapshot(service, lambda: service.start_music_job(caption="c", lyrics="l", duration=300, session_id=sid))

    assert deps.history.entries[-1]["audio_seconds"] == 29.71


def test_video_seed_is_recorded_and_passed(tmp_path):
    service, deps = make_service(tmp_path)
    snap = finished_snapshot(service, lambda: service.start_video_job(
        prompt="p", width=512, height=288, frames=49, steps=12, seed=123, session_id=video_session(deps)))
    assert snap["params"]["seed"] == 123
    cmd = deps.executor.spawned[0]["cmd"]
    assert cmd[cmd.index("--seed") + 1] == "123"


def test_video_omitted_seed_is_random_and_recorded(tmp_path, monkeypatch):
    from desk.media import service as service_mod
    monkeypatch.setattr(service_mod.secrets, "randbelow", lambda n: 424242)
    service, deps = make_service(tmp_path)
    snap = finished_snapshot(service, lambda: service.start_video_job(
        prompt="p", width=512, height=288, frames=49, steps=12, session_id=video_session(deps)))
    assert snap["params"]["seed"] == 424242


@pytest.mark.parametrize("bad", [-1, 2**32, 1.5, True, "7"])
def test_bad_video_or_music_seed_is_400(tmp_path, bad):
    service, deps = make_service(tmp_path)
    with pytest.raises(MediaError) as exc:
        service.start_video_job(prompt="p", width=512, height=288, frames=49, steps=12, seed=bad)
    assert (exc.value.code, exc.value.message) == ("invalid_params", "种子须为 0–4294967295 的整数")
    with pytest.raises(MediaError) as music_exc:
        service.start_music_job(caption="c", lyrics="l", duration=10, seed=bad)
    assert (music_exc.value.code, music_exc.value.message) == ("invalid_params", "种子须为 0–4294967295 的整数")
    assert deps.executor.spawned == []


def test_media_hands_the_arbiter_its_job_params(tmp_path):
    """预算按作业参数算峰值（memory_estimate 就是这么设计的：分辨率×帧数决定体积项）。

    只从 legacy 的 estimated_bytes 通道递过去，预算路径读不到，会退回草稿档默认值
    ——和 llm 侧「不传 config 就把聊天算成 0 字节」是同一类漏。
    """
    service, deps = make_service(tmp_path)

    service.start_video_job(prompt="一只猫", width=1024, height=576, frames=73, steps=16, session_id=video_session(deps))

    passed = deps.arbiter.last_precheck["params"] or {}
    assert passed.get("width") == 1024 and passed.get("frames") == 73, \
        f"can_start_heavy 没收到作业参数，预算只能按草稿档默认值估：{passed}"
    assert deps.arbiter.last_precheck["key"] == "h3"
    assert (deps.arbiter.last_acquire["params"] or {}).get("width") == 1024, \
        "acquire_heavy 没收到作业参数"


def test_two_jobs_in_the_same_second_get_different_output_names(tmp_path):
    from desk.library.outputs import _infer_kind
    from test_media_sessions_service import music, music_ready

    service, deps = make_service(tmp_path)
    videos = [finished_snapshot(service, lambda: start_video(service, deps))["output"] for _ in range(2)]
    assert videos[0] != videos[1]
    assert all(re.match(r"^h3-\d{8}-\d{6}-[0-9a-f]{8}\.mp4$", name) for name in videos)
    assert all(_infer_kind(name) == "video" for name in videos)

    music_ready(service, tmp_path)
    sid = deps.media_sessions["music"].create()["id"]
    songs = [finished_snapshot(service, lambda: music(service, session_id=sid))["output"] for _ in range(2)]
    assert songs[0] != songs[1]
    assert all(re.match(r"^music3-\d{8}-\d{6}-[0-9a-f]{8}\.wav$", name) for name in songs)
    assert all(_infer_kind(name) == "music" for name in songs)


def test_a_refused_request_draws_no_random_seed(tmp_path, monkeypatch):
    from desk.media import service as service_mod
    draws = []
    monkeypatch.setattr(service_mod.secrets, "randbelow", lambda n: draws.append(n) or 7)
    service, deps = make_service(tmp_path)
    with pytest.raises(MediaError) as exc:
        service.start_video_job(prompt="p", width=512, height=288, frames=49, steps=12, seed=None,
                                force="x", session_id=video_session(deps))
    assert exc.value.code == "invalid_params"
    with pytest.raises(MediaError) as exc:
        service.start_image_job(prompt="p", seed=None, force="x", session_id=deps.media_sessions["image"].create()["id"])
    assert exc.value.code == "invalid_params"
    with pytest.raises(MediaError) as exc:
        service.start_music_job(caption="c", lyrics="l", duration=10, seed=None, force="x",
                                session_id=deps.media_sessions["music"].create()["id"])
    assert exc.value.code == "invalid_params"
    assert draws == [] and deps.executor.spawned == []
