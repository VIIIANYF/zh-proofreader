# WPS 加载项边界规则实现

> 对应代码：`wps-addin/js/wps-api.js`、`wps-addin/js/taskpane.js`、`zhproof/ai/*`、`zhproof/server.py`
> 依据：本机 WPS COM 探针与 WPS JSAPI 实测。

## 1. 数据流

```text
WPS 文档
  ├─ doc.Content（正文，不含页眉/页脚）
  ├─ doc.Tables（正文表格）
  ├─ doc.Paragraphs（正文 + 表格内段落）
  └─ Sections.Headers / Footers（仅用于排除）
        │
        ▼
collectBlocks(scope)
  ├─ 过滤页眉/页脚 Range
  ├─ 表格 → 单元格 block（table_index/row/col/range_start）
  ├─ 非表格段落 → paragraph block
  ├─ 内联对象 → ⟦图片1⟧/⟦链接1⟧/⟦图形1⟧/⟦域1⟧
  └─ 返回 { blocks, tables }
        │
        ▼
/check { blocks, table_list }
  ├─ 规则预检
  ├─ prompt: 段落/单元格 <pN> + 表格结构 JSON
  ├─ AI diff
  └─ 含对象 block → fixable=false + note
        │
        ▼
任务窗格
  ├─ 表格项显示“表格 N · 第 r 行第 c 列”
  ├─ 含对象项显示“含对象·不自动应用”，不可勾选
  └─ applyItems 再次过滤 has_objects
```

## 2. 表格：按 `table_list` 结构化

`collectBlocks` 不再把表格单元格当普通段落：

- 遍历 `doc.Tables`；
- 每个 `table.Rows.Item(r).Cells` 取 `RowIndex/ColumnIndex/Range`；
- 生成 `tables` 元数据：

```json
{
  "table_index": 1,
  "row_count": 3,
  "column_count": 3,
  "data": [["表头一", "表头二", "既使表头也校对"], ["...", "...", "..."]]
}
```

- 同时把每个非空单元格生成为 block：

```json
{
  "index": 5,
  "kind": "table_cell",
  "table_index": 1,
  "row": 2,
  "col": 2,
  "text": "按耐不住",
  "range_start": 153,
  "range_end": 157
}
```

- 表格内的 `doc.Paragraphs` 通过 `table.Range` 排除，避免和单元格重复。
- `table_list` 只作为 **prompt 的表格上下文**；模型仍按每个单元格的 `<pN>` 返回修正文本，服务端逐单元格 diff，加载项按单元格 Range 应用。
- 合并单元格：优先使用 `RowIndex/ColumnIndex`，并按实际单元格扩展 `row_count/column_count`；WPS 各版本行为需实测。

本机 WPS COM 探针（`wps-addin/tests/com_api_probe.ps1`）确认：

```text
Content.Start=0 Content.End=214
TABLE1 start=130 end=181 rows=3 cols=3
CELL row=2 item=2 RowIndex=2 ColumnIndex=2 start=153 end=158 text=[按耐不住\r\a]
```

复现：

```powershell
powershell -ExecutionPolicy Bypass -File wps-addin\tests\com_api_probe.ps1 -DocPath <测试文档.docx>
```

## 3. 页眉/页脚：明确不处理

双重过滤：

1. `doc.Content` 的 Start/End 限定正文；
2. `Sections.Headers/Footers` 的 Range 作为保护区，任何与其重叠的段落/单元格都跳过。

COM 探针结果：

```text
HEADER 1 start=216 end=229
FOOTER 1 start=229 end=241
Content.End=214
```

因此页眉页脚不会出现在 blocks、结果列表或应用中。脚注/批注/文本框等 story 目前也未覆盖。

## 4. 内联对象：显式占位符 + 不自动应用

### 4.1 检测

在段落/单元格 Range 上检测：

- `Range.InlineShapes` → `图片`
- `Range.ShapeRange` / `doc.Shapes` → `图形`
- `Range.Hyperlinks` / `doc.Hyperlinks` → `链接`
- `Range.Fields` → `域`

同时用文档级集合兜底，避免某些 WPS 版本 Range 集合不可用。

### 4.2 替换

按对象 Range 与段落起点计算相对偏移，把对象区间替换为：

```text
⟦图片1⟧  ⟦链接1⟧  ⟦图形1⟧  ⟦域1⟧
```

并保留：

```json
{ "has_objects": true, "object_labels": ["图片"] }
```

### 4.3 保护

- 服务端对 `has_objects` 的 block 中所有建议设置 `fixable=false`，并加 `note`；
- 任务窗格把复选框禁用，显示“含对象·不自动应用”；
- `applyItems` 在加载项层再次过滤 `has_objects` block；
- 定位这类建议时选中整个原段落/单元格（`original_range_end`），避免按占位符偏移选错位置。

COM 探针确认图片段落的 API 形态：

```text
P3 start=43 end=77
P3.InlineShapes.Count=1
P3.INLINE1 start=57 end=58 type=3
```

即图片相对段落起点偏移 14。

## 5. 协议与返回

请求 `POST /check` 关键字段：

```json
{
  "blocks": [
    { "index": 0, "text": "...", "kind": "paragraph" },
    { "index": 1, "text": "前面⟦图片1⟧后面", "kind": "paragraph",
      "has_objects": true, "object_labels": ["图片"] },
    { "index": 2, "text": "按耐不住", "kind": "table_cell",
      "table_index": 1, "row": 2, "col": 2 }
  ],
  "table_list": [
    { "table_index": 1, "row_count": 3, "column_count": 3, "data": [["..."]] }
  ]
}
```

返回项新增：

```json
{
  "table_index": 1,
  "row": 2,
  "col": 2,
  "has_objects": false,
  "note": ""
}
```

服务端同时兼容旧字段名 `tables`。

## 6. 测试

```powershell
cd zh-proofreader
python -X utf8 -m unittest discover -s tests -v

cd wps-addin
npm test
node --check js/wps-api.js
node --check js/taskpane.js
```

当前结果：Python 57 个用例通过；Node 2 组通过；`test-wps-api.js` 覆盖：

- 表格 `table_list` 数据与单元格坐标；
- 页眉/表格内段落过滤；
- `⟦图片1⟧` 占位符与 `has_objects`；
- 含对象 block 的 `applyItems` 返回 0（不写入）；
- 普通段落/表格单元格应用偏移；
- 撤销操作按逆操作恢复；
- 单条应用后的偏移重映射：更新被编辑 block，保留其余待应用项；
- 修订模式下按新增文本长度重映射（WPS 保留原文）。

> 当前表格实现是“单元格 block + 顶层 `table_list` 上下文”，便于逐单元格校对与回写。

## 7. 仍需实测

- WPS 不同版本的 `Tables`、`Content`、`Sections.Headers`、`Range.InlineShapes` 兼容性；
- 合并单元格的 `RowIndex/ColumnIndex`；
- 脚注/批注/文本框/Shape/OLE/SmartArt 是否纳入（当前不做）；
- 真实 WPS 窗口内本加载项已实测“校对全文”扫描；任务窗格按钮的点击/应用自动化受 CEF 输入限制，仍建议手动回归一次。
