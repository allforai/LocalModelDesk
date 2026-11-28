# 本地 pi 原生工具调用验收（2026-11-05）

> 下文是原生工具链初次交付时的快照（含当时的安装摘要与包）。后续设置入口、版本用途命名和 Homebrew 安装的最新状态见 [设置接入验收](settings-verification.md)，不要混用两轮结果。

## 已启用

- 控制面：台面 `127.0.0.1:8766`，负责预检和自动装载。
- 数据面：台面网关 `127.0.0.1:8770/v1`，原生 OpenAI tools/tool_calls、真实 usage。
- pi 适配器：`integrations/pi/lmdesk.ts`，已安装到 `~/.pi/agent/extensions/lmdesk.ts`，二者 SHA-256 一致：
  `6423b49d663a5f6613748fc723191aec812dac81446360978783baf6a720a85c`。
  （最终同步目录删除 `llama70`；原生工具与自动加载逻辑不变。）
- 台面：`dist/LocalModelDesk.app` 已换为本次隔离构建并重启；5 个修改的 Python 模块与隔离验收源码逐一核对一致。
- 初次升级前备份：`/var/folders/yk/1lzd8nn12m50n2l4gd8r28340000gp/T/lmdesk-native-backup.mg_k184j/`，包含旧 app 和旧提示式扩展。
- 最终合并打包替换前备份：`/var/folders/yk/1lzd8nn12m50n2l4gd8r28340000gp/T/lmdesk-native-backup.kdrhoumq/`。
- 最终合并构建产物：`/tmp/lmdesk-final-build.vZA9Do/LocalModelDesk.app`；初次原生验收产物保留在
  `/tmp/lmdesk-native-artifacts.CraXuo/build/LocalModelDesk.app`。
- Developer ID 签名及 verify-app 校验通过；**未公证**，本次用于本机，不声称可直接分发。

初次原生工具验收构建从基线导出，只带入网关/LLM/本次测试修改，没有混入当时另一会话的模型目录修改。
随后用户明确要求「全部一起提交推送」和「dist/ 打包」：最终合并打包纳入模型目录调整，
同步从 pi 列表删除已从目录移除的 `llama70`。合并源码相关回归为 Python 217 项、JavaScript 17 项通过；
最终打包前 pi 适配器重新验收 10/10 通过。上面的初次构建与下面的全量 1472 项记录保留各自实际范围，不混作新构建的全量测试。

## 结果

| 检查 | 结果 |
| --- | --- |
| 隔离 Gateway + LLM 回归 | 193 passed |
| pi 适配器 mock 协议测试 | 10 passed，使用 pi 自带转换器/解析器，无推理请求；合并打包前再次 10/10 通过 |
| 合并源码相关回归 | Python 217 passed；JavaScript 17 passed |
| 最终合并打包 | Developer ID 签名与 verify-app 校验通过；未公证；dist 已替换并启动，6 个模块与打包源码一致 |
| 最终包启动冒烟 | 已安装扩展自动加载 qwen35，实际回答「最新版打包验证通过」，active_chats 归零；目录已移除 llama70 |
| 真模型编程闭环 | qwen35：2 个测试失败 → read 源文件和测试 → edit 源文件 → 2 个测试通过 |
| 独立复验 | `python3 -m unittest -q`：2 passed；测试文件 SHA-256 未变 |
| 已安装扩展自动切换 | qwen35 → superqwen → qwen35，两次自动装载、两次正常回答 |
| 真模型原生协议 | 非流式 tool_calls、中文 role:tool 结果回传、流式 tool_calls、真实 usage、[DONE] 均通过 |
| 台面记账 | 流式请求期间 active_chats > 0，结束后归零 |
| 全量非 GUI 回归 | 1472 passed，200.76s；明确排除 Playwright E2E 和窗口快捷键权限用例 |

编程闭环由 pi 实际执行 6 次工具调用：bash×3、read×2、edit×1；其中 1 次工具失败是预期的初次测试失败，不是传输错误。运行元数据显示模型始终为 `lmdesk/qwen35`，累计输入/输出为 10421/569 token。

验收夹具：`/tmp/lmdesk-native-coding.hXfIQ1`。源码从 `unit_cents + quantity` 改为 `unit_cents * quantity`。
测试文件 SHA-256（运行前后相同）：`25be4f148f848c63e185b5b14f136d888a1865f86c0b22c3e9b409f48b53d040`。

流式协议实测该轮 usage：prompt 297、completion 57、total 354。
结构化证据见 [`evidence/2026-11-05/`](evidence/2026-11-05/)。

## 验收边界与中间失败

- 首轮 HTTP 往返测试帮助函数误用 Latin-1 发送中文，已改为显式 UTF-8并复验通过。
- 首轮隔离全量测试目录没有 Git 元数据，且把构建 app 放在源码树内，分别触发 build_id 和重复目录不变量检查；修正隔离布局后两项单独复验通过。
- 窗口 Cmd-W/Cmd-Q 两项测试被 macOS Accessibility 权限阻塞，**未通过**，未调整系统权限。
- Playwright E2E 未运行；最终非 GUI 回归明确排除 `tests/e2e` 和 `tests/test_shell_window.py`。
- 本次只增加 OpenAI 工具协议。Anthropic 工具块、图像输入、严格 schema、强制 tool_choice 未支持，明确拒绝；不丢掉调用后假装成功。
- 编程闭环验收只覆盖 qwen35。其他模型的编程能力未逐一验收；superqwen 已验证自动切换和普通对话。
- 原生协议和这些用例通过不代表模型能正确完成任意工程任务。

## 使用

新 pi：`pi --model lmdesk/qwen35`。
已有 pi：先 `/reload`，再 `/model` 选择 `lmdesk/qwen35`；第一条请求会按需自动加载。
台面已运行时不需要再手动 `lmdesk ask`。pi 的原有默认模型未修改。
配置和重跑命令见 [README](README.md)。

## 2026-11-27 追加：Arete-27B（第 6 个聊天模型）

模型：`mlx-community/Arete-27B-OptiQ-4bit`（NousResearch Arete-27B 的官方 mlx-community
混合精度 OptiQ 4/8bit 构建，revision `4ee56b7c1f491f7621237aa836ff1a5cba303529`，带视觉塔），
外加 `netprojects/Arete-27B-MTP-MLX-4bit`（revision `bf0bcb02…`）里 239 MB 的 Qwen3.8 原生
**MTP 推测头**，映射到模型目录的 `draft/`。catalog key `arete`，
`relpath=llms/mlx-community/Arete-27B-OptiQ-4bit`，manifest 固定为
[`desk/resources/arete-manifest.json`](../../desk/resources/arete-manifest.json)（两个 repo 合并）。

台面首次支持 per-model 草稿：目录条目声明 `draft_kind="mtp"`/`draft_relpath="draft"`，
`MlxLmBackend.spawn` 仅在视觉模型且该目录存在时追加 `--draft-model …/draft --draft-kind mtp`。
推测解码是无损的——被接受的 token 由主模型验证，输出与不加草稿完全一致，因此这项升级只提速度、不改质量。

| 检查 | 结果 |
| --- | --- |
| 权重完整度（`verify_tree` 对固定 manifest） | `state=present`，100%，20,606,463,573 / 20,606,463,573 字节，`gaps=()` |
| 台面加载 + 草稿 | `/api/llm/status` 报 `loaded_model.key=arete`；进程 argv 含 `--draft-model …/draft --draft-kind mtp`；日志 `Loading speculative drafter (mtp)` → `Drafter ready` |
| 吞吐（同一台机、同 prompt、512 tok、取 3 次最好） | 旧 4bit 无草稿 31.4 tok/s → 本次 46.2 tok/s，**≈1.47×**；该 prompt 上草稿接受率 82% |
| 文本推理（网关 `/v1/chat/completions`） | 代码题正确（区间合并函数 + 复杂度），真实 usage 31/512/543 |
| 图片推理 | 128×128 纯红 PNG → 回答「红色」 |
| pi 往返 | `pi --model lmdesk/arete -p '…法国的首都是哪里？'` → 「巴黎。」，exit 0 |
| 扩展同步 | 仓库与已安装 `~/.pi/agent/extensions/lmdesk.ts` SHA-256 均为 `64daa4cb…`；本次未改扩展字节 |

未核实：thinking 各档位、原生工具调用闭环、262144 完整上下文、长时稳定性、视频输入。因此
`catalog.py` 的 `tools`/`abliterated` 保持 False，README 的 thinking 已核实一句仍只指原五个模型。
草稿头是 Qwen3.8 基座头（非专门在 Arete 上训练），只影响接受率、不影响输出。
原始数据见 [`evidence/2026-11-27-arete-optiq-mtp/smoke.json`](evidence/2026-11-27-arete-optiq-mtp/smoke.json)。
本次部署：`dist/LocalModelDesk.app` 序贯替换为重签名构建（旧包保留为 `dist/LocalModelDesk.app.old`），未公证。
旧的 `Duckets/Arete-27B-MLX-4bit`（16 GB）已不再被目录引用，可在台面里删除。

### 能力核实（2026-11-27，M5 Max 128GB）

| 能力 | 结果 |
| --- | --- |
| thinking 开/关 | ✅ 台面网关 `enable_thinking=false` 无 reasoning；`true` 有 `reasoning_content`，答案正确 |
| 分级 thinking | ✅ 直连模型 `reasoning_effort` low/medium/xhigh 推理长度不同（约 500/758/188 字符）；`high` 不在声明档位，服务端报 “Supported types are xhigh (default), medium, and low.”。**已接线**（见下） |
| 原生工具（非流式） | ✅ 发出 `tool_calls`（`get_stock("widget")`），回传结果后正确答 17 |
| 原生工具（流式） | ✅ 增量 `tool_calls` 参数 + `[DONE]` + 真实 usage |
| pi 真实工具闭环 | ✅ `pi --model lmdesk/arete` 用 `read` 读 stock.txt → 答 LOCAL-731（猜不到的值） |
| 长上下文（走台面） | ✅ 5,049 / 20,049 / 62,543 / 131,303 / 140,679 token 的 haystack 检索全部正确；台面后端能扛 382s prefill |
| 满窗 | ✅ 256,299 token（98% 窗口）检索正确，prefill 1179s（约 217 tok/s）；台面已默认给视觉模型设 `MLX_VLM_TOKEN_QUEUE_TIMEOUT=2400`（见下） |
| 视频输入 | ❌ 台面网关只收 base64 图片（拒收 video block）；vision 运行时缺 `cv2`（`mlx_vlm.load_video` 直接 `ModuleNotFoundError`）。模型声明了 `video_token_id`，但两层都不可用 |
| 长时稳定性 | ✅ 15 分钟混合（文本/图片/工具）723 请求，0 失败，平均 1.24s、最大 2.05s；模型仍载、内存回落 |

据此把 catalog 的 `tools` 置为 True；`abliterated` 仍为 False。视频不支持，不冒充。

### 两项接线（2026-11-27）

- **满窗超时**：`MlxLmBackend` 对视觉模型在 `env` 里 `setdefault("MLX_VLM_TOKEN_QUEUE_TIMEOUT", "2400")`（显式环境变量优先，非视觉模型不设）。部署进程实测带上了该值；默认 600s 会在约 20 万 token 处 `Timed out waiting for 600s …` 截断。
- **分级思考**：网关 `openai_dialect` 接收并校验 `reasoning_effort`（字符串），`_upstream_payload` 仅对视觉模型透传；`lmdesk.ts` 给 arete 设 `thinkingLevelMap`（minimal/high/max 置 null），并据 `!!model.thinkingLevelMap` 打开 `supportsReasoningEffort`。用回显网关实测 pi 请求体：`--thinking low/medium/xhigh → reasoning_effort=low/medium/xhigh`，`minimal→low`、`high/max→xhigh`，`off → enable_thinking:false` 且不带 `reasoning_effort`。
原始数据见 [`evidence/2026-11-27-arete-optiq-mtp/capabilities.json`](evidence/2026-11-27-arete-optiq-mtp/capabilities.json)。
