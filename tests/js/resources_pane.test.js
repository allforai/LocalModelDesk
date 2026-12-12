import test from "node:test";
import assert from "node:assert/strict";
import { createResourcesPane } from "../../desk/static/js/panes/resources.js";

class FakeElement {
  constructor(tagName = "div") { this.tagName = tagName; this.children = []; this.listeners = {}; this.textContent = ""; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  addEventListener(type, listener) { this.listeners[type] = listener; }
  click() { return this.listeners.click?.({ preventDefault() {} }); }
}

function find(node, predicate) {
  if (predicate(node)) return node;
  for (const child of node.children) { const found = find(child, predicate); if (found) return found; }
  return null;
}

test("resources 面板渲染三态、磁盘占用和可展开的缺失清单", async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => { globalThis.fetch = originalFetch; });
  globalThis.fetch = async (path) => ({ ok: true, json: async () => {
    if (path === "/api/resources/catalog") return [
      { key: "present", name: "已齐", gb: 2 }, { key: "partial", name: "未完", gb: 3 }, { key: "missing", name: "未下", gb: 4 },
    ];
    if (String(path).startsWith("/api/resources/status")) return { models: [
      { key: "present", state: "present", disk_bytes: 2048 },
      { key: "partial", state: "partial", percent: 40, disk_bytes: 1024, gaps: [{ path: "weights.bin", expected_size: 10, local_size: 4 }] },
      { key: "missing", state: "missing", disk_bytes: 0 },
    ] };
    return { free_bytes: 2048, total_bytes: 4096, per_model: {} };
  }});
  const doc = { createElement: (tag) => new FakeElement(tag) };
  const elements = Object.fromEntries(["refresh", "list", "error", "disk"].map((name) => [name, new FakeElement()]));
  const root = new FakeElement(); root.ownerDocument = doc;
  root.querySelector = (selector) => elements[selector.match(/data-res-(.+)\]/)[1]];
  const pane = createResourcesPane(root);

  await pane.refresh();

  assert.equal(elements.list.children.length, 3);
  assert.equal(elements.list.children[0].className, "card res-row");
  assert.equal(elements.list.children[0].children[0].className, "res-head");
  assert.equal(elements.list.children[0].children[0].children[1].className, "badge badge-ok");
  assert.match(elements.list.children[0].children[0].children[1].textContent, /齐/);
  assert.equal(elements.list.children[1].children[0].children[1].className, "badge badge-busy");
  assert.match(elements.list.children[1].children[0].children[1].textContent, /一半 40%/);
  assert.equal(find(elements.list.children[1], (el) => el.tagName === "progress").className, "res-progress");
  assert.equal(find(elements.list.children[1], (el) => el.tagName === "details").children[1].children[0].textContent, "weights.bin");
  assert.match(elements.disk.textContent, /可用 2 KiB/);
  assert.ok(find(elements.list.children[2], (el) => el.tagName === "button" && el.textContent === "下载"));
});

test("resources 面板将下载、续传、取消和删除操作路由到资源 API", async (t) => {
  const originalFetch = globalThis.fetch;
  const calls = [];
  let running = false;
  t.after(() => { globalThis.fetch = originalFetch; });
  globalThis.fetch = async (path, options = {}) => {
    calls.push([path, options]);
    return { ok: true, json: async () => {
      if (path === "/api/resources/catalog") return [
        { key: "present", name: "已齐", gb: 1 }, { key: "partial", name: "未完", gb: 1 },
        { key: "running", name: "进行中", gb: 1 }, { key: "missing", name: "未下", gb: 1 },
      ];
      if (String(path).startsWith("/api/resources/status")) return { download: running ? { state: "running", key: "running" } : null, models: [
        { key: "present", state: "present", disk_bytes: 1 }, { key: "partial", state: "partial", percent: 1, disk_bytes: 1 },
        { key: "running", state: "partial", percent: 1, disk_bytes: 1 }, { key: "missing", state: "missing", disk_bytes: 0 },
      ] };
      return { free_bytes: 1, total_bytes: 2 };
    }};
  };
  const doc = { createElement: (tag) => new FakeElement(tag) };
  const elements = Object.fromEntries(["refresh", "list", "error", "disk"].map((name) => [name, new FakeElement()]));
  const root = new FakeElement(); root.ownerDocument = doc;
  root.querySelector = (selector) => elements[selector.match(/data-res-(.+)\]/)[1]];
  const pane = createResourcesPane(root);
  await pane.refresh();

  await find(elements.list.children[0], (el) => el.tagName === "button" && el.textContent === "删除").click();
  await find(elements.list.children[1], (el) => el.tagName === "button" && el.textContent === "续传").click();
  await find(elements.list.children[3], (el) => el.tagName === "button" && el.textContent === "下载").click();
  running = true;
  await pane.refresh();
  await find(elements.list.children[2], (el) => el.tagName === "button" && el.textContent === "取消").click();
  assert.deepEqual(calls.filter(([path, options]) => options.method === "POST").map(([path, options]) => [path, options.body]), [
    ["/api/resources/delete", '{"key":"present","confirm":"present"}'],
    ["/api/resources/download", '{"key":"partial"}'],
    ["/api/resources/download", '{"key":"missing"}'],
    ["/api/resources/download/cancel", undefined],
  ]);
});

test("别的模型下载中：本行「下载」禁用且卡片内写原因（F4）", async (t) => {
  const originalFetch = globalThis.fetch;
  t.after(() => { globalThis.fetch = originalFetch; });
  globalThis.fetch = async (path) => ({ ok: true, json: async () => {
    if (path === "/api/resources/catalog") return [{ key: "a", name: "甲", gb: 1 }, { key: "b", name: "乙", gb: 1 }];
    if (String(path).startsWith("/api/resources/status")) return {
      download: { state: "running", key: "a" },
      models: [{ key: "a", state: "partial", percent: 5, disk_bytes: 1 }, { key: "b", state: "missing", disk_bytes: 0 }],
    };
    return { free_bytes: 1, total_bytes: 2 };
  }});
  const doc = { createElement: (tag) => new FakeElement(tag) };
  const elements = Object.fromEntries(["refresh", "list", "error", "disk"].map((name) => [name, new FakeElement()]));
  const root = new FakeElement(); root.ownerDocument = doc;
  root.querySelector = (selector) => elements[selector.match(/data-res-(.+)\]/)[1]];
  await createResourcesPane(root).refresh();
  const rowB = elements.list.children[1];
  const download = find(rowB, (el) => el.tagName === "button" && el.textContent === "下载");
  assert.equal(download.disabled, true);
  const why = find(rowB, (el) => el.className === "hint res-disabled-reason");
  assert.equal(why.textContent, "已有一个下载在进行（同时只允许一个）");
  assert.equal(find(elements.list.children[0], (el) => el.className === "hint res-disabled-reason"), null);
});

class Element { constructor(tag = "div") { this.tagName = tag; this.dataset = {}; this.textContent = ""; this.children = []; this.listeners = {}; this.disabled = false; this.className = ""; this.title = ""; this.hidden = false; }
  append(...n) { this.children.push(...n); } replaceChildren(...n) { this.children = n; }
  addEventListener(t, l) { this.listeners[t] = l; } click() { return this.listeners.click?.(); } }
function makePane() {
  const parts = {
    "res-refresh": new Element("button"), "res-list": new Element("ul"),
    "res-error": new Element("p"), "res-disk": new Element("span"),
    "res-root": new Element("p"),
  };
  return { parts, root: { ownerDocument: { body: new Element("body"), createElement: (t) => new Element(t) }, querySelector: (s) => parts[s.match(/^\[data-([\w-]+)\]$/)[1]] } };
}

test("点『重新校验』发 refresh=1，按钮期间禁用并显示校验中", async () => {
  const { root, parts } = makePane();
  const urls = []; const releases = [];
  const previous = globalThis.fetch;
  globalThis.fetch = (url) => {
    urls.push(String(url));
    return new Promise((resolve) => {
      releases.push(() => resolve({ ok: true, status: 200, json: async () => (String(url).includes("catalog") ? [] : { models: [], disk: { free_bytes: 1, total_bytes: 2 } }) }));
    });
  };
  try {
    createResourcesPane(root);
    const clicking = parts["res-refresh"].click();
    // The refresh button, per Task 16's UI note, wraps its label in a
    // `[data-label]` span; the test double has no querySelector so the
    // implementation falls back to the button's own textContent.
    assert.equal(parts["res-refresh"].disabled, true);
    assert.equal(parts["res-refresh"].textContent, "校验中…");
    while (releases.length < 4) await Promise.resolve();
    for (const release of releases) release();
    await clicking;
    assert.ok(urls.some((u) => u.includes("/api/resources/status?refresh=1")));
    assert.equal(parts["res-refresh"].disabled, false);
    assert.equal(parts["res-refresh"].textContent, "重新校验");
  } finally { globalThis.fetch = previous; }
});

test("删除按钮带 btn-danger，下载带 btn-primary", async () => {
  const { root, parts } = makePane();
  const previous = globalThis.fetch;
  globalThis.fetch = async (url) => ({ ok: true, status: 200, json: async () => String(url).includes("catalog") ? [{ key: "glm", name: "GLM", gb: 16.9 }] : String(url).includes("download") ? { state: "idle" } : { models: [{ key: "glm", state: "partial", percent: 40, disk_bytes: 10, bytes_expected: 20 }], disk: { free_bytes: 1, total_bytes: 2 } } });
  try {
    const pane = createResourcesPane(root); await pane.refresh();
    const li = parts["res-list"].children[0];
    assert.equal(li.className, "card res-row");
    const buttons = li.children.at(-1).children;
    assert.equal(buttons.find((b) => b.textContent === "删除").className.includes("btn-danger"), true);
    assert.equal(buttons.find((b) => b.textContent === "续传").className.includes("btn-primary"), true);
  } finally { globalThis.fetch = previous; }
});

test("resources 面板给每行加机型适配的常驻标记（R-ui-fit）", async () => {
  const { root, parts } = makePane();
  const previous = globalThis.fetch;
  const GIB = 1024 ** 3;
  globalThis.fetch = async (url) => ({ ok: true, status: 200, json: async () => {
    const path = String(url);
    if (path.startsWith("/api/config")) return { models_root: "/m" };
    if (path.includes("catalog")) return [
      { key: "fits", name: "能跑的", gb: 1, fit: { level: "fits", needed_bytes: 16 * GIB, available_bytes: 100 * GIB, headroom_bytes: 84 * GIB, shortfall_bytes: 0 } },
      { key: "too-big", name: "装不下的", gb: 90, fit: { level: "too_big", needed_bytes: 90 * GIB, available_bytes: 100 * GIB, headroom_bytes: -0, shortfall_bytes: 10 * GIB } },
    ];
    if (path.startsWith("/api/resources/status")) return { models: [
      { key: "fits", state: "present", disk_bytes: 1 },
      { key: "too-big", state: "missing", disk_bytes: 0 },
    ] };
    if (path === "/api/resources/download") return {};
    return { free_bytes: 1, total_bytes: 2 };
  }});
  try {
    const pane = createResourcesPane(root);
    await pane.refresh();
    const row0Head = parts["res-list"].children[0].children[0];
    assert.equal(row0Head.children.length, 3);
    assert.equal(row0Head.children[2].className, "badge badge-ok");
    assert.equal(row0Head.children[2].textContent, "能跑");
    const row1Head = parts["res-list"].children[1].children[0];
    assert.equal(row1Head.children[2].className, "badge badge-unknown");
    assert.equal(row1Head.children[2].textContent, "装不下");
  } finally { globalThis.fetch = previous; }
});

test("resources header shows the models root (F11/W8)", async () => {
  const { root, parts } = makePane();
  const previous = globalThis.fetch;
  globalThis.fetch = async (url) => ({ ok: true, status: 200, json: async () => {
    const path = String(url);
    if (path.startsWith("/api/config")) return { models_root: "/Users/example/LocalModelDesk" };
    if (path.includes("catalog")) return [];
    if (path.startsWith("/api/resources/status")) return { models: [] };
    if (path === "/api/resources/download") return {};
    return { free_bytes: 1, total_bytes: 2 };
  }});
  try {
    const pane = createResourcesPane(root);
    await pane.refresh();
    assert.ok(parts["res-root"].textContent.includes("/Users/example/LocalModelDesk"), parts["res-root"].textContent);
  } finally { globalThis.fetch = previous; }
});

test("downloading row names the current file and the rate (F11/W8)", async () => {
  const { root, parts } = makePane();
  const previous = globalThis.fetch;
  globalThis.fetch = async (url) => ({ ok: true, status: 200, json: async () => {
    const path = String(url);
    if (path.startsWith("/api/config")) return { models_root: "/m" };
    if (path.includes("catalog")) return [{ key: "m", name: "M", gb: 1 }];
    if (path.startsWith("/api/resources/status")) return {
      models: [{ key: "m", state: "partial", percent: 50, disk_bytes: 5 }],
      download: {
        state: "running", key: "m", bytes_done: 5 * 1024 ** 2, bytes_total: 10 * 1024 ** 2,
        rate_bps: 42e6, eta_seconds: 480, current_file: "model-00003.safetensors",
      },
    };
    if (path === "/api/resources/download") return {};
    return { free_bytes: 1, total_bytes: 2 };
  }});
  try {
    const pane = createResourcesPane(root);
    await pane.refresh();
    const li = parts["res-list"].children[0];
    const flatten = (node) => [node, ...node.children.flatMap(flatten)];
    const text = flatten(li).map((n) => n.textContent).join(" ");
    assert.ok(text.includes("model-00003.safetensors"), text);
    assert.ok(text.includes("MiB/s"), text);
  } finally { globalThis.fetch = previous; }
});

test("配置读不出来：不渲染旧目录，报错指向修复配置，并通知外层去处理（R-config-corrupt-01）", async () => {
  const { root, parts } = makePane();
  const previous = globalThis.fetch;
  globalThis.fetch = async (url) => {
    const path = String(url);
    if (path.startsWith("/api/resources/status")) {
      return { ok: false, status: 500, json: async () => ({ error: { code: "config_corrupt", message: "配置文件无法读取" } }) };
    }
    return { ok: true, status: 200, json: async () => {
      if (path.startsWith("/api/config")) return { models_root: "/m" };
      if (path.includes("catalog")) return [{ key: "glm", name: "GLM", gb: 1 }];
      if (path === "/api/resources/download") return {};
      return { free_bytes: 1, total_bytes: 2 };
    } };
  };
  let broken = null;
  try {
    const pane = createResourcesPane(root, { onConfigBroken: (err) => { broken = err; } });
    await pane.refresh();
    // config_corrupt 时必须整体失败在 render() 之前——绝不能把「模型都没下载」
    // 渲染出来（那是这次要修的根因：config_corrupt 和"没下载"不能长得一样）。
    assert.equal(parts["res-list"].children.length, 0);
    assert.match(parts["res-error"].textContent, /配置/);
    assert.match(parts["res-error"].textContent, /修复/);
    assert.ok(broken, "应该把错误交给 ctx.onConfigBroken，让台面去引导用户修复");
    assert.equal(broken.code, "config_corrupt");
  } finally { globalThis.fetch = previous; }
});

test("每行只渲染一次名称与状态", async () => {
  const { root, parts } = makePane();
  const previous = globalThis.fetch;
  globalThis.fetch = async (url) => ({ ok: true, status: 200, json: async () => String(url).includes("catalog") ? [{ key: "glm", name: "GLM", gb: 16.9 }] : String(url).includes("download") ? { state: "idle" } : { models: [{ key: "glm", state: "present", disk_bytes: 10, bytes_expected: 10 }], disk: { free_bytes: 1, total_bytes: 2 } } });
  try {
    const pane = createResourcesPane(root); await pane.refresh();
    const li = parts["res-list"].children[0];
    assert.equal(li.textContent, "");
    const flatten = (node) => [node, ...node.children.flatMap(flatten)];
    assert.equal(flatten(li).filter((c) => c.textContent.includes("GLM")).length, 1);
  } finally { globalThis.fetch = previous; }
});
