# zhproof AI + WPS 加载项 MVP

> 状态：MVP 已实现（Python 服务 + 示例 WPS 加载项 + Mock/OpenAI 兼容/ACP Provider）。
> 范围：**仅 WPS 文字（Word）校对；暂不包含 Excel 校对**。
> 目标：在 WPS 文档中按选区/全文校对，逐项预览、批注呈现并一键以修订模式应用修改。
> 说明：本实现为独立编写的开源实现，不包含任何商业软件的专有提示词、代码或词库。
> 边界规则（表格 `table_list`、对象占位符、页眉页脚过滤、对象保护）的实现细节见 [WPS边界实现.md](WPS边界实现.md)。

## 1. 架构

```text
┌──────────────────────── WPS 文字（任务窗格 WebView） ────────────────────────┐
│  ui/taskpane.html + js/taskpane.js                                            │
│   ├─ 读取：正文段落 + 表格单元格（Range.Text / Paragraphs / Tables）             │
│   ├─ 跳过：页眉/页脚；图片/链接等内联对象改用 ⟦图片1⟧ 等占位符                    │
│   ├─ 展示：建议列表（原文 → 建议、来源、原因、表格/对象标记）                     │
│   ├─ 定位：Range.Select()                                                     │
│   ├─ 预览：Range.HighlightColorIndex                                           │
│   ├─ 应用：Range.Text；含对象段落一律不自动应用                                 │
│   └─ 接受/拒绝：Revisions.AcceptAll()/RejectAll()                              │
└──────────────────────────────┬────────────────────────────────────────────────┘
                               │ HTTP JSON（127.0.0.1）
                               ▼
┌──────────────────────── Python 本地服务（zhproof.server） ────────────────────┐
│  POST /check                                                                  │
│   ├─ 规则预检（沿用 zhproof：错别字/标点/搭配/白名单）                         │
│   ├─ AI 校对：分段 prompt（含表格上下文）→ provider → 标签解析 → 段内 diff       │
│   ├─ 词库/白名单保护（避免 AI 改掉术语）                                       │
│   └─ 返回逐项建议（段落/单元格索引 + 表格坐标 + 对象保护标记）                   │
│  Provider：Mock / OpenAI 兼容 / ACP(stdio，例如 OpenCode)                      │
└──────────────────────────────┬────────────────────────────────────────────────┘
                               ▼
                 OpenAI 兼容 API / 本地模型 / opencode acp 子进程
```

## 2. 已实现能力

| 能力 | 状态 |
|---|---|
| 读取选中/全文段落，按段落扩展选区 | ✅ |
| 表格按 `table_list` 结构化读取（行列/单元格坐标），逐单元格定位 | ✅ |
| 页眉/页脚不参与校对 | ✅（按正文 Content 与 Header/Footer Range 双重过滤） |
| 图片/链接/图形/域等内联对象用 `⟦图片1⟧`/`⟦链接1⟧` 占位符送入模型 | ✅ |
| 含内联对象的段落/单元格只提示、不自动应用 | ✅（服务端 `fixable=false` + 加载项二次拦截） |
| 规则引擎预检（错别字、标点、搭配、语义重复等） | ✅ |
| AI 校对（整段修正文本 → 本地 diff） | ✅ |
| 自定义校对要求注入提示词 | ✅ |
| 用户词库/白名单保护（AI 修改与规则结果均过滤） | ✅ |
| 逐项预览高亮、定位 | ✅ |
| 勾选后应用修改（从后往前，避免偏移漂移） | ✅ |
| 修订模式（WPS TrackRevisions）与接受/拒绝全部修订 | ✅ |
| OpenAI 兼容 provider（BaseURL/API Key/模型） | ✅ |
| ACP stdio provider（如 `opencode acp`） | ✅ |
| 内置离线 Mock provider（规则引擎演示） | ✅ |
| Provider 配置保存/测试 | ✅ |
| 流式响应 | ❌（MVP 一次性返回；后续可加） |
| 页眉/脚注/批注/文本框/Shape/OLE/SmartArt | ❌（页眉页脚明确跳过；其他 story 未覆盖） |
| WPS 发布/签名打包 | 仅提供 `wpsjs build/debug` 流程，未签名 |

## 3. 快速开始

### 3.1 启动 Python 服务

要求 Python 3.10+，无需安装第三方 Python 包。

```powershell
cd zh-proofreader
python -X utf8 -m zhproof.server --port 8765
```

看到 `zhproof 本地服务已启动` 即可。可先验证：

```powershell
curl http://127.0.0.1:8765/health
```

默认使用内置 `mock` provider（本地规则引擎，不联网），适合先跑通。

### 3.2 启动 WPS 加载项

要求 Node.js 22+、WPS Office 桌面版。

**调试模式（临时）：**

```powershell
cd zh-proofreader\wps-addin
npm install
npx wpsjs debug
```

`wpsjs debug` 会启动 WPS 并自动加载加载项（首次可能需要按 WPS 提示允许加载项）。注意：调试模式只在 Vite 服务运行时有效；关闭调试后普通 WPS 不会再显示“校对助手”。

**持久安装（推荐）：**

```powershell
cd zh-proofreader\wps-addin
npm.cmd run build
npm.cmd run install-local
```

脚本会安装到 `%APPDATA%\kingsoft\wps\jsaddons\zhproof_0.3.0`，并写入离线 `publish.xml`。完全退出 WPS（包括后台 wps.exe）后重新启动，功能区会出现“校对助手”选项卡；如果右侧没有任务窗格，点击“校对助手”→“打开校对面板”。

在 WPS 中：

1. 打开一篇文档；
2. 功能区“校对助手” → “打开校对面板”；
3. 任务窗格默认连接 `http://127.0.0.1:8765`；
4. 选中一段文字 → “校对选中”（或直接“校对全文”）；
5. 查看建议 → “预览高亮” → 勾选/全选 → “应用勾选项”。

如果仍看不到“校对助手”：

- 确认已完全退出所有 `wps.exe`（包括后台进程），再启动；
- 检查 `%APPDATA%\kingsoft\wps\jsaddons\publish.xml` 里有 `<jsplugin ... url="zhproof_0.3.0">`；
- 检查 `%APPDATA%\kingsoft\wps\jsaddons\zhproof_0.3.0\ribbon.xml` 存在；
- 在 WPS 的“开发工具/加载项”里允许本地 JS 加载项；
- 注意：“校对助手”是功能区选项卡 + 自定义 Web 任务窗格，不一定出现在 WPS 原生“任务窗格”下拉列表中，请从功能区打开。

如果任务窗格显示“连接失败”，请确认 Python 服务已启动、端口一致；可在面板中修改服务地址和 token。

### 3.3 启用 OpenAI 兼容供应商

在任务窗格“供应商设置（JSON）”里编辑：

```json
{
  "id": "my-openai",
  "type": "openai_compatible",
  "display_name": "我的 OpenAI 兼容服务",
  "base_url": "https://api.openai.com/v1",
  "chat_path": "/chat/completions",
  "api_key": "sk-...",
  "model": "gpt-4o-mini",
  "temperature": 0.0,
  "max_tokens": 8192,
  "timeout_seconds": 180
}
```

更安全的做法是不要写明文 key，使用环境变量：

```json
{
  "id": "my-openai",
  "type": "openai_compatible",
  "base_url": "https://api.openai.com/v1",
  "api_key_env": "OPENAI_API_KEY",
  "model": "gpt-4o-mini"
}
```

然后在启动 Python 服务的同一个终端里设置环境变量：

```powershell
$env:OPENAI_API_KEY = "sk-..."
python -X utf8 -m zhproof.server --port 8765
```

也可以把配置保存到 `~/.zhproof/providers.json`（与示例 [config/providers.example.json](../config/providers.example.json) 同结构），服务启动时自动读取。

### 3.4 启用 OpenCode（ACP）

安装 OpenCode CLI 并确认它支持 ACP：

```powershell
opencode --version
opencode acp   # 应作为 stdio JSON-RPC 子进程运行；按 Ctrl+C 退出
```

然后在任务窗格中编辑 provider：

```json
{
  "id": "opencode-go",
  "type": "acp_stdio",
  "display_name": "OpenCode Go",
  "command": "opencode",
  "args": ["acp"],
  "cwd": "D:/work",
  "model": "",
  "timeout_seconds": 300,
  "permission_mode": "deny"
}
```

说明：

- `command` 可以写绝对路径；`args` 必须包含 `acp`（或你的 ACP 入口）。
- `permission_mode` 默认为 `deny`：**不授予外部 Agent 文件读写/终端权限**，只接收文本。
- 如果 OpenCode 的 ACP 入口/参数版本不同，按它的文档调整；本 provider 实现的是 ACP JSON-RPC stdio 握手：`initialize → session/new → [session/set_model] → session/prompt`。
- 你可以在 `model` 中填 OpenCode 的模型 ID；留空则使用其默认模型。

## 4. 本地服务 API

### `GET /health`

返回服务状态、当前 provider、可用 provider、是否需要 token。

### `GET /providers`

返回 provider 列表（本地单机，含配置字段尤其是 API Key，请勿在外网暴露服务）。

### `GET /rules`

只读枚举规则引擎：返回 57 条内置规则的 `rule_id/category/severity/description`，以及当前本地词库警告。用于先摸清规则、再用 UI 验证渲染层。

### `POST /providers/save`

```json
{
  "provider": { "id": "my-openai", "type": "openai_compatible", "...": "..." },
  "set_active": true
}
```

保存到 `~/.zhproof/providers.json`。

### `POST /providers/test`

```json
{ "provider_id": "my-openai" }
```

测试连通性；ACP 会做一次握手并发送一条测试消息。

### `POST /check`

```json
{
  "provider_id": "mock",
  "blocks": [
    { "index": 0, "text": "正文：既使工作再忙，我们也要完成。", "kind": "paragraph" },
    { "index": 1, "text": "前面⟦图片1⟧后面", "kind": "paragraph",
      "has_objects": true, "object_labels": ["图片"] },
    { "index": 2, "text": "既使表头也校对", "kind": "table_cell",
      "table_index": 1, "row": 1, "col": 2 }
  ],
  "table_list": [
    {
      "table_index": 1,
      "row_count": 1,
      "column_count": 2,
      "data": [["表头一", "既使表头也校对"]]
    }
  ],
  "options": {
    "requirements": "只改错别字，保留术语",
    "check_punctuation": true,
    "check_space": true,
    "max_chars": 6000
  },
  "glossary": [
    { "text": "REA", "type": "term", "rules": [] }
  ]
}
```

返回：

```json
{
  "ok": true,
  "provider": "mock",
  "items": [
    {
      "paragraph_index": 2,
      "start": 0,
      "end": 2,
      "original": "既使",
      "revised": "即使",
      "type": "replace",
      "source": "rule",
      "reason": "疑似错别字：「既使」应为「即使」",
      "severity": "error",
      "rule_id": "TYPO_WORD",
      "fixable": true,
      "table_index": 1,
      "row": 1,
      "col": 2,
      "has_objects": false,
      "note": ""
    }
  ],
  "stats": { "total": 1, "ai": 0, "rule": 1, "fixable": 1 },
  "warnings": []
}
```

- `start/end` 是 **block 文本中的 Python 字符偏移**（Unicode 码点），左闭右开；插入项 `start == end`。
- 加载项负责把码点偏移转换为 WPS 的 UTF-16 偏移，并加上 `range_start` 后应用；表格单元格的 `range_start` 是单元格 Range 起点。
- `source` 为 `rule`、`ai`；`fixable=false` 表示只提示、不建议自动应用。
- `table_index`/`row`/`col` 为 1 基；`has_objects=true` 的块（以及其中所有建议）不会被自动应用。
- `table_list` 只用于 prompt 中的表格结构上下文；真正的单元格修改仍以 block 标签逐项返回（服务端同时兼容 `tables` 别名）。

## 5. 校对/应用流程

1. 加载项读取正文的**完整段落**与**表格单元格**（选中片段会扩展到段落/单元格）；页眉/页脚通过 `doc.Content` 与 Header/Footer Range 双重过滤，不参与校对；
2. 图片/链接/图形/域等内联对象替换为 `⟦图片1⟧`/`⟦链接1⟧` 等占位符，并标记 `has_objects=true`；
3. Python 服务先跑现有规则引擎，得到规则建议；
4. 将同一批段落/单元格包装成 `<pN>...</pN>`，附带 `tables` 表格结构上下文，注入术语表/校对要求，调用 provider；
5. 解析模型返回的带标签全文，按 block 做 diff；
6. 规则建议优先；AI 建议与规则重叠时只保留一条；与术语/白名单重叠的 AI 修改被丢弃；
7. 任务窗格展示建议；表格项显示“表格 N · 第 r 行第 c 列”；含对象项显示“含对象·不自动应用”且不可勾选；
8. “预览高亮”只标记可应用的项；“应用勾选项”按 block 内从后往前替换，并在加载项层再次跳过 `has_objects` 的 block；
9. 勾选“用修订模式应用”时先设置 `TrackRevisions=true` 再写入，之后可在 WPS 审阅中或面板按钮接受/拒绝全部修订。

> 单条“应用”会原地更新被编辑 block、重映射同段后续偏移和后续 block 的绝对 Range，并保留其他待应用项；批量“应用勾选项”后仍会清空建议，建议重新校对。修订模式下 WPS 会保留原文并插入修订文本，因此后续 Range 按“新增文本长度”右移，而不是普通模式的 revised-original 差值。

## 6. 测试

```powershell
cd zh-proofreader
python -m unittest discover -s tests -t . -v

cd wps-addin
npm test
```

当前验证结果（2026-10-21）：

- Python：**57 个测试通过**（规则/CLI 34 个 + AI/服务 23 个；本机 Python 3.13.15 / 3.12.14）。
- Node：**2 组测试通过**（`test-core.js`、`test-wps-api.js`，用模拟 WPS 对象验证正文/表格/页眉过滤/内联对象占位符/对象跳过应用/撤销操作）。
- 真实 WPS GUI 冒烟（2026-10-22）：`npx wpsjs debug` 加载本加载项后，WPS 功能区出现“校对助手”，任务窗格成功连接 `127.0.0.1:8765`，对含双表格/合并单元格/超链接的 Word 文档执行“校对全文”得到 16 项（15 项可应用）；修复表格单元格标签与 `<pN>` 解析冲突后，Mock 模式不再报“缺少段落标签”。修复后实测单条“应用”：14 项 → 13 项，其他待应用项保留，状态显示“已应用当前条，剩余 13 项可继续应用”。

测试覆盖：

- 原有规则/词库/CLI 测试；
- OpenAI 兼容 provider（本地 mock HTTP 服务）；
- ACP stdio provider（本地 mock ACP Agent）；
- 校对流水线（DMP diff、规则合并、词库保护、失败回退、表格上下文、对象保护）；
- 本地 HTTP 服务（health/providers/check/save/test、表格/对象元数据）；
- WPS 加载项纯函数与模拟文档读取/应用（表格 `table_list`、页眉过滤、`⟦图片⟧` 占位符、对象跳过应用、撤销操作）。

## 7. 已知限制与后续

- **WPS 版本适配**：本机 WPS 12.1.0.29158；`TrackRevisions`、`Range.HighlightColorIndex`、`Revisions`、`Tables`、`Content`、`Sections` 等 API 在不同 WPS/加载项版本上的行为可能不同，需实测并做兼容处理。
- **文档范围**：仅 WPS 文字（Word）；正文段落 + 表格单元格；页眉/页脚明确跳过；脚注、批注、文本框、Shape/OLE/SmartArt 未覆盖。**暂不包含 Excel/WPS 表格校对**。表格合并单元格的 `RowIndex/ColumnIndex` 兼容性需按 WPS 版本实测。
- **内联对象**：图片/链接/图形/域用占位符送入模型；含对象的 block 只提示、不自动应用，避免误改对象附近文本。对象检测依赖 `Range.InlineShapes/ShapeRange/Hyperlinks/Fields` 与文档级集合，若某版本 API 不可用会退化为普通文本（此时对象保护可能不足）。
- **流式输出**：MVP 一次性返回完整结果，长文档建议分块（服务端已按 6000 字符分块调用模型）。
- **AI 输出稳定性**：模型可能丢失标签/返回代码块；服务会报错并回退到规则结果；后续可加 JSON schema/重试。
- **长文档**：加载项上限 800 个段落/单元格、20 万字符；服务上限 800 个 block、20 万字符。
- **修订模式**：WPS 会保留原文并插入修订文本，后续 Range 已按新增文本长度重映射；应用后仍建议重新校对，现有修订可能与新修改重叠。
- **安全**：默认只监听 127.0.0.1，无 token；不要绑定到 0.0.0.0，不要将服务暴露到局域网/公网。Provider 配置含密钥，禁止分享 `~/.zhproof/providers.json`。
- **合规**：本项目为独立编写的开源实现，不包含任何商业软件的专有代码、提示词或词库。

## 8. 后续路线

1. 流式响应（SSE）与任务窗格逐条刷新；
2. 脚注/批注/文本框/Shape/OLE/SmartArt 的独立锚点；
3. AI 原因生成（异步 reason，仅在需要时调用）；
4. 结构化术语库 UI：术语/变体/禁用词/释义，AI 候选词审核；
5. 词库检索注入（大词库只注入相关术语）；
6. WPS 发布包与签名、错误上报/日志脱敏；
7. 兼容 Word（Microsoft Office）或 LibreOffice 的加载项适配。
