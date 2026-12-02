export const pendingLora = (preset) => ["queued", "running", "downloading"].includes(preset?.state);

const MODE_LABELS = { text: "文生", image: "首帧图生或续写", reference: "视频参考", music_ref: "配乐参考" };

export const loraModes = (preset) => (preset?.modes ?? ["text", "image"]);

export function loraModesLabel(preset) {
  return loraModes(preset).map((mode) => MODE_LABELS[mode]).filter(Boolean).join("、");
}

// A historical alias can be edited or removed. Only a pinned built-in with the exact same bytes can replace it.
export function matchingLora(presets, choice) {
  if (!choice?.id || !choice?.sha256) return undefined;
  return presets.find((p) => p.id === choice.id && p.sha256 === choice.sha256)
    ?? presets.find((p) => p.builtin && p.sha256 === choice.sha256);
}

export function loraState(preset) {
  if (!preset) return "";
  if (!preset.supported) return preset.state === "present" ? "权重在本地 · 当前运行时未验证" : "当前运行时未验证";
  if (preset.state === "present") return "已就绪";
  if (preset.state === "queued") return "等待下载";
  if (preset.state === "downloading") return `下载中 ${Math.floor(preset.percent ?? 0)}%`;
  if (preset.state === "running") return "正在校验";
  if (preset.state === "failed") return preset.message || "下载失败";
  return "未下载";
}

export function normalizeLoraRequest(lora) {
  return lora?.id && lora?.sha256 ? { lora_id: lora.id, lora_sha256: lora.sha256 } : {};
}
