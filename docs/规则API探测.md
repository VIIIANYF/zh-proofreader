# 规则 API 探测（Word 校对）

> 日期：2026-10-22。范围：仅 WPS 文字（Word）校对，不含 Excel。
> 目的：先用本地 HTTP API 枚举规则引擎，再用 WPS 加载项任务窗格验证渲染层。

## 1. API

新增只读接口：

```http
GET /rules
```

返回规则元数据、规则数量和本地词库警告。`POST /check` 仍返回逐项建议：

```json
{
  "provider_id": "mock",
  "blocks": [{"index": 0, "text": "既使这样，他跑的快。"}],
  "options": {"max_chars": 6000}
}
```

探测脚本：[../tools/probe_rules_api.py](../tools/probe_rules_api.py)

```powershell
cd zh-proofreader
python -X utf8 tools\probe_rules_api.py
```

产物：

- `out/rules-api-probe.json`
- `out/rules-api-probe.txt`

## 2. 规则清单结果

本次 API 返回 **57 条规则**，按类别：

| 类别 | 数量 |
|---|---:|
| typo | 13 |
| punctuation | 18 |
| collocation | 8 |
| redundancy | 13 |
| grammar | 4 |
| logic | 1 |

代表性规则 ID：

```text
TYPO_WORD
TYPO_DUPLICATE_CHAR
TYPO_DE_COMPLEMENT
COLLOCATION_JIEZHI
COLLOCATION_JIEZHI_DAO
REDUNDANT_JIEZHI_DAO
PUNCT_HALF_COMMA
PUNCT_DUP
PUNCT_UNBALANCED_BRACKET
REDUNDANT_YUE
REDUNDANT_CHAOGUO
```

完整 57 条见 `out/rules-api-probe.json` 的 `rules` 数组。

## 3. 测试语料与 API 命中

`/check` 使用 Mock provider、6 个段落，得到 **16 条命中**：

| 规则 | 输入 → 建议 |
|---|---|
| `TYPO_WORD` | 既使 → 即使 |
| `TYPO_DE_COMPLEMENT` | 跑的快 → 跑得快 |
| `TYPO_DUPLICATE_CHAR` | 的的 → 的 |
| `COLLOCATION_JIEZHI` | 截止目前 → 截至目前 |
| `COLLOCATION_JIEZHI_DAO` | 截止到 → 截至 |
| `REDUNDANT_JIEZHI_DAO` | 截至到 → 截至 |
| `PUNCT_HALF_COMMA` | `,` → `，` |
| `PUNCT_DUP` | `！！` → 删除重复 |
| `PUNCT_HALF_QUESTION` | `?` → `？` |
| `PUNCT_UNBALANCED_BRACKET` | `（` 未闭合 |
| `TYPO_YIJING` | 以经 → 已经 |
| `TYPO_YINGAI` | 因该 → 应该 |
| `TYPO_ZUOWEI` | 做为 → 作为 |
| `REDUNDANT_YUE` | 约 30 人左右 → 删除冗余 |
| `REDUNDANT_CHAOGUO` | 超过 10 个以上 → 删除冗余 |

这说明规则引擎、位置（`start/end`）、`replacement` 和 `rule_id` 都能通过 API 稳定拿到，UI 只需负责渲染与回写。

## 4. UI 渲染层验证

在 WPS 12.1.0.29158 中通过 `npx wpsjs debug` 加载本加载项：

- 功能区出现“校对助手”；
- 任务窗格连接 `http://127.0.0.1:8765`；
- 对含双表格/合并单元格/超链接的 Word 文档执行“校对全文”，得到 16 项（15 项可应用）；
- 表格单元格、对象保护项与规则原因均能在结果列表中渲染；
- 修复单元格标签解析冲突后，Mock 模式不再出现“缺少段落标签”警告。

（UI 实测截图未随开源仓库提交。）

## 5. 结论

- **API 层已能完整摸清规则引擎**：规则数量、类别、ID、严重级别、描述、命中位置与替换文本均可枚举。
- **UI 层已验证基本渲染**：任务窗格能显示规则结果、表格定位、对象提示和应用按钮。
- 下一步只需要在真实 WPS 中手动点一次“应用勾选项/撤销”，完成 CEF 任务窗格按钮的最终交互回归；规则本身不需要再靠 UI 猜。
