"""统计复算库回归测试：行合计、t 检验、ANOVA、卡方、秩和、配对 t、P 值校验与批量容错。"""

from __future__ import annotations

import math

import pytest

from zhproof.review import run_stats_batch
from zhproof.review import stats_verifier as sv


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
        mapping = sv.verify_row_sum({"优秀": 18, "良好": 12, "待改进": 2}, 32)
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
            {"id": "S1", "location": "表1 A组", "method": "row_sum",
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
        assert by_id["S1"]["location"] == "表1 A组"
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
