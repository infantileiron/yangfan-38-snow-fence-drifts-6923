from .calibration import CalibrationContext, offset_std_array, prepare_rows
from .priorities import CONFIRMED_DRIFT, ROUTINE, prioritize
from .surface import audit_surface, fit_surface, predict_bands
from .survey import map_points


def analyze(rows, parameter, calibration=None):
    context = calibration if isinstance(calibration, CalibrationContext) else None
    # 先按各仪器生效校准把原始下风读数换算到统一坐标；重合实测点全部保留。
    # 运行链路传入数据库校准上下文（严格核对）；直接调用保持旧口径直通。
    prepared = prepare_rows(
        rows, context.specs if context is not None else None,
        strict=context is not None,
    )
    training, holdout, candidates, coincident = map_points(prepared)
    model = fit_surface(training)
    # 盲测只用于门槛评价；其雪深从不参与偏移确定，区间可计入偏移误差。
    holdout_std = offset_std_array(holdout)
    mae, median_mae, coverage = audit_surface(model, holdout, training, holdout_std)
    # 门槛通过后用同轮全体实测点（含盲测）重建雪深场。
    surface = fit_surface(training + holdout)
    candidate_std = offset_std_array(candidates)
    bands = predict_bands(surface, candidates, candidate_std)
    output = []
    for row, band in zip(candidates, bands):
        point = prioritize(row, band[:3], parameter)
        _, _, _, offset_half_cm = band
        point.update({
            "instrument_id": row.get("instrument_id") or "",
            "raw_downwind_m": round(float(row["raw_downwind_m"]), 4),
            "offset_m": round(float(row["offset_m"]), 4),
            "offset_std_m": round(float(row["offset_std_m"]), 4),
            "offset_interval_cm": round(float(offset_half_cm), 3),
        })
        output.append(point)
    prioritized = sum(point["decision"] != ROUTINE for point in output)
    return {
        "summary": f"{len(output)} 个网格候选中 {prioritized} 个需要走廊核验或补测。",
        "rows": output,
        "metrics": [
            {"label": "独立样线盲测 MAE（cm）", "value": round(mae, 4)},
            {"label": "中位数基线 MAE（cm）", "value": round(median_mae, 4)},
            {"label": "独立样线 95% 区间覆盖率", "value": round(coverage, 4)},
            {"label": "拟合与盲测通过后汇入的实测点", "value": len(training) + len(holdout)},
            {"label": "换算后坐标重合且保留的实测位置", "value": coincident},
            {"label": "本轮绑定校准版本", "value": context.revision if context is not None else 0},
            {"label": "深雪下界达到阈值的候选点", "value": sum(point["decision"] == CONFIRMED_DRIFT for point in output)},
        ],
        "notes": [
            "先在独立样线评价固定各向异性核的雪深预测误差和区间覆盖，过门槛后以全体实测点重建此轮雪深图。",
            "下风距离按各测距仪生效校准的共用零点偏移换算（修正=读数-偏移），偏移量限定在校准范围内；换算后重合的实测点全部保留。",
            "偏移仅来自校准记录，实测盲测雪深不参与定偏；固定桩位的 95% 区间已按梯度传播计入偏移误差。",
            "校准记录更新后旧运行立即失效，须按新校准重算并再次通过盲测门槛才能发布。",
            "输出 95% 模型区间包括拟设测量噪声，雪深显示截断至零。阈值跨越与宽区间优先做实测补充。",
            "同轮模拟导雪栅数据用于演示。现场走线只消费已签的排程样点。",
        ],
    }
