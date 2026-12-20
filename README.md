# zhproof —— 本地自用中文校对工具

一个**离线、零第三方依赖（核心）**的中文校对小工具：检测错别字、标点误用、常见搭配/冗余/语法/数量表述问题，并支持通过自定义词库（专业术语 + 白名单）避免误报。

- 核心只用 Python 标准库；读取 `.docx` 时才需要可选的 `python-docx`。
- 规则与词库都在本地，可解释、可修改；默认不联网。
- 新增 **AI 校对 + WPS 加载项 MVP**：在 WPS 任务窗格中校对选中/全文，逐项预览、接受修改，支持高亮与修订模式，可接入 OpenAI 兼容服务或 ACP 代理（如 OpenCode）。
- **当前范围仅 WPS 文字（Word）校对，不包含 Excel 校对**。
- AI 段内 diff 使用 Google Diff Match Patch（DMP，Apache-2.0，源码内嵌于 `zhproof/ai/_dmp.py`），并保留规则引擎作为离线回退。
- 输出终端报告或 JSON；可将高置信修正写入新文件（默认不覆盖原文件）。
- 支持从标准输入读取，方便与剪贴板/编辑器/批处理脚本配合。

> **合规提示**：本项目为独立编写的开源本地校对工具，不包含任何商业软件的专有代码、提示词或词库；用户可将自有体例、术语表与符号规范导入本地知识库使用（默认已在 `.gitignore` 中忽略 `.docx` / `.pdf` / `providers.json` / `prompts.json` 等私密文件）。

## 快速开始

要求：Python 3.10+（在 Python 3.13.15 与 3.12.14 上验证）。在项目根目录执行：

```powershell
cd zh-proofreader

# 1. 跑一遍演示文档
python -X utf8 -m zhproof check examples/demo.txt

# 2. 加载示例自定义词库（书名/自造术语豁免）
python -X utf8 -m zhproof check examples/demo.txt --dict examples/user_dict.example.json

# 3. JSON 报告并写入文件
python -X utf8 -m zhproof check examples/demo.txt --format json --output out/report.json

# 4. 生成修正副本（先加载词库，避免把专有名词/书名改掉）
python -X utf8 -m zhproof check examples/demo.txt --dict examples/user_dict.example.json --fix out/demo-fixed.txt

# 5. 从标准输入校对（Windows PowerShell 5.1 请显式指定编码）
Get-Content examples\demo.txt -Raw -Encoding UTF8 | python -X utf8 -m zhproof check -
```

> Windows 控制台如果出现乱码，请保留 `-X utf8`（或设置 `PYTHONUTF8=1`）。报告也可以统一用 `--output` 写文件，文件始终为 UTF-8。Windows PowerShell 5.1 读取无 BOM 的 UTF-8 文件时默认按系统 ANSI 编码解码，管道输入会变成乱码；请像上面那样加 `-Encoding UTF8`，或直接传文件路径。

### 安装为命令（可选）

```powershell
python -m pip install -e .
zhproof check examples/demo.txt
```

需要本机可获取 setuptools（pip 会自动安装构建依赖，通常需要联网）。如果离线或不想安装，直接使用 `python -X utf8 -m zhproof ...` 即可。

### 读取 .docx（可选依赖）

```powershell
python -m pip install python-docx
python -X utf8 -m zhproof check 你的文档.docx
```

未安装 `python-docx` 时，`.txt` / `.md` 仍可正常使用；`.docx` 会给出明确的安装提示。

## v0.4.0 升级亮点（期刊校对工作台）

基于 v0.3.0 演进，融合了深度思考流式输出、WPS 批注呈现 + 默认修订留痕、自定义提示词与本地 RAG 知识库，以及 `nursing-manuscript-annotation` v1.2.0 科学性审校流程：

- **默认开启 WPS 修订留痕 + 批注呈现**：任务窗格默认勾选「修订留痕应用」与「自动以批注呈现」。扫描完成后先以 `【zhproof #N｜类别】` 临时批注标注问题；点击卡片「应用」默认以 `doc.TrackRevisions = true` 写入并自动删除该条临时批注（清除校对批注绝不误删作者或审稿专家批注）。
- **按「接受所有修订」视图提取正文**：`zhproof/docx_accepted.py` 与 `zhproof/textio.py` 解析 `.docx` 时保留 `<w:ins>`/`<w:moveTo>`、剔除 `<w:del>`/`<w:moveFrom>`，还原自动编号、`gridSpan`/`vMerge` 合并单元格、`m:oMath` 及 Symbol 符号（`χ²`/`±`）；WPS 实时读取同样带删除修订剥离守卫（`u16_map` 映射精确回写）。
- **深度思考 + SSE 流式输出**：`zhproof/ai/providers.py` 支持 `deepseek`/`dashscope`/`openai`/`openrouter` 方言自动识别、`<think>...</think>` 与 `reasoning_content` 流式拆分、动态超时（最高 900s）与 HTTP 400 自动去参重试；`POST /check/stream` 实时推送思考过程与分块进度。
- **自定义提示词 + 全文语境 + 可选二次复核**：`~/.zhproof/prompts.json` 支持「勾选模式 / 自定义提示词模式」双模式，默认内置「期刊论文全文语境校对」预设（始终保留不可变更的 `<pN>` 与内联对象占位符协议），默认单次全文上下文上限 `24000` 字，并可选开启 Evaluator 二次复核。
- **本地 RAG 知识库（OpenAI 兼容 Embedding）**：基于 SQLite FTS5 + `numpy` 余弦相似度（零原生 DLL 风险），支持 `.docx`/`.pdf`/`.txt`/`.md` 导入与混合检索；Embedding 接口支持任意 OpenAI 兼容网关（如通义千问 `text-embedding-v3`，配置示例见 `config/providers.example.json`），未配置 Embedding 时自动回退为中文词法检索。
- **科学性审校 Tab（可选接入外部审校技能）**：支持热加载本地审校技能目录（缺失时自动使用内置通用医学期刊规则摘要），执行「LLM 审计计划 → `scipy` 确定性统计复算与全接受文本检索 → 结构化报告与只读批注」流程，支持一键写入 WPS 批注或无损导出 `<原文件名>_批注版.docx`。
- **v0.4.1 通用化增强**：内置 GB/T 7714 参考文献英文标点豁免（避免误改刊名与参考文献符号）、AI 修改理由强制 ≤20 字简明输出与智能回退、WPS 故事区上下文锚定定位（免疫未接受删除修订及连续批注引发的坐标漂移）。

## AI 校对 + WPS 加载项（MVP）

在 WPS 文档中选中文字或校对全文，任务窗格展示建议，可预览高亮、勾选应用、用修订模式写回。完整说明见 [docs/WPS-AI-MVP.md](docs/WPS-AI-MVP.md)。

```powershell
# 1) 启动本地 AI 校对服务（默认端口 8765，默认使用离线 mock provider）
cd zh-proofreader
python -X utf8 -m zhproof.server --port 8765

# 2) 安装并调试 WPS 加载项（首次需 npm install；会启动 WPS）
cd wps-addin
npm install
npx wpsjs debug
```

- 任务窗格默认连接 `http://127.0.0.1:8765`；可在面板中修改服务地址、token、AI 供应商。
- 供应商支持：`mock`（离线规则引擎）、`openai_compatible`（OpenAI 兼容 API）、`acp_stdio`（如 `opencode acp`）。
- OpenAI Key 建议用环境变量（`api_key_env`），不要把密钥写进共享文件。
- 详细配置、API 格式、安全提示见 [docs/WPS-AI-MVP.md](docs/WPS-AI-MVP.md)。

## 常用命令

```text
python -X utf8 -m zhproof check PATH [--format text|json] [--output FILE]
                                        [--dict FILE ...] [--user-dict FILE]
                                        [--no-user-dict] [--disable IDS]
                                        [--min-severity hint|warning|error]
                                        [--fail-on none|hint|warning|error]
                                        [--fix OUT]

python -X utf8 -m zhproof dict list   [--builtin] [--format table|json]
python -X utf8 -m zhproof dict add    --word 词条 [--kind whitelist|term]
                                       [--match substring|word|regex]
                                       [--rules 规则ID/类别] [--note 备注]
python -X utf8 -m zhproof dict import 词库.json|词库.csv
python -X utf8 -m zhproof dict export 输出.json|输出.csv
python -X utf8 -m zhproof dict remove --word 词条
python -X utf8 -m zhproof rules       [--format table|json]
```

`check` 的 `PATH` 为 `-` 时读取标准输入。默认用户词库位于 `~/.zhproof/user_dict.json`，存在时自动加载；`--dict` 可再加一个或多个词库文件。

## 自定义词库（防误报）

词库条目有三种匹配方式：

| 匹配方式 | 适用场景 | 说明 |
|---|---|---|
| `substring` | 中文术语、书名、固定短语 | 默认值；文本包含即保护 |
| `word` | 英文/数字术语（如 `REA`、`WPS`） | 只按 ASCII 词边界匹配，避免命中 `REAL` 内部 |
| `regex` | 代码片段、编号格式 | 使用 Python 正则；注意性能与转义 |

条目可只对指定规则生效（`rules` 留空表示豁免全部规则）。示例：

```json
{
  "version": 1,
  "entries": [
    {"text": "REA", "type": "term", "match": "word", "note": "项目名"},
    {"text": "《截止目前》", "type": "whitelist", "match": "substring",
     "rules": ["collocation"], "note": "书名，仅豁免词语搭配类规则"},
    {"text": "NC\\d{3}", "type": "term", "match": "regex",
     "rules": ["TYPO_WORD"], "note": "项目编号"}
  ]
}
```

> 使用 `--fix` 前建议先加载自己的词库：自动修正只依据当前启用的规则和词库，未加载的专有名词可能被改掉。

CSV 格式（UTF-8，可带 BOM，方便 Excel 编辑）：

```csv
text,type,match,rules,note
REA,term,word,,项目名
WPS,term,word,,产品名
```

项目结构与设计说明见 [docs/WPS-AI-MVP.md](docs/WPS-AI-MVP.md) 与 [docs/WPS边界实现.md](docs/WPS边界实现.md)。

## 规则概览

| 类别 | 内容 | 数量（v0.1.0） |
|---|---|---|
| 错别字 | 音近/形近误写词表、连续重复字、「的/得」补语启发式 | 词表 124 条 + 2 类启发式规则 |
| 标点符号 | 中文语境半角标点、重复标点、省略号、破折号、引号、括号配对、空格、全角英数、范围号 | 18 条 |
| 词语搭配 | 截至/截止、登录/登陆、反映/反应、启事/启示、过渡/过度、渡过/度过等 | 8 条 |
| 语义重复 | 约……左右、超过……以上、目的是为了、凯旋而归等 | 13 条 |
| 语法/句式 | 目的是为了、原因是由于、无时无刻都……等 | 4 条 |
| 逻辑/数量 | 减少……倍等 | 1 条 |

合计 57 条规则（含词表规则与启发式规则）。

```powershell
python -X utf8 -m zhproof rules
```

## 测试

```powershell
python -m unittest discover -s tests -t . -v
```

共 57 个用例（规则/CLI 34 个 + AI/服务 23 个；未安装 `python-docx` 时 docx 用例自动跳过）。WPS 加载项的纯函数测试：

```powershell
cd wps-addin
npm test
```

测试覆盖规则命中、误报防护、词库豁免、修正、CLI、txt/docx 抽取、OpenAI 兼容 provider、ACP stdio provider、DMP 段内 diff、AI 校对流水线、本地 HTTP 服务，以及 WPS 加载项的表格 `table_list`、页眉过滤、内联对象占位符、对象保护、撤销操作与单条应用偏移重映射。当前 WPS 集成只覆盖文字（Word），不含 Excel。

## 目录结构

```text
zh-proofreader/
├── zhproof/
│   ├── cli.py             # 命令行：check / dict / rules
│   ├── engine.py          # 规则执行、白名单过滤、去重排序
│   ├── dictionaries.py    # 词库加载/合并/导入导出
│   ├── protection.py      # 白名单/术语保护索引
│   ├── fixer.py           # 只读式自动修正
│   ├── report.py          # 文本 / JSON 报告
│   ├── textio.py          # txt/md/docx 文本抽取
│   ├── server.py          # 本地 HTTP 服务（AI 校对 API）
│   ├── ai/                # provider（Mock/OpenAI 兼容/ACP）、流水线、diff
│   ├── data/              # 内置错字词表、上下文规则、内置白名单
│   └── rules/             # 标点、错别字、正则规则实现
├── wps-addin/             # WPS JS 加载项（任务窗格/功能区/文档操作）
├── config/                # provider 配置示例
├── examples/              # 演示文本、示例用户词库
├── tests/                 # 57 个 unittest 用例（含 AI/服务）
├── docs/
│   ├── WPS-AI-MVP.md       # AI + WPS 加载项说明
│   ├── WPS边界实现.md      # 表格/内联对象/页眉边界规则实现
│   └── 规则API探测.md      # /rules 与 /check 的 API 探测记录
└── out/                   # 演示输出（自动生成）
```

## 已实现 / 未实现

已实现：错别字、标点、常见搭配/冗余/语法/数量问题检测；txt/md/docx 读取；自定义词库导入/维护；文本/JSON 报告；保守自动修正；标准输入；**AI 校对本地服务；`/rules` 规则枚举 API；DMP 段内 diff；WPS 文字加载项任务窗格；选区/全文校对；表格按 `table_list` 逐单元格处理；页眉/页脚跳过；图片/链接等内联对象用显式占位符并禁止自动应用；高亮预览、逐项/全部应用、撤销上次应用、修订模式与接受/拒绝修订；Mock/OpenAI 兼容/ACP provider**。当前范围仅 Word，不含 Excel。

未实现（扩展方向）：流式响应、脚注/批注/文本框/Shape/OLE/SmartArt 的独立锚点、AI 原因异步生成、结构化术语库 UI、大词库检索注入、WPS 发布签名、Word/LibreOffice 加载项适配。详见 [docs/WPS-AI-MVP.md](docs/WPS-AI-MVP.md)。

## WPS 集成

已提供 WPS JS 加载项 MVP（见上文与 [wps-addin/README.md](wps-addin/README.md)）。

### 安装到普通 WPS（推荐，不再依赖 debug 服务）

`npx wpsjs debug` 只写入指向 `http://127.0.0.1:3889` 的 `jspluginonline` 临时项；一旦 Vite 停止，普通 WPS 就不会再显示“校对助手”。要持久使用，安装离线包：

```powershell
cd zh-proofreader\wps-addin
npm.cmd run build
npm.cmd run install-local
```

脚本会复制 `dist` 和 `wpsjsrpcsdk.js` 到 `%APPDATA%\kingsoft\wps\jsaddons\zhproof_0.4.0`，并把 `publish.xml` 改为离线 `<jsplugin>`。重启 WPS 后，功能区出现“校对助手” → “打开校对面板”。如果仍不显示，先完全退出 WPS（包括后台 wps.exe），再启动。

路线：

1. **WPS JS 加载项 + 本地 HTTP 服务**（已实现）：任务窗格读取 `Range.Text`，调用本机 `127.0.0.1` 服务校对，结果列表回写文档。
2. **COM / pywin32 桌面自动化**（备选）：从 WPS/Word 活动文档读取选区或全文，适合个人本机批处理；若桌面版 JS API 兼容性不足可回退。
3. 直接读取 `.docx` 文件（已支持），适合离线文档流水线。

## 合规与安全

- 本工具只处理你本机上的文档，不联网、不上传。
- 仅用于个人学习和本地使用；商业软件的行为分析应遵守其许可协议，不复制其代码、提示词或词库。
- 自动修正默认输出到新文件；请人工复核后再替换正式文档。
- 词库与规则可能产生误报/漏报，重要文稿请保留人工校对环节。
