// ui:resourcesPane —— 模型完整性、磁盘占用与单飞下载操作。
import * as api from "../api.js";
import { formatBytes, formatDuration, formatRate } from "../pure/format.js";
import { rowView } from "../pure/model_status.js";
import { confirmDialog } from "../widgets/confirm.js";
import { addIcon } from "../icons.js";
import { loraState } from "../pure/h3_lora.js";

const ACTION_LABEL = { download: "下载", resume: "续传", cancel: "取消", delete: "删除" };
const ACTION_ICON = { download: "download", resume: "refresh", cancel: "x", delete: "trash" };

export function createResourcesPane(root, ctx = {}) {
  const doc = root.ownerDocument;
  let downloadProgress = null;
  let modelsRoot = null;
  const loraPanel = root.querySelector("[data-res-lora-library]");
  const loraForm = loraPanel?.querySelector("[data-lora-form]");
  const loraNotice = loraPanel?.querySelector("[data-lora-library-status]");
  let loraPresets = [];
  let renderedLoraCatalog = "";
  async function refreshLoras() {
    if (!loraPanel) return;
    try {
      loraPresets = (await api.listH3Loras()).presets;
      const rendered = JSON.stringify(loraPresets);
      if (rendered === renderedLoraCatalog) return;
      const list = loraPanel.querySelector("[data-lora-list]");
      const openDetails = new Set([...list.querySelectorAll("details[open]")].map((d) => d.dataset.loraId));
      list.replaceChildren();
      for (const preset of loraPresets) {
        const row = doc.createElement("li");
        row.textContent = `${preset.name} · ${loraState(preset)}`;
        const purpose = doc.createElement("p");
        purpose.className = "hint";
        purpose.textContent = preset.purpose;
        row.append(purpose);
        const source = doc.createElement("details");
        source.dataset.loraId = preset.id;
        source.open = openDetails.has(preset.id);
        const summary = doc.createElement("summary");
        summary.textContent = `来源与固定版本 · ${formatBytes(preset.size)}`;
        const sourceLine = doc.createElement("p");
        sourceLine.className = "hint";
        sourceLine.textContent = `${preset.repo} · ${preset.file} · ${preset.revision}`;
        source.append(summary, sourceLine);
        row.append(source);
        if (preset.supported && ["missing", "failed"].includes(preset.state)) {
          const download = doc.createElement("button");
          download.type = "button"; download.textContent = preset.state === "failed" ? "重试下载" : "下载 LoRA";
          download.addEventListener("click", async () => {
            download.disabled = true;
            try { await api.ensureH3Lora(preset.id, preset.sha256); await refreshLoras(); }
            catch (error) { loraNotice.textContent = error.message; }
            finally { download.disabled = false; }
          });
          row.append(download);
        }
        list.append(row);
      }
      const editor = loraForm.elements.namedItem("id");
      const options = [["", "新增预设"], ...loraPresets.filter((p) => !p.builtin).map((p) => [p.id, p.name])];
      if (editor.options.length !== options.length || options.some(([id, name], i) =>
        editor.options[i]?.value !== id || editor.options[i]?.textContent !== name)) {
        const previous = editor.value;
        editor.replaceChildren(...options.map(([id, name]) => {
          const item = doc.createElement("option"); item.value = id; item.textContent = name; return item;
        }));
        editor.value = options.some(([id]) => id === previous) ? previous : "";
      }
      renderedLoraCatalog = rendered;
    } catch (error) { loraNotice.textContent = error.message; }
  }
  loraForm?.elements.namedItem("id").addEventListener("change", (event) => {
    const preset = loraPresets.find((p) => p.id === event.target.value);
    for (const name of ["name", "repo", "revision", "file", "purpose"]) loraForm.elements.namedItem(name).value = preset?.[name] ?? "";
  });
  loraForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = loraForm.querySelector("button[type=submit]");
    submit.disabled = true; loraNotice.textContent = "正在确认来源和版本…";
    try {
      const payload = Object.fromEntries(new FormData(loraForm));
      const preset = await api.saveH3Lora(payload);
      await refreshLoras();
      loraForm.elements.namedItem("id").value = preset.id;
      loraForm.elements.namedItem("revision").value = preset.revision;
      loraNotice.textContent = preset.supported ? "已保存。到视频页选择后按需下载。" : "已登记。当前 H3 运行时尚未验证此权重，暂不能使用。";
    } catch (error) { loraNotice.textContent = error.message; }
    finally { submit.disabled = false; }
  });
  const els = {
    refreshBtn: root.querySelector("[data-res-refresh]"),
    list: root.querySelector("[data-res-list]"),
    error: root.querySelector("[data-res-error]"),
    disk: root.querySelector("[data-res-disk]"),
    root: root.querySelector("[data-res-root]"),
  };

  function refreshLabel() {
    return els.refreshBtn?.querySelector?.("[data-label]") ?? els.refreshBtn;
  }

  async function refresh({ revalidate = false } = {}) {
    if (!root.hidden) void refreshLoras();
    if (els.error) els.error.textContent = "";
    if (revalidate && els.refreshBtn) {
      els.refreshBtn.disabled = true;
      const label = refreshLabel();
      if (label) label.textContent = "校验中…";
    }
    try {
      const [catalogPayload, statusPayload, disk, config] = await Promise.all([
        api.listCatalog(), api.verifyAllModels(revalidate), api.diskUsage(),
        modelsRoot === null ? api.readConfig() : null,
      ]);
      if (config) modelsRoot = config.models_root ?? "";
      const catalog = catalogPayload.models ?? catalogPayload;
      const statuses = statusPayload.models ?? [];
      ctx.onModels?.(statuses);
      downloadProgress = statusPayload.download ?? statusPayload.download_progress ?? downloadProgress;
      render(catalog, statuses, downloadProgress, disk ?? statusPayload.disk);
    } catch (err) {
      ctx.onModels?.(null);
      if (err?.code === "config_corrupt") {
        // 配置读不出来就不知道模型目录在哪——这时候绝不能把上一次成功拿到的目录
        // 继续渲染下去（那会看着像"这些模型都没下载"），只能说config坏了，并把
        // 用户引去台面已有的配置修复入口（fatal 屏 + 「重新设置」），不额外造一个
        // 新屏（R-config-corrupt-01）。
        if (els.error) els.error.textContent = "配置文件读不出来，不知道模型装在哪——请修复配置后再试";
        ctx.onConfigBroken?.(err);
      } else if (els.error) {
        els.error.textContent = err.message;
      }
    } finally {
      if (revalidate && els.refreshBtn) {
        els.refreshBtn.disabled = false;
        const label = refreshLabel();
        if (label) label.textContent = "重新校验";
      }
    }
    return downloadProgress;
  }

  function render(catalog, statuses, download, disk) {
    if (els.list) els.list.replaceChildren();
    const statusByKey = new Map(statuses.map((status) => [status.key, status]));
    for (const entry of catalog) {
      const status = statusByKey.get(entry.key) ?? { key: entry.key, state: "unknown" };
      els.list?.append(rowNode(entry, rowView(entry, status, download), download));
    }
    if (els.disk && disk) {
      els.disk.textContent = `可用 ${formatBytes(disk.free_bytes)} / ${formatBytes(disk.total_bytes)}（剩余空间）`;
    }
    if (els.root && modelsRoot !== null) els.root.textContent = `模型目录：${modelsRoot}`;
  }

  function rowNode(entry, view, download) {
    const li = doc.createElement("li");
    li.className = "card res-row";
    // The browser tests and future automation address a row by the catalog key,
    // not a localized display name.
    (li.dataset ??= {}).model = entry.key;

    const head = doc.createElement("div");
    head.className = "res-head";
    const name = doc.createElement("h4");
    name.className = "res-name";
    name.textContent = entry.name;
    const badge = doc.createElement("span");
    badge.className = `badge badge-${view.badgeKind}`;
    badge.textContent = view.badge;
    // 机型适配是常驻标记，和下载完整度并列，不是要点开才看得到（用户在这个
    // 页面反复看的就是这个信息）。
    const fitBadge = doc.createElement("span");
    fitBadge.className = `badge badge-${view.fit.badgeKind}`;
    fitBadge.textContent = view.fit.label;
    fitBadge.title = view.fitDetail;
    head.append(name, badge, fitBadge);

    const meta = doc.createElement("p");
    meta.className = "res-meta";
    const activeDownload = download && download.state === "running" && download.key === entry.key ? download : null;
    if (activeDownload) {
      meta.textContent = [
        `已下 ${formatBytes(activeDownload.bytes_done)} / ${formatBytes(activeDownload.bytes_total)}`,
        activeDownload.rate_bps ? formatRate(activeDownload.rate_bps) : null,
        Number.isFinite(activeDownload.eta_seconds) ? `剩约 ${formatDuration(activeDownload.eta_seconds)}` : null,
        activeDownload.current_file,
      ].filter(Boolean).join(" · ");
    } else {
      meta.textContent = [`预计 ${view.sizeText} · 占用 ${view.diskText}`, view.note, view.fitDetail].filter(Boolean).join(" · ");
    }
    li.append(head, meta);
    if (entry.runtime_note) {
      const note = doc.createElement("p"); note.className = "hint";
      note.textContent = `${entry.abliterated ? "Abliterated · " : ""}${entry.tools ? "原生工具 · 编程 · 图片理解 · " : ""}磁盘 ${entry.disk_bytes / 1e9} GB · ${entry.runtime_note}`;
      li.append(note);
    }
    if (entry.sources?.length) {
      const sources = doc.createElement("details");
      sources.className = "res-sources";
      const summary = doc.createElement("summary");
      summary.textContent = "模型来源与固定版本";
      const text = doc.createElement("p");
      text.className = "hint";
      text.textContent = entry.sources.map((source) => `${source.repo} · ${source.revision}`).join("\n");
      sources.append(summary, text); li.append(sources);
    }
    if (view.pct > 0 && view.pct < 100) {
      const progress = doc.createElement("progress");
      progress.className = "res-progress";
      progress.value = view.pct;
      progress.max = 100;
      progress.textContent = `${view.pct}%`;
      li.append(progress);
    }
    if (view.missing.length) li.append(missingNode(view.missing));

    const actions = doc.createElement("div");
    actions.className = "res-actions";
    for (const action of view.actions) {
      const button = doc.createElement("button");
      button.type = "button";
      button.className = action === "delete" ? "btn-danger" : action === "download" || action === "resume" ? "btn-primary" : "";
      button.textContent = ACTION_LABEL[action];
      addIcon(button, ACTION_ICON[action], doc);
      button.disabled = view.downloadDisabled && (action === "download" || action === "resume");
      if (button.disabled) button.title = view.downloadDisabledReason;
      button.addEventListener("click", async () => {
        if (button.disabled) return;
        try {
          if (action === "cancel") downloadProgress = await api.cancelDownload();
          else if (action === "delete") {
            // The small DOM doubles used by unit tests have no document body;
            // production deletes always require an explicit confirmation.
            if (doc.body && !await confirmDialog(doc, {
              title: "删除模型",
              message: `确定删除「${entry.name}」？将回收约 ${view.diskText} 磁盘空间。`,
              confirmLabel: "确认",
            })) return;
            await api.deleteModel(entry.key);
          }
          else downloadProgress = await api.startDownload(entry.key);
          await refresh();
        } catch (err) {
          if (els.error) els.error.textContent = err.message;
        }
      });
      actions.append(button);
    }
    if (view.downloadDisabled && view.downloadDisabledReason) {
      const why = doc.createElement("p");
      why.className = "hint res-disabled-reason";
      why.textContent = view.downloadDisabledReason;
      actions.append(why);
    }
    li.append(actions);
    return li;
  }

  function missingNode(gaps) {
    const details = doc.createElement("details");
    details.className = "res-missing";
    const summary = doc.createElement("summary");
    summary.textContent = `缺失文件（${gaps.length}）`;
    const list = doc.createElement("ul");
    for (const gap of gaps) {
      const item = doc.createElement("li");
      item.textContent = gap.path;
      list.append(item);
    }
    details.append(summary, list);
    return details;
  }

  els.refreshBtn?.addEventListener("click", () => refresh({ revalidate: true }));
  return { refresh: () => refresh() };
}
