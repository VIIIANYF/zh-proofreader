"""``zhproof.review`` 测试：统计复算库 / 护理审稿 Agent 三阶段集成。

覆盖：
  - stats_verifier：行合计、Student/Welch t、ANOVA、四格表（Pearson/Yates/Fisher 与
    方法反转）、R×C、SPSS 秩和 Z、配对 t、P 值校验、批量容错；
  - load_nursing_skill_docs：配置目录 / 环境变量 / home 默认目录 / ~/.dsh 扫描 /
    内置兜底；
  - NursingReviewAgent.review：WPS 实时块与带修订 .docx 两条提取路径，
    Stage 1 规划 → Stage 2 确定性统计+检索门禁 → Stage 3 结构化只读批注。
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from zhproof.review import NursingReviewAgent, load_nursing_skill_docs, run_stats_batch
from zhproof.review import nursing_agent as na
from zhproof.review import stats_verifier as sv


# ===========================================================================
# 统计复算库
# ===========================================================================


class TestRowSum:
    def test_mismatch_18_plus_15_plus_0_is_33_not_32(self):
        res = sv.verify_row_sum([18, 15, 0], 32, reported_pct=93.75, positive_count=32)
        assert res["verdict"] == "MISMATCH"
        assert res["sum_counts"] == 33
        assert res["count_sum_match"] is False
        assert [item["calc_pct_2dec"] for item in res["pct_checks"]] == ["56.25", "46.88", "0.00"]
        # 32/32 = 100.00% ≠ 表内 93.75%
        assert res["positive_rate_check"]["calc_pct_2dec"] == "100.00"
        assert res["positive_rate_check"]["reported_pct"] == 93.75
        assert res["positive_rate_check"]["match"] is False
        assert res["n"] == 32

    def test_match_with_item_percentages_and_total_rate(self):
        res = sv.verify_row_sum(
            [18, 12, 2],
            32,
            reported_pct=[56.25, 37.50, 6.25],
            total_indices=[0, 1],
            reported_total_pct=93.75,
        )
        assert res["verdict"] == "MATCH"
        assert res["count_sum_match"] is True
        assert res["total_rate_check"]["sub_count"] == 30
        assert res["total_rate_check"]["calc_total_pct_2dec"] == "93.75"
        assert res["total_rate_check"]["match"] is True
        assert all(item["match"] for item in res["pct_checks"])

    def test_positive_count_semantics(self):
        ok = sv.verify_row_sum([18, 12, 2], 32, reported_pct=93.75, positive_count=30)
        assert ok["verdict"] == "MATCH"
        assert ok["positive_rate_check"]["match"] is True
        assert ok["total_rate_check"] is None  # 未给 total_indices 时不臆造总率检查

        impossible = sv.verify_row_sum([18, 12, 2], 32, reported_pct=100.0, positive_count=33)
        assert impossible["verdict"] == "MISMATCH"
        assert impossible["positive_rate_check"]["within_n"] is False

    def test_scalar_reported_pct_for_single_count_and_multi_count_total(self):
        single = sv.verify_row_sum([18], 32, reported_pct=56.25)
        assert single["pct_checks"][0]["match"] is True
        multi = sv.verify_row_sum([18, 12, 2], 32, reported_pct=100.0)
        assert multi["total_rate_check"]["indices"] == [0, 1, 2]
        assert multi["total_rate_check"]["match"] is True
        assert multi["verdict"] == "MATCH"

    def test_counts_mapping_and_invalid_inputs(self):
        mapping = sv.verify_row_sum({"非常满意": 18, "满意": 12, "不满意": 2}, 32)
        assert mapping["verdict"] == "MATCH"
        with pytest.raises(ValueError):
            sv.verify_row_sum([1, 2], 0)
        with pytest.raises(ValueError):
            sv.verify_row_sum([], 32)
        with pytest.raises(ValueError):
            sv.verify_row_sum([-1, 33], 32)


class TestTTestAndAnova:
    def test_student_vs_welch(self):
        res = sv.verify_t_ind(20, 10.2, 3.1, 15, 12.6, 2.4)
        assert res["verdict"] == "COMPUTED"
        assert res["student"]["abs_t"] == pytest.approx(2.4879, abs=1e-4)
        assert res["student"]["df"] == 33
        assert res["welch"]["abs_t"] == pytest.approx(2.5812, abs=1e-4)
        assert res["welch"]["df"] == pytest.approx(32.95, abs=0.01)
        # 同一数据，Student 与 Welch 的 t 值不同
        assert abs(res["student"]["abs_t"] - res["welch"]["abs_t"]) > 0.05

        welch_match = sv.verify_t_ind(20, 10.2, 3.1, 15, 12.6, 2.4, reported_t=2.5812, reported_p="<0.05")
        assert welch_match["verdict"] == "MATCH_WELCH"
        student_match = sv.verify_t_ind(20, 10.2, 3.1, 15, 12.6, 2.4, reported_t=2.4879, reported_p="0.018")
        assert student_match["verdict"] == "MATCH"
        assert student_match["p_check"]["p_consistent"] is True

    def test_t_mismatch_and_p_mismatch_with_significance_flip(self):
        absent = sv.verify_t_ind(32, 12.40, 2.10, 32, 12.90, 2.30, reported_t=2.50, reported_p="<0.05")
        assert absent["verdict"] == "MISMATCH"
        assert absent["student"]["abs_t"] < 1.0

        flip = sv.verify_t_ind(20, 10.2, 3.1, 15, 12.6, 2.4, reported_t=2.4879, reported_p=">0.05")
        assert flip["verdict"] == "P_MISMATCH"
        assert "significance_flip" in flip
        assert ">0.05" in flip["significance_flip"] and "<0.05" in flip["significance_flip"]

    def test_t_invalid_params(self):
        with pytest.raises(ValueError):
            sv.verify_t_ind(1, 1.0, 1.0, 10, 2.0, 1.0)
        with pytest.raises(ValueError):
            sv.verify_t_ind(10, 1.0, -0.1, 10, 2.0, 1.0)

    def test_anova_known_values_and_verdicts(self):
        groups = [
            {"n": 30, "mean": 10.0, "sd": 2.0},
            {"n": 30, "mean": 12.0, "sd": 2.2},
            {"n": 30, "mean": 14.5, "sd": 2.1},
        ]
        res = sv.verify_anova(groups)
        assert res["k"] == 3
        assert res["total_n"] == 90
        assert res["df1"] == 2 and res["df2"] == 87
        assert res["F"] == pytest.approx(34.5283, abs=1e-4)
        assert res["p"] < 0.001

        ok = sv.verify_anova(groups, reported_f=34.53, reported_p="<0.001")
        assert ok["verdict"] == "MATCH"
        bad = sv.verify_anova(groups, reported_f=3.0, reported_p="<0.05")
        assert bad["verdict"] == "MISMATCH"
        pbad = sv.verify_anova(groups, reported_f=34.53, reported_p=">0.05")
        assert pbad["verdict"] == "P_MISMATCH"
        assert pbad["significance_flip"]

        # 兼容 [n, mean, sd] 元组写法
        tuples = sv.verify_anova([(30, 10.0, 2.0), (30, 12.0, 2.2), (30, 14.5, 2.1)])
        assert tuples["F"] == res["F"]
        with pytest.raises(ValueError):
            sv.verify_anova([{"n": 30, "mean": 1.0, "sd": 1.0}])


class TestChiSquare:
    def test_pearson_2x2(self):
        r = sv.verify_chi2_2x2(20, 10, 10, 20)
        assert r["N"] == 60
        assert r["T_min"] == 15.0
        assert r["recommended_method"] == "pearson"
        assert r["pearson"]["chi2"] == pytest.approx(6.6667, abs=1e-4)
        assert r["pearson"]["p"] == pytest.approx(0.009823, abs=1e-6)
        ok = sv.verify_chi2_2x2(20, 10, 10, 20, reported_chi2=6.6667, reported_p="<0.05")
        assert ok["verdict"] == "MATCH"
        bad = sv.verify_chi2_2x2(20, 10, 10, 20, reported_chi2=3.0)
        assert bad["verdict"] == "MISMATCH"

    def test_yates_when_1_le_tmin_lt_5(self):
        r = sv.verify_chi2_2x2(29, 1, 22, 8)
        assert r["N"] == 60
        assert r["T_min"] == 4.5
        assert r["recommended_method"] == "yates_corrected"
        assert r["yates_corrected"]["chi2"] == pytest.approx(4.7059, abs=1e-4)
        assert r["yates_corrected"]["p"] == pytest.approx(0.03006, abs=1e-6)

        # 表内报未校正 Pearson χ² -> 方法不当
        wrong = sv.verify_chi2_2x2(29, 1, 22, 8, reported_chi2=6.4052)
        assert wrong["verdict"] == "METHOD_INAPPROPRIATE"
        assert "method_error_detail" in wrong
        # 表内报 Yates 校正值 -> MATCH_YATES
        ok = sv.verify_chi2_2x2(29, 1, 22, 8, reported_chi2=4.7059, reported_p="0.030")
        assert ok["verdict"] == "MATCH_YATES"

    def test_yates_correction_reverses_conclusion(self):
        # N=40, Tmin=2.55：Pearson P=0.0282 (<0.05) 但 Yates P=0.0807 (>=0.05)
        rev = sv.verify_chi2_2x2(5, 1, 12, 22, reported_chi2=4.8162, reported_p="<0.05")
        assert rev["recommended_method"] == "yates_corrected"
        assert rev["pearson"]["p"] < 0.05 <= rev["yates_corrected"]["p"]
        assert rev["verdict"] == "METHOD_INAPPROPRIATE"
        assert "significance_flip" in rev
        assert "结论反转" in rev["significance_flip"]

    def test_fisher_when_n_lt_40_or_tmin_lt_1(self):
        r = sv.verify_chi2_2x2(10, 2, 3, 12)
        assert r["N"] == 27
        assert r["recommended_method"] == "fisher_exact"
        assert r["fisher_exact"]["p"] == pytest.approx(0.001838, abs=1e-6)
        ok = sv.verify_chi2_2x2(10, 2, 3, 12, reported_p="0.002")
        assert ok["verdict"] == "MATCH"

        small_cell = sv.verify_chi2_2x2(49, 1, 10, 0)
        assert small_cell["N"] == 60
        assert small_cell["T_min"] == pytest.approx(0.1667, abs=1e-4)
        assert small_cell["recommended_method"] == "fisher_exact"
        wrong = sv.verify_chi2_2x2(49, 1, 10, 0, reported_chi2=30.0)
        assert wrong["verdict"] == "METHOD_INAPPROPRIATE"

    def test_chi2_invalid_inputs(self):
        with pytest.raises(ValueError):
            sv.verify_chi2_2x2(0, 0, 1, 1)  # 合计为 0 的行/列
        with pytest.raises(ValueError):
            sv.verify_chi2_2x2(1.5, 2, 3, 4)  # 非整数频数
        with pytest.raises(ValueError):
            sv.verify_chi2_2x2(-1, 2, 3, 4)


class TestChi2RxcAndRanksum:
    def test_chi2_rxc(self):
        rc = sv.verify_chi2_rxc([[15, 10, 5], [5, 12, 13]])
        assert rc["shape"] == [2, 3]
        assert rc["df"] == 2
        assert rc["N"] == 60
        assert rc["T_min"] == 9.0
        assert rc["chi2"] == pytest.approx(8.7374, abs=1e-4)
        assert rc["p"] == pytest.approx(0.012668, abs=1e-6)
        assert rc["warnings"] == []
        ok = sv.verify_chi2_rxc([[15, 10, 5], [5, 12, 13]], reported_chi2=8.7374, reported_p="0.013")
        assert ok["verdict"] == "MATCH"
        pm = sv.verify_chi2_rxc([[15, 10, 5], [5, 12, 13]], reported_chi2=8.7374, reported_p=">0.05")
        assert pm["verdict"] == "P_MISMATCH"

    def test_chi2_rxc_low_expected_warning(self):
        rc = sv.verify_chi2_rxc([[10, 1, 10], [5, 2, 5]])
        assert rc["cells_lt_5"] == 2
        assert rc["cells_lt_5_pct"] == pytest.approx(33.33, abs=0.01)
        assert rc["warnings"]
        warned = sv.verify_chi2_rxc([[10, 1, 10], [5, 2, 5]], reported_chi2=rc["chi2"], reported_p="0.520")
        assert warned["verdict"] == "METHOD_WARNING"

    def test_chi2_rxc_invalid(self):
        with pytest.raises(ValueError):
            sv.verify_chi2_rxc([[1, 2]])
        with pytest.raises(ValueError):
            sv.verify_chi2_rxc([[0, 0], [1, 2]])
        with pytest.raises(ValueError):
            sv.verify_chi2_rxc([[1, 2], [3]])
        with pytest.raises(ValueError):
            sv.verify_chi2_rxc([[1, 2], [3, 4.5]])

    def test_ranksum_spss_default_matches_known_values(self):
        rk = sv.verify_ranksum(row1=[18, 12, 2], row2=[10, 14, 8])
        assert rk["n1"] == 32 and rk["n2"] == 32
        assert rk["U"] == 350.0
        assert rk["spss_default"]["Z"] == pytest.approx(-2.3655, abs=1e-4)
        assert rk["spss_default"]["abs_Z"] == pytest.approx(2.3655, abs=1e-4)
        assert rk["spss_default"]["p"] == pytest.approx(0.018008, abs=1e-6)
        assert rk["continuity_corrected_ref"]["Z"] == pytest.approx(-2.3582, abs=1e-4)
        assert rk["input_mode"] == "frequencies"

        # 报告 SPSS 口径 Z / P 一致
        ok = sv.verify_ranksum(row1=[18, 12, 2], row2=[10, 14, 8], reported_z=2.3655, reported_p="<0.05")
        assert ok["verdict"] == "MATCH"
        # Z 明显对不上
        wrong = sv.verify_ranksum(row1=[18, 12, 2], row2=[10, 14, 8], reported_z=9.99)
        assert wrong["verdict"] == "MISMATCH"

    def test_ranksum_continuity_corrected_z_is_recognized(self):
        # 小样本下 SPSS 口径 Z 与连续性校正 Z 相差 0.144（>0.05 容差），可区分 MATCH_CC
        r = sv.verify_ranksum([1, 2, 3, 4], [5, 6, 7, 8])
        assert r["spss_default"]["Z"] == pytest.approx(-2.3094, abs=1e-4)
        assert r["continuity_corrected_ref"]["Z"] == pytest.approx(-2.1651, abs=1e-4)
        cc = sv.verify_ranksum(
            [1, 2, 3, 4], [5, 6, 7, 8],
            reported_z=r["continuity_corrected_ref"]["abs_Z"], reported_p="<0.05",
        )
        assert cc["verdict"] == "MATCH_CC"
        assert cc["p_check"]["calc_p"] == pytest.approx(0.030383, abs=1e-6)

    def test_ranksum_raw_observations_equal_frequency_rows(self):
        g1: list[int] = []
        g2: list[int] = []
        for grade, (c1, c2) in enumerate(zip([18, 12, 2], [10, 14, 8])):
            g1.extend([grade] * c1)
            g2.extend([grade] * c2)
        raw = sv.verify_ranksum(g1, g2)
        freq = sv.verify_ranksum(row1=[18, 12, 2], row2=[10, 14, 8])
        assert raw["input_mode"] == "raw"
        assert raw["U"] == freq["U"]
        assert raw["spss_default"] == freq["spss_default"]
        assert raw["continuity_corrected_ref"] == freq["continuity_corrected_ref"]
        # 以 frequencies=True 把 g1/g2 当频数亦可复现
        flag = sv.verify_ranksum([18, 12, 2], [10, 14, 8], frequencies=True)
        assert flag["spss_default"] == freq["spss_default"]

    def test_ranksum_invalid(self):
        with pytest.raises(ValueError):
            sv.verify_ranksum(row1=[0, 0], row2=[1, 2])
        with pytest.raises(ValueError):
            sv.verify_ranksum(row1=[1, 2, 3], row2=[1, 2])
        with pytest.raises(ValueError):
            sv.verify_ranksum([], [1, 2])
        with pytest.raises(ValueError):
            sv.verify_ranksum(row1=[1, 2])


class TestPairedAndPCheck:
    def test_paired_t_always_returns_cannot_recompute(self):
        res = sv.verify_paired_t(n1=32, m1=12.40, sd1=2.10, n2=32, m2=15.80, sd2=2.30, reported_t=8.50)
        assert res == {
            "status": "CANNOT_RECOMPUTE_PAIRED",
            "note": "仅凭组均值与标准差无法复算配对t检验（缺少差值标准差Sd或配对相关系数r），请勿猜算。",
        }

    def test_p_check(self):
        ok = sv.verify_p_check("t", 2.0, df=62, reported_p="<0.05")
        assert ok["verdict"] == "MATCH"
        assert ok["calc_p"] == pytest.approx(0.049886, abs=1e-6)
        bad = sv.verify_p_check("t", 1.5, df=62, reported_p="<0.05")
        assert bad["verdict"] == "P_MISMATCH"
        z = sv.verify_p_check("z", 1.96, reported_p="0.05")
        assert z["verdict"] == "MATCH"
        f = sv.verify_p_check("f", 4.0, df=2, df2=30, reported_p="<0.05")
        assert f["verdict"] == "MATCH"
        chi2 = sv.verify_p_check("chi2", 6.6667, df=1, reported_p="0.010")
        assert chi2["verdict"] == "MATCH"
        with pytest.raises(ValueError):
            sv.verify_p_check("unknown", 1.0)
        with pytest.raises(ValueError):
            sv.verify_p_check("t", 1.0)


class TestZeroVarianceAndBatch:
    def test_zero_variance_edge_cases_do_not_crash(self):
        both_zero_equal = sv.verify_t_ind(10, 5.0, 0.0, 10, 5.0, 0.0)
        assert math.isnan(both_zero_equal["student"]["t"])
        assert "note" in both_zero_equal
        both_zero_diff = sv.verify_t_ind(10, 5.0, 0.0, 10, 6.0, 0.0)
        assert math.isinf(both_zero_diff["student"]["t"])
        # 一组方差为 0、另一组非 0 仍可正常计算有限 t
        one_zero = sv.verify_t_ind(10, 5.0, 0.0, 10, 6.0, 1.0)
        assert math.isfinite(one_zero["student"]["t"])

        az = sv.verify_anova([{"n": 10, "mean": 1.0, "sd": 0.0}, {"n": 10, "mean": 2.0, "sd": 0.0}])
        assert math.isinf(az["F"])
        assert az["p"] == 0.0

    def test_run_stats_batch_resilience_and_metadata_preservation(self):
        tasks = [
            {"id": "S1", "location": "表1 对照组", "method": "row_sum",
             "counts": [18, 15, 0], "n": 32, "positive_count": 32, "reported_pct": 93.75},
            {"id": "S2", "location": "表2 第1行", "task": "ttest",
             "params": {"n1": 20, "m1": 10.2, "sd1": 3.1, "n2": 15, "m2": 12.6, "sd2": 2.4,
                        "reported_t": 2.5812, "reported_p": "<0.05"}},
            {"id": "S3", "location": "表3", "method": "paired_t"},
            {"id": "BAD1", "location": "表4", "method": "chi2_2x2", "cells": [0, 0, 1, 1]},
            {"id": "BAD2", "method": "verify_row_sum", "counts": [1, 2], "n": 0},
            {"id": "BAD3", "method": "no_such_method"},
            "not-a-task",
            {"id": "S4", "method": "ranksum", "row1": [18, 12, 2], "row2": [10, 14, 8],
             "reported_z": 2.3655, "reported_p": "<0.05"},
            {"id": "S5", "method": "chi2-2x2", "cells": [5, 1, 12, 22], "reported_chi2": 4.8162,
             "reported_p": "<0.05"},
            {"id": "S6", "method": "anova",
             "groups": [{"n": 30, "mean": 10.0, "sd": 2.0}, {"n": 30, "mean": 12.0, "sd": 2.2},
                        {"n": 30, "mean": 14.5, "sd": 2.1}],
             "reported_f": 34.53, "reported_p": "<0.001"},
            {"id": "S7", "method": "chi2_rxc", "table": [[15, 10, 5], [5, 12, 13]],
             "reported_chi2": 8.7374},
            {"id": "S8", "method": "p_check", "stat_type": "t", "value": 2.0, "df": 62,
             "reported_p": "<0.05"},
            {"id": "S9", "method": "t_ind", "paired": True, "n1": 10, "m1": 1.0, "sd1": 1.0,
             "n2": 10, "m2": 2.0, "sd2": 1.0},
        ]
        results = run_stats_batch(tasks)
        assert len(results) == len(tasks)
        by_id = {r["id"]: r for r in results if isinstance(r, dict) and r.get("id")}

        assert by_id["S1"]["verdict"] == "MISMATCH"
        assert by_id["S1"]["location"] == "表1 对照组"
        assert by_id["S1"]["sum_counts"] == 33

        assert by_id["S2"]["verdict"] == "MATCH_WELCH"
        assert by_id["S2"]["location"] == "表2 第1行"

        assert by_id["S3"]["status"] == "CANNOT_RECOMPUTE_PAIRED"
        assert by_id["S3"]["verdict"] == "CANNOT_RECOMPUTE_PAIRED"
        assert by_id["S3"]["location"] == "表3"

        assert by_id["S4"]["verdict"] == "MATCH"
        assert by_id["S5"]["verdict"] == "METHOD_INAPPROPRIATE"
        assert "significance_flip" in by_id["S5"]
        assert by_id["S6"]["verdict"] == "MATCH"
        assert by_id["S7"]["verdict"] == "MATCH"
        assert by_id["S8"]["verdict"] == "MATCH"
        assert by_id["S9"]["status"] == "CANNOT_RECOMPUTE_PAIRED"

        for bad_id in ("BAD1", "BAD2", "BAD3"):
            assert by_id[bad_id]["status"] == "ERROR"
            assert by_id[bad_id]["verdict"] == "ERROR"
            assert by_id[bad_id]["error"]
        # 非字典任务项也只产生 ERROR 条目，不抛异常
        assert results[6]["status"] == "ERROR"
        assert results[6]["method"] == ""

        assert run_stats_batch([]) == []
        assert run_stats_batch(None) == []

    def test_batch_accepts_verify_prefixed_and_alias_methods(self):
        r1 = run_stats_batch([{"method": "verify_chi2_2x2", "cells": [20, 10, 10, 20]}])
        assert r1[0]["method"] == "chi2_2x2"
        assert r1[0]["recommended_method"] == "pearson"
        r2 = run_stats_batch([{"method": "t_test", "n1": 10, "m1": 1.0, "sd1": 1.0,
                               "n2": 10, "m2": 2.0, "sd2": 1.0}])
        assert r2[0]["method"] == "t_ind"
        assert r2[0]["verdict"] == "COMPUTED"

    def test_batch_keeps_nested_location_and_parses_comma_strings(self):
        res = run_stats_batch([
            {"id": "N1", "method": "row_sum",
             "params": {"location": "表5", "counts": "18,12,2", "n": "32"}},
            {"id": "N2", "method": "chi2_rxc", "table": "15,10,5;5,12,13"},
            {"id": "N3", "method": "chi2_2x2", "cells": "20,10,10,20"},
        ])
        assert res[0]["location"] == "表5"
        assert res[0]["verdict"] == "MATCH"
        assert res[1]["df"] == 2
        assert res[1]["chi2"] == pytest.approx(8.7374, abs=1e-4)
        assert res[2]["recommended_method"] == "pearson"


# ===========================================================================
# 技能文档加载
# ===========================================================================


def _make_skill_dir(
    root: Path,
    *,
    rules: str | None = "LOCAL RULES",
    style: str | None = "LOCAL STYLE",
    skill_md: bool = True,
) -> Path:
    d = root / "nursing-manuscript-annotation"
    d.mkdir(parents=True, exist_ok=True)
    if skill_md:
        (d / "SKILL.md").write_text(
            "---\nname: nursing-manuscript-annotation\nversion: 1.2.0\n---\n", encoding="utf-8"
        )
    refs = d / "references"
    refs.mkdir(exist_ok=True)
    if rules is not None:
        (refs / "review-rules.md").write_text(rules, encoding="utf-8")
    if style is not None:
        (refs / "comment-style.md").write_text(style, encoding="utf-8")
    return d


def _fake_home(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("ZHPROOF_NURSING_SKILL_DIR", raising=False)
    monkeypatch.setattr(na.Path, "home", classmethod(lambda cls: home))


class TestLoadSkillDocs:
    def test_configured_dir_has_priority(self, tmp_path, monkeypatch):
        d = _make_skill_dir(tmp_path, rules="RULES-CONFIG", style="STYLE-CONFIG")
        monkeypatch.setenv("ZHPROOF_NURSING_SKILL_DIR", str(tmp_path / "does-not-exist"))
        docs = load_nursing_skill_docs(str(d))
        assert docs["found"] is True
        assert docs["source"] == "configured"
        assert Path(docs["path"]) == d
        assert docs["review_rules"] == "RULES-CONFIG"
        assert docs["comment_style"] == "STYLE-CONFIG"

    def test_invalid_configured_dir_falls_through_to_env(self, tmp_path, monkeypatch):
        env_dir = _make_skill_dir(tmp_path / "envroot", rules="ENV RULES", style="ENV STYLE")
        monkeypatch.setenv("ZHPROOF_NURSING_SKILL_DIR", str(env_dir))
        docs = load_nursing_skill_docs(str(tmp_path / "missing-dir"))
        assert docs["source"] == "env"
        assert docs["found"] is True
        assert docs["review_rules"] == "ENV RULES"
        assert Path(docs["path"]) == env_dir

    def test_env_dir_with_skill_md_only_is_accepted(self, tmp_path, monkeypatch):
        d = tmp_path / "only_skill_md"
        d.mkdir()
        (d / "SKILL.md").write_text("# skill", encoding="utf-8")
        monkeypatch.setenv("ZHPROOF_NURSING_SKILL_DIR", str(d))
        docs = load_nursing_skill_docs()
        assert docs["source"] == "env"
        assert docs["found"] is True
        # references 缺失时用内置精简规则补齐
        assert "数据自洽" in docs["review_rules"]
        assert "修改意见" in docs["comment_style"]

    def test_home_default_directory(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        d = _make_skill_dir(home / ".agents" / "skills", rules="HOME RULES", style="HOME STYLE")
        _fake_home(monkeypatch, home)
        docs = load_nursing_skill_docs()
        assert docs["source"] == "home_default"
        assert docs["found"] is True
        assert Path(docs["path"]) == d
        assert docs["review_rules"] == "HOME RULES"

    def test_dsh_scan_finds_deep_skill_dir(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        skill = (
            home / ".dsh" / "agy-accounts" / "acc_x" / ".agents" / "skills"
            / "nursing-manuscript-annotation"
        )
        (skill / "references").mkdir(parents=True)
        (skill / "references" / "review-rules.md").write_text("DSH RULES", encoding="utf-8")
        (skill / "references" / "comment-style.md").write_text("DSH STYLE", encoding="utf-8")
        _fake_home(monkeypatch, home)
        docs = load_nursing_skill_docs()
        assert docs["source"] == "dsh_scan"
        assert docs["found"] is True
        assert Path(docs["path"]) == skill
        assert docs["review_rules"] == "DSH RULES"
        assert docs["comment_style"] == "DSH STYLE"

    def test_builtin_fallback_when_no_local_skill(self, tmp_path, monkeypatch):
        home = tmp_path / "empty_home"
        home.mkdir()
        _fake_home(monkeypatch, home)
        docs = load_nursing_skill_docs()
        assert docs["found"] is False
        assert docs["source"] == "builtin_fallback"
        assert docs["path"] == ""
        assert "数据自洽" in docs["review_rules"]
        assert "Yates" in docs["review_rules"] and "Fisher" in docs["review_rules"]
        assert "## 修改意见" in docs["comment_style"]
        assert "fixable" in docs["comment_style"]

    def test_real_environment_either_finds_skill_or_falls_back(self):
        docs = load_nursing_skill_docs()
        assert set(docs) == {"source", "found", "path", "review_rules", "comment_style"}
        if docs["found"]:
            assert docs["source"] != "builtin_fallback"
            assert Path(docs["path"]).is_dir()
            assert len(docs["review_rules"]) > 200
            assert len(docs["comment_style"]) > 200
        else:
            assert docs["source"] == "builtin_fallback"
            assert docs["review_rules"] and docs["comment_style"]


# ===========================================================================
# 模型输出解析 / Provider 调用
# ===========================================================================


class TestParsingHelpers:
    def test_extract_json_block_tolerates_think_fences_and_prose(self):
        text = (
            '<think>先想想，不要输出 {"fake": true}</think>\n'
            "计划如下：\n```json\n"
            '{"stats_checks": [{"method": "row_sum"}], "search_queries": ["伦理"], '
            '"note": "括号 } 在字符串里"}\n```\n以上。'
        )
        data = na._extract_json_block(text, prefer_keys=("stats_checks",))
        assert isinstance(data, dict)
        assert data["stats_checks"][0]["method"] == "row_sum"
        assert data["search_queries"] == ["伦理"]
        assert data["note"] == "括号 } 在字符串里"

        assert na._extract_json_block("说明\n[1, 2, 3]\n尾随") == [1, 2, 3]
        assert na._extract_json_block('{"a": 1, "b": [1, 2,],}') == {"a": 1, "b": [1, 2]}
        assert na._extract_json_block("没有 JSON") is None
        assert na._extract_json_block("") is None

    def test_call_provider_stream_and_complete(self):
        seen = {}

        class StreamProvider:
            def stream_complete(self, messages, *, on_reasoning=None, overrides=None):
                seen["messages"] = messages
                seen["overrides"] = overrides
                if on_reasoning:
                    on_reasoning("思考增量")
                return SimpleNamespace(content='{"a": 1}', reasoning="完整推理")

        chunks: list[str] = []
        content, reasoning = na._call_provider(
            StreamProvider(),
            [{"role": "user", "content": "hi"}],
            on_reasoning=chunks.append,
            overrides={"reasoning_effort": "high"},
        )
        assert content == '{"a": 1}'
        assert reasoning == "完整推理"
        assert chunks == ["思考增量"]
        assert seen["overrides"] == {"reasoning_effort": "high"}

        class CompleteProvider:
            def complete(self, messages):
                seen["complete_messages"] = messages
                return "纯文本回复"

        content2, reasoning2 = na._call_provider(CompleteProvider(), [{"role": "user", "content": "hi"}])
        assert content2 == "纯文本回复"
        assert reasoning2 == ""
        assert seen["complete_messages"][0]["content"] == "hi"

        with pytest.raises(TypeError):
            na._call_provider(object(), [])

    def test_sanitize_comments_forces_readonly_metadata_and_unique_ids(self):
        raw = [
            {"id": "C01", "category": "数据与科学性", "target_id": "P001", "anchor_text": "x",
             "comment": "正文一句话。", "fixable": True, "comment_only": False, "replacement": "改字"},
            {"id": "C01", "comment": "重复 ID 应重新编号。", "fixable": True},
            {"comment": ""},
            "无 id 的字符串批注",
        ]
        out = na._sanitize_comments(raw)
        assert len(out) == 3
        assert all(c["fixable"] is False and c["comment_only"] is True for c in out)
        assert all("replacement" not in c for c in out)
        assert len({c["id"] for c in out}) == 3
        assert out[0]["id"] == "C01" and out[1]["id"] != "C01"
        assert out[0]["author"] == "审稿专家" and out[0]["initials"] == "审"
        assert out[2]["comment"] == "无 id 的字符串批注"

    def test_parse_final_response_markdown_only_fallback(self):
        text = (
            "## 修改意见\n\n"
            "### 一、数据与科学性\n"
            "- [位置：T001:R2:C2] 表1总满意度应为100.00%而非93.75%，请作者核实修改。\n"
            "- 无（已核：表1其余数据一致）。\n\n"
            "### 四、引用\n"
            "无（已核：全部文献题名与刊名均匹配）。\n"
        )
        md, comments = na._parse_final_response(text, [])
        assert md.startswith("## 修改意见")
        assert len(comments) == 1
        c = comments[0]
        assert c["category"] == "数据与科学性"
        assert c["target_id"] == "T001:R2:C2"
        assert c["comment"].startswith("表1总满意度应为")
        assert c["fixable"] is False and c["comment_only"] is True

    def test_parse_final_response_markdown_plus_json_block(self):
        md = (
            "## 修改意见\n\n### 二、设计与缺失\n"
            "- [位置：P002] 方法称随机分组但未交代随机方法，请补充。\n"
        )
        block = {"comments": [{
            "id": "C01", "category": "设计与缺失", "target_id": "P002",
            "anchor_text": "随机分组", "comment": "方法称随机分组但未交代随机方法，请补充。",
            "fixable": True,
        }]}
        text = md + "\n```json\n" + json.dumps(block, ensure_ascii=False) + "\n```\n"
        warnings: list[str] = []
        out_md, comments = na._parse_final_response(text, warnings)
        assert "## 修改意见" in out_md and "### 二、设计与缺失" in out_md
        assert "```" not in out_md
        assert len(comments) == 1
        assert comments[0]["target_id"] == "P002"
        assert comments[0]["fixable"] is False and comments[0]["comment_only"] is True
        assert warnings == []


# ===========================================================================
# 实时块 doc_data 构造
# ===========================================================================


def _live_blocks() -> list[dict]:
    return [
        {"index": 0, "kind": "paragraph", "text": "某护理干预对患者满意度的影响"},
        {"index": 1, "kind": "paragraph", "text": "采用随机数字表法分组，每组32例。"},
        {"index": 2, "kind": "table_cell", "table_index": 1, "row": 1, "col": 1, "text": "组别"},
        {"index": 3, "kind": "table_cell", "table_index": 1, "row": 1, "col": 2, "text": "观察指标"},
        {"index": 4, "kind": "table_cell", "table_index": 1, "row": 2, "col": 1, "text": "对照组"},
        {"index": 5, "kind": "table_cell", "table_index": 1, "row": 2, "col": 2,
         "text": "非常满意18例，满意15例，不满意0例（n=32）。"},
        {"index": 6, "kind": "table_cell", "table_index": 1, "row": 2, "col": 3, "text": "总满意度93.75%。"},
        {"index": 7, "kind": "paragraph", "text": "表后说明。"},
    ]


class TestBuildDocDataFromBlocks:
    def test_ids_tables_and_live_source_mode(self):
        data = na._build_doc_data_from_blocks(_live_blocks(), [])
        assert data["source_mode"] == "live_blocks"
        assert [p["id"] for p in data["paragraphs"]] == ["P001", "P002", "P003"]
        assert data["paragraphs"][2]["text"] == "表后说明。"
        assert len(data["tables"]) == 1
        table = data["tables"][0]
        assert table["id"] == "T001"
        assert table["row_count"] == 2 and table["column_count"] == 3
        assert table["rows"][1]["cells"][2]["cell_id"] == "T001:R2:C3"
        assert table["cells"][0]["id"] == "T001:R1:C1"
        assert table["cells"][-1]["text"] == "总满意度93.75%。"
        assert data["footnotes"] == []
        assert data["existing_comments"] == []
        assert data["revisions"] == {
            "ins_count": 0, "del_count": 0, "move_to_count": 0, "move_from_count": 0,
        }
        assert "[P001] 某护理干预" in data["markdown_view"]
        assert "T001:R2:C3" in data["markdown_view"]
        assert "93.75%" in data["plain_text"]
        # 与 docx_accepted.search_accepted_text 的 flat cells 结构对齐
        assert all({"id", "row", "col", "text"} <= set(c) for c in table["cells"])

    def test_tables_param_fills_grid(self):
        tables = [{"table_index": 1, "data": [["A", "B"], ["1", "2"]]}]
        data = na._build_doc_data_from_blocks(
            [{"index": 0, "kind": "paragraph", "text": "标题"}], tables
        )
        table = data["tables"][0]
        assert table["row_count"] == 2 and table["column_count"] == 2
        assert table["rows"][1]["cells"][1]["text"] == "2"
        assert table["cells"][3]["id"] == "T001:R2:C2"
        # 流式顺序：段落在前，仅由 tables 提供的表追加在后
        assert [b["type"] for b in data["blocks"]] == ["paragraph", "table"]


# ===========================================================================
# 端到端：实时块路径
# ===========================================================================


LIVE_PLAN = {
    "stats_checks": [
        {"method": "row_sum", "id": "S1", "location": "表1 对照组",
         "counts": [18, 15, 0], "n": 32, "positive_count": 32, "reported_pct": 93.75},
        {"method": "paired_t", "id": "S2", "location": "表1 组内前后比较"},
        {"method": "bogus_method", "id": "S3"},
    ],
    "search_queries": ["伦理", "知情同意", "总满意度"],
    "draft_findings": [
        {"category": "数据与科学性", "target_id": "T001:R2:C2",
         "anchor_text": "非常满意18例", "comment": "草稿：合计不符。"}
    ],
}

LIVE_FINAL = {
    "markdown": (
        "## 修改意见\n\n"
        "### 一、数据与科学性\n"
        "- [位置：表1 对照组] 表1对照组非常满意18例、满意15例、不满意0例相加为33例，"
        "与本组样本量32例不符，总满意度应为100.00%而非表内93.75%，请作者核实修改。\n\n"
        "### 二、设计与缺失\n"
        "无（已核：全文检索“伦理”“知情同意”均为0处，按常规精简版面规则不报缺项）。\n\n"
        "### 三、矛盾与重复\n无（已核：摘要、正文、表格数值一致）。\n\n"
        "### 四、引用\n无（已核：正文引用序号与文末文献一一对应）。\n\n"
        "### 五、文字与体例\n无（已核：文字与体例未见异常）。"
    ),
    "comments": [
        {"id": "C01", "category": "数据与科学性", "target_id": "T001:R2:C2",
         "anchor_text": "非常满意18例",
         "comment": "表1对照组非常满意18例、满意15例、不满意0例相加为33例，与本组样本量32例不符，"
                    "总满意度应为100.00%而非表内93.75%，请作者核实修改。",
         "fixable": True, "comment_only": False},
    ],
}


class _ScriptedCompleteProvider:
    def __init__(self, responses):
        self.responses = responses
        self.calls: list[list[dict[str, str]]] = []

    def complete(self, messages):
        self.calls.append(messages)
        value = self.responses[len(self.calls) - 1]
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


class TestReviewLiveBlocks:
    def test_three_stage_gate_and_structured_comments(self):
        provider = _ScriptedCompleteProvider([
            "<think>先分析一下：{不是JSON}</think>\n```json\n"
            + json.dumps(LIVE_PLAN, ensure_ascii=False)
            + "\n```\n以上为规划。",
            json.dumps(LIVE_FINAL, ensure_ascii=False),
        ])
        events: list[tuple[str, dict]] = []
        agent = NursingReviewAgent()
        result = agent.review(
            provider,
            blocks=_live_blocks(),
            tables=[],
            overrides={"temperature": 0.1},
            on_event=lambda name, payload: events.append((name, payload)),
        )

        # ---- 返回结构 ----
        assert result["ok"] is True
        assert result["source_mode"] == "live_blocks"
        assert result["skill_source"] in {
            "configured", "env", "home_default", "dsh_scan", "builtin_fallback",
        }
        assert result["markdown"].startswith("## 修改意见")
        assert "### 一、数据与科学性" in result["markdown"]
        assert result["reasoning"] == ""
        assert len(provider.calls) == 2

        # ---- Stage 2 确定性统计门禁 ----
        stats = result["stats_results"]
        assert [r.get("id") for r in stats] == ["S1", "S2", "S3"]
        row = stats[0]
        assert row["method"] == "row_sum"
        assert row["verdict"] == "MISMATCH"
        assert row["sum_counts"] == 33 and row["count_sum_match"] is False
        assert row["positive_rate_check"]["calc_pct_2dec"] == "100.00"
        assert stats[1]["status"] == "CANNOT_RECOMPUTE_PAIRED"
        assert stats[2]["status"] == "ERROR"
        assert any("ERROR" in w for w in result["warnings"])

        # ---- Stage 2 全文检索门禁（真实 search_accepted_text，覆盖表格 cells） ----
        search = result["search_results"]
        assert search["伦理"]["count"] == 0
        assert search["知情同意"]["count"] == 0
        assert search["总满意度"]["count"] == 1
        assert search["总满意度"]["matches"][0]["location"] == "T001:R2:C3"

        # ---- Stage 3 结构化批注：只读元数据被强制覆盖 ----
        assert len(result["comments"]) == 1
        c = result["comments"][0]
        assert c["id"] == "C01" and c["category"] == "数据与科学性"
        assert c["target_id"] == "T001:R2:C2" and c["anchor_text"] == "非常满意18例"
        assert c["fixable"] is False and c["comment_only"] is True
        assert c["author"] == "审稿专家" and c["initials"] == "审"
        assert "33例" in c["comment"] and "100.00%" in c["comment"]

        # ---- 提示词传递：Stage 1 含规范/脚注豁免，Stage 3 含 VERIFICATION_REPORT ----
        stage1_prompt = "\n".join(m["content"] for m in provider.calls[0])
        stage3_prompt = "\n".join(m["content"] for m in provider.calls[1])
        assert "source_mode】live_blocks" in stage1_prompt
        assert "没有 Word 脚注区" in stage1_prompt
        assert "stats_checks" in stage1_prompt and "search_queries" in stage1_prompt
        assert "[T001:R2:C2]" in stage1_prompt and "非常满意18例" in stage1_prompt
        assert "VERIFICATION_REPORT" in stage3_prompt
        assert '"sum_counts": 33' in stage3_prompt
        assert '"verdict": "MISMATCH"' in stage3_prompt
        assert '"伦理"' in stage3_prompt and '"count": 0' in stage3_prompt
        assert "fixable=false" in stage3_prompt and "comment_only=true" in stage3_prompt
        assert "draft_findings" in stage3_prompt
        # 注入的规范文本（本地技能或内置兜底）
        assert "审" in stage1_prompt and "修改意见" in stage3_prompt

        # ---- 事件 ----
        names = [name for name, _ in events]
        assert names[0] == "extract"
        assert names.count("status") == 3
        assert names.index("verify_stats") < names.index("verify_search")
        extract_payload = events[0][1]
        assert extract_payload["source_mode"] == "live_blocks"
        # 8 个输入块归并后：3 个正文段落块 + 1 个表格块
        assert extract_payload["block_count"] == 4
        assert extract_payload["paragraph_count"] == 3
        assert extract_payload["table_count"] == 1
        assert extract_payload["footnote_count"] == 0
        assert extract_payload["revisions"]["ins_count"] == 0
        verify_stats_payload = dict(events)["verify_stats"]
        assert verify_stats_payload["count"] == 3
        assert verify_stats_payload["results"] == stats
        verify_search_payload = dict(events)["verify_search"]
        assert verify_search_payload["queries"] == ["伦理", "知情同意", "总满意度"]
        assert verify_search_payload["results"] == search

    def test_requires_docx_path_or_blocks(self):
        agent = NursingReviewAgent()
        with pytest.raises(ValueError):
            agent.review(_ScriptedCompleteProvider([]), blocks=None)

    def test_builtin_fallback_runs_without_local_skill(self, tmp_path, monkeypatch):
        # 不依赖真实本机技能目录：强制走内置规则（并验证 warnings / skill_source）
        home = tmp_path / "empty_home"
        home.mkdir()
        _fake_home(monkeypatch, home)
        agent = NursingReviewAgent()
        assert agent.skill_docs["source"] == "builtin_fallback"
        provider = _ScriptedCompleteProvider([LIVE_PLAN, LIVE_FINAL])
        result = agent.review(provider, blocks=_live_blocks())
        assert result["ok"] is True
        assert result["skill_source"] == "builtin_fallback"
        assert any("内置精简规则" in w for w in result["warnings"])
        assert result["stats_results"][0]["verdict"] == "MISMATCH"
        assert result["comments"][0]["fixable"] is False


# ===========================================================================
# 端到端：带修订 .docx 路径（依赖 subagent 1 的 zhproof.docx_accepted）
# ===========================================================================


def _build_revision_docx(path: Path) -> Path:
    from docx import Document
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    doc = Document()
    doc.add_paragraph("某护理干预对患者满意度的影响")
    para = doc.add_paragraph()
    para.add_run("本研究共纳入患儿 ")
    para._p.append(
        parse_xml(
            f'<w:del {nsdecls("w")} w:id="10" w:author="作者">'
            f"<w:r><w:delText>80例</w:delText></w:r></w:del>"
        )
    )
    para._p.append(
        parse_xml(
            f'<w:ins {nsdecls("w")} w:id="11" w:author="作者">'
            f"<w:r><w:t>64例</w:t></w:r></w:ins>"
        )
    )
    para.add_run("，采用随机数字表法分组。")
    doc.add_paragraph("1.3 统计学方法 采用SPSS 26.0软件进行分析。")
    doc.add_paragraph("本研究已通过医院伦理审批。")
    table = doc.add_table(rows=2, cols=5)
    for i, txt in enumerate(["组别", "非常满意", "满意", "不满意", "总满意度"]):
        table.cell(0, i).text = txt
    for i, txt in enumerate(["对照组", "18", "15", "0", "93.75%"]):
        table.cell(1, i).text = txt
    doc.save(str(path))
    return path


DOCX_PLAN = {
    "stats_checks": [{
        "method": "row_sum", "id": "S1", "location": "T001 第2行 对照组",
        "counts": [18, 15, 0], "n": 32, "positive_count": 32, "reported_pct": 93.75,
    }],
    "search_queries": ["伦理", "知情同意", "批件号", "80例", "64例", "总满意度"],
    "draft_findings": [{
        "category": "数据与科学性", "target_id": "T001:R2:C1", "anchor_text": "对照组",
        "comment": "草稿：合计不符。",
    }],
}

DOCX_FINAL_COMMENTS = {
    "comments": [{
        "id": "C01", "category": "数据与科学性", "target_id": "T001:R2:C1",
        "anchor_text": "对照组",
        "comment": "表1对照组非常满意18例、满意15例、不满意0例相加为33例，与本组样本量32例不符，"
                   "总满意度应为100.00%而非表内93.75%，请作者核实修改。",
        "fixable": True, "comment_only": False,
    }]
}

DOCX_MARKDOWN = (
    "## 修改意见\n\n"
    "### 一、数据与科学性\n"
    "- [位置：表1 对照组] 表1对照组非常满意18例、满意15例、不满意0例相加为33例，"
    "与本组样本量32例不符，总满意度应为100.00%而非表内93.75%，请作者核实修改。\n\n"
    "### 二、设计与缺失\n无（已核：全文检索“知情同意”“批件号”均为0处，符合精简版面豁免）。\n\n"
    "### 三、矛盾与重复\n无（已核：摘要、正文、表格数值一致）。\n\n"
    "### 四、引用\n无（已核：正文引用与文末文献一一对应）。\n\n"
    "### 五、文字与体例\n无（已核：文字与体例未见异常）。"
)


class _ScriptedStreamProvider:
    """验证 stream_complete 路径：返回 (content, reasoning) 并记录 overrides / on_reasoning。"""

    def __init__(self, replies):
        self.replies = replies
        self.calls: list[list[dict[str, str]]] = []
        self.overrides_seen: list[dict | None] = []

    def stream_complete(self, messages, *, on_reasoning=None, overrides=None):
        self.calls.append(messages)
        self.overrides_seen.append(overrides)
        content, reasoning = self.replies[len(self.calls) - 1]
        if on_reasoning and reasoning:
            on_reasoning(reasoning)
        return SimpleNamespace(content=content, reasoning=reasoning)


class TestReviewDocxAccepted:
    def test_docx_with_ins_del_uses_accepted_view_and_searches_footnotes_scope(self, tmp_path):
        pytest.importorskip("zhproof.docx_accepted")
        pytest.importorskip("docx")
        docx_path = _build_revision_docx(tmp_path / "manuscript.docx")

        # 模型输出：思考块 + 代码围栏规划；最终为「Markdown 正文 + 独立 JSON 批注块」
        plan_text = (
            "<think>先核对合计：18+15+0=33，与 n=32 不符。</think>\n"
            "```json\n" + json.dumps(DOCX_PLAN, ensure_ascii=False) + "\n```\n"
        )
        final_text = (
            DOCX_MARKDOWN + "\n```json\n"
            + json.dumps(DOCX_FINAL_COMMENTS, ensure_ascii=False) + "\n```\n"
        )
        provider = _ScriptedStreamProvider([
            (plan_text, "阶段一推理：需要复算行合计并检索被删除的旧数字。"),
            (final_text, "阶段三推理：依据复算值与检索结果出批注。"),
        ])
        events: list[tuple[str, dict]] = []
        overrides = {"reasoning_effort": "high", "temperature": 0.2}
        agent = NursingReviewAgent()
        result = agent.review(
            provider,
            docx_path=docx_path,
            overrides=overrides,
            on_event=lambda name, payload: events.append((name, payload)),
        )

        # ---- 提取：接受修订后的最终文本 ----
        assert result["source_mode"] == "docx_accepted"
        assert result["revisions"]["ins_count"] == 1
        assert result["revisions"]["del_count"] == 1
        assert result["revisions"]["has_revisions"] is True
        extract_payload = events[0][1]
        assert events[0][0] == "extract"
        assert extract_payload["source_mode"] == "docx_accepted"
        assert extract_payload["revisions"]["ins_count"] == 1
        assert extract_payload["revisions"]["del_count"] == 1
        assert extract_payload["paragraph_count"] >= 4
        assert extract_payload["table_count"] == 1
        assert extract_payload["block_count"] == extract_payload["paragraph_count"] + 1

        # ---- 统计门禁 ----
        stats = result["stats_results"]
        assert len(stats) == 1
        assert stats[0]["id"] == "S1" and stats[0]["location"] == "T001 第2行 对照组"
        assert stats[0]["verdict"] == "MISMATCH"
        assert stats[0]["sum_counts"] == 33 and stats[0]["n"] == 32
        assert stats[0]["positive_rate_check"]["calc_pct_2dec"] == "100.00"

        # ---- 反幻觉检索：保留 ins 文本、剔除 del 文本 ----
        search = result["search_results"]
        assert search["80例"]["count"] == 0, "已删除的 80 例不得出现在接受视图检索中"
        assert search["64例"]["count"] == 1
        assert search["伦理"]["count"] == 1
        assert search["知情同意"]["count"] == 0
        assert search["批件号"]["count"] == 0
        assert search["总满意度"]["count"] == 1
        # “总满意度”仅出现在表头单元格 T001:R1:C5（数据格是 93.75%）
        assert search["总满意度"]["matches"][0]["location"] == "T001:R1:C5"

        # ---- 提示词使用的是接受修订后的最终文本 ----
        stage1_prompt = "\n".join(m["content"] for m in provider.calls[0])
        stage3_prompt = "\n".join(m["content"] for m in provider.calls[1])
        assert "64例" in stage1_prompt and "80例" not in stage1_prompt.split("【原稿全文")[-1]
        assert "docx_accepted" in stage1_prompt and "已解析脚注区" in stage1_prompt
        assert "VERIFICATION_REPORT" in stage3_prompt
        assert '"sum_counts": 33' in stage3_prompt
        assert '"count": 0' in stage3_prompt
        assert "批注意见输出格式" in stage3_prompt  # comment_style 规范文本（本地技能或内置兜底）

        # ---- 最终 Markdown + JSON 块混合输出：两者都提取 ----
        assert result["markdown"].startswith("## 修改意见")
        assert "```" not in result["markdown"]
        assert "总满意度应为100.00%" in result["markdown"]
        assert len(result["comments"]) == 1
        c = result["comments"][0]
        assert c["id"] == "C01" and c["category"] == "数据与科学性"
        assert c["target_id"] == "T001:R2:C1" and c["anchor_text"] == "对照组"
        assert c["fixable"] is False and c["comment_only"] is True

        # ---- stream_complete 路径：overrides / reasoning / 事件 ----
        assert provider.overrides_seen == [overrides, overrides]
        assert "阶段一推理" in result["reasoning"]
        assert "阶段三推理" in result["reasoning"]
        reasoning_events = [payload for name, payload in events if name == "reasoning"]
        assert len(reasoning_events) == 2
        assert reasoning_events[0]["stage"] == "stage1"
        assert reasoning_events[1]["stage"] == "stage3"
        names = [name for name, _ in events]
        assert names.index("extract") == 0
        assert names.index("verify_stats") < names.index("verify_search")
        assert names.count("status") == 3
        assert result["warnings"] == []

    def test_missing_docx_accepted_module_message_is_actionable(self, tmp_path, monkeypatch):
        # 通过让模块导入失败，确认抛出可操作的 ImportError（而不是静默给出错误结论）
        agent = NursingReviewAgent()
        real_import_module = na.importlib.import_module

        def fake_import_module(name, package=None):
            if "docx_accepted" in str(name):
                raise ImportError("simulated missing module")
            return real_import_module(name, package=package)

        monkeypatch.setattr(na.importlib, "import_module", fake_import_module)
        with pytest.raises(ImportError) as excinfo:
            agent.review(_ScriptedStreamProvider([]), docx_path=tmp_path / "x.docx")
        assert "docx_accepted" in str(excinfo.value)
        assert "blocks" in str(excinfo.value)
