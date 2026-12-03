from math import exp, sin
from random import Random

#: 演示班次两台测距仪的台账编号；校准种子为零偏差（offset=0），
#: 因此换算前后坐标与既有核对断言完全一致。
DEMO_INSTRUMENTS = ("YL-RF-01", "YL-RF-02")

#: 沿栅桩号 -> 测距仪：同一连接样线始终由同台仪器量测，共用一个偏移量。
_MEASURED_INSTRUMENT_BY_ALONG = {
    0: "YL-RF-01",
    28: "YL-RF-01",
    56: "YL-RF-01",
    14: "YL-RF-02",
    42: "YL-RF-02",
    70: "YL-RF-02",
}

#: 待补测样线沿用其样线包所属仪器。
_CANDIDATE_INSTRUMENT_BY_TRANSECT = {
    "YL-T35": "YL-RF-01",
    "YL-T91": "YL-RF-02",
    "YL-T06": "YL-RF-01",
    "YL-T63": "YL-RF-02",
    "YL-T112": "YL-RF-01",
}


def snow_depth(along, downwind):
    crest = 25 + 4 * sin(along / 19)
    peak = 63 + 15 * exp(-((along - 31) / 23) ** 2)
    return 7 + peak * exp(-((downwind - crest) / 13) ** 2) + 3.5 * sin(along / 16)


def sample(sample_id, transect, along, downwind, stage, depth=None, instrument_id=None):
    return {
        "sample_id": sample_id, "survey_round": "YL-1129-S09",
        "transect": transect, "along_fence_m": along, "downwind_m": downwind,
        "split": stage, "depth_cm": depth, "instrument_id": instrument_id or "",
    }


def demo_rows():
    rng = Random(382026)
    rows = []
    for along in (0, 14, 28, 42, 56, 70):
        stage = "实测盲测" if along in (14, 42) else "实测拟合"
        name = f"YL-T{along:02}"
        instrument = _MEASURED_INSTRUMENT_BY_ALONG[along]
        for downwind in (4, 11, 18, 25, 32, 39, 46, 53):
            depth = round(max(0.0, snow_depth(along, downwind) + rng.gauss(0, 1.25)), 2)
            rows.append(sample(f"{name}-{downwind:02}", name, along, downwind, stage, depth, instrument))

    points = [
        ("P01", 35, 29), ("P02", 35, 14), ("P03", 35, 50), ("P04", 91, 32),
        ("P05", 91, 52), ("P06", 6, 23), ("P07", 63, 34), ("P08", 63, 46),
        ("P09", 112, 10), ("P10", 112, 56),
    ]
    for index, along, downwind in points:
        transect = f"YL-T{along:02}"
        instrument = _CANDIDATE_INSTRUMENT_BY_TRANSECT[transect]
        rows.append(sample(f"YL-{index}", transect, along, downwind, "待补测", None, instrument))
    return rows
