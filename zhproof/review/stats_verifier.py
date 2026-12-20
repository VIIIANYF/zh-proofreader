"""护理类期刊统计学确定性复算（nursing-manuscript-annotation v1.2.0 的进程内库移植）。

来源：``nursing-manuscript-annotation/scripts/verify_stats.py``。
保持同一套计算与判定口径（``scipy.stats`` / ``numpy``），但不启动子进程、不读写
JSON 文件，供 ``zhproof.review`` 在进程内直接调用。

对外接口：
  - :func:`verify_row_sum`     计数资料行/列合计、逐项百分比与总率
  - :func:`verify_t_ind`       两独立样本 Student t / Welch t（含舍入容差）
  - :func:`verify_anova`       单因素方差分析 F / P
  - :func:`verify_chi2_2x2`    四格表 Pearson χ² / Yates 校正 / Fisher 确切概率
  - :func:`verify_chi2_rxc`    R×C 列联表 χ² 与理论频数条件
  - :func:`verify_ranksum`     两组有序等级资料秩和检验 Z（SPSS 默认口径）
  - :func:`verify_paired_t`    配对 t：仅返回不可复算提示，严禁猜算
  - :func:`verify_p_check`     由统计量与自由度反算 P 值并核对一致性
  - :func:`run_stats_batch`    批量执行，单项出错不影响整批

所有判定口径与 ``verify_stats.py`` 一致；在此基础上只增加了输入校验、清晰的
错误信息，以及四格表校正方法导致的“结论反转”标记。
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import numpy as np
from scipy import stats

__all__ = [
    "verify_row_sum",
    "verify_t_ind",
    "verify_anova",
    "verify_chi2_2x2",
    "verify_chi2_rxc",
    "verify_ranksum",
    "verify_paired_t",
    "verify_p_check",
    "run_stats_batch",
]

_MISSING = object()


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def _round_half_up(val: float, decimals: int = 2) -> float:
    """四舍五入（与技能脚本一致，避免二进制浮点的 banker's rounding 偏差）。"""
    q = Decimal(10) ** (-decimals)
    return float(Decimal(str(val)).quantize(q, rounding=ROUND_HALF_UP))


def _clean_num(val: float) -> int | float:
    """整数值的浮点数输出为 int，其余保持 float。"""
    if isinstance(val, (int, np.integer)) and not isinstance(val, bool):
        return int(val)
    try:
        f = float(val)
    except (TypeError, ValueError):
        return val  # type: ignore[return-value]
    if math.isfinite(f) and f.is_integer():
        return int(f)
    return f


def _to_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{name} 必须是数值，收到：{value!r}")
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是数值，收到：{value!r}") from exc
    if not math.isfinite(out):
        raise ValueError(f"{name} 必须是有限数值，收到：{value!r}")
    return out


def _to_int(value: Any, name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{name} 必须是整数，收到：{value!r}")
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是整数，收到：{value!r}") from exc
    if not math.isfinite(num) or abs(num - round(num)) > 1e-9:
        raise ValueError(f"{name} 必须是整数，收到：{value!r}")
    out = int(round(num))
    if minimum is not None and out < minimum:
        raise ValueError(f"{name} 必须不小于 {minimum}，收到：{value!r}")
    return out


def _to_count(value: Any, name: str) -> int:
    """频数：非负整数（允许 10.0 这样的整值浮点数）。"""
    return _to_int(value, name, minimum=0)


def _parse_p_expr(p_expr: Any) -> tuple[str, float] | None:
    """解析报告的 P 值表达式（支持数值、'<0.05'、'＞0.05'、'P=0.032' 等）。"""
    if p_expr is None:
        return None
    if isinstance(p_expr, (int, float, np.integer, np.floating)) and not isinstance(p_expr, bool):
        val = float(p_expr)
        return ("=", val) if math.isfinite(val) else None
    s = str(p_expr).strip()
    if not s:
        return None
    s = (
        s.replace("＜", "<")
        .replace("＞", ">")
        .replace("≤", "<=")
        .replace("≥", ">=")
        .replace("＝", "=")
    )
    s = re.sub(r"^[pP]\s*", "", s).strip()
    m = re.match(r"^(<=|>=|<|>|=)?\s*([0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?)$", s)
    if not m:
        return None
    op = m.group(1) or "="
    val = float(m.group(2))
    if not math.isfinite(val):
        return None
    return (op, val)


def _check_p_consistency(calc_p: float, reported_p: Any) -> dict[str, Any]:
    """核对复算 P 值与稿件报告 P 值是否一致（与技能脚本完全一致的口径）。"""
    if reported_p is None:
        return {"checked": False}
    parsed = _parse_p_expr(reported_p)
    if parsed is None:
        return {"checked": False, "reported_p": reported_p, "error": "无法解析 P 值格式"}
    op, rep_val = parsed
    consistent = False
    note = ""
    if op == "<":
        consistent = calc_p < rep_val
    elif op == "<=":
        consistent = calc_p <= rep_val + 1e-12
    elif op == ">":
        consistent = calc_p > rep_val
    elif op == ">=":
        consistent = calc_p >= rep_val - 1e-12
    elif op == "=":
        if rep_val == 0.0:
            consistent = calc_p < 0.0005
            note = "表内写 P=0.000，按医学期刊惯例对应 P<0.0005（规范应写作 P<0.001）"
        else:
            consistent = abs(calc_p - rep_val) <= 0.005
    return {
        "checked": True,
        "reported_p": reported_p,
        "calc_p": round(float(calc_p), 6),
        "p_consistent": bool(consistent),
        **({"note": note} if note else {}),
    }


def _sig_bucket(p: float) -> str:
    if p < 0.01:
        return "<0.01"
    if p < 0.05:
        return "0.01<=P<0.05"
    return ">=0.05"


def _significance_flip(calc_p: float, reported_p: Any) -> str | None:
    """表内报“有/无统计学意义”而按复算 P 跨过 0.05 时，返回结论反转提示。"""
    parsed = _parse_p_expr(reported_p)
    if parsed is None:
        return None
    op, val = parsed
    if op in ("<", "<=") and val <= 0.05 and calc_p >= 0.05:
        return f"结论反转：表内报 {reported_p}，复算 P={calc_p:.4f} (>=0.05)"
    if op in (">", ">=") and val >= 0.05 and calc_p < 0.05:
        return f"结论反转：表内报 {reported_p}，复算 P={calc_p:.4f} (<0.05)"
    return None


# ---------------------------------------------------------------------------
# 计数资料：行合计 / 百分比 / 总率
# ---------------------------------------------------------------------------


def verify_row_sum(
    counts: Sequence[float] | Mapping[str, float],
    n: float,
    reported_pct: float | Sequence[float] | None = None,
    positive_count: float | None = None,
    *,
    reported_pcts: Sequence[float] | None = None,
    total_indices: Sequence[int] | None = None,
    reported_total_pct: float | None = None,
) -> dict[str, Any]:
    """核验例数合计、逐项百分比（两位小数）及总有效率/总满意度。

    参数
    ----
    counts:
        各分项例数（按分项顺序；也接受 ``{分项名: 例数}`` 映射）。
    n:
        本组样本量，必须大于 0。
    reported_pct:
        表内报告的百分比。可以是一个标量，也可以是逐项百分比列表（等价于
        ``reported_pcts``）。标量的语义按以下优先级判定：

        1. 提供了 ``positive_count`` 时，它是“阳性合计（如满意及以上/有效）”
           对应的总率；
        2. 提供了 ``total_indices`` 时，它是这些分项合计后的总率；
        3. 只有一个分项时，它是该分项的百分比；
        4. 其余情况（多个分项、无其他提示）视为“所有分项合计”的总率。

        多分项逐项核对请使用列表或 ``reported_pcts``。
    positive_count:
        表内“满意及以上/有效/阳性”合计例数。给出后额外核对
        ``positive_count / n`` 是否等于 ``reported_pct``，以及该例数是否不超过
        ``n``；若同时给了 ``total_indices``，还会核对其是否等于这些分项之和。
    reported_pcts:
        与 ``counts`` 对齐的逐项报告百分比列表。
    total_indices:
        计入“总率”的分项下标（0 基），与 ``reported_total_pct`` 配合使用。
    reported_total_pct:
        表内报告的总率。

    返回 ``verdict`` 为 ``MATCH`` / ``MISMATCH``。其中 ``pct_checks``、
    ``total_rate_check`` 与技能脚本 ``run_row_sum`` 的字段保持一致。
    """
    if isinstance(counts, Mapping):
        counts = list(counts.values())
    if not isinstance(counts, (list, tuple, np.ndarray)) or len(counts) == 0:
        raise ValueError("counts 必须是非空数组")
    counts_f = [_to_float(c, f"counts[{i}]") for i, c in enumerate(counts)]
    if any(c < 0 for c in counts_f):
        raise ValueError("counts 不能包含负数")

    n_val = _to_float(n, "n")
    if n_val <= 0:
        raise ValueError("n 必须大于 0")

    sum_counts = sum(counts_f)
    count_sum_match = math.isclose(sum_counts, n_val, rel_tol=0.0, abs_tol=1e-6)

    item_reports: list[float] | None = None
    if reported_pcts is not None:
        if not isinstance(reported_pcts, (list, tuple, np.ndarray)):
            raise ValueError("reported_pcts 必须是数组")
        item_reports = [_to_float(x, f"reported_pcts[{i}]") for i, x in enumerate(reported_pcts)]

    scalar_reported: float | None = None
    if reported_pct is not None:
        if isinstance(reported_pct, (list, tuple, np.ndarray)):
            if item_reports is None:
                item_reports = [_to_float(x, f"reported_pct[{i}]") for i, x in enumerate(reported_pct)]
        else:
            scalar_reported = _to_float(reported_pct, "reported_pct")

    positive_val: float | None = None
    if positive_count is not None:
        positive_val = _to_float(positive_count, "positive_count")
        if positive_val < 0:
            raise ValueError("positive_count 不能为负数")

    total_idx: list[int] | None = None
    if total_indices is not None:
        if not isinstance(total_indices, (list, tuple, np.ndarray)):
            raise ValueError("total_indices 必须是下标数组")
        total_idx = [_to_int(i, f"total_indices[{k}]") for k, i in enumerate(total_indices)]

    reported_total: float | None = None
    if reported_total_pct is not None:
        reported_total = _to_float(reported_total_pct, "reported_total_pct")

    # 标量 reported_pct 的路由（见 docstring）。
    if scalar_reported is not None:
        if positive_val is not None:
            pass  # 作为阳性率 reported_pct 使用
        elif total_idx is not None:
            if reported_total is None:
                reported_total = scalar_reported
        elif len(counts_f) == 1:
            if item_reports is None:
                item_reports = [scalar_reported]
        else:
            if reported_total is None:
                total_idx = list(range(len(counts_f)))
                reported_total = scalar_reported

    pct_checks: list[dict[str, Any]] = []
    pct_all_match = True
    for idx, c in enumerate(counts_f):
        exact = c / n_val * 100.0
        hu = _round_half_up(exact, 2)
        he = round(exact, 2)
        item: dict[str, Any] = {
            "index": idx,
            "count": _clean_num(c),
            "calc_pct_exact": round(exact, 4),
            "calc_pct_2dec": f"{hu:.2f}",
        }
        if item_reports is not None and idx < len(item_reports):
            rep = item_reports[idx]
            match = abs(rep - hu) <= 1e-6 or abs(rep - he) <= 1e-6
            if not match:
                pct_all_match = False
            item["reported_pct"] = rep
            item["match"] = bool(match)
        pct_checks.append(item)

    total_rate_check: dict[str, Any] | None = None
    total_rate_match = True
    sub_count: float | None = None
    if total_idx is not None:
        valid = [i for i in total_idx if 0 <= i < len(counts_f)]
        sub_count = sum(counts_f[i] for i in valid)
        exact_tot = sub_count / n_val * 100.0
        hu_tot = _round_half_up(exact_tot, 2)
        he_tot = round(exact_tot, 2)
        sum_reported_sub_pcts = (
            round(sum(item_reports[i] for i in valid if i < len(item_reports)), 2)
            if item_reports
            else None
        )
        total_rate_check = {
            "indices": total_idx,
            "sub_count": _clean_num(sub_count),
            "calc_total_pct_exact": round(exact_tot, 4),
            "calc_total_pct_2dec": f"{hu_tot:.2f}",
            "sum_of_reported_sub_pcts": sum_reported_sub_pcts,
        }
        if reported_total is not None:
            match_by_count = (
                abs(reported_total - hu_tot) <= 1e-6 or abs(reported_total - he_tot) <= 1e-6
            )
            match_by_sum = (
                sum_reported_sub_pcts is not None
                and abs(reported_total - sum_reported_sub_pcts) <= 0.011
            )
            total_rate_match = bool(match_by_count or match_by_sum)
            total_rate_check["reported_total_pct"] = reported_total
            total_rate_check["match"] = total_rate_match

    positive_rate_check: dict[str, Any] | None = None
    positive_count_ok = True
    if positive_val is not None:
        exact_pos = positive_val / n_val * 100.0
        hu_pos = _round_half_up(exact_pos, 2)
        he_pos = round(exact_pos, 2)
        within_n = positive_val <= n_val + 1e-9
        if not within_n:
            positive_count_ok = False
        positive_rate_check = {
            "positive_count": _clean_num(positive_val),
            "calc_pct_exact": round(exact_pos, 4),
            "calc_pct_2dec": f"{hu_pos:.2f}",
            "within_n": bool(within_n),
        }
        if sub_count is not None:
            match_sub = math.isclose(positive_val, sub_count, rel_tol=0.0, abs_tol=1e-6)
            positive_rate_check["matches_total_count"] = bool(match_sub)
            if not match_sub:
                positive_count_ok = False
        if scalar_reported is not None:
            match_pos = abs(scalar_reported - hu_pos) <= 1e-6 or abs(scalar_reported - he_pos) <= 1e-6
            positive_rate_check["reported_pct"] = scalar_reported
            positive_rate_check["match"] = bool(match_pos)
            if not match_pos:
                positive_count_ok = False

    verdict = (
        "MATCH"
        if (count_sum_match and pct_all_match and total_rate_match and positive_count_ok)
        else "MISMATCH"
    )
    return {
        "task": "row-sum",
        "method": "row_sum",
        "verdict": verdict,
        "n": _clean_num(n_val),
        "sum_counts": _clean_num(sum_counts),
        "count_sum_match": bool(count_sum_match),
        "pct_checks": pct_checks,
        "pct_all_match": bool(pct_all_match),
        "total_rate_check": total_rate_check,
        "positive_rate_check": positive_rate_check,
    }


# ---------------------------------------------------------------------------
# 计量资料：两独立样本 t / ANOVA
# ---------------------------------------------------------------------------


def verify_t_ind(
    n1: int,
    m1: float,
    sd1: float,
    n2: int,
    m2: float,
    sd2: float,
    reported_t: float | None = None,
    reported_p: Any = None,
) -> dict[str, Any]:
    """由两组 n、均数、标准差反算 Student t 与 Welch t。

    判定口径与技能脚本 ``run_ttest`` 一致：若报告 t 与 Student t 之差 <= 0.05
    或落在两位小数舍入边界内，判 ``MATCH``；Student 不符但 Welch 相符判
    ``MATCH_WELCH``；否则 ``MISMATCH``。报告 P 与对应复算 P 不一致时判
    ``P_MISMATCH``；跨过 0.05 临界线时附 ``significance_flip``。
    配对 t 请调用 :func:`verify_paired_t`（不可用本函数反算）。
    """
    n1i = _to_int(n1, "n1", minimum=2)
    n2i = _to_int(n2, "n2", minimum=2)
    m1f = _to_float(m1, "m1")
    m2f = _to_float(m2, "m2")
    sd1f = _to_float(sd1, "sd1")
    sd2f = _to_float(sd2, "sd2")
    if sd1f < 0 or sd2f < 0:
        raise ValueError("样本量需 >=2 且标准差不得为负")

    t_stu, p_stu = stats.ttest_ind_from_stats(m1f, sd1f, n1i, m2f, sd2f, n2i, equal_var=True)
    df_stu = n1i + n2i - 2

    t_wel, p_wel = stats.ttest_ind_from_stats(m1f, sd1f, n1i, m2f, sd2f, n2i, equal_var=False)
    v1 = (sd1f**2) / n1i
    v2 = (sd2f**2) / n2i
    df_denom = (v1**2) / (n1i - 1) + (v2**2) / (n2i - 1)
    # 两组方差均为 0 时 Welch 自由度分母为 0（原脚本此处会 ZeroDivisionError），
    # 这里降级为 nan 并附说明，交由 verdict / 调用方人工判断。
    df_wel = ((v1 + v2) ** 2) / df_denom if df_denom > 0 else float("nan")

    # 估计两位小数舍入引起的 t 值区间（m ± 0.005, sd ± 0.005），与脚本一致。
    t_candidates: list[float] = []
    for dm1 in (-0.005, 0.005):
        for dm2 in (-0.005, 0.005):
            for dsd1 in (-0.005, 0.005):
                for dsd2 in (-0.005, 0.005):
                    s1 = max(1e-6, sd1f + dsd1)
                    s2 = max(1e-6, sd2f + dsd2)
                    tv, _ = stats.ttest_ind_from_stats(
                        m1f + dm1, s1, n1i, m2f + dm2, s2, n2i, equal_var=True
                    )
                    t_candidates.append(abs(float(tv)))
    t_abs_min, t_abs_max = min(t_candidates), max(t_candidates)

    out: dict[str, Any] = {
        "task": "ttest",
        "method": "t_ind",
        "paired": False,
        "student": {
            "t": round(float(t_stu), 4),
            "abs_t": round(abs(float(t_stu)), 4),
            "df": df_stu,
            "p": round(float(p_stu), 6),
        },
        "welch": {
            "t": round(float(t_wel), 4),
            "abs_t": round(abs(float(t_wel)), 4),
            "df": round(float(df_wel), 2),
            "p": round(float(p_wel), 6),
        },
        "rounding_abs_t_range_student": [round(t_abs_min, 4), round(t_abs_max, 4)],
    }
    if sd1f == 0 and sd2f == 0:
        out["note"] = "两组标准差均为 0（方差为 0），t 统计量或自由度无法按常规解释，请人工核对原始数据。"

    verdict = "COMPUTED"
    if reported_t is not None:
        rep_abs = abs(_to_float(reported_t, "reported_t"))
        diff_stu = abs(abs(float(t_stu)) - rep_abs)
        diff_wel = abs(abs(float(t_wel)) - rep_abs)
        in_rounding_stu = (t_abs_min - 1e-6) <= rep_abs <= (t_abs_max + 1e-6)
        match_stu = diff_stu <= 0.05 or in_rounding_stu
        match_wel = diff_wel <= 0.05

        out["reported_t"] = _clean_num(rep_abs)
        out["diff_abs_student"] = round(diff_stu, 4)
        out["diff_abs_welch"] = round(diff_wel, 4)
        out["within_2dec_rounding_bounds"] = bool(in_rounding_stu)

        if match_stu:
            verdict = "MATCH"
        elif match_wel:
            verdict = "MATCH_WELCH"
        else:
            verdict = "MISMATCH"

    if reported_p is not None:
        ref_p = float(p_wel) if verdict == "MATCH_WELCH" else float(p_stu)
        p_check = _check_p_consistency(ref_p, reported_p)
        out["p_check"] = p_check
        if p_check.get("checked") and not p_check.get("p_consistent"):
            if verdict in ("MATCH", "MATCH_WELCH", "COMPUTED"):
                verdict = "P_MISMATCH"
        flip = _significance_flip(ref_p, reported_p)
        if flip:
            out["significance_flip"] = flip

    out["verdict"] = verdict
    return out


def _normalize_anova_group(group: Any, idx: int) -> tuple[int, float, float]:
    if isinstance(group, Mapping):
        n = group.get("n", group.get("count", group.get("size")))
        mean = group.get("mean", group.get("m", group.get("average", group.get("avg"))))
        sd = group.get("sd", group.get("std", group.get("s", group.get("stddev", group.get("stdev")))))
        if n is None or mean is None or sd is None:
            raise ValueError(f"groups[{idx}] 需要同时包含 n、mean、sd")
    elif isinstance(group, (list, tuple, np.ndarray)) and len(group) == 3:
        n, mean, sd = group
    else:
        raise ValueError(f"groups[{idx}] 必须是 {{'n','mean','sd'}} 或 [n, mean, sd]")
    n_i = _to_int(n, f"groups[{idx}].n", minimum=1)
    mean_f = _to_float(mean, f"groups[{idx}].mean")
    sd_f = _to_float(sd, f"groups[{idx}].sd")
    if sd_f < 0:
        raise ValueError(f"groups[{idx}].sd 不得为负")
    return n_i, mean_f, sd_f


def verify_anova(
    groups: Sequence[Any],
    reported_f: float | None = None,
    reported_p: Any = None,
) -> dict[str, Any]:
    """由各组 (n, mean, sd) 反算单因素方差分析 F 值与 P 值。

    ``groups`` 接受 ``[{"n": 30, "mean": 10.0, "sd": 2.0}, ...]``，也兼容
    ``[(30, 10.0, 2.0), ...]``。
    """
    if not isinstance(groups, (list, tuple, np.ndarray)) or len(groups) < 2:
        raise ValueError("ANOVA 至少需要 2 组数据")
    normalized = [_normalize_anova_group(g, i) for i, g in enumerate(groups)]
    total_n = sum(g[0] for g in normalized)
    k = len(normalized)
    df1 = k - 1
    df2 = total_n - k
    if df2 <= 0:
        raise ValueError("ANOVA 各组样本量之和必须大于组数（每组至少 2 例才能估计组内方差）")

    grand_mean = sum(g[0] * g[1] for g in normalized) / total_n
    ssb = sum(g[0] * ((g[1] - grand_mean) ** 2) for g in normalized)
    ssw = sum((g[0] - 1) * (g[2] ** 2) for g in normalized)
    msb = ssb / df1
    msw = ssw / df2
    f_val = msb / msw if msw > 0 else float("inf")
    p_val = float(stats.f.sf(f_val, df1, df2))

    verdict = "COMPUTED"
    out: dict[str, Any] = {
        "task": "anova",
        "method": "anova",
        "k": k,
        "total_n": total_n,
        "df1": df1,
        "df2": df2,
        "F": round(f_val, 4),
        "p": round(p_val, 6),
    }
    if msw <= 0:
        out["note"] = "组内均方为 0（各组标准差均为 0），F 值按 +inf 处理，请人工核对原始数据。"
    if reported_f is not None:
        rep_f = _to_float(reported_f, "reported_f")
        diff = abs(f_val - rep_f)
        out["reported_f"] = _clean_num(rep_f)
        out["diff_f"] = round(diff, 4)
        verdict = "MATCH" if diff <= 0.05 else "MISMATCH"
    if reported_p is not None:
        p_check = _check_p_consistency(p_val, reported_p)
        out["p_check"] = p_check
        if p_check.get("checked") and not p_check.get("p_consistent") and verdict == "MATCH":
            verdict = "P_MISMATCH"
        flip = _significance_flip(p_val, reported_p)
        if flip:
            out["significance_flip"] = flip
    out["verdict"] = verdict
    return out


# ---------------------------------------------------------------------------
# 计数资料：四格表 / R×C 列联表
# ---------------------------------------------------------------------------


def verify_chi2_2x2(
    a: float,
    b: float,
    c: float,
    d: float,
    reported_chi2: float | None = None,
    reported_p: Any = None,
) -> dict[str, Any]:
    """四格表 Pearson χ²、Yates 连续性校正 χ²、Fisher 确切概率及方法合规判定。

    方法选择与技能脚本一致：
      - N≥40 且 Tmin≥5：Pearson χ²；
      - N≥40 且 1≤Tmin<5：Yates 连续性校正 χ²；
      - N<40 或 Tmin<1：Fisher 确切概率法。

    若表内报未校正 Pearson χ² 而实际应使用 Yates（或 N<40/Tmin<1 应改用
    Fisher），判 ``METHOD_INAPPROPRIATE``；校正方法使 P 跨越 0.05 时附
    ``significance_flip``。
    """
    cells_int = [_to_count(v, name) for v, name in ((a, "a"), (b, "b"), (c, "c"), (d, "d"))]
    table = np.array([[cells_int[0], cells_int[1]], [cells_int[2], cells_int[3]]], dtype=np.int64)
    total_n = int(table.sum())
    if total_n <= 0:
        raise ValueError("四格表总例数必须大于 0")
    row_sums = table.sum(axis=1)
    col_sums = table.sum(axis=0)
    if np.any(row_sums == 0) or np.any(col_sums == 0):
        raise ValueError("四格表存在合计为 0 的行或列，无法计算 χ²（请核对频数）")

    try:
        chi2_p, p_p, dof, expected = stats.chi2_contingency(table, correction=False)
        chi2_y, p_y, _, _ = stats.chi2_contingency(table, correction=True)
        _, p_fisher = stats.fisher_exact(table, alternative="two-sided")
    except ValueError as exc:
        raise ValueError(f"四格表 χ² 计算失败：{exc}") from exc
    t_min = float(expected.min())

    if total_n < 40 or t_min < 1.0:
        recommended = "fisher_exact"
        rec_reason = f"N={total_n}, Tmin={t_min:.4f}（满足 N<40 或 Tmin<1），须使用 Fisher 确切概率法"
    elif t_min < 5.0:
        recommended = "yates_corrected"
        rec_reason = f"N={total_n}≥40 且 1≤Tmin={t_min:.4f}<5，须使用 Yates 连续性校正 χ²"
    else:
        recommended = "pearson"
        rec_reason = f"N={total_n}≥40 且 Tmin={t_min:.4f}≥5，适用 Pearson χ²"

    target_p = (
        float(p_fisher)
        if recommended == "fisher_exact"
        else (float(p_y) if recommended == "yates_corrected" else float(p_p))
    )

    out: dict[str, Any] = {
        "task": "chi2-2x2",
        "method": "chi2_2x2",
        "N": total_n,
        "T_min": round(t_min, 4),
        "expected": [[round(float(x), 4) for x in row] for row in expected],
        "pearson": {"chi2": round(float(chi2_p), 4), "df": int(dof), "p": round(float(p_p), 6)},
        "yates_corrected": {
            "chi2": round(float(chi2_y), 4),
            "df": int(dof),
            "p": round(float(p_y), 6),
        },
        "fisher_exact": {"p": round(float(p_fisher), 6)},
        "recommended_method": recommended,
        "recommended_p": round(target_p, 6),
        "recommendation_reason": rec_reason,
    }

    verdict = "COMPUTED"
    if reported_chi2 is not None:
        rep_chi2 = _to_float(reported_chi2, "reported_chi2")
        out["reported_chi2"] = _clean_num(rep_chi2)
        match_pearson = abs(float(chi2_p) - rep_chi2) <= 0.05
        match_yates = abs(float(chi2_y) - rep_chi2) <= 0.05
        if recommended == "pearson":
            verdict = "MATCH" if match_pearson else "MISMATCH"
        elif recommended == "yates_corrected":
            if match_yates:
                verdict = "MATCH_YATES"
            elif match_pearson:
                verdict = "METHOD_INAPPROPRIATE"
                out["method_error_detail"] = "Tmin<5 却使用了未校正 Pearson χ²，应改用连续性校正 χ²"
            else:
                verdict = "MISMATCH"
        else:  # fisher_exact
            verdict = "METHOD_INAPPROPRIATE"
            out["method_error_detail"] = "N<40 或 Tmin<1，不应报告 χ²，须直接给出 Fisher 确切概率 P 值"

        # 未校正/不适用的卡方方法是否改变了 0.05 显著性结论
        if recommended == "yates_corrected" and match_pearson and not match_yates:
            pearson_sig = float(p_p) < 0.05
            yates_sig = float(p_y) < 0.05
            if pearson_sig != yates_sig:
                out["significance_flip"] = (
                    f"方法校正后结论反转：未校正 Pearson χ²={float(chi2_p):.4f}、P={float(p_p):.4f}"
                    f"（{'<0.05' if pearson_sig else '>=0.05'}），"
                    f"Yates 校正 χ²={float(chi2_y):.4f}、P={float(p_y):.4f}"
                    f"（{'<0.05' if yates_sig else '>=0.05'}）"
                )
        elif recommended == "fisher_exact":
            pearson_sig = float(p_p) < 0.05
            fisher_sig = float(p_fisher) < 0.05
            if pearson_sig != fisher_sig:
                out["significance_flip"] = (
                    f"方法校正后结论反转：Pearson χ²={float(chi2_p):.4f}、P={float(p_p):.4f}"
                    f"（{'<0.05' if pearson_sig else '>=0.05'}），"
                    f"Fisher 确切概率 P={float(p_fisher):.4f}"
                    f"（{'<0.05' if fisher_sig else '>=0.05'}）"
                )
    elif reported_p is not None and recommended == "fisher_exact":
        p_check = _check_p_consistency(float(p_fisher), reported_p)
        out["p_check"] = p_check
        verdict = "MATCH" if p_check.get("p_consistent", True) else "P_MISMATCH"

    if reported_p is not None and "p_check" not in out:
        p_check = _check_p_consistency(target_p, reported_p)
        out["p_check"] = p_check
        if (
            p_check.get("checked")
            and not p_check.get("p_consistent")
            and verdict in ("MATCH", "MATCH_YATES", "COMPUTED")
        ):
            verdict = "P_MISMATCH"

    if reported_p is not None:
        flip = _significance_flip(target_p, reported_p)
        if flip and "significance_flip" not in out:
            out["significance_flip"] = flip

    out["verdict"] = verdict
    return out


def verify_chi2_rxc(
    table: Sequence[Sequence[float]],
    reported_chi2: float | None = None,
    reported_p: Any = None,
) -> dict[str, Any]:
    """R×C 列联表 Pearson χ² 及理论频数条件核验（R≥2、C≥2）。"""
    if not isinstance(table, (list, tuple, np.ndarray)) or len(table) < 2:
        raise ValueError("R×C 列联表至少需 2 行 2 列")
    rows: list[list[int]] = []
    for r_idx, row in enumerate(table):
        if not isinstance(row, (list, tuple, np.ndarray)) or len(row) < 2:
            raise ValueError("R×C 列联表至少需 2 行 2 列")
        rows.append([_to_count(v, f"table[{r_idx}][{c_idx}]") for c_idx, v in enumerate(row)])
    width = len(rows[0])
    if any(len(row) != width for row in rows):
        raise ValueError("R×C 列联表每行列数必须一致")
    arr = np.array(rows, dtype=np.int64)
    if int(arr.sum()) <= 0:
        raise ValueError("R×C 列联表总例数必须大于 0")
    if np.any(arr.sum(axis=1) == 0) or np.any(arr.sum(axis=0) == 0):
        raise ValueError("R×C 列联表存在合计为 0 的行或列，无法计算 χ²（请核对频数）")

    try:
        chi2_val, p_val, dof, expected = stats.chi2_contingency(arr, correction=False)
    except ValueError as exc:
        raise ValueError(f"R×C 列联表 χ² 计算失败：{exc}") from exc
    total_n = int(arr.sum())
    t_min = float(expected.min())
    lt5_count = int((expected < 5.0).sum())
    total_cells = int(expected.size)
    lt5_pct = lt5_count / total_cells * 100.0

    warnings: list[str] = []
    if t_min < 1.0:
        warnings.append(
            f"最小理论频数 Tmin={t_min:.4f}＜1，不宜直接用 Pearson χ²，需改用 Fisher 确切概率或合并分组"
        )
    elif lt5_pct > 20.0:
        warnings.append(
            f"理论频数＜5 的格子占比 {lt5_pct:.1f}%（＞20%），建议改用 Fisher 确切概率或合理合并分组"
        )

    verdict = "COMPUTED"
    out: dict[str, Any] = {
        "task": "chi2-rc",
        "method": "chi2_rxc",
        "shape": list(arr.shape),
        "N": total_n,
        "df": int(dof),
        "T_min": round(t_min, 4),
        "cells_lt_5": lt5_count,
        "cells_lt_5_pct": round(lt5_pct, 2),
        "chi2": round(float(chi2_val), 4),
        "p": round(float(p_val), 6),
        "warnings": warnings,
    }
    if reported_chi2 is not None:
        rep_chi2 = _to_float(reported_chi2, "reported_chi2")
        diff = abs(float(chi2_val) - rep_chi2)
        out["reported_chi2"] = _clean_num(rep_chi2)
        out["diff_chi2"] = round(diff, 4)
        verdict = "MATCH" if diff <= 0.05 else "MISMATCH"
    if reported_p is not None:
        p_check = _check_p_consistency(float(p_val), reported_p)
        out["p_check"] = p_check
        if p_check.get("checked") and not p_check.get("p_consistent") and verdict == "MATCH":
            verdict = "P_MISMATCH"
        flip = _significance_flip(float(p_val), reported_p)
        if flip:
            out["significance_flip"] = flip
    if warnings and verdict == "MATCH":
        verdict = "METHOD_WARNING"
    out["verdict"] = verdict
    return out


# ---------------------------------------------------------------------------
# 有序等级资料：秩和检验（SPSS 默认口径）
# ---------------------------------------------------------------------------


def verify_ranksum(
    g1: Sequence[float] | None = None,
    g2: Sequence[float] | None = None,
    reported_z: float | None = None,
    reported_p: Any = None,
    *,
    row1: Sequence[int] | None = None,
    row2: Sequence[int] | None = None,
    frequencies: bool | None = None,
) -> dict[str, Any]:
    """两组有序等级资料 Mann-Whitney U / Wilcoxon 秩和检验 Z。

    两种输入方式（计算结果口径一致）：
      - **原始观测值**（默认）：``verify_ranksum(g1, g2)``，例如
        ``g1=[1, 1, 1, 2, 3]``（等级值或分数）。
      - **各等级频数**：``verify_ranksum(row1=[18, 12, 2], row2=[10, 14, 8])``，
        或 ``verify_ranksum([18, 12, 2], [10, 14, 8], frequencies=True)``；
        第 i 个元素是“等级 i”的例数。

    按 SPSS 默认口径（同秩校正、不作连续性校正）计算 ``spss_default`` 的 Z 与 P，
    同时输出带连续性校正的参考值 ``continuity_corrected_ref``（与技能脚本
    ``run_ranksum`` 的字段一致）。
    """
    use_freq = False
    if row1 is not None or row2 is not None:
        if row1 is None or row2 is None:
            raise ValueError("row1 与 row2 必须同时提供")
        seq_a, seq_b = row1, row2
        use_freq = True
    else:
        if g1 is None or g2 is None:
            raise ValueError("必须提供 g1/g2（原始观测值）或 row1/row2（各等级频数）")
        seq_a, seq_b = g1, g2
        if frequencies:
            use_freq = True
    if not isinstance(seq_a, (list, tuple, np.ndarray)) or not isinstance(seq_b, (list, tuple, np.ndarray)):
        raise ValueError("两组数据必须是数值数组")
    a_list = list(seq_a)
    b_list = list(seq_b)

    if use_freq:
        if len(a_list) != len(b_list) or len(a_list) < 2:
            raise ValueError("两组等级频数列表长度须一致且不少于 2 档")
        row1_int = [_to_count(c, f"row1[{i}]") for i, c in enumerate(a_list)]
        row2_int = [_to_count(c, f"row2[{i}]") for i, c in enumerate(b_list)]
        x1 = np.repeat(np.arange(len(row1_int), dtype=float), row1_int)
        x2 = np.repeat(np.arange(len(row2_int), dtype=float), row2_int)
        n1, n2 = int(x1.size), int(x2.size)
        if n1 == 0 or n2 == 0:
            raise ValueError("任一组总例数不得为 0")
        tie_sum = sum((c1 + c2) ** 3 - (c1 + c2) for c1, c2 in zip(row1_int, row2_int))
        input_mode = "frequencies"
    else:
        x1 = np.asarray([_to_float(v, f"g1[{i}]") for i, v in enumerate(a_list)], dtype=float)
        x2 = np.asarray([_to_float(v, f"g2[{i}]") for i, v in enumerate(b_list)], dtype=float)
        n1, n2 = int(x1.size), int(x2.size)
        if n1 == 0 or n2 == 0:
            raise ValueError("任一组总例数不得为 0")
        combined = np.concatenate([x1, x2])
        _, tie_counts = np.unique(combined, return_counts=True)
        tie_sum = sum(int(t) ** 3 - int(t) for t in tie_counts)
        input_mode = "raw"

    try:
        u1, p_spss = stats.mannwhitneyu(x1, x2, method="asymptotic", use_continuity=False)
        _, p_cc = stats.mannwhitneyu(x1, x2, method="asymptotic", use_continuity=True)
    except ValueError as exc:
        raise ValueError(f"秩和检验计算失败：{exc}") from exc

    total_n = n1 + n2
    mu_u = n1 * n2 / 2.0
    var_u = (n1 * n2 / 12.0) * (
        total_n + 1.0 - tie_sum / (total_n * (total_n - 1.0))
    ) if total_n > 1 else 0.0
    sigma_u = math.sqrt(max(0.0, var_u))
    z_spss = (float(u1) - mu_u) / sigma_u if sigma_u > 0 else 0.0
    if sigma_u > 0:
        diff_u = float(u1) - mu_u
        if diff_u > 0:
            z_cc = max(0.0, diff_u - 0.5) / sigma_u
        elif diff_u < 0:
            z_cc = min(0.0, diff_u + 0.5) / sigma_u
        else:
            z_cc = 0.0
    else:
        z_cc = 0.0

    out: dict[str, Any] = {
        "task": "ranksum",
        "method": "ranksum",
        "input_mode": input_mode,
        "n1": n1,
        "n2": n2,
        "U": round(float(u1), 4),
        "Z": round(z_spss, 4),
        "abs_Z": round(abs(z_spss), 4),
        "p": round(float(p_spss), 6),
        "spss_default": {
            "Z": round(z_spss, 4),
            "abs_Z": round(abs(z_spss), 4),
            "p": round(float(p_spss), 6),
        },
        "continuity_corrected_ref": {
            "Z": round(z_cc, 4),
            "abs_Z": round(abs(z_cc), 4),
            "p": round(float(p_cc), 6),
        },
    }

    verdict = "COMPUTED"
    if reported_z is not None:
        rep_z = _to_float(reported_z, "reported_z")
        rep_abs = abs(rep_z)
        diff_spss = abs(abs(z_spss) - rep_abs)
        diff_cc = abs(abs(z_cc) - rep_abs)
        out["reported_z"] = _clean_num(rep_z)
        out["diff_abs_spss"] = round(diff_spss, 4)
        out["diff_abs_cc"] = round(diff_cc, 4)
        if diff_spss <= 0.05:
            verdict = "MATCH"
        elif diff_cc <= 0.05:
            verdict = "MATCH_CC"
        else:
            verdict = "MISMATCH"

    if reported_p is not None:
        ref_p = float(p_cc) if verdict == "MATCH_CC" else float(p_spss)
        p_check = _check_p_consistency(ref_p, reported_p)
        out["p_check"] = p_check
        if (
            p_check.get("checked")
            and not p_check.get("p_consistent")
            and verdict in ("MATCH", "MATCH_CC", "COMPUTED")
        ):
            verdict = "P_MISMATCH"
        flip = _significance_flip(ref_p, reported_p)
        if flip:
            out["significance_flip"] = flip

    out["verdict"] = verdict
    return out


# ---------------------------------------------------------------------------
# 配对 t：不可复算
# ---------------------------------------------------------------------------


def verify_paired_t(**kwargs: Any) -> dict[str, Any]:
    """配对 t 检验：仅凭两组均值与标准差不可复算，永远返回不可复算提示。"""
    return {
        "status": "CANNOT_RECOMPUTE_PAIRED",
        "note": "仅凭组均值与标准差无法复算配对t检验（缺少差值标准差Sd或配对相关系数r），请勿猜算。",
    }


# ---------------------------------------------------------------------------
# P 值一致性校验
# ---------------------------------------------------------------------------


def verify_p_check(
    stat_type: str,
    value: float,
    df: float | None = None,
    df2: float | None = None,
    reported_p: Any = None,
) -> dict[str, Any]:
    """根据统计量与自由度反算理论 P 值并校验一致性。"""
    st = str(stat_type).strip().lower()
    val = _to_float(value, "value")
    if st == "t":
        if df is None:
            raise ValueError("t 检验必须提供正的 df")
        df_v = _to_float(df, "df")
        if df_v <= 0:
            raise ValueError("t 检验必须提供正的 df")
        p_val = float(2.0 * stats.t.sf(abs(val), df_v))
    elif st == "z":
        df_v = None if df is None else _to_float(df, "df")
        p_val = float(2.0 * stats.norm.sf(abs(val)))
    elif st in ("chi2", "chi_square", "χ2", "χ²"):
        st = "chi2"
        if df is None:
            raise ValueError("chi2 检验必须提供正的 df")
        df_v = _to_float(df, "df")
        if df_v <= 0:
            raise ValueError("chi2 检验必须提供正的 df")
        p_val = float(stats.chi2.sf(val, df_v))
    elif st == "f":
        if df is None or df2 is None:
            raise ValueError("F 检验必须提供正的 df 和 df2")
        df_v = _to_float(df, "df")
        df2_v = _to_float(df2, "df2")
        if df_v <= 0 or df2_v <= 0:
            raise ValueError("F 检验必须提供正的 df 和 df2")
        p_val = float(stats.f.sf(val, df_v, df2_v))
    else:
        raise ValueError(f"不支持的统计量类型：{stat_type}")

    p_check = _check_p_consistency(p_val, reported_p)
    verdict = "COMPUTED"
    if p_check.get("checked"):
        verdict = "MATCH" if p_check.get("p_consistent") else "P_MISMATCH"
    return {
        "task": "p-check",
        "method": "p_check",
        "stat_type": st,
        "value": _clean_num(val),
        "df": None if df is None else _clean_num(float(df)),
        "df2": None if df2 is None else _clean_num(float(df2)),
        "calc_p": round(p_val, 6),
        "p_check": p_check,
        "verdict": verdict,
    }


# ---------------------------------------------------------------------------
# 批量调度（按 task["method"]）
# ---------------------------------------------------------------------------


_METHOD_ALIASES: dict[str, str] = {}


def _register_method(canonical: str, *aliases: str) -> None:
    for alias in aliases:
        _METHOD_ALIASES[alias] = canonical


_register_method(
    "row_sum",
    "row_sum", "rowsum", "row_sum_check", "row", "sum", "rows", "counts_row",
    "row_sum_percent", "row_sum_percentage",
    "行合计", "行合计与百分比", "计数行合计",
)
_register_method(
    "t_ind",
    "t_ind", "tind", "ttest", "t_test", "ttest_ind", "t_test_ind", "t_independent",
    "independent_t", "independent_t_test", "two_sample_t_test", "student_t_test",
    "welch_t_test", "student_t", "welch_t", "ttest_independent", "ind_t_test",
    "verify_t_ind", "verify_ttest",
    "两独立样本t检验", "独立样本t检验", "t检验",
)
_register_method(
    "paired_t",
    "paired_t", "paired_t_test", "paired_ttest", "paired", "pairedtest",
    "verify_paired_t", "配对t检验",
)
_register_method(
    "anova",
    "anova", "one_way_anova", "oneway_anova", "anova_one_way", "f_test", "f_test_anova",
    "verify_anova", "方差分析", "单因素方差分析",
)
_register_method(
    "chi2_2x2",
    "chi2_2x2", "chi2_2_x_2", "chi2x2", "chi2", "chi_square_2x2", "chisq_2x2",
    "chi2_2x2_test", "chi_square_2x2_test", "chi_square_2_by_2", "chisquare_2x2",
    "chi2_fourfold", "fourfold", "four_fold", "2x2_chi2", "chi2_2by2",
    "chi2_2_by_2", "verify_chi2_2x2", "四格表卡方", "四格表χ2", "四格表χ²",
)
_register_method(
    "chi2_rxc",
    "chi2_rxc", "chi2_rx_c", "chi2_rc", "chi2_r_x_c", "rxc", "r_x_c", "chi2_table",
    "chi_square", "chisquare", "chi_square_test", "chi2_contingency", "contingency",
    "chi_square_rxc", "chi2_rxc_test",
    "r×c", "rxc卡方", "r×c卡方", "列联表卡方",
)
_register_method(
    "ranksum",
    "ranksum", "rank_sum", "rank_sum_test", "rank_sum_test_z", "ranksum_test",
    "mann_whitney", "mannwhitney", "mann_whitney_u", "mann_whitney_u_test",
    "mannwhitneyu", "mwu", "wilcoxon_rank_sum", "wilcoxon", "wilcoxon_mann_whitney",
    "two_sample_rank_sum", "verify_ranksum",
    "秩和检验", "秩和", "曼惠特尼",
)
_register_method(
    "p_check",
    "p_check", "pcheck", "p_value_check", "check_p", "pvalue_check", "p_value",
    "verify_p_check", "p值校验", "p值一致性",
)

_META_KEYS = {
    "method", "task", "type", "id", "location", "params", "arguments", "args", "input",
    "label", "title", "description", "reason", "note", "source", "stage", "finding_id",
    "evidence", "action", "tool", "target", "target_id", "anchor_text", "category",
}


def _normalize_method(raw_method: Any) -> str:
    key = str(raw_method or "").strip().lower().replace("-", "_").replace(" ", "_")
    if key.startswith("verify_"):
        key = key[len("verify_"):]
    return _METHOD_ALIASES.get(key, "")


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or "").strip().lower() in {"true", "1", "yes", "y", "paired", "是", "配对"}


def _task_params(task: Mapping[str, Any]) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    for container_key in ("params", "arguments", "args", "input"):
        nested = task.get(container_key)
        if isinstance(nested, Mapping):
            raw.update(nested)
    for key, value in task.items():
        if key in _META_KEYS:
            continue
        raw.setdefault(key, value)
    return raw


def _pick(raw: Mapping[str, Any], *names: str, default: Any = _MISSING) -> Any:
    for name in names:
        if name in raw and raw[name] is not None:
            return raw[name]
    return default


def _req(raw: Mapping[str, Any], *names: str) -> Any:
    value = _pick(raw, *names)
    if value is _MISSING:
        raise ValueError(f"缺少参数 {names[0]}")
    return value


def _maybe_number_list(value: Any) -> Any:
    """把 "18,15,0"（含中文逗号）这类字符串转成列表，其余原样返回。"""
    if isinstance(value, str):
        text = value.strip().replace("，", ",")
        if not text:
            return []
        return [part.strip() for part in text.split(",") if part.strip()]
    return value


def _attach_reported(kwargs: dict[str, Any], raw: Mapping[str, Any], canonical: str) -> None:
    """把 reported_* 参数（含常见别名）附加到调用参数上。"""
    if canonical in ("row_sum",):
        return  # row_sum 单独处理
    stat_aliases = {
        "t_ind": ("reported_t", "t", "t_value", "statistic"),
        "anova": ("reported_f", "f", "f_value", "statistic"),
        "chi2_2x2": ("reported_chi2", "chi2", "chi_square", "chi2_value", "x2", "c2", "statistic"),
        "chi2_rxc": ("reported_chi2", "chi2", "chi_square", "chi2_value", "x2", "c2", "statistic"),
        "ranksum": ("reported_z", "z", "Z", "z_value", "statistic"),
    }
    p_aliases = ("reported_p", "p", "p_value", "pvalue")
    names = stat_aliases.get(canonical)
    if names:
        value = _pick(raw, *names)
        if value is not _MISSING:
            kwargs[names[0]] = value
    value = _pick(raw, *p_aliases)
    if value is not _MISSING:
        kwargs["reported_p"] = value


def _build_call(canonical: str, raw: Mapping[str, Any]) -> tuple[Any, dict[str, Any], str]:
    if canonical == "row_sum":
        counts = _req(raw, "counts", "values", "items", "item_counts", "frequencies", "data")
        counts = _maybe_number_list(counts)
        if isinstance(counts, Mapping):
            counts = list(counts.values())
        kwargs: dict[str, Any] = {
            "counts": counts,
            "n": _req(raw, "n", "total", "total_n", "sample_size"),
        }
        reported_pcts = _pick(raw, "reported_pcts", "reported_percentages", "reported_pct_list", "pcts")
        reported_pct = _pick(
            raw, "reported_pct", "reported_percentage", "reported_rate", "percentage", "pct"
        )
        if reported_pcts is not _MISSING:
            kwargs["reported_pcts"] = reported_pcts
        if reported_pct is not _MISSING:
            if isinstance(reported_pct, (list, tuple)) and "reported_pcts" not in kwargs:
                kwargs["reported_pcts"] = reported_pct
            else:
                kwargs["reported_pct"] = reported_pct
        for key, aliases in (
            ("positive_count", ("positive_count", "positive_n", "total_positive_count", "positive_numerator")),
            ("total_indices", ("total_indices", "positive_indices", "total_index")),
            (
                "reported_total_pct",
                ("reported_total_pct", "reported_total_rate", "reported_total_percentage", "total_reported_pct"),
            ),
        ):
            value = _pick(raw, *aliases)
            if value is not _MISSING:
                kwargs[key] = value
        return verify_row_sum, kwargs, "row_sum"

    if canonical == "t_ind":
        if _truthy(_pick(raw, "paired", "is_paired", default=False)):
            return verify_paired_t, {}, "paired_t"
        kwargs = {
            "n1": _req(raw, "n1", "n_1", "group1_n"),
            "m1": _req(raw, "m1", "mean1", "mean_1", "group1_mean"),
            "sd1": _req(raw, "sd1", "std1", "sd_1", "group1_sd", "s1"),
            "n2": _req(raw, "n2", "n_2", "group2_n"),
            "m2": _req(raw, "m2", "mean2", "mean_2", "group2_mean"),
            "sd2": _req(raw, "sd2", "std2", "sd_2", "group2_sd", "s2"),
        }
        _attach_reported(kwargs, raw, canonical)
        return verify_t_ind, kwargs, "t_ind"

    if canonical == "paired_t":
        return verify_paired_t, {}, "paired_t"

    if canonical == "anova":
        groups = _req(raw, "groups", "group_stats", "data")
        if isinstance(groups, Mapping):
            groups = list(groups.values())
        kwargs = {"groups": groups}
        _attach_reported(kwargs, raw, canonical)
        return verify_anova, kwargs, "anova"

    if canonical == "chi2_2x2":
        cells = _pick(raw, "cells", "counts", "data", "values")
        if cells is not _MISSING:
            cells = _maybe_number_list(cells)
            if isinstance(cells, Mapping):
                cells = [cells.get("a"), cells.get("b"), cells.get("c"), cells.get("d")]
            if not isinstance(cells, (list, tuple, np.ndarray)) or len(cells) != 4:
                raise ValueError("chi2_2x2 的 cells 必须是 [a,b,c,d] 四个频数")
            a, b, c, d = cells
        else:
            a = _req(raw, "a", "cell_a")
            b = _req(raw, "b", "cell_b")
            c = _req(raw, "c", "cell_c")
            d = _req(raw, "d", "cell_d")
        kwargs = {"a": a, "b": b, "c": c, "d": d}
        _attach_reported(kwargs, raw, canonical)
        return verify_chi2_2x2, kwargs, "chi2_2x2"

    if canonical == "chi2_rxc":
        table = _req(raw, "table", "matrix", "data", "rows", "contingency_table")
        if isinstance(table, str):
            # 兼容 "15,10,5;5,12,13" 的矩阵写法
            table = [
                _maybe_number_list(row)
                for row in table.replace("；", ";").split(";")
                if row.strip()
            ]
        kwargs = {"table": table}
        _attach_reported(kwargs, raw, canonical)
        return verify_chi2_rxc, kwargs, "chi2_rxc"

    if canonical == "ranksum":
        row1 = _maybe_number_list(_pick(raw, "row1", "freq1", "frequency1", "frequencies1"))
        row2 = _maybe_number_list(_pick(raw, "row2", "freq2", "frequency2", "frequencies2"))
        g1 = _maybe_number_list(_pick(raw, "g1", "group1", "samples1", "values1"))
        g2 = _maybe_number_list(_pick(raw, "g2", "group2", "samples2", "values2"))
        freq_flag = _truthy(_pick(raw, "frequencies", "frequency_mode", "is_frequencies", default=False))
        mode = str(_pick(raw, "input_mode", "mode", "kind", default="") or "").strip().lower()
        if mode in {"frequencies", "frequency", "freq", "counts", "频数"}:
            freq_flag = True
        elif mode in {"raw", "samples", "values", "观测值", "原始值"}:
            freq_flag = False
        kwargs = {}
        if row1 is not _MISSING or row2 is not _MISSING:
            if row1 is _MISSING or row2 is _MISSING:
                raise ValueError("ranksum 的 row1 与 row2 必须同时提供")
            kwargs["row1"] = row1
            kwargs["row2"] = row2
        else:
            if g1 is _MISSING or g2 is _MISSING:
                raise ValueError("ranksum 缺少 g1/g2（原始观测值）或 row1/row2（各等级频数）")
            kwargs["g1"] = g1
            kwargs["g2"] = g2
            if freq_flag:
                kwargs["frequencies"] = True
        _attach_reported(kwargs, raw, canonical)
        return verify_ranksum, kwargs, "ranksum"

    if canonical == "p_check":
        kwargs = {
            "stat_type": _req(raw, "stat_type", "stat", "statistic_type", "test_type"),
            "value": _req(raw, "value", "stat_value", "statistic"),
        }
        df = _pick(raw, "df", "df1", "degrees_of_freedom")
        df2 = _pick(raw, "df2", "df_2")
        if df is not _MISSING:
            kwargs["df"] = df
        if df2 is not _MISSING:
            kwargs["df2"] = df2
        reported_p = _pick(raw, "reported_p", "p", "p_value", "pvalue")
        if reported_p is not _MISSING:
            kwargs["reported_p"] = reported_p
        return verify_p_check, kwargs, "p_check"

    raise ValueError(f"未知的统计任务类型：{canonical!r}")


def run_stats_batch(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """批量执行统计核验任务（按 ``task["method"]`` 分派）。

    任务形如::

        {"id": "S1", "location": "表1 对照组", "method": "row_sum",
         "counts": [18, 15, 0], "n": 32, "positive_count": 32, "reported_pct": 93.75}

    参数既可平铺在任务对象上，也可放在 ``params`` 子对象里；``method`` 同时兼容
    技能脚本的 ``row-sum`` / ``ttest`` / ``chi2-2x2`` / ``chi2-rc`` / ``ranksum`` /
    ``p-check`` 等写法。

    单项任务参数非法、方法未知或计算失败时，只在该项返回
    ``{"status": "ERROR", "verdict": "ERROR", "error": ...}``，不会中断整批；
    任务中的 ``id`` 与 ``location`` （若存在）原样保留在结果中。
    """
    if tasks is None:
        return []
    if isinstance(tasks, Mapping):
        tasks = [tasks]  # type: ignore[list-item]
    if not isinstance(tasks, (list, tuple)):
        raise TypeError("tasks 必须是统计任务对象数组")

    results: list[dict[str, Any]] = []
    for index, task in enumerate(tasks):
        base: dict[str, Any] = {"method": ""}
        if isinstance(task, Mapping):
            if "id" in task:
                base["id"] = task["id"]
            if "location" in task:
                base["location"] = task["location"]
            # 也兼容放在 params 子对象里的 id / location
            nested = task.get("params")
            if isinstance(nested, Mapping):
                if "id" not in base and nested.get("id") is not None:
                    base["id"] = nested["id"]
                if "location" not in base and nested.get("location") is not None:
                    base["location"] = nested["location"]
            raw_method = task.get("method") or task.get("task") or task.get("tool") or task.get("action")
            base["method"] = str(raw_method) if raw_method is not None else ""
        try:
            if not isinstance(task, Mapping):
                raise ValueError(f"第 {index + 1} 个统计任务不是 JSON 对象")
            raw_method = task.get("method") or task.get("task") or task.get("tool") or task.get("action")
            canonical = _normalize_method(raw_method)
            if not canonical:
                raise ValueError(f"未知的统计任务类型：{raw_method!r}")
            raw = _task_params(task)
            func, kwargs, actual_method = _build_call(canonical, raw)
            res = func(**kwargs)
            if not isinstance(res, dict):
                res = {"result": res}
            entry = dict(base)
            entry.update(res)
            entry["method"] = actual_method
            if actual_method == "paired_t":
                entry.setdefault("status", "CANNOT_RECOMPUTE_PAIRED")
                entry.setdefault("verdict", "CANNOT_RECOMPUTE_PAIRED")
            results.append(entry)
        except Exception as exc:  # noqa: BLE001 - 单项异常不得拖垮整批
            entry = dict(base)
            entry.update(
                {
                    "status": "ERROR",
                    "verdict": "ERROR",
                    "error": f"{type(exc).__name__}: {exc}",
                    "error_type": type(exc).__name__,
                }
            )
            results.append(entry)
    return results
