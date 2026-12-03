"""校准/偏移规则的纯业务单元测试（不依赖数据库与环境变量）。"""

import copy

import pytest

from src.business.algorithm import analyze
from src.business.calibration import (
    CalibrationContext,
    CalibrationSpec,
    fit_bias_from_checks,
    prepare_rows,
)
from src.business.demo import demo_rows
from src.business.profile import PROFILE
from src.utils.csv_data import parse_csv, render_csv

THRESHOLD = 57


def _spec(code, offset, lo=-5.0, hi=5.0, std=0.0, revision=1):
    return CalibrationSpec(
        instrument_code=code, record_id=f"rec-{code}", revision=revision,
        offset_m=offset, range_min_m=lo, range_max_m=hi, offset_std_m=std,
    )


def _shifted_demo(offsets, *, stds=None, extra_coincident=False):
    """把演示数据的“真实坐标”按仪器偏差改写成原始读数。

    约定 raw = true + offset（因为 corrected = raw - offset = true）。
    """
    stds = stds or {}
    rows = copy.deepcopy(demo_rows())
    for row in rows:
        code = row["instrument_id"] or "YL-RF-01"
        row["downwind_m"] = round(row["downwind_m"] + offsets[code], 6)
    if extra_coincident:
        # 与 YL-T00-04（沿栅 0、下风真值 4，仪器 YL-RF-01）换算后重合，
        # 但由另一台仪器 YL-RF-02 量得：raw = 4 + offset_B。
        base = next(r for r in rows if r["sample_id"] == "YL-T00-04")
        rows.append({
            "sample_id": "YL-T00-04-X", "survey_round": base["survey_round"],
            "transect": "YL-T00", "along_fence_m": 0.0,
            "downwind_m": round(4.0 + offsets["YL-RF-02"], 6),
            "split": "实测拟合", "depth_cm": float(base["depth_cm"]) + 0.4,
            "instrument_id": "YL-RF-02",
        })
    specs = {code: _spec(code, off, std=stds.get(code, 0.0)) for code, off in offsets.items()}
    return rows, CalibrationContext(revision=3, specs=specs)


def test_offset_sign_and_shared_per_instrument():
    offsets = {"YL-RF-01": 0.8, "YL-RF-02": -0.6}
    rows, ctx = _shifted_demo(offsets)
    prepared = prepare_rows(rows, ctx.specs, strict=True)
    by_id = {r["sample_id"]: r for r in prepared}
    # YL-T00-04 属 RF-01：raw = 4 + 0.8 = 4.8，换算回 4.0。
    assert by_id["YL-T00-04"]["raw_downwind_m"] == pytest.approx(4.8)
    assert by_id["YL-T00-04"]["downwind_m"] == pytest.approx(4.0)
    assert by_id["YL-T00-04"]["offset_m"] == 0.8
    # YL-T14-04 属 RF-02（盲测样线 T14）：raw = 4 - 0.6 = 3.4，换算回 4.0。
    assert by_id["YL-T14-04"]["raw_downwind_m"] == pytest.approx(3.4)
    assert by_id["YL-T14-04"]["downwind_m"] == pytest.approx(4.0)
    assert by_id["YL-T14-04"]["offset_m"] == -0.6
    # 同台仪器所有测点共用同一偏移量。
    for r in prepared:
        if r["instrument_id"] == "YL-RF-01":
            assert r["offset_m"] == 0.8
        elif r["instrument_id"] == "YL-RF-02":
            assert r["offset_m"] == -0.6


def test_offset_must_stay_within_calibration_range():
    spec = _spec("X", offset=2.5, lo=-1.0, hi=1.0)
    with pytest.raises(ValueError, match="超出校准范围"):
        spec.validate()
    ok = _spec("X", offset=1.0, lo=-1.0, hi=1.0)
    ok.validate()  # 边界允许
    with pytest.raises(ValueError):
        prepare_rows([{"sample_id": "s1", "downwind_m": 10.0, "instrument_id": "GHOST"}],
                      {}, strict=True)


def test_coincident_converted_measured_points_are_retained():
    offsets = {"YL-RF-01": 0.8, "YL-RF-02": -0.6}
    rows, ctx = _shifted_demo(offsets, extra_coincident=True)
    result = analyze(rows, THRESHOLD, calibration=ctx)
    metrics = {m["label"]: m["value"] for m in result["metrics"]}
    assert metrics["换算后坐标重合且保留的实测位置"] >= 1
    # 32 个原始拟合点 + 1 个重合复测点 = 33 拟合；盲测 16；汇入 49。
    assert metrics["拟合与盲测通过后汇入的实测点"] == 49
    # 重合行确实进入拟合集合且坐标一致。
    prepared = prepare_rows(rows, ctx.specs)
    from src.business.survey import map_points
    training, holdout, pending, coincident = map_points(prepared)
    ids = {r["sample_id"] for r in training}
    assert "YL-T00-04" in ids and "YL-T00-04-X" in ids
    pair = [r for r in training if r["sample_id"] in ("YL-T00-04", "YL-T00-04-X")]
    assert len(pair) == 2
    assert all(abs(r["downwind_m"] - 4.0) < 1e-9 for r in pair)
    assert coincident >= 1


def test_calibrated_run_recovers_baseline_predictions():
    offsets = {"YL-RF-01": 0.8, "YL-RF-02": -0.6}
    rows, ctx = _shifted_demo(offsets)
    result = analyze(rows, THRESHOLD, calibration=ctx)
    by_id = {r["sample_id"]: r for r in result["rows"]}
    # 换算后坐标与原始演示一致，零误差偏移下预测数值与基线一致。
    assert by_id["YL-P01"]["downwind_m"] == 29.0
    assert by_id["YL-P01"]["depth_estimate_cm"] == pytest.approx(87.434, abs=0.01)
    assert 68 <= by_id["YL-P01"]["p95_low_cm"] <= 78
    assert by_id["YL-P01"]["decision"] == "深雪走廊核验"
    assert by_id["YL-P04"]["decision"] == "补测空白样带"
    assert by_id["YL-P06"]["decision"] == "补测阈值过渡"
    assert by_id["YL-P03"]["decision"] == "常规巡点"


def test_offset_error_widens_prediction_intervals():
    offsets = {"YL-RF-01": 0.0, "YL-RF-02": 0.0}
    rows_zero, ctx_zero = _shifted_demo(offsets, stds={"YL-RF-01": 0.0, "YL-RF-02": 0.0})
    rows_wide, ctx_wide = _shifted_demo(offsets, stds={"YL-RF-01": 0.6, "YL-RF-02": 0.6})
    base = {r["sample_id"]: r for r in analyze(rows_zero, THRESHOLD, ctx_zero)["rows"]}
    wide = {r["sample_id"]: r for r in analyze(rows_wide, THRESHOLD, ctx_wide)["rows"]}
    widened = [
        sid for sid in base
        if wide[sid]["interval_width_cm"] + 1e-6 >= base[sid]["interval_width_cm"]
    ]
    assert len(widened) == len(base)  # 截断后宽度对 sigma 仍单调不减
    assert any(wide[sid]["offset_interval_cm"] > 0 for sid in wide)
    # 至少一个位于下风坡面的固定桩位区间明显变宽。
    assert max(wide[s]["interval_width_cm"] - base[s]["interval_width_cm"] for s in base) > 0.5


def test_blind_depths_do_not_determine_offsets():
    # 偏移由校准上下文决定，换算过程不读取雪深：把盲测雪深改成任意值，
    # 逐点换算坐标与采用的偏移必须保持不变（盲测雪深不参与定偏）。
    offsets = {"YL-RF-01": 0.8, "YL-RF-02": -0.6}
    rows_a, ctx = _shifted_demo(offsets)
    prepared_a = prepare_rows(rows_a, ctx.specs, strict=True)
    rows_b = copy.deepcopy(rows_a)
    for row in rows_b:
        if row["split"] == "实测盲测":
            row["depth_cm"] = 999.0 if row["depth_cm"] is not None else None
    prepared_b = prepare_rows(rows_b, ctx.specs, strict=True)
    for a, b in zip(prepared_a, prepared_b):
        assert a["downwind_m"] == b["downwind_m"]
        assert a["raw_downwind_m"] == b["raw_downwind_m"]
        assert a["offset_m"] == b["offset_m"]
        assert a["offset_std_m"] == b["offset_std_m"]
    blind = [r for r in prepared_b if r["split"] == "实测盲测"]
    assert blind and {r["instrument_id"] for r in blind} == {"YL-RF-02"}
    assert all(abs(r["offset_m"] - (-0.6)) < 1e-9 for r in blind)


def test_fit_bias_from_checks():
    offset, std = fit_bias_from_checks([
        {"reference_m": 10.0, "reading_m": 10.3},
        {"reference_m": 20.0, "reading_m": 20.5},
        {"reference_m": 30.0, "reading_m": 30.2},
    ])
    assert offset == pytest.approx(0.3333333, abs=1e-6)
    assert std > 0
    single, _ = fit_bias_from_checks(
        [{"reference_m": 5, "reading_m": 5.2}])
    assert single == pytest.approx(0.2)


def test_csv_parser_accepts_legacy_and_alias_headers():
    columns = PROFILE["columns"]
    # 旧版 7 列 CSV（无仪器列）仍可解析，instrument_id 为 None（零偏移直通）。
    parsed = parse_csv(
        "sample_id,survey_round,transect,along_fence_m,downwind_m,split,depth_cm\n"
        "S1,R1,T1,0,10,实测拟合,12.5\n", columns)
    assert parsed[0]["instrument_id"] is None

    alias = render_csv(demo_rows()[:1], ["sample_id", "survey_round", "transect",
                                         "along_fence_m", "downwind_m", "split",
                                         "depth_cm", "instrument_id"])
    alias = alias.replace("instrument_id", "测距仪编号")
    parsed_alias = parse_csv(alias, columns)
    assert parsed_alias[0]["instrument_id"] == "YL-RF-01"

    with pytest.raises(ValueError, match="无法识别的列"):
        parse_csv("sample_id,bogus\nS1,x\n", columns)
