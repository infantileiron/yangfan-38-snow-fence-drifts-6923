"""测距仪零点偏差（偏移量）换算与校准约束。

业务约定
--------
两台（或多台）测距仪给出的 ``downwind_m`` 是仪器读数，存在恒定零点偏差。
校准记录给出每台仪器共用的偏移量 ``offset_m``（定义为 **读数 − 真值**，
正值表示读数偏大）以及该偏移量允许取值的校准范围 ``[range_min_m,
range_max_m]`` 和偏移误差 ``offset_std_m``（1σ，米）。

换算口径：

    真实下风距离 = 仪器读数 - offset_m

同一台仪器的全部测点共用同一个偏移量；偏移量必须落在校准范围内。
盲测样线的雪深从不参与偏移确定——偏移只来自校准记录（以及仅使用拟合
测点的重合核对），本模块不读取任何雪深字段。
"""

from dataclasses import dataclass, field
from math import isfinite

#: 未登记仪器的历史数据走零偏移直通口径。
LEGACY_CODE = None


@dataclass(frozen=True)
class CalibrationSpec:
    """一台测距仪在某个校准版本下生效的偏移参数。"""

    instrument_code: str
    record_id: str
    revision: int
    offset_m: float
    range_min_m: float
    range_max_m: float
    offset_std_m: float = 0.0

    def validate(self) -> None:
        values = (self.offset_m, self.range_min_m, self.range_max_m, self.offset_std_m)
        if not all(isfinite(float(v)) for v in values):
            raise ValueError(f"测距仪 {self.instrument_code} 的校准数值必须是有限数字。")
        if self.range_min_m > self.range_max_m:
            raise ValueError(
                f"测距仪 {self.instrument_code} 的校准范围无效："
                f"下限 {self.range_min_m:g} m 大于上限 {self.range_max_m:g} m。"
            )
        if not (self.range_min_m <= self.offset_m <= self.range_max_m):
            raise ValueError(
                f"测距仪 {self.instrument_code} 共用偏移量 {self.offset_m:g} m "
                f"超出校准范围 [{self.range_min_m:g}, {self.range_max_m:g}] m；"
                "请核对校准记录后再计算。"
            )
        if self.offset_std_m < 0:
            raise ValueError(f"测距仪 {self.instrument_code} 的偏移误差不能为负。")

    @property
    def correction_m(self) -> float:
        """加到读数上的修正量（即 -offset_m）。"""
        return -self.offset_m


@dataclass(frozen=True)
class CalibrationContext:
    """一次计算单绑定的校准版本与各仪器生效偏移。"""

    revision: int
    specs: dict[str, CalibrationSpec] = field(default_factory=dict)

    def spec_for(self, instrument_code: str | None) -> CalibrationSpec | None:
        if not instrument_code:
            return None
        return self.specs.get(instrument_code)


def fit_bias_from_checks(checks) -> tuple[float, float]:
    """从校准核对点（已知真值距离 vs 仪器读数）估计零点偏差。

    偏差模型为 ``reading = reference + bias``，故单点偏差为
    ``reading - reference``；共用偏移取均值，偏移误差取均值的标准误
    （单点时退化为残差标准差，至少给 1 mm 下限避免零方差）。

    返回 ``(offset_m, offset_std_m)``。
    """
    deviations = []
    for item in checks:
        if isinstance(item, dict):
            reference = _first_number(
                item, ("reference_m", "true_m", "truth_m", "reference", "true_distance_m", "已知距离", "真值")
            )
            reading = _first_number(
                item, ("reading_m", "measured_m", "observed_m", "reading", "measured_distance_m", "读数", "实测距离")
            )
        else:
            reference, reading = float(item[0]), float(item[1])
        if reference is None or reading is None:
            raise ValueError("校准核对点需要同时提供已知距离与仪器读数。")
        deviations.append(float(reading) - float(reference))
    if not deviations:
        raise ValueError("校准记录至少需要一个校准核对点。")
    offset = sum(deviations) / len(deviations)
    if len(deviations) >= 2:
        mean = offset
        var = sum((d - mean) ** 2 for d in deviations) / (len(deviations) - 1)
        std = (var / len(deviations)) ** 0.5
    else:
        std = 0.0
    return offset, max(std, 0.001)


def _first_number(payload: dict, names) -> float | None:
    for name in names:
        if name in payload and payload[name] not in (None, ""):
            try:
                return float(payload[name])
            except (TypeError, ValueError):
                continue
    return None


def normalize_instrument_code(value) -> str | None:
    if value is None:
        return None
    code = str(value).strip()
    return code or None


def correct_downwind(raw_downwind: float, offset_m: float) -> float:
    """单点换算：校正后距离 = 仪器读数 − 零点偏差（读数−真值）。"""
    return float(raw_downwind) - float(offset_m)


def apply_calibration(raw_downwind: float, spec: "CalibrationSpec") -> float:
    """按某台仪器的共用校准偏移换算单个下风读数。"""
    spec.validate()
    return correct_downwind(raw_downwind, spec.offset_m)


def prepare_rows(rows, specs: dict[str, CalibrationSpec] | None, *, strict: bool = True):
    """按仪器共用偏移换算原始测点，返回带换算痕迹的新行列表。

    * 保留全部原始记录（包括换算后坐标重合的实测点），绝不归并或删除；
    * 每行写入 ``raw_downwind_m``（原始读数）、``downwind_m``（换算后
      坐标）、``instrument_id``、``offset_m``、``offset_std_m``；
    * 没有仪器编号的历史数据按零偏移直通；
    * ``strict=True``（运行链路，校准上下文来自数据库）时，使用了未绑定
      校准的仪器直接报错；``strict=False``（无上下文的直接算法调用）时
      对未知仪器按零偏移直通，保持旧口径可独立调用。
    """
    specs = specs or {}
    prepared = []
    for row in rows:
        code = normalize_instrument_code(row.get("instrument_id"))
        raw_downwind = float(row["downwind_m"])
        new_row = dict(row)
        new_row["instrument_id"] = code or ""
        new_row["raw_downwind_m"] = raw_downwind
        spec = specs.get(code) if code is not None else None
        if code is None or spec is None:
            if code is not None and spec is None and strict:
                raise ValueError(
                    f"测点 {row.get('sample_id', '?')} 使用的测距仪「{code}」"
                    "没有绑定的校准记录，无法换算下风距离；请先核对仪器与校准记录。"
                )
            new_row["offset_m"] = 0.0
            new_row["offset_std_m"] = 0.0
            new_row["downwind_m"] = raw_downwind
        else:
            spec.validate()
            new_row["offset_m"] = spec.offset_m
            new_row["offset_std_m"] = spec.offset_std_m
            new_row["downwind_m"] = raw_downwind - spec.offset_m
        prepared.append(new_row)
    return prepared


def offset_std_array(rows):
    """供预测区间传播偏移误差使用的逐点 1σ（米）数组。"""
    import numpy as np

    return np.asarray(
        [float(row.get("offset_std_m") or 0.0) for row in rows],
        dtype=float,
    )


# 语义别名，便于不同调用口径直接引用。
apply_offset = apply_calibration
resolve_offsets = prepare_rows
