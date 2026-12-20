# zhproof —— 本地自用中文校对工具

一个**离线、零第三方依赖（核心）**的中文校对小工具：检测错别字、标点误用、常见搭配/冗余/语法/数量用法问题，并支持通过自定义词库（专业术语 + 白名单）避免误报。

- 核心只用 Python 标准库；读取 `.docx` 时才需要可选的 `python-docx`。
- 规则与词库都在本地，可解释、可修改；默认不联网。
- 新增 **AI 校对 + WPS 加载项 MVP**：在 WPS 任务窗格中校对选中/全文，逐项预览、接受修改，支持高亮与修订模式，可接入 OpenAI 兼容服务或 ACP 代理（如 OpenCode）。
- **当前范围仅 WPS 文字（Word）校对，不包含 Excel 校对**。
- **当前版本 v0.5.3（纯净通用版）**：仅提供面向一般学术论文与专业文档的通用科学性审校，不含任何特定学科或期刊专属模板与专属配置项。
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

## v0.5.3 升级亮点（纯净通用版）

zhproof v0.5.3 为**纯净通用版**：仅保留面向一般学术论文、研究报告、技术方案与专业文档的通用科学性审校（`general`）。`providers.json` 不再包含任何审校专属配置段；审校配置读写接口与专属学科审校接口已移除；`/review/modes` 仅返回 `general` 档案。

### 通用科学性审校（General Scientific Review）

- **固定五个审校维度**：逻辑严密性、论点与论据一致性、数据与事实表述准确性、前后矛盾、通用学术规范；只找问题，不改写原文、不润色、不打分，不输出纯错别字、标点或排版微调。
- **四种文档类型**：`academic_paper`（通用学术论文，默认）、`research_report`（研究报告 / 白皮书）、`technical_doc`（技术方案 / 专业文档）、`thesis_review`（学位论文 / 文献综述）；可在请求中通过 `doc_type` 指定，也可在构造 `GeneralScientificReviewAgent(doc_type=...)` 时设定，`review(..., doc_type=...)` 传入时优先覆盖。
- **三阶段流程**：① LLM 通读全文，输出统计复算任务、全文检索词与初步发现（JSON）；② 确定性门禁——`scipy` 统计复算（行合计与百分比、t 检验、ANOVA、χ² / Yates / Fisher、秩和、P 值一致性等）、全接受文本检索（反幻觉核对“未提及 / 缺失”）、表号 / 图号 / 缩略语一致性预检；③ 依据核验报告合成固定五类 Markdown 意见与只读结构化批注（`fixable=false`、`comment_only=true`）。
- **覆盖范围与局限透明**：返回 `coverage`（`source_sha256`、段落 / 表格 / 脚注 / 字符数、修订状态、已审读范围与未覆盖边界）与 `limitations`（未联网核验外部参考文献、未附原始数据集、未 OCR 图片内文字、WPS 实时块无脚注区等真实边界）。
- **批注锚定预检**：为每条批注计算 `fingerprint` 去重并标注 `anchor_status`（`exact` / `target` / `global` / `fallback`），汇总为 `technical_gate`；定位失败不会中断审校，仍保留只读意见供人工核对。
- **审校入口**：`GET /review/modes`（仅 `general`）、`POST /review/stream`（省略 `mode` / `review_mode` 或传 `general` 时执行通用审校，其他值返回 HTTP 400）、`POST /review/general/stream`（推荐）、`POST /review/export-comments`（导出 `<原文件名>_批注版.docx`）。

### 校对体验与通用能力

- **供应商预设 + 模型发现**：`GET /providers/presets` 返回内置厂商预设（DeepSeek、通义千问、Kimi、智谱、火山方舟等），`POST /providers/models` 通过 `/models` 接口拉取可用模型；API Key 建议用 `api_key_env` 环境变量注入。示例配置见 `config/providers.example.json`。
- **深度思考 + SSE 流式输出**：`zhproof/ai/providers.py` 支持 `deepseek` / `dashscope` / `openai` / `openrouter` 方言自动识别、`<think>...</think>` 与 `reasoning_content` 流式拆分、动态超时（最高 900s）与 HTTP 400 自动去参重试；`POST /check/stream` 与审校接口实时推送思考过程与分块进度。
- **平滑进度条**：校对与科学性审校共用指数缓动进度控制器，依据 `stream_progress` / `chunk_progress` 事件推进并设上限渐近，不越界、不抖动，完成时回到 100%；思考文本批量写入，折叠时不刷新 DOM，展开时一次性补齐。
- **WPS COM 优化**：文档级对象集合（图片 / 图形 / 链接 / 域 / 修订）一次性缓存并按范围复用；段落定位单遍扫描并缓存；批量操作期间暂停 / 恢复 `ScreenUpdating`，减少 COM 往返；修订写入统一走 `TrackRevisions` 守卫。
- **默认开启 WPS 修订留痕 + 批注呈现**：任务窗格默认勾选「修订留痕应用」与「自动以批注呈现」。扫描完成后先以 `【zhproof #N｜类别】` 临时批注标注问题；点击「应用」默认以 `doc.TrackRevisions = true` 写入并自动删除该条临时批注（清除校对批注绝不误删作者或审稿专家批注）。
- **按「接受所有修订」视图提取正文**：`zhproof/docx_accepted.py` 与 `zhproof/textio.py` 解析 `.docx` 时保留 `<w:ins>` / `<w:moveTo>`、剔除 `<w:del>` / `<w:moveFrom>`，还原自动编号、`gridSpan` / `vMerge` 合并单元格、`m:oMath` 及 Symbol 符号（`χ²` / `±`）；WPS 实时读取同样带删除修订剥离守卫（`u16_map` 映射精确回写）。
- **审校批注锚点坐标映射**：科学性审校定位/写入批注时，若段落含已删除修订等隐藏字符（`Paragraph.Range.Text` 不含但 `Range` 坐标计数），会把可见文本偏移二分映射回原始故事区坐标，避免定位与选中范围、批注锚点整体左移。
- **缺失内容类型容错**：当 `.docx` 的 `[Content_Types].xml` 缺少辅助部件声明（如 WPS 保存后残留的 0 字节 `docProps/thumbnail.`）导致 python-docx 无法打开时，解析器会在内存中为缺失部件补充内容类型声明后重试；原稿文件只读、正文内容与关系结构不受影响。
- **自定义提示词 + 全文语境**：`~/.zhproof/prompts.json` 支持「勾选模式 / 自定义提示词模式」双模式，默认内置「学术论文全文语境校对」预设（始终保留不可变更的 `<pN>` 与内联对象占位符协议），默认单次全文上下文上限 `24000` 字，并可选开启 Evaluator 二次复核。
- **本地 RAG 知识库（OpenAI 兼容 Embedding）**：基于 SQLite FTS5 + `numpy` 余弦相似度（零原生 DLL 风险），支持 `.docx` / `.pdf` / `.txt` / `.md` 导入与混合检索；Embedding 接口支持任意 OpenAI 兼容网关（如通义千问 `text-embedding-v3`），未配置 Embedding 时自动回退为中文词法检索。
- **其他通用化增强**：内置 GB/T 7714 参考文献英文标点豁免（避免误改刊名与参考文献符号）、AI 修改理由强制 ≤20 字简明输出与智能回退、WPS 故事区上下文锚定定位（免疫未接受删除修订及连续批注引发的坐标漂移）、批注 Scope 上下文防错位校验与单条应用后活条目偏移就地重映射。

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

### 本地 API 端点（v0.5.3）

- 服务与能力：`GET /health`、`GET /`（服务信息与端点清单）
- 供应商与模型：`GET /providers`、`GET /providers/presets`、`POST /providers/save`、`POST /providers/delete`、`POST /providers/active`、`POST /providers/test`、`POST /providers/models`
- 提示词：`GET /prompts`、`POST /prompts/save`、`POST /prompts/delete`、`DELETE /prompts/<id>`
- Embedding 与知识库：`GET /embedding/config`、`POST /embedding/save`、`POST /embedding/test`、`GET /kb`、`POST /kb/create`、`POST /kb/delete`、`POST /kb/import`、`POST /kb/query`、`POST /kb/reindex`
- 校对与文档：`POST /check`、`POST /check/stream`、`POST /docx/extract`、`GET /rules`
- 通用科学性审校：`GET /review/modes`、`POST /review/stream`、`POST /review/general/stream`、`POST /review/export-comments`

`GET /review/modes` 仅返回 `general` 档案；`POST /review/stream` 未传 `mode` / `review_mode` 或传 `general` 时执行通用科学性审校，传其他值返回 HTTP 400 与“当前仅支持 general（通用科学性审校）”。服务不再提供审校配置读写接口与任何专属学科审校接口；`CAPABILITIES` 为 `sse, thinking, rag, accepted_docx, provider_presets, list_models, general_review`。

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

| 类别 | 内容 | 数量 |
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

用例覆盖规则/CLI、AI/服务、通用科学性审校与统计复算（未安装 `python-docx` 时 docx 用例自动跳过）。WPS 加载项的纯函数测试：

```powershell
cd wps-addin
npm test
```

测试覆盖规则命中、误报防护、词库豁免、修正、CLI、txt/docx 抽取、OpenAI 兼容 provider、ACP stdio provider、DMP 段内 diff、AI 校对流水线、本地 HTTP 服务、通用科学性审校三阶段流程与确定性统计复算，以及 WPS 加载项的表格 `table_list`、页眉过滤、内联对象占位符、对象保护、撤销操作、单条应用偏移重映射与对象扫描缓存。当前 WPS 集成只覆盖文字（Word），不含 Excel。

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
│   ├── docx_accepted.py   # 按「接受所有修订」视图提取 .docx 正文 / 表格 / 脚注
│   ├── docx_comments.py   # 将只读批注写入 .docx
│   ├── server.py          # 本地 HTTP/SSE 服务（AI 校对 API + 通用科学性审校）
│   ├── ai/                # provider（Mock/OpenAI 兼容/ACP）、预设目录、流水线、diff
│   ├── review/            # 通用科学性审校：general_agent / stats_verifier / common / profiles
│   ├── data/              # 内置错字词表、上下文规则、内置白名单
│   └── rules/             # 标点、错别字、正则规则实现
├── wps-addin/             # WPS JS 加载项（任务窗格/功能区/文档操作）
├── config/                # provider 配置示例
├── examples/              # 演示文本、示例用户词库
├── tests/                 # unittest 用例（规则 / AI / 服务 / 通用科学性审校）
├── docs/
│   ├── WPS-AI-MVP.md       # AI + WPS 加载项说明
│   ├── WPS边界实现.md      # 表格/内联对象/页眉边界规则实现
│   └── 规则API探测.md      # /rules 与 /check 的 API 探测记录
└── out/                   # 演示输出（自动生成）
```

## 已实现 / 未实现

已实现：错别字、标点、常见搭配/冗余/语法/数量问题检测；txt/md/docx 读取；自定义词库导入/维护；文本/JSON 报告；保守自动修正；标准输入；**AI 校对本地服务；`/rules` 规则枚举 API；DMP 段内 diff；WPS 文字加载项任务窗格；选区/全文校对；表格按 `table_list` 逐单元格处理；页眉/页脚跳过；图片/链接等内联对象用显式占位符并禁止自动应用；高亮预览、逐项/全部应用、撤销上次应用、修订模式与接受/拒绝修订；Mock/OpenAI 兼容/ACP provider；SSE 流式输出与思考过程；供应商预设与模型发现；本地 RAG 知识库；WPS 修订留痕与批注呈现；通用科学性审校（五维度、四类文档、确定性统计复算 / 全文检索 / 一致性预检、覆盖范围与局限、批注锚定预检、批注版导出）**。当前范围仅 Word，不含 Excel。

未实现（扩展方向）：脚注/批注/文本框/Shape/OLE/SmartArt 的独立锚点、AI 原因异步生成、结构化术语库 UI、大词库检索注入、WPS 发布签名、Word/LibreOffice 加载项适配。详见 [docs/WPS-AI-MVP.md](docs/WPS-AI-MVP.md)。

## WPS 集成

已提供 WPS JS 加载项 MVP（见上文与 [wps-addin/README.md](wps-addin/README.md)）。

### Windows 一键安装版（独立 exe）

不想手动运行 PowerShell / Node.js 时，可直接使用 Inno Setup 安装包（`zhproof-Setup-<版本>.exe`，64 位 Windows，每用户安装、默认免管理员权限，装到 `%LOCALAPPDATA%\Programs\zhproof`）：

- 安装程序会先结束旧版后台服务，再安装程序文件，自动注册内置的 WPS 文字加载项并拉起后台托盘服务（监听 `127.0.0.1:8765`）。之后打开 WPS 即可在功能区使用“校对助手”，无需再手动打开 PowerShell 启动服务或安装加载项。
- 系统托盘图标菜单提供：启动 / 停止 / 重启后台服务、打开配置目录、查看日志、修复 WPS 加载项、开机自启开关与退出。
- 卸载时会自动停止后台服务，并且只移除 `zhproof` 自己的 WPS 加载项（保留其他加载项）；用户配置与本地知识库位于 `~/.zhproof`，默认保留。交互式卸载会询问是否同时删除，默认“否”；静默卸载不会删除用户数据。
- 安装时可选创建桌面快捷方式与开机自启（默认勾选）；二者均可在安装后调整。

开发者可在仓库根目录一键构建（需要 Python 3.10+ 并已安装 `pyinstaller`、`pystray`、`Pillow`、`python-docx`、`pypdf`、`numpy`、`scipy` 等依赖，Node.js，以及 Inno Setup 7.1.1）：

```powershell
powershell -ExecutionPolicy Bypass -File packaging/build-installer.ps1
```

产物位于 `out\installer\zhproof-Setup-<版本>.exe`，脚本末尾会输出体积（MB）与 SHA256；`-SkipNpmBuild` 可跳过前端构建，`-SkipInno` 只生成 `dist\zhproof-desktop\`。

### 安装到普通 WPS（推荐，不再依赖 debug 服务）

`npx wpsjs debug` 只写入指向 `http://127.0.0.1:3889` 的 `jspluginonline` 临时项；一旦 Vite 停止，普通 WPS 就不会再显示“校对助手”。要持久使用，安装离线包：

```powershell
cd zh-proofreader\wps-addin
npm.cmd run build
npm.cmd run install-local
```

脚本会复制 `dist` 和 `wpsjsrpcsdk.js` 到 `%APPDATA%\kingsoft\wps\jsaddons\zhproof_0.5.3`，并把 `publish.xml` 改为离线 `<jsplugin>`。重启 WPS 后，功能区出现“校对助手” → “打开校对面板”。如果仍不显示，先完全退出 WPS（包括后台 wps.exe），再启动。

路线：

1. **WPS JS 加载项 + 本地 HTTP 服务**（已实现）：任务窗格读取 `Range.Text`，调用本机 `127.0.0.1` 服务校对，结果列表回写文档。
2. **COM / pywin32 桌面自动化**（备选）：从 WPS/Word 活动文档读取选区或全文，适合个人本机批处理；若桌面版 JS API 兼容性不足可回退。
3. 直接读取 `.docx` 文件（已支持），适合离线文档流水线。

## 合规与安全

- 本工具只处理你本机上的文档，不联网、不上传。
- 仅用于个人学习和本地使用；商业软件的行为分析应遵守其许可协议，不复制其代码、提示词或词库。
- 自动修正默认输出到新文件；请人工复核后再替换正式文档。
- 词库与规则可能产生误报/漏报，重要文稿请保留人工校对环节。
