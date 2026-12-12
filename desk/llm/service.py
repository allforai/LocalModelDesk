"""Load local LLMs through the arbiter and an injectable backend."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from ..arbiter.state import still_holds
from .backend import BackendHttpError
from .omlx import MODEL_KEY, model_alias
from .sampling import model_sampling_defaults
from .content import normalize_content, has_images, uses_vision
from .state import (
    DEFAULT_CHAT_MAX_TOKENS,
    DEFAULT_LLM_PORT,
    ERR_BACKEND_EXITED,
    ERR_EVICTED,
    ERR_KEY_REQUIRED,
    ERR_LOAD_IN_PROGRESS,
    ERR_LOAD_TIMEOUT,
    ERR_MEDIA_BUSY,
    ERR_MODEL_MISMATCH,
    ERR_MODEL_DIR_MISSING,
    ERR_MODEL_NOT_FOUND,
    ERR_NO_MODEL_LOADED,
    ERR_PORT_BUSY,
    ERR_PORT_NOT_RELEASED,
    ERR_UPSTREAM_ERROR,
    STATUS_ERROR,
    STATUS_IDLE,
    STATUS_LOADED,
    STATUS_LOADING,
    LlmError,
    LlmRejected,
    LlmState,
    LoadedModel,
    UpstreamError,
    delta_event,
    done_event,
    error_event,
)


def _read_model_config(model_dir: Path) -> dict:
    """The model's config.json, for Budget's cost estimate.

    Unreadable or corrupt config becomes {} rather than raising: estimate.py already
    treats missing fields as "can't tell" (R-budget-02), so a quiet {} routes to the
    same unavailable/conservative path instead of blocking a load over a budget input.
    """
    try:
        data = json.loads((Path(model_dir) / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _short_command(command: str, limit: int = 80) -> str:
    """Program name plus its arguments: an install path can fill the whole limit and hide the clue."""
    program, _, args = command.strip().partition(" ")
    short = " ".join(filter(None, (program.rsplit("/", 1)[-1], args.strip())))
    return short if len(short) <= limit else short[: limit - 1] + "…"



# A-40：界面最近这么多秒内对话过，agent 就不换模型、也不让生图卸掉对话模型。
UI_CHAT_RECENT_S = 300.0


class LlmService:
    """Coordinate asynchronous model loading without owning process details."""

    def __init__(self, backend: Any, arbiter: Any, catalog: Any, paths: Any, *,
                 port: int = DEFAULT_LLM_PORT, load_timeout_s: float = 180.0,
                 poll_interval_s: float = 0.4, term_grace_s: float = 8.0,
                 budget: Any = None, clock: Any = time.monotonic) -> None:
        self._backend = backend
        self._arbiter = arbiter
        self._catalog = catalog
        self._paths = paths
        self._port = port
        # Optional: existing callers/fixtures that predate the budget subsystem still
        # construct LlmService without one, so every use below is guarded on this being
        # not None rather than requiring every caller to supply a no-op budget.
        self._budget = budget
        self._load_timeout_s = load_timeout_s
        self._poll_interval_s = poll_interval_s
        self._term_grace_s = term_grace_s
        self._lock = threading.Lock()
        self._state = LlmState(status=STATUS_IDLE)
        self._loaded_by = None
        self._proc = None
        self._token: str | None = None
        self._entry = None
        self._load_thread: threading.Thread | None = None
        self._load_generation = 0
        self._unsubscribe = self._arbiter.subscribe(self._on_desk_state)
        self._closed = False
        self._clock = clock
        self._active_chats = 0
        self._last_ui_chat: float | None = None
        self._loaded_by: str | None = None
        # 换模型期间台面上记的还是旧模型；这段时间送达的状态不能被读成「被收回了」。
        self._swapping_from: str | None = None

    def owned_pids(self) -> set[int]:
        """Pids this service spawned — the only ones the arbiter may reap (P1)."""
        proc = self._proc
        pid = getattr(proc, "pid", None)
        return {pid} if isinstance(pid, int) else set()

    def close(self) -> None:
        """Release subscriptions and any child process owned by this service."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._load_generation += 1
            proc, token = self._proc, self._token
            self._proc = None
            self._token = None
            self._entry = None
            self._state = LlmState(status=STATUS_IDLE)
            self._loaded_by = None
        self._unsubscribe()
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(self._term_grace_s)
            except Exception:
                proc.kill()
        if token is not None:
            self._arbiter.release_heavy(token)

    def _heavy_request(self, entry: Any) -> dict[str, Any]:
        model_dir = Path(self._paths.resolve_paths().models_root) / entry.relpath
        return {"config": _read_model_config(model_dir), "weights_gb": getattr(entry, "gb", None)}

    def precheck_load(self, key: str) -> dict[str, Any]:
        """A-45: what acquire_heavy would answer for loading *key*, without acquiring."""
        entry = self._find_entry(key) if isinstance(key, str) else None
        if entry is None:
            raise LlmRejected(ERR_MODEL_NOT_FOUND, f"未找到模型: {key}")
        answer = self._arbiter.can_start_heavy("llm", params=self._heavy_request(entry), key=entry.key)
        return {"ok": bool(answer.get("ok")), "reason": answer.get("reason"),
                "release": list(answer.get("release") or []), "memory_warning": answer.get("memory_warning")}

    def _find_entry(self, key: str) -> Any | None:
        return next((entry for entry in self._catalog.list_catalog() if entry.key == key), None)

    @staticmethod
    def _log_path(roots: Any) -> Path:
        return Path(roots.logs_dir) / "mlx-lm.log"

    def load(self, key: Any, origin: str = "ui") -> dict[str, Any]:
        """Start loading *key* and immediately return its loading state."""
        if not isinstance(key, str) or not key.strip():
            raise LlmRejected(ERR_KEY_REQUIRED, "缺少 key 参数")
        with self._lock:
            if self._state.status == STATUS_LOADING:
                raise LlmRejected(ERR_LOAD_IN_PROGRESS, "已有模型正在加载")
            entry = self._find_entry(key)
            if entry is None:
                raise LlmRejected(ERR_MODEL_NOT_FOUND, f"未找到模型: {key}")
            roots = self._paths.resolve_paths()
            model_dir = Path(roots.models_root) / entry.relpath
            if not model_dir.is_dir():
                raise LlmRejected(ERR_MODEL_DIR_MISSING, f"模型目录不存在: {model_dir}")
            validate = getattr(self._backend, "validate_entry", None)
            if validate:
                try:
                    validate(entry, model_dir)
                except (OSError, ValueError, TimeoutError) as exc:
                    raise LlmRejected("runtime_unavailable", str(exc)) from exc
            previous = (self._state, self._entry, self._loaded_by)
            swap_token = self._token if self._state.status == STATUS_LOADED else None
            if swap_token is not None:
                self._swapping_from = self._state.model_key
            self._entry = None
            self._state = LlmState(status=STATUS_LOADING, model_key=entry.key)
            self._load_generation += 1
            generation = self._load_generation
        if swap_token is not None:
            return self._swap(entry, model_dir, roots, origin, generation, swap_token, previous)

        # 预算要靠 config 与权重才算得出这个模型的真实开销；不传的话 budget.cost
        # 会把聊天算成 0 字节，于是预算对任何组合都说「装得下」（Task 9）。
        acquired = self._arbiter.acquire_heavy(
            "llm", entry.key, getattr(entry, "name", None),
            params=self._heavy_request(entry), key=entry.key,
        )
        if not acquired.get("ok"):
            reason = acquired.get("reason") or {}
            code = reason.get("code") if isinstance(reason, dict) else None
            message = reason.get("message") if isinstance(reason, dict) else None
            with self._lock:
                if generation == self._load_generation:
                    self._state = previous[0]
            raise LlmRejected(code or ERR_MEDIA_BUSY, message or "媒体任务正在运行")

        with self._lock:
            self._token = acquired.get("token")
            return self._start_load_locked(entry, model_dir, roots, origin, generation)

    def _swap(self, entry: Any, model_dir: Path, roots: Any, origin: str, generation: int,
              token: str, previous: tuple) -> dict[str, Any]:
        """换模型：同一张令牌改记成新模型，再停旧进程、起新进程（cross-exam G6/G7）。

        先问 arbiter 再停旧进程：新模型装不下时旧模型原样留着，不会两头落空。
        """
        try:
            answer = self._arbiter.retarget_heavy(token, entry.key, getattr(entry, "name", None),
                                                  params=self._heavy_request(entry), key=entry.key)
        except BaseException:
            with self._lock:
                self._swapping_from = None
                if generation == self._load_generation:
                    self._state, self._entry, self._loaded_by = previous
            raise
        with self._lock:
            self._swapping_from = None
            if generation != self._load_generation:
                return self._state.to_dict()
            if not answer.get("ok"):
                self._state, self._entry, self._loaded_by = previous
                reason = answer.get("reason") or {}
                raise LlmRejected(reason.get("code") or ERR_MEDIA_BUSY, reason.get("message") or "换模型失败")
            if not self._teardown_proc_locked():
                self._state = LlmState(
                    status=STATUS_ERROR, model_key=entry.key,
                    error=LlmError(ERR_PORT_NOT_RELEASED, f"切换后端口 {self._port} 仍被占用"),
                )
                return self._state.to_dict()
            return self._start_load_locked(entry, model_dir, roots, origin, generation)

    def _start_load_locked(self, entry: Any, model_dir: Path, roots: Any, origin: str,
                           generation: int) -> dict[str, Any]:
        self._loaded_by = "agent" if origin == "agent" else "ui"
        self._load_thread = threading.Thread(
            target=self._load_worker,
            args=(entry, model_dir, Path(roots.venv_python), self._log_path(roots), generation),
            daemon=True,
            name="llm-load",
        )
        self._load_thread.start()
        return self._state.to_dict()

    def _load_worker(self, entry: Any, model_dir: Path, python: Path, log_path: Path,
                     generation: int) -> None:
        with self._lock:
            if generation != self._load_generation:
                return
        reap = self._arbiter.reap_llm_port(self._port)
        if not reap.get("ok"):
            with self._lock:
                if generation != self._load_generation:
                    return
                token = self._token
                self._token = None
                self._state = LlmState(
                    status=STATUS_ERROR,
                    model_key=entry.key,
                    error=LlmError(ERR_PORT_NOT_RELEASED, reap.get("error") or "无法释放 LLM 端口"),
                )
            if token is not None:
                self._arbiter.release_heavy(token)
            return
        strangers = self._arbiter.llm_port_listeners(self._port)
        if strangers:
            first = strangers[0]
            message = (f"端口 {self._port} 被其他程序占用（pid {first['pid']}："
                       f"{_short_command(first['command'])}），请先结束它再加载")
            with self._lock:
                if generation != self._load_generation:
                    return
                token = self._token
                self._token = None
                self._state = LlmState(status=STATUS_ERROR, model_key=entry.key,
                                       error=LlmError(ERR_PORT_BUSY, message))
            if token is not None:
                self._arbiter.release_heavy(token)
            return
        extra_args = None
        if self._budget is not None:
            extra_args = self._budget.launch_args(
                entry.key, _read_model_config(model_dir), entry.gb
            )
        # Only hand the backend a draft when the catalog says the model ships one
        # and the directory is really present; a missing draft must not fail the load.
        draft = None
        draft_relpath = getattr(entry, "draft_relpath", None)
        draft_kind = getattr(entry, "draft_kind", None)
        if draft_relpath and draft_kind:
            draft_path = model_dir / draft_relpath
            if draft_path.is_dir():
                draft = (draft_path, draft_kind)
        try:
            proc = self._backend.spawn(python, model_dir, self._port, log_path, extra_args=extra_args, draft=draft)
        except OSError as exc:
            with self._lock:
                if generation != self._load_generation:
                    return
                token, self._token = self._token, None
                self._state = LlmState(status=STATUS_ERROR, model_key=entry.key,
                                       error=LlmError(ERR_BACKEND_EXITED, f"无法启动模型运行环境: {exc}"))
            if token is not None:
                self._arbiter.release_heavy(token)
            return
        with self._lock:
            if generation != self._load_generation:
                proc.terminate()
                return
            self._proc = proc
        timeout = max(self._load_timeout_s, 900) if getattr(entry, "backend", "") == "omlx" else self._load_timeout_s
        deadline = time.monotonic() + timeout
        while True:
            return_code = proc.poll()
            if return_code is not None:
                log_tail = self._backend.log_tail(log_path)
                with self._lock:
                    if generation != self._load_generation:
                        return
                    token = self._token
                    self._token = None
                    self._proc = None
                    self._state = LlmState(
                        status=STATUS_ERROR,
                        model_key=entry.key,
                        error=LlmError(
                            ERR_BACKEND_EXITED,
                            f"{getattr(entry, 'backend', 'mlx-lm')} 进程退出，退出码 {return_code}",
                            log_tail,
                        ),
                    )
                if token is not None:
                    self._arbiter.release_heavy(token)
                return
            if self._backend.health(self._port):
                with self._lock:
                    if generation != self._load_generation:
                        return
                    self._state = LlmState(
                        status=STATUS_LOADED, model_key=entry.key, loaded_at=time.time()
                    )
                    self._entry = entry
                return
            startup_error = getattr(self._backend, "startup_error", None)
            if startup_error or time.monotonic() >= deadline:
                proc.terminate()
                try:
                    proc.wait(self._term_grace_s)
                except Exception:
                    proc.kill()
                    proc.wait(self._term_grace_s)
                log_tail = self._backend.log_tail(log_path)
                with self._lock:
                    if generation != self._load_generation:
                        return
                    token = self._token
                    self._token = None
                    self._proc = None
                    self._state = LlmState(
                        status=STATUS_ERROR,
                        model_key=entry.key,
                        error=LlmError(
                            ERR_BACKEND_EXITED if startup_error else ERR_LOAD_TIMEOUT,
                            startup_error or f"{getattr(entry, 'backend', 'mlx-lm')} 超过 {timeout:.0f}s 未就绪",
                            log_tail,
                        ),
                    )
                if token is not None:
                    self._arbiter.release_heavy(token)
                return
            time.sleep(self._poll_interval_s)

    def _on_desk_state(self, desk_state: dict[str, Any]) -> None:
        """Make an arbiter eviction visible without waiting for the load poll loop."""
        with self._lock:
            if self._state.status not in {STATUS_LOADING, STATUS_LOADED}:
                return
            # 看全部持有者，不是只看「主」那个：预算模式下媒体作业可以与聊天共存，
            # 而 `holder` 取的是最后授予的一件。只看它的话，视频一开始我们就会
            # 把「别人也拿到了」误读成「我被驱逐了」（真机上就是这么拆的）。
            holders = desk_state.get("holders")
            if not isinstance(holders, list):
                holders = [desk_state.get("holder")]
            labels = {self._state.model_key, self._swapping_from} - {None}
            still_held = any(
                isinstance(h, dict)
                and h.get("kind") == "llm"
                and h.get("label") in labels
                for h in holders
            )
            if still_held:
                return
            proc = self._proc
            self._proc = None
            self._token = None
            self._entry = None
            self._load_generation += 1
            self._state = LlmState(
                status=STATUS_ERROR,
                model_key=self._state.model_key,
                error=LlmError(ERR_EVICTED, "LLM 已被媒体任务驱逐"),
            )
        if proc is not None:
            proc.terminate()

    def _memory_taken_by(self, desk_state: dict[str, Any] | None, model_key: str | None) -> bool:
        """True when heavy-work ownership has moved away from this model.

        The arbiter marks a media job as holder *before* it reaps mlx-lm and only notifies
        subscribers afterwards, so a dying backend or a broken stream must consult the
        holder directly to tell an eviction from a crash.

        「让位了吗」要问全部持有者：只看 `holder`（最后授予的那件）的话，视频一开始
        它就是 video，共存期间任何崩溃都会被归因成让位，真正的原因被那句话盖掉。
        台面上一个持有者都没有时仍算崩溃——那是状态不一致，不是有人把内存拿走了。
        """
        holders = (desk_state or {}).get("holders")
        if not isinstance(holders, list):
            holder = (desk_state or {}).get("holder")
            holders = [holder] if isinstance(holder, dict) else []
        if not any(isinstance(h, dict) for h in holders):
            return False
        return not still_holds({"holders": holders}, "llm", model_key)

    def status(self) -> dict[str, Any]:
        """Return the current public state and loaded model, when one is resident."""
        token = None
        desk_state = self._arbiter.desk_state()  # read before our lock: the arbiter has its own
        with self._lock:
            if self._state.status == STATUS_LOADED and self._proc is not None:
                return_code = self._proc.poll()
                if return_code is not None:
                    token = self._token
                    self._proc = None
                    self._token = None
                    self._entry = None
                    if self._memory_taken_by(desk_state, self._state.model_key):
                        error = LlmError(ERR_EVICTED, "LLM 已被媒体任务驱逐")
                    else:
                        log_path = self._log_path(self._paths.resolve_paths())
                        error = LlmError(
                            ERR_BACKEND_EXITED,
                            f"mlx-lm 进程已退出，退出码 {return_code}",
                            self._backend.log_tail(log_path),
                        )
                    self._state = LlmState(
                        status=STATUS_ERROR, model_key=self._state.model_key, error=error,
                    )
            loaded = None
            if self._state.status == STATUS_LOADED and self._entry is not None:
                loaded = LoadedModel.from_entry(self._entry).to_dict()
            recent = (self._last_ui_chat is not None
                      and self._clock() - self._last_ui_chat < UI_CHAT_RECENT_S)
            result = {
                "state": self._state.to_dict(), "loaded_model": loaded,
                "active_chats": self._active_chats, "ui_chat_recent": recent,
                "loaded_by": self._loaded_by if self._state.status == STATUS_LOADED else None,
            }
        if token is not None:
            self._arbiter.release_heavy(token)
        return result

    def _teardown_proc_locked(self) -> bool:
        """Stop the owned child and confirm the LLM port has been released."""
        proc = self._proc
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(self._term_grace_s)
            except Exception:
                proc.kill()
        self._proc = None
        return bool(self._arbiter.reap_llm_port(self._port).get("ok"))

    def unload(self) -> dict[str, Any]:
        """Unload a settled model, or cancel a load that is still in progress."""
        token = None
        proc = None
        with self._lock:
            if self._state.status == STATUS_LOADING:
                self._load_generation += 1
                proc, token = self._proc, self._token
                self._proc = None
                self._token = None
                self._entry = None
                self._state = LlmState(status=STATUS_IDLE)
                self._loaded_by = None
                result = self._state.to_dict()
            elif self._state.status == STATUS_IDLE:
                return self._state.to_dict()
            elif self._teardown_proc_locked():
                token = self._token
                self._token = None
                self._entry = None
                self._state = LlmState(status=STATUS_IDLE)
                self._loaded_by = None
                result = self._state.to_dict()
            else:
                self._state = LlmState(
                    status=STATUS_ERROR,
                    model_key=self._state.model_key,
                    error=LlmError(
                        ERR_PORT_NOT_RELEASED,
                        f"卸载后端口 {self._port} 仍被占用",
                    ),
                )
                result = self._state.to_dict()
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(self._term_grace_s)
            except Exception:
                proc.kill()
        if token is not None:
            self._arbiter.release_heavy(token)
        return result

    def _chat_precheck(self, request: dict[str, Any]) -> Any:
        """Reject chat requests that cannot use the currently resident model."""
        desk_state = self._arbiter.desk_state() or {}
        with self._lock:
            if self._state.status != STATUS_LOADED or self._entry is None:
                raise LlmRejected(ERR_NO_MODEL_LOADED, "当前没有加载模型")
            entry = self._entry
        # 问「台面还认不认这个模型」，不问「有没有媒体作业在跑」。后者是互斥时代的
        # 问法：预算模式下媒体能与聊天共存，而共存的安全性在授予那一刻就算过了——
        # `budget.cost("llm")` 报的 bytes_needed 就是权重加满窗 KV，视频能开正说明
        # 两者一起装得下。这道闸真正要挡的是另一件事：驱逐是异步送达的，
        # `_on_desk_state` 把状态改成 error 之前有一个窗口，那时 status 还是 loaded
        # 而持有权已经没了。
        if not still_holds(desk_state, "llm", entry.key):
            raise LlmRejected(ERR_EVICTED, "模型已被台面收回")
        requested_model = request.get("model")
        if requested_model and requested_model not in (entry.key, entry.hf_repo):
            raise LlmRejected(
                ERR_MODEL_MISMATCH,
                f"请求模型 {requested_model!r} 与驻留模型 {entry.key!r} 不符",
            )
        try:
            messages = request["messages"]
            for message in messages:
                message["content"] = normalize_content(message.get("content"), message.get("role"))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise LlmRejected("invalid_request", f"消息格式无效: {exc}") from exc
        model_dir = Path(self._paths.resolve_paths().models_root) / entry.relpath
        if has_images(messages) and getattr(entry, "backend", "") != "omlx" and not uses_vision(model_dir):
            raise LlmRejected("invalid_request", "当前模型没有视觉权重，请选择支持图片的模型")
        return entry

    def _upstream_payload(self, request: dict[str, Any], entry: Any) -> dict[str, Any]:
        # mlx_lm.server maps this stable alias to the model supplied on its
        # command line. Sending the public HF repository id makes it resolve
        # and download a second model from the Hub instead of using the
        # already resident local path.
        payload: dict[str, Any] = {"model": "default_model", "messages": request["messages"]}
        for key in ("temperature", "top_p", "top_k", "max_tokens", "tools", "tool_choice", "presence_penalty"):
            if request.get(key) is not None:
                payload[key] = request[key]
        payload.setdefault("max_tokens", DEFAULT_CHAT_MAX_TOKENS)
        model_dir = Path(self._paths.resolve_paths().models_root) / entry.relpath
        if uses_vision(model_dir):
            # mlx-vlm caches by exact local path; it has no mlx-lm default_model alias.
            payload["model"] = str(model_dir)
            # Only mlx-vlm understands graded thinking here; the values are the
            # model's own (verified: low/medium/xhigh).
            if request.get("reasoning_effort") is not None:
                payload["reasoning_effort"] = request["reasoning_effort"]
        if "enable_thinking" in request:
            if not isinstance(request["enable_thinking"], bool):
                raise LlmRejected("invalid_request", "enable_thinking 必须为布尔值")
            if uses_vision(model_dir):
                payload["enable_thinking"] = request["enable_thinking"]
            else:
                payload["chat_template_kwargs"] = {"enable_thinking": request["enable_thinking"]}
        if getattr(entry, "backend", "") == "omlx":
            payload["model"] = model_alias(entry.key)
            payload.pop("enable_thinking", None)
            if "enable_thinking" in request:
                payload["chat_template_kwargs"] = {"enable_thinking": request["enable_thinking"]}
            if entry.key == MODEL_KEY:
                thinking = request.get("enable_thinking", True)
                payload.setdefault("temperature", 1.0 if thinking else .7)
                payload.setdefault("top_p", .95 if thinking else .8)
                payload.setdefault("top_k", 20)
                payload.setdefault("presence_penalty", 0.0 if thinking else 1.5)
        for key, value in model_sampling_defaults(model_dir).items():
            payload.setdefault(key, value)
        return payload

    def _chat_begin(self, request: dict[str, Any]) -> None:
        with self._lock:
            self._active_chats += 1
            if request.get("origin") != "agent":
                self._last_ui_chat = self._clock()

    def _chat_end(self, request: dict[str, Any]) -> None:
        with self._lock:
            self._active_chats = max(0, self._active_chats - 1)
            if request.get("origin") != "agent":
                self._last_ui_chat = self._clock()

    def chat_completion(self, request: dict[str, Any]) -> dict[str, Any]:
        """Forward a non-streaming chat request without fabricating response data."""
        entry = self._chat_precheck(request)
        self._chat_begin(request)
        try:
            return self._chat_completion(request, entry)
        finally:
            self._chat_end(request)

    def _chat_completion(self, request: dict[str, Any], entry: Any) -> dict[str, Any]:
        payload = self._upstream_payload(request, entry)
        payload["stream"] = False
        try:
            raw = self._backend.chat(self._port, payload)
        except BackendHttpError as exc:
            raise UpstreamError(str(exc)) from exc
        try:
            choice = raw["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise UpstreamError(f"上游响应缺 choices/message: {exc}") from exc
        usage = raw.get("usage")
        finish_reason = choice.get("finish_reason")
        if usage is None or finish_reason is None:
            raise UpstreamError("上游响应缺 usage/finish_reason")
        reasoning = message.get("reasoning_content")
        if reasoning is None:
            reasoning = message.get("reasoning")
        result = {
            "content": message.get("content") if message.get("content") is not None else "",
            "reasoning": reasoning,
            "usage": usage,
            "finish_reason": finish_reason,
            "model": entry.key,
        }
        # Preserve the existing result shape for ordinary text-only responses.
        if message.get("tool_calls"):
            result["tool_calls"] = message["tool_calls"]
        return result

    def chat_stream(self, request: dict[str, Any]):
        """Yield separated chat deltas and one terminal event from the resident model."""
        entry = self._chat_precheck(request)
        payload = self._upstream_payload(request, entry)
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
        return self._counted_stream(request, payload, entry)

    def _counted_stream(self, request: dict[str, Any], payload: dict[str, Any], entry: Any):
        self._chat_begin(request)
        try:
            yield from self._stream_events(payload, entry)
        finally:
            self._chat_end(request)

    def _interruption_event(self, fallback_message: str) -> dict[str, Any]:
        """Name the real cause when the resident model was taken away mid-stream."""
        desk_state = self._arbiter.desk_state()
        with self._lock:
            error, model_key = self._state.error, self._state.model_key
        if (error is not None and error.code == ERR_EVICTED) or self._memory_taken_by(desk_state, model_key):
            return error_event(ERR_EVICTED, "内存让给了媒体作业，回答被中断")
        return error_event(ERR_UPSTREAM_ERROR, fallback_message)

    def _stream_events(self, payload: dict[str, Any], entry: Any):
        usage = None
        finish_reason = None
        try:
            for chunk in self._backend.chat_stream(self._port, payload):
                choices = chunk.get("choices") or []
                choice = choices[0] if choices else {}
                delta = choice.get("delta") or {}
                text = delta.get("content") or None
                reasoning = delta.get("reasoning_content")
                if reasoning is None:
                    reasoning = delta.get("reasoning")
                reasoning = reasoning or None
                tool_calls = delta.get("tool_calls") or None
                if text is not None or reasoning is not None or tool_calls is not None:
                    yield delta_event(text, reasoning, tool_calls)
                if choice.get("finish_reason") is not None:
                    finish_reason = choice["finish_reason"]
                if chunk.get("usage") is not None:
                    usage = chunk["usage"]
        except BackendHttpError as exc:
            yield self._interruption_event(str(exc))
            return
        if usage is None or finish_reason is None:
            yield self._interruption_event("上游流终止但缺 usage/finish_reason")
            return
        model_dir = Path(self._paths.resolve_paths().models_root) / entry.relpath
        if self._budget is not None and not uses_vision(model_dir):
            log_path = self._log_path(self._paths.resolve_paths())
            log_text = self._backend.log_tail(log_path, 200)
            # 缓存里存的是 prompt + 生成的全部 token，所以分母用 total_tokens；
            # 只用 prompt_tokens 会把每 token 开销算大（偏保守，但不必要）。
            total_tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
            self._budget.record_turn(entry.key, log_text, total_tokens, entry.gb)
        yield done_event(usage, finish_reason)

    def wait_settled(self, timeout_s: float = 5.0) -> dict[str, Any]:
        """Wait for an in-flight load; intended for polling callers and tests.
        Test seam: production code never calls this (census 2026-09-08, F13)."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            with self._lock:
                if self._state.status != STATUS_LOADING:
                    return self._state.to_dict()
            time.sleep(0.001)
        with self._lock:
            return self._state.to_dict()
