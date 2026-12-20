# WPS 加载项：zhproof 校对助手

这是 zhproof 的 WPS 文字任务窗格前端。它负责：

- **仅处理 WPS 文字（Word）文档；暂不支持 WPS 表格/Excel 校对**；
- 读取当前选区/全文的正文段落与表格单元格；
- 表格按 `table_list` 结构化读取（行列/单元格坐标），选中片段扩展到完整单元格；
- 页眉/页脚不参与校对；
- 图片/链接/图形/域等内联对象替换为 `⟦图片1⟧`/`⟦链接1⟧` 占位符；含对象的段落/单元格只提示、不自动应用；
- 调用本机 `zhproof` Python 服务获取校对建议；
- 在文档中定位、预览高亮、按项/全部应用修改；
- 使用 WPS 的修订（TrackRevisions）模式写入修改，并支持接受/拒绝全部修订；
- 应用时采用「段落相对定位 + 块内倒序 + 原文校验」：原文对不上就跳过，不写错位置（见下文“定位与安全写入”）。

本地 Python 服务见项目上一级目录的 `zhproof/server.py`，说明见 [../docs/WPS-AI-MVP.md](../docs/WPS-AI-MVP.md)。

## 环境

- WPS Office（桌面版；本机验证环境为 WPS 12.1.0.29158，**加载项 JS API 需要在你的 WPS 版本上实测**）
- Node.js 22+（本机为 24.19.0）
- `wpsjs` 2.2.3（安装依赖后通过 npx 调用）
- 已启动的 zhproof 本地服务

## 启动

```powershell
# 1) 在 zh-proofreader 根目录启动 Python 服务
python -X utf8 -m zhproof.server --port 8765

# 2) 在 wps-addin 目录安装前端依赖（首次）
cd wps-addin
npm install

# 3) 调试加载项：wpsjs 会启动 WPS 并加载本加载项
npx wpsjs debug
```

或者用项目脚本：

```powershell
npm run debug
```

### 安装到普通 WPS（非 debug）

`wpsjs debug` 注册的是：

```xml
<jspluginonline ... url="http://127.0.0.1:3889/" .../>
```

它只在 Vite 调试服务运行时有效；关闭 `wpsjs debug` 后，普通 WPS 不会显示“校对助手”。要持久使用：

```powershell
npm.cmd run build
npm.cmd run install-local
```

脚本会安装到：

```text
%APPDATA%\kingsoft\wps\jsaddons\zhproof_0.3.0
```

并写入离线 `publish.xml`。**完全退出 WPS（包括后台 wps.exe）后重新启动**，功能区会出现“校对助手”。

启动后：

1. 在 WPS 文字中打开一篇文档；
2. 功能区选择“校对助手” → “打开校对面板”；
3. 任务窗格默认连接 `http://127.0.0.1:8765`；
4. 选择供应商（默认 `mock`，无需联网），选中文字后点“校对选中”；
5. 先“预览高亮”，确认后“应用勾选项”；勾选“用修订模式应用”会把修改写成修订。

> WPS 个人版一般不需要管理员权限。首次运行 `wpsjs debug` 时，WPS 可能会提示加载项/调试相关设置，请按 wpsjs 的提示操作。

### 看不到“校对助手”时

1. 完全退出所有 `wps.exe`（任务管理器里包括后台进程），再启动 WPS；
2. 确认 `%APPDATA%\kingsoft\wps\jsaddons\publish.xml` 包含离线项：
   ```xml
   <jsplugin name="zhproof" type="wps" url="zhproof_0.3.0" version="0.3.0" .../>
   ```
3. 确认 `%APPDATA%\kingsoft\wps\jsaddons\zhproof_0.3.0\ribbon.xml`、`ui\taskpane.html`、`js\ribbon.js` 存在；
4. 在 WPS“开发工具/加载项”中允许本地 JS 加载项；
5. “校对助手”是功能区选项卡 + 自定义 Web 任务窗格，**不保证出现在 WPS 原生“任务窗格”下拉列表**；请从功能区“校对助手” → “打开校对面板”打开。

## 构建

```powershell
npm run build
```

构建会询问“在线插件 / 离线插件”，按需选择；产物用于发布/分发。具体发布流程参见 WPS 开放平台文档与 `wpsjs publish`。

## 文件说明

| 文件 | 作用 |
|---|---|
| `ribbon.xml` | 功能区按钮 |
| `manifest.xml` | 加载项元信息 |
| `index.html` / `main.js` | 加载项入口，加载功能区脚本 |
| `js/ribbon.js` | 打开任务窗格、传递“校对选中/全文”命令 |
| `js/core.js` | 纯函数：偏移换算、应用计划、勾选统计 |
| `js/wps-api.js` | WPS 文档读取、高亮、定位、应用、修订操作 |
| `js/taskpane.js` | 任务窗格交互与本地服务调用 |
| `ui/taskpane.html` / `taskpane.css` | 任务窗格界面 |
| `tests/test-core.js` | 纯函数测试（`npm test`） |
| `tests/test-wps-api.js` | 用模拟 WPS 对象测试正文/表格读取、页眉过滤、对象占位符与应用保护 |
| `tests/test-locate.js` | 定位算法回归：倒序应用、原文校验跳过、段号/指纹兜底 |

## 已实现的交互

- 按段落/单元格扩展到完整内容（选中片段会扩展为覆盖段落或单元格）；
- 预览高亮、清除标记；
- 勾选后应用，或全部应用；含内联对象的项不可勾选，应用时二次跳过；
- 支持“撤销上次应用”（按本次应用的逆操作恢复）；
- 支持“智能校对 / 仅纠错别字”两种模式；
- 修订模式写入，支持接受/拒绝全部修订；
- 供应商（provider）选择、JSON 编辑、保存、连接测试；
- 服务地址与可选 token。

## 定位与安全写入

定位策略基于 WPS JSAPI/COM 实测：

三层锚定 + 一条方向纪律：

1. **块级锚定**（`resolveBlockRange`）：段落先按 `paragraph_number` 取，文本对不上再全文档精确匹配，最后用首尾指纹（≥ 20 字符，前后各 12 字符）兜底；表格按 `table_index/row/col` 取，失败后在同一张表内做指纹扫描。
2. **段内相对定位**：坐标一律是 `实时 Range.Start + 块内 UTF-16 偏移`，**不使用**快照里的绝对偏移。跨段长度变化因此不影响后续段落。
3. **块内倒序**：`planBlockOps` 按 `range_start` 降序、块内按 `start` 降序写入。同一段内前面的修改不会移动后面项的位置。
4. **原文校验**：写之前比对 `Range.Text` 与 `item.original`，不一致就记入 `skipped` 并跳过。

为什么必须倒序：原文 `0123456789`，两处修改（pos3 → `XX`、pos7 → `Y`）在 WPS 实测得到：

| 修订模式 | 顺序 | 结果 |
|---|---|---|
| 关 | 正序 | `012XX45Y789`（改错，落到原 `6` 上） |
| 开 | 正序 | `012XX4Y6789`（错得更早一位） |
| 开 | **倒序** | `012XX456Y89`（正确，4 条修订） |

修订模式下 `Paragraph.Range.Text` 返回的是逻辑文本（被删原文不计入可见文本），所以 `remapAfterApply` 的 `delta` 在两种模式下一致，不再按“保留原文”特殊处理。

应用结果会带回 `skipped`（含原因）与 `located`（各锚定方式命中次数），任务窗格会提示未写入的条数。

## 已知限制

- 只处理正文段落/表格单元格；页眉/页脚明确跳过；脚注、批注、文本框、Shape/OLE/SmartArt 暂未覆盖；
- 表格合并单元格的坐标依赖 WPS 的 `RowIndex/ColumnIndex`，不同版本需实测；
- 内联对象检测依赖 `Range.InlineShapes/ShapeRange/Hyperlinks/Fields` 与文档级集合；若某版本 API 不可用，会退化为普通文本，建议先小范围测试；
- 任务窗格在 `wpsjs debug` 模式下依赖 `.debugTemp/wpsjsrpcsdk.js`；发布模式请按 wpsjs 文档处理；
- WPS 不同版本的 `Range`/`Revisions` 行为可能不同，需实测；
- 逐项应用会更新当前 block 并重映射其余建议的偏移，其他待应用项会保留；批量应用后仍会清空建议，建议重新校对；
- 应用前会校验目标 Range 的原文；文档在校对期间被改动时该条会被跳过并在状态栏给出原因，不会写错位置；
- 指纹兜底只在段落长度 ≥ 20 字符时生效；短段落只接受完全一致，找不到就提示重新校对。
- 演示 provider `mock` 只用规则引擎，不代表真实模型效果。
