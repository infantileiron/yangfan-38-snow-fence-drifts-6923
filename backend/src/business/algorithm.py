from .priorities import CONFIRMED_DRIFT, ROUTINE, prioritize
from .surface import audit_surface, fit_surface, predict_intervals
from .survey import map_points


def analyze(rows, parameter):
    training, holdout, candidates = map_points(rows)
    model = fit_surface(training)
    mae, median_mae, coverage = audit_surface(model, holdout, training)
    # The untouched transects above measure generalization before reusing all observations.
    surface = fit_surface(training + holdout)
    output = [
        prioritize(row, interval, parameter)
        for row, interval in zip(candidates, predict_intervals(surface, candidates))
    ]
    prioritized = sum(point["decision"] != ROUTINE for point in output)
    return {
        "summary": f"{len(output)} 个网格候选中 {prioritized} 个需要走廊核验或补测。",
        "rows": output,
        "metrics": [
            {"label": "独立样线盲测 MAE（cm）", "value": round(mae, 4)},
            {"label": "中位数基线 MAE（cm）", "value": round(median_mae, 4)},
            {"label": "独立样线 95% 区间覆盖率", "value": round(coverage, 4)},
            {"label": "拟合与盲测通过后汇入的实测点", "value": len(training) + len(holdout)},
            {"label": "深雪下界达到阈值的候选点", "value": sum(point["decision"] == CONFIRMED_DRIFT for point in output)},
        ],
        "notes": [
            "先在独立样线评价固定各向异性核的雪深预测误差和区间覆盖，过门槛后以全体实测点重建此轮雪深图。",
            "输出 95% 模型区间包括拟设测量噪声，雪深显示截断至零。阈值跨越与宽区间优先做实测补充。",
            "同轮模拟导雪栅数据用于演示。现场走线只消费已签的排程样点。",
        ],
    }
