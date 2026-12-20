"""护理类期刊科学性与统计学审稿 Agent（nursing-manuscript-annotation v1.2.0 集成）。

流程（三步）：
  1. 提取：``.docx`` 走接受修订后的最终文本视图（``zhproof.docx_accepted``），
     未保存的 WPS 文档走 ``blocks`` / ``tables`` 实时块视图；
  2. LLM 审读全文，产出统计复算任务、全文检索词与初步发现（JSON）；
  3. 确定性门禁：``run_stats_batch`` 复算统计量，``search_accepted_text`` 做
     反幻觉全文检索（两者都不依赖 LLM 心算）；
  4. LLM 依据确定性核验报告与批注风格规范合成最终「修改意见」Markdown 与
     结构化只读批注（``fixable=False`` / ``comment_only=True``）。

本模块不直接读写交付文件：``review`` 只返回内存结果，由调用方决定如何展示或
写入批注版 ``.docx``。
"""

from __future__ import annotations

import importlib
import json
import os
import re
from pathlib import Path
from typing import Any, Callable

from .stats_verifier import run_stats_batch

__all__ = ["NursingReviewAgent", "load_nursing_skill_docs"]

_SKILL_DIR_NAME = "nursing-manuscript-annotation"

_REVISION_KEYS = ("ins_count", "del_count", "move_to_count", "move_from_count")


# ---------------------------------------------------------------------------
# 内置兜底规则（找不到本地技能目录时使用；内容为技能 v1.2.0 的精简摘要）
# ---------------------------------------------------------------------------

_BUILTIN_REVIEW_RULES = """# 护理类期刊科学性与统计学审校规则（内置精简版，对应 nursing-manuscript-annotation v1.2.0）

## 角色定位
护理类期刊科学性与统计学审稿人，输出直接用作编辑批注。**只找问题，不改字、不润色、不打分、不评价整体、不做录用/退稿结论。**

## 默认合规项（不要报）
- 必须以「接受修订后的最终文本」视图审阅：保留 w:ins / moveTo，剔除 w:del / moveFrom。
- 常见精简版面豁免（稿件未提及则不报缺项，写了才核查完整性）：医学伦理审批、样本量估算依据、分配隐藏与盲法、研究期间失访/脱落/剔除及处理。
- 作者署名 `*` 为作者简介符号、`△` 为通信作者符号，内容在 Word 脚注区；仅在审校 .docx（已解析 footnotes.xml）或显式提供脚注区时核查。纯文本粘贴或 WPS 实时块（无脚注）不得报“缺通信作者/作者简介脚注”。
- 组内配对 t 检验允许以表内上标 `#` / `*` / `△` ＋表注（如“与同组干预前比较，#P＜0.05”）呈现，不得因没有单独的组内统计量列而判缺失；仅当正文/结论称干预后优于干预前而表格既无组内统计列也无上标表注时才提示补充。
- 表格跨行/跨列合并单元格导致的视觉复用不得判为“两列数据重复”；对照组/参照组在前、观察组/试验组在后合规；表格空单元格用短横线 `-` 补齐合规。
- 纯文本粘贴漏带 Word 自动编号（参考文献 [1]…、结构序号）时，只要正文编号连续且与文末条数一致，不判缺号；「1 资料与方法」下可单列 1.2 纳排标准，序号连续即可。
- 英文作者姓名“姓氏全大写、名字首字母大写”、英文关键词按分号分隔且每个关键词条仅首词首字母大写，若符合目标期刊体例则不判错。

## 先判定研究类型，再启用适用条款
随机对照试验（RCT）／非随机或回顾性对照／单组前后对照／危险因素或病例对照／横断面或相关性研究／病例报告与综述。
仅对适用条款下结论，避免把横断面、危险因素研究套用 RCT 标准；单组前后对照全为组内配对数据，禁止套用独立样本公式反算 t。

## 九类排查
1. **数据自洽（最高优先级，必须经脚本确定性复算）**
   - 行/列合计＝本组例数；百分比＝例数÷本组例数（两位小数）；总有效率/总满意度＝各分项例数之和÷组例数（或表内各分项率之和，允许四舍五入 0.01～0.02 的尾差）。
   - 两独立样本 t：由 n、均数±SD 反算 Student t 与 Welch t；仅当 |t复算 − t表内| > 0.05 且超出两位小数舍入边界，或 P 值跨越 0.05/0.01 临界线改变结论时才判不符；复算通过者不得改、不得称“数据可疑”。
   - 组内配对 t：仅凭前后均数±SD 无法反算（缺差值标准差 Sd 或前后相关系数 r），严禁判错；仅当均数完全相等却报非零 t 或 P＜0.05 等明显悖论时才报。
   - 多组计量对比：单因素方差分析 ANOVA 复算 F、P。
   - 四格表 χ²：N≥40 且 Tmin≥5 用 Pearson χ²；N≥40 且 1≤Tmin<5 必须用 Yates 连续性校正 χ²（若表内报未校正 Pearson χ² 判方法不当并给出校正后 χ²、P）；N<40 或 Tmin<1 必须用 Fisher 确切概率法并给出确切 P。
   - R×C 列联表：核对 χ²、自由度与 T<5 格子占比（>20% 或 Tmin<1 时提示改用 Fisher 确切概率或合并分组）。
   - 两组有序等级资料秩和检验：按 SPSS 默认口径（同秩校正、无连续性校正）复算 Z、P。
   - 统计量或 P 值不符必须写出“复算值 vs 表内值”；同一数字在摘要/正文/表格不一致的全部列出。
2. **指标性质与结局错用**
   - 区分基线指标（年龄、病程、分娩孕周、初始分度、术前基础疾病等）、过程指标（护理依从性、操作时间等）、结局指标（症状评分、并发症、住院时间、满意度等）。
   - 把基线指标当干预结局并称“干预后显著优于对照组”属严重科学性错误，须指明摘要、结果、讨论、结论四处连带修改。
   - 声称两组基线可比的干预对照研究，基线指标出现 P<0.001 极显著差异须警示“随机/分组失败”或“该指标实非基线”。
3. **纳排标准、时间线与设计一致性**
   - 纳入与排除标准互斥；诊断或分级标准与病种、年龄段相符；研究类型表述全篇一致。
   - 伦理审批日期不得晚于病例入组起始时间；随访时长不得超过研究截止时间减去末例入组时间。
   - 写了剔除/失访 N 例，但结果各表合计仍等于初始入组总例数且未交代 ITT 分析 → 样本量不守恒，必报。
   - 方法学要素：随机方法表述自洽；伦理/样本量/分配隐藏/盲法/失访未提及不报缺项，写了但信息不完整才报。
4. **方法与结果闭环**
   - 方法写到的核心干预、结局指标、评估时点结果须有对应数据；结果出现的指标、分组、时点方法须有定义。
   - 量表/分级须有工具全称、分值范围、判定阈值与评估时点；自拟量表/问卷须有维度、条目数、计分规则及信效度检验。
5. **前后矛盾与结论过度外推**
   - 逐处交叉比对：方法 vs 讨论、摘要 vs 正文、标题 vs 结果、结论 vs 数据。
   - P>0.05（无统计学意义）不得表述为“明显改善/显著优于”；短期指标不得外推长期预后；横断面相关不得写成因果。
6. **内容重复**：方法各小项功能重复须合并并重排序号；同一小节重复叙述同一步骤或数据须合并；结果与讨论大段机械复述同一数据/句式须精简。
7. **缺失项**：基线仅文字称 P>0.05 而无数据表；量表无名称/版本/判定标准；疗效分级无阈值；诊断或纳排标准无文献依据；英文缩写首次出现未给中英文全称；.docx 脚注区缺通信作者 `△` / 作者简介 `*` 内容（仅限已解析脚注时）。
8. **引用（纯离线，最多 2 条）**
   - 正文引用序号与文末参考文献条数/顺序一一对应，不跳号、不漏引、不错位。
   - 逐条核对题名、刊名与引用语境的匹配；仅当题名或刊名即可确证错配（动物实验、兽医文献、成人/老年研究用于儿童论点、明显异病种/异主题）才判引用错误；题名无法判断时严禁臆测。
   - 一条序号只对应一篇文献；期刊名不得中英文重复并列；参考文献使用英文半角标点且每个符号后空一格。
9. **文字与体例（最多 2 条）**
   - 错别字、漏字、多字、重复标点、缺句号、句子碎片、术语前后不一、罗马数字Ⅰ/Ⅱ/Ⅲ与I/II/III混用、度与级混用、小数位数不一致等。
   - 作者姓名须规范简体字，中英文作者、单位及排序一一对应；标题序号连续无跳号；表序与正文“见表n”对应；表头无空缺、单位齐全；数值两位小数、P 值三位小数且 0.000 写为＜0.001。

## 归类与条数
五大类固定顺序：一、数据与科学性（检查1、2，不设上限）；二、设计与缺失（检查3、4、7，不设上限）；三、矛盾与重复（检查5、6，不设上限）；四、引用（检查8，最多2条）；五、文字与体例（检查9，最多2条）。
无下限要求，严禁凑数；第四、五类超过 2 处时保留最严重的 2 条，并在该类末条末尾括号注明“同类另发现相似问题 X 处”。

## 反幻觉铁律
凡拟判定某要素“未交代/未提及/未引用/无”，必须先做全接受文本检索（正文＋表格＋脚注，WPS 实时块无脚注）；检索命中的要素不得报缺失（除非该处信息不完整，如仅写“已签署知情同意”而无伦理批件号）。报缺失时必须在批注中写明真实检索范围与结果，例如“全文及表格检索‘伦理’‘知情’均为 0 处”。不得把“未查到”写成“未引用”，不得以“可能”“似乎”“疑为”作判断依据。"""

_BUILTIN_COMMENT_STYLE = """# 批注意见输出格式与语料规范（内置精简版，对应 nursing-manuscript-annotation v1.2.0）

## 一、纯文本「修改意见」输出规范
只输出一节 **`## 修改意见`**，其下固定五类小标题，按严重度顺序排列（不得增删、改名、换序）：
1. **一、数据与科学性**（检查 1、2，不设上限）
2. **二、设计与缺失**（检查 3、4、7，不设上限）
3. **三、矛盾与重复**（检查 5、6，不设上限）
4. **四、引用**（检查 8，最多 2 条）
5. **五、文字与体例**（检查 9，最多 2 条）

- 不写总结段、不评价整体、不打分、不写录用/退稿结论、不输出额外解释。
- 无下限要求，绝不凑数。第四、五类超过 2 处时保留最严重的 2 条，并在该类末条末尾括号补注（如“（注：同类中另发现相似文字/格式问题 X 处，建议全篇通查一并修正）”）。
- 某类确无问题写 `无（已核：……）`，括号内写明具体核查动作、范围与结果，不能只写“无”。
  示例：`无（已使用脚本逐格复算表1～表3全部合计、百分比、t/c2/Z值与P值，均与原表一致）`

## 二、单条格式、字数与顺序
- 类内按问题在稿件中首次出现的顺序排列。
- 单条格式：`[位置：小节号／表号／原句前10字] 以自然流畅的一句话直陈问题与具体核验数据（复算值、原文对比或检索结果），并在句末给出处置要求。`
- 严禁在句中硬插机械的“（依据：……）”括号块；复算值、原文片段或检索结果须自然融入一句完整的编辑批注语。
- 字数一般 40～100 字；涉及复杂统计复算（含校正 χ² / Fisher 确切概率 / SPSS 秩和）或须指明“摘要、结果、讨论、结论四处连带修改”时可放宽至 140 字，确保关键复算数值不被截断。

## 三、硬性要求
1. 一事一条，禁止把多项不相关缺失合并成一条。
2. 统计双列：凡统计量不符或检验方法错误，必须同时列出“复算值 vs 表内值”及校正/确切概率结果。
3. 缺失带检索：凡“未交代/未提及/无”，必须依据全接受文本检索结果，把检索词与命中次数自然写入句中（如“全文及表格检索‘伦理’‘知情’均为0处”）。
4. 理论频数<5 补算：N≥40 且 1≤Tmin<5 给出 Yates 校正 χ² 与 P；N<40 或 Tmin<1 给出 Fisher 确切概率 P。
5. 标准处置语：请核对／请补充／请作者核实修改／请核实更换／请合并并重排序号／请统一／请删除／请连带修改摘要、结果、讨论与结论。
6. 反幻觉红线：宁可少报，不可虚报；不得把“未查到”写成“未引用”，不得以“可能”“似乎”“疑为”作判断依据。
7. 常见体例豁免对齐：组内配对比较允许 `#`/`*`/`△` 上标＋表注；伦理/样本量/分配隐藏与盲法/失访未写不报缺项；纯文本或 WPS 实时块无脚注不报通信作者/作者简介缺失；纯文本缺参考文献自动编号但正文角标连续且与文末条数一致时不报缺序号。

## 四、Word 批注 JSON 输入规范
每个 comments 元素：
```json
{
  "id": "C01",
  "category": "数据与科学性",
  "target_id": "T001:R4:C3",
  "anchor_text": "93.75%",
  "comment": "自然一句话批注正文（不含 [位置：…] 前缀）",
  "author": "审稿专家",
  "initials": "审"
}
```
- `target_id` 取正文段落 `P###` 或表格坐标 `T###:R#:C#`（也可 `T###`）；`anchor_text` 取目标段落/单元格内的原文片段，尽量精确到关键句或数字，省略或未命中时锚定整段/整格。
- 气泡内文案默认不含 `[位置：…]` 前缀；若锚定失败回退首段，由写入脚本自动补回定位说明。
- 本集成中批注一律为只读建议：`fixable=false`、`comment_only=true`，不得附替换文本。"""


# ---------------------------------------------------------------------------
# 技能文档加载
# ---------------------------------------------------------------------------


def _read_text_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        try:
            return path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            return ""


def _looks_like_skill_dir(path: Path) -> bool:
    try:
        if not path.is_dir():
            return False
    except OSError:
        return False
    try:
        return (path / "SKILL.md").is_file() or (path / "references").is_dir()
    except OSError:
        return False


def _skill_docs_from_dir(path: Path, source: str) -> dict[str, Any]:
    refs = path / "references"
    review_rules = _read_text_file(refs / "review-rules.md").strip()
    comment_style = _read_text_file(refs / "comment-style.md").strip()
    if not review_rules:
        review_rules = _BUILTIN_REVIEW_RULES
    if not comment_style:
        comment_style = _BUILTIN_COMMENT_STYLE
    return {
        "source": source,
        "found": True,
        "path": str(path),
        "review_rules": review_rules,
        "comment_style": comment_style,
    }


def _scan_dsh_for_skill(base: Path, max_depth: int = 8) -> Path | None:
    """在 ~/.dsh 下有限深度地查找含 references/review-rules.md 的技能目录。"""
    try:
        if not base.is_dir():
            return None
    except OSError:
        return None
    base_depth = len(base.parts)
    skip_dirs = {"node_modules", "__pycache__", ".git", "sessions", "logs", "Cache", "cache"}
    matches: list[Path] = []
    try:
        for root, dirs, _files in os.walk(base):
            root_path = Path(root)
            depth = len(root_path.parts) - base_depth
            try:
                if root_path.name == _SKILL_DIR_NAME and (root_path / "references" / "review-rules.md").is_file():
                    matches.append(root_path)
                    dirs[:] = []
                    continue
            except OSError:
                dirs[:] = []
                continue
            if depth >= max_depth:
                dirs[:] = []
                continue
            dirs[:] = sorted(d for d in dirs if d not in skip_dirs)
    except OSError:
        pass
    if not matches:
        return None
    matches.sort(key=lambda p: (len(p.parts), str(p)))
    return matches[0]


def load_nursing_skill_docs(configured_dir: str = "") -> dict[str, Any]:
    """加载 nursing-manuscript-annotation 技能规范文档。

    目录解析顺序：
      1. 显式配置的 ``configured_dir``（含 ``SKILL.md`` 或 ``references/`` 即采用）；
      2. 环境变量 ``ZHPROOF_NURSING_SKILL_DIR``；
      3. ``~/.agents/skills/nursing-manuscript-annotation``；
      4. 在 ``~/.dsh`` 下有限深度扫描名为 ``nursing-manuscript-annotation`` 且含
         ``references/review-rules.md`` 的目录；
      5. 以上都没找到时，返回内置精简规则摘要（``source="builtin_fallback"``），
         保证没有本地技能目录的同事也能运行科学性与统计学审校。

    返回 dict：``source``（configured / env / home_default / dsh_scan /
    builtin_fallback）、``found``、``path``、``review_rules``、``comment_style``。
    """
    candidates: list[tuple[str, Path]] = []
    configured = str(configured_dir or "").strip()
    if configured:
        candidates.append(("configured", Path(configured).expanduser()))
    env_dir = os.environ.get("ZHPROOF_NURSING_SKILL_DIR", "").strip()
    if env_dir:
        candidates.append(("env", Path(env_dir).expanduser()))
    candidates.append(("home_default", Path.home() / ".agents" / "skills" / _SKILL_DIR_NAME))
    for source, path in candidates:
        if _looks_like_skill_dir(path):
            return _skill_docs_from_dir(path, source)

    found = _scan_dsh_for_skill(Path.home() / ".dsh")
    if found is not None:
        return _skill_docs_from_dir(found, "dsh_scan")

    return {
        "source": "builtin_fallback",
        "found": False,
        "path": "",
        "review_rules": _BUILTIN_REVIEW_RULES,
        "comment_style": _BUILTIN_COMMENT_STYLE,
    }


# ---------------------------------------------------------------------------
# 模型输出解析（JSON 抽取 / Provider 调用）
# ---------------------------------------------------------------------------

_THINK_RE = re.compile(r"<(think|thinking|analysis)>.*?</\1>", re.S | re.I)
_UNCLOSED_THINK_RE = re.compile(r"<think(?:ing)?>.*$", re.S | re.I)
_FENCE_LINE_RE = re.compile(r"^\s*```[A-Za-z0-9_-]*\s*$", re.M)


def _strip_think(text: str) -> str:
    out = _THINK_RE.sub("", str(text or ""))
    out = _UNCLOSED_THINK_RE.sub("", out)
    return out


def _strip_code_fences(text: str) -> str:
    out = _FENCE_LINE_RE.sub("", str(text or ""))
    stripped = out.strip()
    if stripped.startswith("```"):
        # 例如 ```json {...}``` 单行围栏
        stripped = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
    return stripped.strip()


def _iter_json_values(text: str):
    """在文本中扫描平衡的 JSON 对象/数组候选，产出 (value, start, end)。"""
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch not in "{[":
            i += 1
            continue
        stack: list[str] = []
        in_string = False
        escaped = False
        j = i
        end = -1
        while j < n:
            c = text[j]
            if in_string:
                if escaped:
                    escaped = False
                elif c == "\\":
                    escaped = True
                elif c == '"':
                    in_string = False
            else:
                if c == '"':
                    in_string = True
                elif c in "{[":
                    stack.append(c)
                elif c in "}]":
                    if not stack:
                        break
                    opening = stack.pop()
                    if (opening == "{" and c != "}") or (opening == "[" and c != "]"):
                        break
                    if not stack:
                        end = j
                        break
            j += 1
        if end < 0:
            i += 1
            continue
        raw = text[i : end + 1]
        value: Any = None
        parsed = False
        for candidate in (raw, re.sub(r",\s*([}\]])", r"\1", raw)):
            try:
                value = json.loads(candidate)
                parsed = True
                break
            except (json.JSONDecodeError, ValueError):
                continue
        if parsed:
            yield value, i, end + 1
            i = end + 1
        else:
            i += 1


def _extract_json_block(
    text: str, *, prefer_keys: tuple[str, ...] | list[str] = ()
) -> dict[str, Any] | list[Any] | None:
    """从模型输出中稳健地抽取 JSON 对象/数组。

    容忍 ``<think>...</think>`` 思考块、Markdown 代码围栏、JSON 前后的说明文字、
    以及 JSON 内部的尾随逗号。``prefer_keys`` 指定优先选择的顶层键（用于区分
    规划 JSON 与其它示例片段）。
    """
    cleaned = _strip_think(str(text or ""))
    candidates = list(_iter_json_values(cleaned))
    if not candidates:
        whole = _strip_code_fences(cleaned)
        if whole:
            try:
                value = json.loads(whole)
            except (json.JSONDecodeError, ValueError):
                value = None
            if isinstance(value, (dict, list)):
                return value
        return None
    if prefer_keys:
        for value, _start, _end in candidates:
            if isinstance(value, dict) and any(key in value for key in prefer_keys):
                return value
    for value, _start, _end in candidates:
        if isinstance(value, dict):
            return value
    first = candidates[0][0]
    return first if isinstance(first, (dict, list)) else None


def _call_provider(
    provider: Any,
    messages: list[dict[str, str]],
    *,
    on_reasoning: Callable[[Any], None] | None = None,
    overrides: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """调用 Provider，返回 ``(content, reasoning)``。

    优先使用流式接口 ``provider.stream_complete(messages, on_reasoning=...,
    overrides=...)``（返回带 ``.content`` / ``.reasoning`` 的结果对象）；否则退回
    简单的 ``provider.complete(messages) -> str``（兼容测试用 FakeProvider）。
    """
    if provider is None:
        raise ValueError("provider 不能为空")
    stream_complete = getattr(provider, "stream_complete", None)
    if callable(stream_complete):
        res = stream_complete(messages, on_reasoning=on_reasoning, overrides=overrides)
        content = getattr(res, "content", None)
        reasoning = getattr(res, "reasoning", "") or ""
        if content is None and isinstance(res, dict):
            content = res.get("content")
            reasoning = res.get("reasoning", reasoning) or ""
        if content is None and isinstance(res, (tuple, list)) and len(res) >= 2:
            content, reasoning = res[0], res[1]
        if content is None and isinstance(res, str):
            content = res
        return str(content or ""), str(reasoning or "")
    complete = getattr(provider, "complete", None)
    if not callable(complete):
        raise TypeError("provider 需要提供 stream_complete 或 complete 方法")
    return str(complete(messages) or ""), ""


# ---------------------------------------------------------------------------
# 未保存 WPS 文档：blocks / tables -> doc_data
# ---------------------------------------------------------------------------


def _block_get(block: Any, key: str, default: Any = None) -> Any:
    if isinstance(block, dict):
        return block.get(key, default)
    return getattr(block, key, default)


def _empty_revisions() -> dict[str, int]:
    return {key: 0 for key in _REVISION_KEYS}


def _parse_table_param(table: Any, idx: int) -> tuple[int, dict[tuple[int, int], dict[str, Any]], str]:
    """把 tables 参数归一化成 (table_no, {(row, col): cell}, title)。"""
    table_no = idx
    title = ""
    rows_src: Any = None
    if isinstance(table, dict):
        cand = table.get("table_index", table.get("index"))
        if cand is None and table.get("id"):
            m = re.search(r"(\d+)", str(table.get("id")))
            if m:
                cand = int(m.group(1))
        try:
            if cand is not None and int(cand) >= 1:
                table_no = int(cand)
        except (TypeError, ValueError):
            pass
        title = str(table.get("title") or table.get("caption") or "")
        for key in ("data", "rows", "cells", "matrix"):
            if table.get(key) is not None:
                rows_src = table.get(key)
                break
    else:
        rows_src = table
    cells: dict[tuple[int, int], dict[str, Any]] = {}
    if isinstance(rows_src, (list, tuple)):
        for r_idx, row in enumerate(rows_src, start=1):
            if isinstance(row, dict) and "cells" in row:
                try:
                    row_no = int(row.get("row") or r_idx)
                except (TypeError, ValueError):
                    row_no = r_idx
                for c_idx, cell in enumerate(row.get("cells") or [], start=1):
                    if isinstance(cell, dict):
                        cell_id = str(cell.get("cell_id") or cell.get("id") or "")
                        m = re.match(r"^T(\d+):R(\d+):C(\d+)$", cell_id)
                        try:
                            r = int(cell.get("row") or (m.group(2) if m else row_no))
                        except (TypeError, ValueError):
                            r = row_no
                        try:
                            c = int(
                                cell.get("cell_index")
                                or cell.get("col")
                                or cell.get("col_start")
                                or (m.group(3) if m else c_idx)
                            )
                        except (TypeError, ValueError):
                            c = c_idx
                        text_val = cell.get("text")
                        if text_val is None:
                            text_val = cell.get("content") or ""
                        cells[(r, c)] = {
                            "text": str(text_val),
                            "col_span": int(cell.get("col_span") or 1),
                            "v_merge": str(cell.get("v_merge") or ""),
                        }
                    else:
                        cells[(row_no, c_idx)] = {
                            "text": str(cell if cell is not None else ""),
                            "col_span": 1,
                            "v_merge": "",
                        }
            elif isinstance(row, (list, tuple)):
                for c_idx, cell in enumerate(row, start=1):
                    cells[(r_idx, c_idx)] = {
                        "text": str(cell if cell is not None else ""),
                        "col_span": 1,
                        "v_merge": "",
                    }
            else:
                cells[(r_idx, 1)] = {"text": str(row if row is not None else ""), "col_span": 1, "v_merge": ""}
    return table_no, cells, title


def _build_doc_data_from_blocks(
    blocks: list[dict[str, Any]] | None,
    tables: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """把 WPS 实时文档块（未保存的文档）构造成与 .docx 提取结果兼容的 doc_data。

    - 普通段落按出现顺序编号 ``P001``、``P002``…；
    - 带 ``table_index`` / ``row`` / ``col``（1 基）的块或 ``T001:R1:C1`` 形式的块
      归入表格单元格，坐标 ID 为 ``T001:R1:C1``…；
    - ``tables`` 参数（WPS 表格数据）用于补齐未在 blocks 中出现的表格单元格；
    - ``footnotes`` 恒为空（实时块没有 Word 脚注区，审校时按纯文本豁免处理）；
    - 返回的 dict 含 ``blocks``、``paragraphs``、``tables``、``footnotes``、
      ``existing_comments``、``revisions``、``plain_text``、``markdown_view``、
      ``source_mode="live_blocks"``。
    """
    block_list = list(blocks or [])
    table_map: dict[int, dict[str, Any]] = {}

    for idx, table in enumerate(tables or []):
        ti, cells, title = _parse_table_param(table, idx + 1)
        info = table_map.setdefault(ti, {"cells": {}, "title": ""})
        if title and not info["title"]:
            info["title"] = title
        for key, cell in cells.items():
            info["cells"].setdefault(key, cell)

    paragraphs: list[dict[str, str]] = []
    paragraph_by_id: dict[str, dict[str, str]] = {}
    ordered: list[tuple[str, Any]] = []
    emitted_tables: set[int] = set()
    p_seq = 0

    for block in block_list:
        text = str(_block_get(block, "text", "") or "")
        kind = str(_block_get(block, "kind", "") or _block_get(block, "type", "") or "").strip().lower()
        bid = str(_block_get(block, "id", "") or _block_get(block, "block_id", "") or "")
        m = re.match(r"^T(\d+):R(\d+):C(\d+)$", bid)
        is_cell = m is not None
        ti = r = c = None
        if is_cell and m:
            ti, r, c = int(m.group(1)), int(m.group(2)), int(m.group(3))
        elif kind not in ("paragraph", "p", "text"):
            try:
                ti_raw = _block_get(block, "table_index", _block_get(block, "tableIndex", None))
                row_raw = _block_get(block, "row", None)
                col_raw = _block_get(block, "col", None)
                if col_raw is None:
                    col_raw = _block_get(block, "column", None)
                if ti_raw is not None and row_raw is not None and col_raw is not None:
                    ti, r, c = int(ti_raw), int(row_raw), int(col_raw)
                    is_cell = ti >= 1 and r >= 1 and c >= 1
            except (TypeError, ValueError):
                is_cell = False

        if is_cell and ti is not None and r is not None and c is not None:
            info = table_map.setdefault(int(ti), {"cells": {}, "title": ""})
            old = info["cells"].get((int(r), int(c)))
            if old is None:
                info["cells"][(int(r), int(c))] = {"text": text, "col_span": 1, "v_merge": ""}
            elif text or not old.get("text"):
                old["text"] = text
            if int(ti) not in emitted_tables:
                emitted_tables.add(int(ti))
                ordered.append(("t", int(ti)))
            continue

        p_seq += 1
        pid = f"P{p_seq:03d}"
        p_obj = {"id": pid, "text": text}
        paragraphs.append(p_obj)
        paragraph_by_id[pid] = p_obj
        ordered.append(("p", pid))

    for ti in sorted(table_map):
        if ti not in emitted_tables:
            emitted_tables.add(ti)
            ordered.append(("t", ti))

    tables_out: list[dict[str, Any]] = []
    table_by_no: dict[int, dict[str, Any]] = {}
    for ti in sorted(table_map):
        info = table_map[ti]
        cells = info["cells"]
        if not cells:
            cells = {(1, 1): {"text": "", "col_span": 1, "v_merge": ""}}
        max_row = max(r for r, _ in cells)
        max_col = max(
            c + max(1, int(cell.get("col_span") or 1)) - 1 for (_r, c), cell in cells.items()
        )
        rows_out: list[dict[str, Any]] = []
        for r in range(1, max_row + 1):
            row_cells: list[dict[str, Any]] = []
            for c in range(1, max_col + 1):
                cell = cells.get((r, c), {"text": "", "col_span": 1, "v_merge": ""})
                cid = f"T{ti:03d}:R{r}:C{c}"
                row_cells.append(
                    {
                        "cell_id": cid,
                        "id": cid,
                        "row": r,
                        "cell_index": c,
                        "col": c,
                        "col_start": c,
                        "col_span": int(cell.get("col_span") or 1),
                        "v_merge": str(cell.get("v_merge") or ""),
                        "text": str(cell.get("text") or ""),
                    }
                )
            rows_out.append({"row": r, "cells": row_cells})
        flat_cells = [
            {"id": cell["cell_id"], "row": cell["row"], "col": cell["col"], "text": cell["text"]}
            for row in rows_out
            for cell in row["cells"]
        ]
        table_obj: dict[str, Any] = {
            "id": f"T{ti:03d}",
            "table_index": ti,
            "title": info.get("title") or "",
            "row_count": max_row,
            "column_count": max_col,
            "grid_cols": max_col,
            "rows": rows_out,
            "cells": flat_cells,
            "data": [[cell["text"] for cell in row["cells"]] for row in rows_out],
            "revisions": _empty_revisions(),
        }
        tables_out.append(table_obj)
        table_by_no[ti] = table_obj

    blocks_out: list[dict[str, Any]] = []
    plain_lines: list[str] = []
    md_lines: list[str] = [
        "# 稿件全文（WPS 实时文档块，当前可见文本；未附 Word 脚注）",
        "",
    ]
    for kind, ref in ordered:
        if kind == "p":
            p = paragraph_by_id[str(ref)]
            blocks_out.append({"type": "paragraph", "id": p["id"], "text": p["text"]})
            plain_lines.append(p["text"])
            md_lines.append(f"[{p['id']}] {p['text']}")
        else:
            table_obj = table_by_no[int(ref)]
            blocks_out.append({"type": "table", **table_obj})
            for row in table_obj["rows"]:
                cell_texts = [cell["text"] for cell in row["cells"]]
                if any(cell_texts):
                    plain_lines.append("\t".join(cell_texts))
            md_lines.append(
                f"--- [{table_obj['id']}]（rows={table_obj['row_count']}, cols={table_obj['grid_cols']}）---"
            )
            for row in table_obj["rows"]:
                parts: list[str] = []
                for cell in row["cells"]:
                    tags: list[str] = []
                    if cell["col_span"] > 1:
                        tags.append(f"colspan={cell['col_span']}")
                    if cell["v_merge"] == "continue":
                        tags.append("^vMerge")
                    prefix = f"[{','.join(tags)}] " if tags else ""
                    value = cell["text"] if cell["text"] else "<空>"
                    parts.append(f"[{cell['cell_id']}] {prefix}{value}")
                md_lines.append(" | ".join(parts))
            md_lines.append(f"--- [/{table_obj['id']}] ---")

    markdown_view = "\n".join(md_lines).strip() + "\n"
    return {
        "source_file": "",
        "source_mode": "live_blocks",
        "view_mode": "live_blocks",
        "revisions": _empty_revisions(),
        "revision_summary": _empty_revisions(),
        "paragraph_count": len(paragraphs),
        "table_count": len(tables_out),
        "footnote_count": 0,
        "existing_comment_count": 0,
        "blocks": blocks_out,
        "paragraphs": paragraphs,
        "tables": tables_out,
        "footnotes": [],
        "existing_comments": [],
        "plain_text": "\n".join(line for line in plain_lines if line != ""),
        "markdown_view": markdown_view,
    }


# ---------------------------------------------------------------------------
# .docx 提取结果归一化 / 通用渲染 / 全文检索降级实现
# ---------------------------------------------------------------------------


def _render_doc_markdown(doc_data: dict[str, Any]) -> str:
    """在提取结果缺少 markdown_view 时，按段落/表格 ID 渲染可读全文。"""
    lines = ["# 稿件全文（接受修订后的最终文本）", ""]
    blocks = doc_data.get("blocks") or []
    paragraphs = doc_data.get("paragraphs") or []
    tables = doc_data.get("tables") or []
    if blocks:
        for blk in blocks:
            if not isinstance(blk, dict):
                continue
            btype = blk.get("type")
            if btype == "paragraph" or (btype is None and "text" in blk and "rows" not in blk):
                lines.append(f"[{blk.get('id', '')}] {blk.get('text', '')}")
            elif btype == "table" or "rows" in blk:
                _render_table_lines(blk, lines)
    else:
        for p in paragraphs:
            lines.append(f"[{p.get('id', '')}] {p.get('text', '')}")
        for table in tables:
            _render_table_lines(table, lines)
    footnotes = doc_data.get("footnotes") or []
    if footnotes:
        lines.append("")
        lines.append("=== 脚注 ===")
        for fn in footnotes:
            lines.append(f"[{fn.get('id', '')}] {fn.get('text', '')}")
    return "\n".join(lines).strip() + "\n"


def _render_table_lines(table: dict[str, Any], lines: list[str]) -> None:
    tid = table.get("id") or f"T{int(table.get('table_index') or 0):03d}"
    rows_src = table.get("rows") or []
    lines.append(f"--- [{tid}]（rows={table.get('row_count', len(rows_src))}, cols={table.get('grid_cols', '')}）---")
    for r_idx, row in enumerate(rows_src, start=1):
        if isinstance(row, dict) and "cells" in row:
            r_no = row.get("row", r_idx)
            cells = row.get("cells") or []
        else:
            r_no = r_idx
            cells = row if isinstance(row, (list, tuple)) else [row]
        parts = []
        for c_idx, cell in enumerate(cells, start=1):
            if isinstance(cell, dict):
                cid = cell.get("cell_id") or cell.get("id") or f"{tid}:R{r_no}:C{c_idx}"
                value = str(cell.get("text") or "")
            else:
                cid = f"{tid}:R{r_no}:C{c_idx}"
                value = str(cell if cell is not None else "")
            parts.append(f"[{cid}] {value if value else '<空>'}")
        lines.append(" | ".join(parts))
    lines.append(f"--- [/{tid}] ---")


def _plain_text_from_doc(doc_data: dict[str, Any]) -> str:
    lines: list[str] = []
    for p in doc_data.get("paragraphs") or []:
        if isinstance(p, dict):
            text = str(p.get("text") or "")
            if text:
                lines.append(text)
    for table in doc_data.get("tables") or []:
        if not isinstance(table, dict):
            continue
        for row in table.get("rows") or []:
            cells = row.get("cells") if isinstance(row, dict) else row
            if not isinstance(cells, (list, tuple)):
                continue
            texts = [
                str(cell.get("text") or "") if isinstance(cell, dict) else str(cell or "")
                for cell in cells
            ]
            if any(texts):
                lines.append("\t".join(texts))
    for fn in doc_data.get("footnotes") or []:
        if isinstance(fn, dict) and fn.get("text"):
            lines.append(str(fn.get("text")))
    return "\n".join(lines)


def _normalize_docx_doc_data(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise TypeError("extract_accepted_docx 必须返回 dict")
    out = dict(data)
    out.setdefault("blocks", [])
    out.setdefault("paragraphs", [])
    out.setdefault("tables", [])
    out.setdefault("footnotes", [])
    out.setdefault("existing_comments", [])
    revisions = out.get("revisions")
    if not isinstance(revisions, dict):
        summary = out.get("revision_summary")
        revisions = summary if isinstance(summary, dict) else {}
    out["revisions"] = dict(revisions)
    out.setdefault("revision_summary", dict(out["revisions"]))
    if not out.get("paragraphs"):
        derived = [
            {"id": str(b.get("id")), "text": str(b.get("text") or "")}
            for b in (out.get("blocks") or [])
            if isinstance(b, dict) and b.get("type") == "paragraph" and b.get("id")
        ]
        out["paragraphs"] = derived
    if not out.get("tables"):
        out["tables"] = [
            b for b in (out.get("blocks") or []) if isinstance(b, dict) and b.get("type") == "table"
        ]
    if not str(out.get("plain_text") or "").strip():
        out["plain_text"] = _plain_text_from_doc(out)
    if not str(out.get("markdown_view") or "").strip():
        out["markdown_view"] = _render_doc_markdown(out)
    out["source_mode"] = "docx_accepted"
    return out


def _fallback_search_accepted(doc_data: dict[str, Any], queries: list[str]) -> dict[str, Any]:
    """与 ``zhproof.docx_accepted.search_accepted_text`` 返回结构一致的本地全文检索。

    返回 ``{查询词: {"count": 命中总次数, "matches": [{"location", "snippet"}]}}``；
    忽略大小写与全部空白，覆盖正文段落、表格单元格与脚注。
    """
    corpus: list[tuple[str, str]] = []
    for p in doc_data.get("paragraphs") or []:
        if isinstance(p, dict) and p.get("text"):
            corpus.append((str(p.get("id") or p.get("block_id") or ""), str(p.get("text") or "")))
    for table in doc_data.get("tables") or []:
        if not isinstance(table, dict):
            continue
        tid = str(table.get("id") or "")
        flat = table.get("cells")
        if isinstance(flat, (list, tuple)):
            for cell in flat:
                if isinstance(cell, dict) and cell.get("text"):
                    cid = str(cell.get("id") or cell.get("cell_id") or "")
                    corpus.append((cid, str(cell.get("text") or "")))
            continue
        for r_idx, row in enumerate(table.get("rows") or [], start=1):
            cells = row.get("cells") if isinstance(row, dict) else row
            if not isinstance(cells, (list, tuple)):
                continue
            r_no = row.get("row", r_idx) if isinstance(row, dict) else r_idx
            for c_idx, cell in enumerate(cells, start=1):
                if isinstance(cell, dict):
                    cid = str(cell.get("cell_id") or cell.get("id") or f"{tid}:R{r_no}:C{c_idx}")
                    text = str(cell.get("text") or "")
                else:
                    cid = f"{tid}:R{r_no}:C{c_idx}"
                    text = str(cell or "")
                if text:
                    corpus.append((cid, text))
    for fn in doc_data.get("footnotes") or []:
        if isinstance(fn, dict) and fn.get("text"):
            corpus.append((str(fn.get("id") or ""), str(fn.get("text") or "")))

    def _fold(text: str) -> str:
        return "".join(ch.casefold() for ch in text if not ch.isspace())

    normalized = [(location, text, _fold(text)) for location, text in corpus]
    results: dict[str, Any] = {}
    for term in queries:
        q = str(term).strip()
        if not q:
            continue
        norm_q = _fold(q)
        if not norm_q:
            continue
        total = 0
        matches: list[dict[str, str]] = []
        for location, text, norm_text in normalized:
            cnt = 0
            cursor = 0
            while True:
                pos = norm_text.find(norm_q, cursor)
                if pos == -1:
                    break
                cnt += 1
                cursor = pos + len(norm_q)
            if cnt:
                total += cnt
                matches.append({"location": location, "snippet": text[:160]})
        results[q] = {"count": total, "matches": matches}
    return results


def _search_gate(
    doc_data: dict[str, Any], queries: list[str], warnings: list[str]
) -> dict[str, Any]:
    """优先使用 zhproof.docx_accepted.search_accepted_text，失败时降级为内置检索。"""
    search_fn = None
    try:
        module = importlib.import_module("..docx_accepted", package=__package__ or "zhproof.review")
        search_fn = getattr(module, "search_accepted_text", None)
    except Exception:
        search_fn = None
    if callable(search_fn):
        try:
            result = search_fn(doc_data, list(queries))
            if isinstance(result, dict):
                return result
            warnings.append("search_accepted_text 返回格式异常，已使用内置全文检索降级。")
        except Exception as exc:  # noqa: BLE001 - 检索门禁必须有降级实现
            warnings.append(f"search_accepted_text 执行失败，已使用内置全文检索降级：{exc}")
    return _fallback_search_accepted(doc_data, queries)


# ---------------------------------------------------------------------------
# 修改意见 Markdown / 结构化批注解析
# ---------------------------------------------------------------------------

_CATEGORY_ORDER = ["数据与科学性", "设计与缺失", "矛盾与重复", "引用", "文字与体例"]
_CATEGORY_SECTION_TITLES = {
    "数据与科学性": "一、数据与科学性",
    "设计与缺失": "二、设计与缺失",
    "矛盾与重复": "三、矛盾与重复",
    "引用": "四、引用",
    "文字与体例": "五、文字与体例",
}
_HEADING_LINE_RE = re.compile(r"(?m)^[ \t]*(?:#{1,6}[ \t]*)?(?:\*\*)?[ \t]*修改意见[ \t]*(?:\*\*)?[ \t]*$")


def _normalize_category(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s:
        return "未分类"
    for cat in _CATEGORY_ORDER:
        if cat in s:
            return cat
    compact = re.sub(r"\s+", "", s)
    for cat in _CATEGORY_ORDER:
        if cat in compact:
            return cat
    if "引用" in s:
        return "引用"
    if "体例" in s or "文字" in s:
        return "文字与体例"
    if "矛盾" in s or "重复" in s:
        return "矛盾与重复"
    if "设计" in s or "缺失" in s:
        return "设计与缺失"
    if "数据" in s or "科学" in s:
        return "数据与科学性"
    return s


def _tidy_markdown(text: str) -> str:
    """清理代码围栏/思考块，并把标题规整为 `## 修改意见` 并从此处截取。"""
    cleaned = _strip_code_fences(_strip_think(str(text or "")))
    if not cleaned:
        return ""
    m = _HEADING_LINE_RE.search(cleaned)
    if m:
        body = cleaned[m.start() :].lstrip()
        first_line, sep, rest = body.partition("\n")
        return ("## 修改意见" + sep + rest).strip()
    idx = cleaned.find("## 修改意见")
    if idx >= 0:
        return cleaned[idx:].strip()
    return cleaned.strip()


def _markdown_from_comments(comments: list[dict[str, Any]]) -> str:
    lines = ["## 修改意见", ""]
    if not comments:
        lines.append("模型未返回可解析的修改意见，请人工复核。")
        return "\n".join(lines).strip() + "\n"
    groups: dict[str, list[dict[str, Any]]] = {}
    for cat in _CATEGORY_ORDER:
        items = [c for c in comments if _normalize_category(c.get("category")) == cat]
        if items:
            groups[cat] = items
    others = [c for c in comments if _normalize_category(c.get("category")) not in _CATEGORY_ORDER]
    if others:
        groups["其他"] = others
    for cat, items in groups.items():
        lines.append(f"### {_CATEGORY_SECTION_TITLES.get(cat, '其他')}")
        for c in items:
            pos = c.get("target_id") or "见正文"
            lines.append(f"- [位置：{pos}] {c.get('comment', '')}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _ensure_markdown(markdown: str, comments: list[dict[str, Any]]) -> str:
    md = _tidy_markdown(markdown or "")
    if not md:
        md = _markdown_from_comments(comments)
    elif "## 修改意见" not in md:
        md = "## 修改意见\n\n" + md
    return md.strip() + "\n"


def _parse_markdown_comments(markdown_text: str) -> list[dict[str, Any]]:
    """从 Markdown「修改意见」的列表行回退解析出结构化批注（尽量保留类别/位置）。"""
    comments: list[dict[str, Any]] = []
    current_cat = "未分类"
    for raw_line in str(markdown_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#") or (
            re.match(r"^[一二三四五]、", line) and len(line) < 40
        ):
            cat = _normalize_category(line.lstrip("#").strip())
            if cat in _CATEGORY_ORDER:
                current_cat = cat
            continue
        m = re.match(r"^(?:[-*+•·]|\d+[.、．)])\s+(.*)$", line)
        if m:
            content = m.group(1).strip()
        elif line.startswith("[位置"):
            content = line
        else:
            continue
        if not content:
            continue
        if re.match(r"^无\s*[（(]?\s*已核", content) or content == "无":
            continue
        position = ""
        pm = re.match(r"^\[位置[:：]\s*(.*?)\]\s*(.*)$", content, flags=re.S)
        if pm:
            position = pm.group(1).strip()
            content = pm.group(2).strip()
        if not content:
            continue
        target_id = ""
        tm = re.search(r"T\d{3}(?::R\d+:C\d+)?", position) or re.search(r"P\d{3}", position)
        if tm:
            target_id = tm.group(0)
        comments.append(
            {
                "id": f"C{len(comments) + 1:02d}",
                "category": current_cat,
                "target_id": target_id,
                "anchor_text": "",
                "comment": content,
            }
        )
    return comments


def _sanitize_comments(raw_items: Any) -> list[dict[str, Any]]:
    """归一化批注并强制只读元数据（fixable=False、comment_only=True）。"""
    if isinstance(raw_items, dict):
        raw_items = [raw_items]
    if not isinstance(raw_items, (list, tuple)):
        return []
    comments: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for item in raw_items:
        if isinstance(item, str):
            item = {"comment": item}
        if not isinstance(item, dict):
            continue
        comment = str(item.get("comment") or item.get("text") or item.get("content") or "").strip()
        if not comment:
            continue
        target_hint = ""
        pm = re.match(r"^\[位置[:：]\s*(.*?)\]\s*(.*)$", comment, flags=re.S)
        if pm:
            target_hint = pm.group(1).strip()
            comment = pm.group(2).strip()
            if not comment:
                continue
        target_id = str(item.get("target_id") or item.get("target") or "").strip()
        if not target_id and target_hint:
            tm = re.search(r"T\d{3}(?::R\d+:C\d+)?", target_hint) or re.search(r"P\d{3}", target_hint)
            if tm:
                target_id = tm.group(0)
        cid = str(item.get("id") or "").strip()
        if not cid or cid in used_ids:
            n = len(comments) + 1
            while f"C{n:02d}" in used_ids:
                n += 1
            cid = f"C{n:02d}"
        used_ids.add(cid)
        comments.append(
            {
                "id": cid,
                "category": str(item.get("category") or "未分类").strip() or "未分类",
                "target_id": target_id,
                "anchor_text": str(item.get("anchor_text") or item.get("anchor") or "").strip(),
                "comment": comment,
                "author": str(item.get("author") or "审稿专家").strip() or "审稿专家",
                "initials": str(item.get("initials") or "审").strip() or "审",
                # 强制只读：模型返回的同名字段一律被覆盖
                "fixable": False,
                "comment_only": True,
            }
        )
    return comments


def _parse_final_response(text: str, warnings: list[str]) -> tuple[str, list[dict[str, Any]]]:
    """解析阶段 3 的返回：JSON（markdown + comments）/ Markdown + JSON / 纯 Markdown。"""
    cleaned = _strip_think(str(text or ""))
    chosen: tuple[dict[str, Any], int, int] | None = None
    for value, start, end in _iter_json_values(cleaned):
        if isinstance(value, dict) and ("comments" in value or "markdown" in value):
            chosen = (value, start, end)
            break
    markdown = ""
    raw_comments: Any = []
    if chosen is not None:
        payload, start, end = chosen
        md_val = payload.get("markdown")
        if isinstance(md_val, str) and md_val.strip():
            markdown = md_val
        c_val = payload.get("comments")
        if isinstance(c_val, list):
            raw_comments = c_val
        elif isinstance(c_val, dict):
            raw_comments = [c_val]
        if not markdown.strip():
            leftover = (cleaned[:start] + "\n" + cleaned[end:]).strip()
            leftover = _strip_code_fences(leftover)
            if leftover and (
                "修改意见" in leftover
                or _HEADING_LINE_RE.search(leftover)
                or re.search(r"(?m)^\s*(?:[-*+•·]|\d+[.、．)])\s+\S", leftover)
            ):
                markdown = leftover
    else:
        plain = _strip_code_fences(cleaned).strip()
        if plain:
            warnings.append("阶段 3 未返回可解析的 JSON，已回退为从 Markdown 正文解析修改意见。")
            markdown = plain
        else:
            warnings.append("阶段 3 返回内容为空，无法生成修改意见。")

    if not raw_comments and markdown.strip():
        parsed = _parse_markdown_comments(markdown)
        if parsed:
            raw_comments = parsed
    comments = _sanitize_comments(raw_comments)
    markdown = _ensure_markdown(markdown, comments)
    return markdown, comments


# ---------------------------------------------------------------------------
# 提示词
# ---------------------------------------------------------------------------

_STATS_SCHEMA_HINT = """stats_checks 只列可由 n / 均数 / 标准差 / 频数确定性复算的条目，每条必须包含 "method"（取下列之一，字段名必须一致）：
1. "row_sum"：{"method":"row_sum","id":"S1","location":"表1 对照组","counts":[18,15,0],"n":32,"reported_pcts":[56.25,46.88,0.0],"total_indices":[0,1],"reported_total_pct":93.75,"positive_count":32,"reported_pct":93.75}
   counts=各分项例数；reported_pcts=与 counts 对齐的各分项百分比；total_indices=计入总率的分项下标（0 基）；reported_total_pct=表内总率；positive_count=表内“满意及以上/有效”合计例数（给出时 reported_pct 为该合计例数对应的百分比）。
2. "t_ind"：{"method":"t_ind","id":"S2","location":"表2 第1行","n1":32,"m1":12.40,"sd1":2.10,"n2":32,"m2":15.80,"sd2":2.30,"reported_t":6.18,"reported_p":"<0.05"}
3. "anova"：{"method":"anova","groups":[{"n":30,"mean":10.0,"sd":2.0},{"n":30,"mean":12.0,"sd":2.2}],"reported_f":3.21,"reported_p":"<0.05"}
4. "chi2_2x2"：{"method":"chi2_2x2","a":20,"b":10,"c":10,"d":20,"reported_chi2":6.67,"reported_p":"<0.05"}
5. "chi2_rxc"：{"method":"chi2_rxc","table":[[15,10,5],[5,12,13]],"reported_chi2":8.74,"reported_p":"<0.05"}
6. "ranksum"：{"method":"ranksum","row1":[18,12,2],"row2":[10,14,8],"reported_z":2.37,"reported_p":"<0.05"}
   row1/row2 为从低到高的各等级频数；若只有原始等级观测值，改用 "g1"/"g2" 两个数组。
7. "paired_t"：{"method":"paired_t","id":"S7","location":"表3 组内前后比较"}
   组内配对 t 仅凭前后均数±SD 不可复算，工具只返回 CANNOT_RECOMPUTE_PAIRED，绝不能据此判错。
"""


def _stage1_messages(markdown_view: str, review_rules: str, source_mode: str) -> list[dict[str, str]]:
    system = (
        "你是护理类期刊的科学性与统计学审稿人，输出直接用作编辑批注。"
        "只找问题：不改字、不润色、不打分、不评价整体、不做录用或退稿结论。\n"
        "必须遵守以下审校规范：\n" + review_rules
    )
    if source_mode == "live_blocks":
        footnote_note = (
            "当前为 WPS 实时文档块（live_blocks），没有 Word 脚注区：不得因未见作者简介/通信作者脚注、"
            "参考文献自动编号等报缺项；表格合并单元格信息未知时不得臆断“重复”。"
        )
    else:
        footnote_note = (
            "当前为 .docx 接受修订后的最终文本（docx_accepted），已解析脚注区，"
            "可按规范核查 `*` 作者简介与 `△` 通信作者脚注。"
        )
    user = (
        "请基于下面的原稿全文完成第一轮审校规划，只输出一个 JSON 对象（不要输出其它文字）：\n"
        '{"stats_checks": [...], "search_queries": [...], "draft_findings": '
        '[{"category":"数据与科学性","target_id":"T001:R2:C3","anchor_text":"93.75%","comment":"..."}]}\n\n'
        f"【source_mode】{source_mode}\n{footnote_note}\n\n"
        "【search_queries】列出一旦要判“未提及/未交代/未引用/缺失”就必须全文检索的关键词"
        "（如 伦理、知情同意、批件号、盲法、随机、量表 等，按稿件实际内容与需要列出；"
        "也可加入草稿怀疑已被修订删除的旧数字等词）。\n"
        "【draft_findings】通读全文后的初步问题清单：一事一条；category 取"
        "“数据与科学性/设计与缺失/矛盾与重复/引用/文字与体例”之一；"
        "target_id 只能用正文出现的 P### 或表格坐标 T###:R#:C#；anchor_text 为对应位置的原文片段；"
        "comment 用自然一句话说明问题、复算/对比数据并给出处置要求。后续会与确定性复算结果合并。\n"
        + _STATS_SCHEMA_HINT
        + "\n注意：所有 reported_p 建议写成 \"<0.05\"、\">0.05\" 或 \"0.032\" 这样的字符串；"
        "无法确定的字段不要编造。\n\n"
        "【原稿全文（含段落/表格 ID）】\n" + markdown_view
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _stage3_messages(
    markdown_view: str,
    comment_style: str,
    verification_report_json: str,
    draft_findings_json: str,
) -> list[dict[str, str]]:
    system = (
        "你是护理类期刊的科学性与统计学审稿人，输出直接用作编辑批注。"
        "只找问题：不改字、不润色、不打分、不评价整体、不做录用或退稿结论。"
        "必须严格遵守以下批注格式规范：\n" + comment_style +
        "\n\n【集成输出模式】本次为 zh-proofreader 系统集成调用：最终只输出用户消息要求的 JSON 对象"
        "（其中 markdown 字段承载「修改意见」正文，comments 字段承载结构化只读批注数组），"
        "不要输出 JSON 之外的说明文字。"
    )
    user = (
        "请依据原稿全文与下面的 VERIFICATION_REPORT（Stage 2 确定性统计复算 + 全文检索结果）"
        "完成最终审校，只输出一个 JSON 对象（不要输出其它文字）：\n"
        '{"markdown": "## 修改意见\\n...", "comments": [{"id":"C01","category":"数据与科学性",'
        '"target_id":"P001","anchor_text":"...","comment":"...","author":"审稿专家","initials":"审"}]}\n\n'
        "硬性要求：\n"
        "1. markdown 必须严格按批注格式规范：只含 `## 修改意见` 一节与固定五类小标题"
        "（一、数据与科学性；二、设计与缺失；三、矛盾与重复；四、引用；五、文字与体例），不加总结段；"
        "确无问题的类别写 `无（已核：……）`。\n"
        "2. comments 每条意见与 markdown 一一对应；category 取五类之一；"
        "comment 为自然一句话批注（不含 `[位置：…]` 前缀，位置由 target_id/anchor_text 承载）；"
        "target_id 用正文出现的 P### 或 T###:R#:C#；anchor_text 取目标位置内的原文片段。\n"
        "3. 统计结论只能引用 VERIFICATION_REPORT.stats_results 中的复算值："
        "verdict 为 MATCH / MATCH_YATES 的条目复算通过，不得改、不得称“数据可疑”；"
        "只有 MISMATCH / P_MISMATCH / METHOD_INAPPROPRIATE / METHOD_WARNING 才可指出问题，"
        "且必须同时写出“复算值 vs 表内值”（含校正/确切概率结果）；"
        "status 为 CANNOT_RECOMPUTE_PAIRED 的配对 t 不得套用独立样本公式判错；"
        "status 为 ERROR 的条目只提示人工核对，不得据此下错误结论。\n"
        "4. 凡拟写“未交代 / 未提及 / 未引用 / 无”的地方，必须依据 VERIFICATION_REPORT.search_results "
        "的真实检索结果（写出检索词与命中次数，如“全文及表格检索‘伦理’‘知情’均为 0 处”）；"
        "检索命中 >0 的不得报缺失（除非该处信息不完整）。\n"
        "5. 批注是只读建议：每条 comment 对象必须 fixable=false、comment_only=true，"
        "不得输出替换文本或改字指令。\n"
        "6. 若 VERIFICATION_REPORT 已否定某条初步发现（如检索有命中、复算一致），请删除或改写该条，宁缺毋滥。\n\n"
        "【原稿全文（含段落/表格 ID）】\n" + markdown_view +
        "\n\n【VERIFICATION_REPORT】\n" + verification_report_json +
        "\n\n【初步发现 draft_findings（仅供参考，须以核验结果为准）】\n" + draft_findings_json
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ---------------------------------------------------------------------------
# 审稿 Agent
# ---------------------------------------------------------------------------


def _normalize_queries(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts: list[Any] = re.split(r"[,，;；\n]+", value)
    elif isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if isinstance(part, dict):
            part = part.get("query") or part.get("term") or part.get("keyword") or ""
        q = str(part or "").strip()
        if q and q not in seen:
            seen.add(q)
            out.append(q)
    return out


class NursingReviewAgent:
    """护理类期刊科学性与统计学审稿 Agent（只读批注，不改写正文）。"""

    def __init__(self, skill_dir: str = "") -> None:
        self.skill_dir = str(skill_dir or "")
        self.skill_docs = load_nursing_skill_docs(self.skill_dir)

    # ---------- 提取 ----------
    @staticmethod
    def _extract_docx(docx_path: str | Path) -> dict[str, Any]:
        try:
            module = importlib.import_module("..docx_accepted", package=__package__ or "zhproof.review")
        except Exception as exc:  # pragma: no cover - 并行开发期间可能尚未就绪
            raise ImportError(
                "未能导入 zhproof.docx_accepted（按接受修订视图解析 .docx 的模块）；"
                f"请改用 blocks 实时块模式或确认该模块已就绪：{exc}"
            ) from exc
        extractor = getattr(module, "extract_accepted_docx", None)
        if not callable(extractor):
            raise ImportError("zhproof.docx_accepted 缺少 extract_accepted_docx(path) 函数")
        return _normalize_docx_doc_data(extractor(str(docx_path)))

    # ---------- 主流程 ----------
    def review(
        self,
        provider: Any,
        *,
        docx_path: str | Path | None = None,
        blocks: list[dict[str, Any]] | None = None,
        tables: list[dict[str, Any]] | None = None,
        overrides: dict[str, Any] | None = None,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """执行三阶段科学性与统计学审稿，返回结构化结果。

        返回 dict:
          ``ok`` (True)、``markdown``（含 ``## 修改意见``）、``comments``（每条含
          ``fixable=False``、``comment_only=True``）、``stats_results``、
          ``search_results``、``revisions``、``source_mode``、``skill_source``、
          ``reasoning``、``warnings``。

        ``on_event(event_name, payload)`` 事件：
          - ``extract``：``source_mode`` / ``revisions`` / 计数
          - ``status``：``stage`` / ``message``（stage1 / verify / stage3）
          - ``reasoning``：``stage`` / ``text``（模型流式思考增量）
          - ``verify_stats``：``results`` / ``count``
          - ``verify_search``：``results`` / ``queries``
        """
        warnings: list[str] = []
        reasoning_parts: list[str] = []

        def emit(event_name: str, payload: dict[str, Any]) -> None:
            if on_event is None:
                return
            try:
                on_event(event_name, payload)
            except Exception:  # noqa: BLE001 - UI 回调异常不应中断审稿
                pass

        def reasoning_cb(stage: str) -> Callable[[Any], None]:
            def _cb(chunk: Any) -> None:
                text = str(chunk or "")
                if text:
                    emit("reasoning", {"stage": stage, "text": text})

            return _cb

        docs = self.skill_docs or load_nursing_skill_docs(self.skill_dir)
        review_rules = str(docs.get("review_rules") or _BUILTIN_REVIEW_RULES)
        comment_style = str(docs.get("comment_style") or _BUILTIN_COMMENT_STYLE)
        skill_source = str(docs.get("source") or "builtin_fallback")
        if not docs.get("found"):
            warnings.append("未找到本地 nursing-manuscript-annotation 技能目录，已使用内置精简规则继续审校。")

        # ---------- 提取 ----------
        if docx_path is not None:
            doc_data = self._extract_docx(docx_path)
            source_mode = "docx_accepted"
        else:
            if not blocks:
                raise ValueError("必须提供 docx_path 或非空的 blocks（WPS 实时文档块）")
            doc_data = _build_doc_data_from_blocks(blocks, tables or [])
            source_mode = "live_blocks"

        revisions = dict(doc_data.get("revisions") or {})
        paragraphs = doc_data.get("paragraphs") or []
        doc_tables = doc_data.get("tables") or []
        doc_blocks = doc_data.get("blocks") or []
        footnotes = doc_data.get("footnotes") or []
        existing_comments = doc_data.get("existing_comments") or []
        markdown_view = str(doc_data.get("markdown_view") or "")
        plain_text = str(doc_data.get("plain_text") or "")
        if not markdown_view.strip():
            markdown_view = _render_doc_markdown(doc_data)
            doc_data["markdown_view"] = markdown_view

        emit(
            "extract",
            {
                "source_mode": source_mode,
                "revisions": revisions,
                "revision_summary": revisions,
                "block_count": len(doc_blocks),
                "paragraph_count": len(paragraphs),
                "table_count": len(doc_tables),
                "footnote_count": len(footnotes),
                "existing_comment_count": len(existing_comments),
                "char_count": len(plain_text),
            },
        )

        # ---------- 阶段 1：LLM 审校规划 ----------
        emit("status", {"stage": "stage1", "message": "阶段 1/3：模型审读全文，生成统计复算与全文检索计划…"})
        messages1 = _stage1_messages(markdown_view, review_rules, source_mode)
        response1, reasoning1 = _call_provider(
            provider,
            messages1,
            on_reasoning=reasoning_cb("stage1"),
            overrides=overrides,
        )
        if reasoning1:
            reasoning_parts.append(reasoning1)

        plan = _extract_json_block(
            response1, prefer_keys=("stats_checks", "search_queries", "draft_findings")
        )
        if plan is None:
            warnings.append("阶段 1 未返回可解析的 JSON，已按空计划继续执行确定性核验。")
            plan = {}
        elif isinstance(plan, list):
            if plan and all(
                isinstance(item, dict) and ("method" in item or "task" in item or "task_type" in item)
                for item in plan
            ):
                plan = {"stats_checks": plan}
            else:
                warnings.append("阶段 1 返回的 JSON 不是规划对象，已忽略无法识别的字段。")
                plan = {}
        if not isinstance(plan, dict):
            plan = {}

        raw_stats_tasks = plan.get("stats_checks")
        if isinstance(raw_stats_tasks, dict):
            raw_stats_tasks = [raw_stats_tasks]
        stats_tasks = list(raw_stats_tasks) if isinstance(raw_stats_tasks, (list, tuple)) else []
        if raw_stats_tasks is not None and not isinstance(raw_stats_tasks, (list, tuple, dict)):
            warnings.append("阶段 1 的 stats_checks 不是数组，已忽略。")

        search_queries = _normalize_queries(plan.get("search_queries"))
        draft_findings = plan.get("draft_findings")
        if not isinstance(draft_findings, list):
            draft_findings = []

        # ---------- 阶段 2：确定性门禁（统计复算 + 全文检索） ----------
        emit("status", {"stage": "verify", "message": "阶段 2/3：确定性统计复算与全文检索门禁…"})
        stats_results = run_stats_batch(stats_tasks)
        emit("verify_stats", {"results": stats_results, "count": len(stats_results)})

        search_results = _search_gate(doc_data, search_queries, warnings)
        emit("verify_search", {"results": search_results, "queries": search_queries})

        failed_stats = [r for r in stats_results if isinstance(r, dict) and r.get("status") == "ERROR"]
        if failed_stats:
            warnings.append(f"阶段 2 有 {len(failed_stats)} 条统计任务参数非法或无法复算，已标记为 ERROR，请人工核对。")

        # ---------- 阶段 3：最终综合 ----------
        emit("status", {"stage": "stage3", "message": "阶段 3/3：依据核验报告生成修改意见与结构化批注…"})
        verification_report = {"stats_results": stats_results, "search_results": search_results}
        verification_report_json = json.dumps(verification_report, ensure_ascii=False, indent=2, default=str)
        draft_findings_json = json.dumps(draft_findings, ensure_ascii=False, indent=2, default=str)
        messages3 = _stage3_messages(
            markdown_view, comment_style, verification_report_json, draft_findings_json
        )
        response3, reasoning3 = _call_provider(
            provider,
            messages3,
            on_reasoning=reasoning_cb("stage3"),
            overrides=overrides,
        )
        if reasoning3:
            reasoning_parts.append(reasoning3)

        markdown, comments = _parse_final_response(response3, warnings)

        return {
            "ok": True,
            "markdown": markdown,
            "comments": comments,
            "stats_results": stats_results,
            "search_results": search_results,
            "revisions": revisions,
            "source_mode": source_mode,
            "skill_source": skill_source,
            "reasoning": "\n\n".join(part for part in reasoning_parts if part),
            "warnings": warnings,
        }
