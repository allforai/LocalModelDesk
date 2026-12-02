import test from "node:test";
import assert from "node:assert/strict";
import { loraModes, loraModesLabel, matchingLora, pendingLora } from "../../desk/static/js/pure/h3_lora.js";

test("历史 LoRA 优先精确匹配；名称被覆盖时只接受同哈希的固定来源", () => {
  const old = { id: "custom", sha256: "original" };
  const current = { id: "custom", sha256: "different" };
  const builtin = { id: "larry", sha256: "original", builtin: true };
  assert.equal(matchingLora([builtin, old], old), old);
  assert.equal(matchingLora([builtin, current], old), builtin);
  assert.equal(matchingLora([current], old), undefined);
  assert.equal(matchingLora([{ id: "other", sha256: "original" }], old), undefined);
  assert.equal(matchingLora([builtin], { id: "larry" }), undefined);
});

test("没有 LoRA 选择时轮询不访问下载状态", () => {
  assert.equal(pendingLora(null), false);
  assert.equal(pendingLora(undefined), false);
  assert.equal(pendingLora({ state: "present" }), false);
  assert.equal(pendingLora({ state: "downloading" }), true);
});

test("Ref2VA 专用预设不会继承首帧图生的兼容模式", () => {
  assert.deepEqual(loraModes({ modes: ["reference"] }), ["reference"]);
  assert.equal(loraModesLabel({ modes: ["reference", "music_ref"] }), "视频参考、配乐参考");
  assert.equal(loraModesLabel({ modes: [] }), "");
});
