// The browser's only HTTP boundary. UI modules consume named operations, never routes.
const ROUTES = {
  config: "/api/config", configReset: "/api/config/reset", firstRun: "/api/first-run", adopt: "/api/adopt", discoverModels: "/api/models/discover",
  catalog: "/api/resources/catalog", status: "/api/resources/status",
  h3Loras: "/api/resources/h3-loras",
  download: "/api/resources/download", cancelDownload: "/api/resources/download/cancel",
  deleteModel: "/api/resources/delete", disk: "/api/resources/disk", memory: "/api/memory", deskState: "/api/state",
  budget: "/api/budget",
  llmLoad: "/api/llm/load", llmUnload: "/api/llm/unload", llmStatus: "/api/llm/status",
  chatStream: "/api/llm/chat/stream", promptAssist: "/api/llm/prompt-assist",
  video: "/api/media/video", music: "/api/media/music", image: "/api/media/image", capabilities: "/api/capabilities",
  compose: "/api/media/compose", soundtrack: "/api/media/soundtrack", cancelJob: "/api/media/cancel", job: "/api/media/job", outputs: "/api/outputs",
  history: "/api/history", sessions: "/api/sessions", mediaSessions: "/api/media-sessions", gatewayConfig: "/api/gateway/config",
  agentSkill: "/api/agent-skill", agentSkillCheck: "/api/agent-skill/check",
  piIntegration: "/api/pi-integration", piIntegrationCheck: "/api/pi-integration/check",
  skills: "/api/skills", skillsRescan: "/api/skills/rescan",
  skillsPreview: "/api/skills/preview", skillsInstall: "/api/skills/install", skillsDiscard: "/api/skills/discard",
};

export class DeskApiError extends Error {
  constructor(status, code, message, detail) {
    super(message);
    this.name = "DeskApiError";
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

async function toError(response) {
  let code = `http_${response.status}`;
  let message = `${response.status} ${response.statusText}`.trim();
  let detail;
  try {
    const payload = await response.json();
    const error = payload && typeof payload.error === "object" ? payload.error : null;
    // library 路由（会话、媒体会话）的错误是 {"error": "<中文原因>"}，不是对象信封。
    if (payload && typeof payload.error === "string" && payload.error) message = payload.error;
    if (error) {
      code = error.code || code;
      message = error.message || message;
      detail = error.detail;
    }
  } catch { /* Preserve the HTTP status line for non-JSON responses. */ }
  return new DeskApiError(response.status, code, message, detail);
}

// setRequestTimeout 已删（零调用点，F13 census 2026-09-08）。
const REQUEST_TIMEOUT_MS = 8000;

async function request(path, { method = "GET", body, stream = false, keepalive = false, timeoutMs = REQUEST_TIMEOUT_MS, signal } = {}) {
  const options = { method };
  if (signal) options.signal = signal;
  if (keepalive) options.keepalive = true;
  if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  let timer = null;
  if (!stream && typeof AbortController === "function") {
    const controller = new AbortController();
    options.signal = controller.signal;
    timer = setTimeout(() => controller.abort(), timeoutMs);
  }
  let response;
  try {
    response = await globalThis.fetch(path, options);
  } catch (error) {
    if (error?.name === "AbortError") throw new DeskApiError(0, "timeout", `请求超时（${timeoutMs / 1000} 秒无响应）`);
    throw error;
  } finally { if (timer) clearTimeout(timer); }
  if (!response.ok) throw await toError(response);
  return stream ? response.body : response.json();
}

const json = (path, method, body) => request(path, { method, body });
const encoded = (value) => encodeURIComponent(value);

export const readConfig = () => request(ROUTES.config);
export const writeConfig = (patch) => json(ROUTES.config, "PUT", patch);
export const resetConfig = () => json(ROUTES.configReset, "POST", {});
export const completeFirstRun = (modelsRoot) =>
  json(ROUTES.firstRun, "POST", modelsRoot ? { models_root: modelsRoot } : {});
export const adoptLegacyModels = (legacyRoot, mode) =>
  json(ROUTES.adopt, "POST", { legacy_root: legacyRoot, mode });
export const discoverModels = () => json(ROUTES.discoverModels, "POST");

export const agentSkillStatus = () => request(ROUTES.agentSkill);
export const agentSkillApply = (targets) => json(ROUTES.agentSkill, "POST", { targets });
export const agentSkillCheck = () => json(ROUTES.agentSkillCheck, "POST", {});
export const piIntegrationStatus = () => request(ROUTES.piIntegration);
export const piIntegrationApply = (action) => json(ROUTES.piIntegration, "POST", { action });
export const piIntegrationCheck = () => request(ROUTES.piIntegrationCheck, { method: "POST", body: {}, timeoutMs: 12000 });

export const listCatalog = () => request(ROUTES.catalog);
export const listH3Loras = () => request(ROUTES.h3Loras);
export const saveH3Lora = (preset) => request(ROUTES.h3Loras, { method: "POST", body: preset, timeoutMs: 30_000 });
export const scanH3Loras = () => request(`${ROUTES.h3Loras}/scan`, { method: "POST", body: {}, timeoutMs: 60_000 });
export const ensureH3Lora = (id, sha256) => json(`${ROUTES.h3Loras}/ensure`, "POST", { id, sha256 });
export const verifyAllModels = async (refresh = false) => {
  const [status, progress] = await Promise.all([
    request(`${ROUTES.status}?refresh=${refresh ? 1 : 0}`),
    request(ROUTES.download).catch(() => null),
  ]);
  return { ...status, download: progress?.state ? progress : status.download };
};
export const startDownload = (key) => json(ROUTES.download, "POST", { key });
export const cancelDownload = () => json(ROUTES.cancelDownload, "POST");
export const deleteModel = (key) => json(ROUTES.deleteModel, "POST", { key, confirm: key });
export const diskUsage = () => request(ROUTES.disk);
export const memorySnapshot = () => request(ROUTES.memory);
export const deskState = () => request(ROUTES.deskState);
export const budget = () => request(ROUTES.budget);
export const capabilities = () => request(ROUTES.capabilities);

export const loadLlm = (key) => json(ROUTES.llmLoad, "POST", { key });
export const unloadLlm = () => json(ROUTES.llmUnload, "POST");
export const llmStatus = () => request(ROUTES.llmStatus);
export const chatStream = (messages, { signal } = {}) => request(ROUTES.chatStream, {
  method: "POST", body: { messages }, stream: true, signal,
});
// A reasoning model may think for a while before it writes the prompt.
export const promptAssist = (body) => request(ROUTES.promptAssist, { method: "POST", body, timeoutMs: 180_000 });

export const startVideoJob = (params) => json(ROUTES.video, "POST", params);
export async function uploadMediaInput(file) {
  if (!file.size || file.size > 32 * 1024 * 1024) throw new Error("请选择非空且不超过 32 MB 的素材");
  const data = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1]);
    reader.onerror = () => reject(new Error("无法读取文件，请重新选择"));
    reader.readAsDataURL(file);
  });
  return json("/api/media/inputs", "POST", { name: file.name, data });
}
export const startMusicJob = (params) => json(ROUTES.music, "POST", params);
export const startImageJob = (params) => json(ROUTES.image, "POST", params);
export const startComposeJob = (params) => json(ROUTES.compose, "POST", params);
export const startSoundtrackJob = (params) => json(ROUTES.soundtrack, "POST", params);
export const cancelJob = () => json(ROUTES.cancelJob, "POST");
export const jobStatus = (logFrom = 0, jobId = null) =>
  request(`${ROUTES.job}?log_from=${logFrom}${jobId === null ? "" : `&job_id=${jobId}`}`);

export const listOutputs = () => request(ROUTES.outputs);
export const serveOutput = (name) => `${ROUTES.outputs}/${encoded(name)}`;
export const revealOutput = (name) =>
  json(name ? `${ROUTES.outputs}/${encoded(name)}/reveal` : `${ROUTES.outputs}/reveal`, "POST");
export const listHistory = (limit = 200) => request(`${ROUTES.history}?limit=${limit}`);
export const listChatSessions = () => request(ROUTES.sessions);
export const createChatSession = (init = {}) => json(ROUTES.sessions, "POST", init);
export const updateChatSession = (id, patch, { keepalive = false } = {}) =>
  request(`${ROUTES.sessions}/${encoded(id)}`, { method: "PATCH", body: patch, keepalive });
export const deleteChatSession = (id) => json(`${ROUTES.sessions}/${encoded(id)}`, "DELETE");
// 媒体会话（设计 §3）：尝试只由后端写，前端只列、建、读、改名、删。
const mediaSessionsUrl = (kind) => `${ROUTES.mediaSessions}/${encoded(kind)}`;
export const listMediaSessions = (kind) => request(mediaSessionsUrl(kind));
export const createMediaSession = (kind) => json(mediaSessionsUrl(kind), "POST", {});
export const getMediaSession = (kind, id) => request(`${mediaSessionsUrl(kind)}/${encoded(id)}`);
export const renameMediaSession = (kind, id, title) => json(`${mediaSessionsUrl(kind)}/${encoded(id)}`, "PATCH", { title });
export const deleteMediaSession = (kind, id) => json(`${mediaSessionsUrl(kind)}/${encoded(id)}`, "DELETE");
export const gatewayConfig = (apply = false) => request(ROUTES.gatewayConfig, { method: apply ? "POST" : "GET" });

export const listSkills = () => request(ROUTES.skills);
export const rescanSkills = () => json(ROUTES.skillsRescan, "POST", {});
// 三个装 skill 的动作（R-skill-11）：预览只落暂存、不装；确认落盘但不启用；
// 取消把暂存扔掉。三个都是 409 报错带后端自己的中文消息，走跟别处一样的
// DeskApiError（toError 已经把 payload.error.message 摘出来了），UI 层不用
// 另外处理格式，直接读 error.message 显示即可。
export const previewSkill = (url) => json(ROUTES.skillsPreview, "POST", { url });
export const installSkill = (stagingId) => json(ROUTES.skillsInstall, "POST", { staging_id: stagingId });
export const discardSkill = (stagingId) => json(ROUTES.skillsDiscard, "POST", { staging_id: stagingId });
