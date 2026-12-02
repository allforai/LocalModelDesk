// ui:settingsPane —— 保存 gateway 配置后显式 apply，并展示实际监听状态。
import * as api from "../api.js";
import { baseUrls } from "../pure/base_url.js";
import { confirmDialog } from "../widgets/confirm.js";
import { createAgentSkillSection } from "./agent_skill.js";
import { createPiIntegrationSection } from "./pi_integration.js";

export function createSettingsPane(root, ctx = {}) {
  const els = {
    omlxPython: root.querySelector("[data-settings-omlx-python]"),
    omlxSave: root.querySelector("[data-settings-omlx-save]"),
    enabled: root.querySelector("[data-settings-enabled]"),
    host: root.querySelector("[data-settings-host]"),
    port: root.querySelector("[data-settings-port]"),
    save: root.querySelector("[data-settings-save]"),
    listening: root.querySelector("[data-settings-listening]"),
    error: root.querySelector("[data-settings-error]"),
    openaiUrl: root.querySelector("[data-settings-openai-url]"),
    anthropicUrl: root.querySelector("[data-settings-anthropic-url]"),
    lanNote: root.querySelector("[data-settings-lan-note]"),
    authWarning: root.querySelector("[data-settings-auth-warning]"),
    copyOpenai: root.querySelector("[data-settings-copy-openai]"),
    copyAnthropic: root.querySelector("[data-settings-copy-anthropic]"),
    modelsRoot: root.querySelector("[data-settings-models-root]"),
    modelsApply: root.querySelector("[data-settings-models-apply]"),
    modelsScan: root.querySelector("[data-settings-models-scan]"),
    modelsReset: root.querySelector("[data-settings-models-reset]"),
    modelsResult: root.querySelector("[data-settings-models-result]"),
    urlGroup: root.querySelector("[data-url-group]"),
  };
  const agentSkillRoot = root.querySelector("[data-agent-skill]");
  const agentSkill = agentSkillRoot ? createAgentSkillSection(agentSkillRoot) : null;
  const piRoot = root.querySelector("[data-pi-integration]");
  const piIntegration = piRoot ? createPiIntegrationSection(piRoot, ctx) : null;
  let urls = { openai: "", anthropic: "" };

  const setError = (text) => { els.error.textContent = text ?? ""; };

  function render(payload) {
    const config = payload.config ?? {};
    const status = payload.status ?? {};
    els.enabled.checked = config.enabled ?? status.enabled ?? false;
    els.host.value = config.host ?? status.host ?? "";
    els.port.value = config.port ?? status.port ?? "";
    els.listening.textContent = status.listening ? "监听中" : "未监听";
    els.listening.dataset.listening = String(Boolean(status.listening));
    els.listening.className = `badge ${status.listening ? "badge-ok" : "badge-none"}`;
    setError(status.apply_error ?? status.last_error);

    urls = baseUrls({
      host: status.host ?? config.host,
      port: status.port ?? config.port,
      lanHost: status.lan_host,
    });
    els.openaiUrl.textContent = urls.openai;
    els.anthropicUrl.textContent = urls.anthropic;
    els.lanNote.textContent = urls.note ?? "";

    const listening = Boolean(status.listening);
    // The "OpenAI base URL" / "Anthropic base URL" labels are static markup with
    // no value under them when not listening (F5) — hide the whole group, not
    // just the code/copy controls inside it.
    if (els.urlGroup) els.urlGroup.hidden = !listening;
    for (const el of [els.authWarning, els.openaiUrl, els.anthropicUrl, els.copyOpenai, els.copyAnthropic]) if (el) el.hidden = !listening;
    els.authWarning.textContent = listening ? "当前为无鉴权监听：同一网络任何设备都能调用本机模型" : "";
    els.lanNote.hidden = false;
    els.lanNote.textContent = listening ? (urls.note ?? "") : "开启对外接口并「保存并应用」后，这里会显示可复制的地址。";
  }

  async function save() {
    setError("");
    const port = Number(els.port.value);
    if (!Number.isInteger(port) || port < 1 || port > 65535) {
      setError("端口须在 1 到 65535 之间");
      return;
    }
    const host = els.host.value.trim();
    if (!host) {
      setError("主机不能为空");
      return;
    }
    const gateway = {
      enabled: els.enabled.checked,
      host,
      port,
    };
    try {
      await api.writeConfig({ gateway });
      render(await api.gatewayConfig(true));
      piIntegration?.init();
    } catch (error) { setError(error.message); }
  }

  async function copy(url) {
    try { await globalThis.navigator.clipboard.writeText(url); }
    catch (error) { setError(error.message); }
  }

  async function applyModelsRoot() {
    setError("");
    try {
      const config = await api.completeFirstRun(els.modelsRoot.value.trim() || undefined);
      els.modelsRoot.value = config.models_root;
      els.modelsResult.textContent = `已使用：${config.models_root}`;
    } catch (error) { setError(error.message); }
  }

  async function scanModels() {
    setError("");
    try {
      const result = await api.discoverModels();
      let message = "未发现可识别的本地模型目录";
      if (result.found) {
        els.modelsRoot.value = result.models_root;
        const count = result.candidates?.[0]?.model_keys?.length ?? 0;
        message = `已自动采用：${result.models_root}${count ? `（识别 ${count} 个模型）` : ""}`;
      }
      els.modelsResult.textContent = message;
      const { presets } = await api.scanH3Loras();
      els.modelsResult.textContent = `${message} · 找到 ${presets.filter((p) => p.state === "present").length} 个 LoRA 预设的权重`;
    } catch (error) { setError(error.message); }
  }

  async function resetModels() {
    setError("");
    // A stray click here must not silently drop the user out of the desk and
    // back into first-run (A-Task 7b) — confirm first.
    const confirm = ctx.confirm ?? ((options) => confirmDialog(root.ownerDocument, options));
    const ok = await confirm({
      title: "重新设置模型目录",
      message: "台面会回到首次运行，重新选择模型目录后才能继续使用。已下载的模型不会被删除。",
      confirmLabel: "回到首次运行",
    });
    if (!ok) return;
    try {
      await api.writeConfig({ first_run_done: false });
      if (ctx.onReset) ctx.onReset(); else globalThis.location?.reload?.();
    } catch (error) { setError(error.message); }
  }

  els.omlxSave?.addEventListener("click", async () => {
    try {
      await api.writeConfig({ omlx_python: els.omlxPython.value.trim() });
      setError("oMLX 路径已保存，下次加载生效");
    } catch (error) { setError(error.message); }
  });
  els.save.addEventListener("click", save);
  els.copyOpenai.addEventListener("click", () => copy(urls.openai));
  els.copyAnthropic.addEventListener("click", () => copy(urls.anthropic));
  els.modelsApply?.addEventListener("click", applyModelsRoot);
  els.modelsScan?.addEventListener("click", scanModels);
  els.modelsReset?.addEventListener("click", resetModels);

  async function init() {
    agentSkill?.init();
    piIntegration?.init();
    try {
      const [gateway, config] = await Promise.all([api.gatewayConfig(), api.readConfig()]);
      render(gateway);
      if (els.omlxPython) els.omlxPython.value = config.omlx_python ?? "";
      if (els.modelsRoot) els.modelsRoot.value = config.models_root ?? "";
    }
    catch (error) { setError(error.message); }
  }

  return { init };
}
