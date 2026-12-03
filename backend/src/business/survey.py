from collections import defaultdict

import numpy as np

STAGES = ("实测拟合", "实测盲测", "待补测")
MAX_FIT_POINTS = 400


def map_points(rows):
    campaigns = {row["survey_round"] for row in rows}
    if len(campaigns) != 1:
        raise ValueError("只接受同一场风雪后的测深轮次。请按轮次分别计算。")
    by_stage = defaultdict(list)
    transects = {}
    known_locations = set()
    for row in sorted(rows, key=lambda row: (row["transect"], row["downwind_m"], row["sample_id"])):
        stage = row["split"]
        depth = row["depth_cm"]
        if (depth is None) != (stage == "待补测"):
            raise ValueError(f"{row['sample_id']} 的测深值与记录阶段不一致。")
        transect = row["transect"]
        across = row["along_fence_m"]
        if transects.setdefault(transect, across) != across:
            raise ValueError(f"样线 {transect} 的沿栅坐标不一致。")
        location = (across, row["downwind_m"])
        if location in known_locations:
            raise ValueError(f"{row['sample_id']} 的测点坐标已出现。请先归并同点记录。")
        known_locations.add(location)
        by_stage[stage].append(row)
    training, holdout, pending = (by_stage[stage] for stage in STAGES)
    if not 20 <= len(training) <= MAX_FIT_POINTS or len(holdout) < 6 or not pending:
        raise ValueError("每轮至少需 20 个拟合点、6 个盲测点和 1 个候选点，拟合点最多 400 个。")
    training_transects = {row["transect"] for row in training}
    holdout_transects = {row["transect"] for row in holdout}
    if len(training_transects) < 3 or training_transects & holdout_transects:
        raise ValueError("至少保留三条拟合样线，盲测样线必须与拟合样线分开。")
    if np.ptp([row["depth_cm"] for row in training]) <= 5:
        raise ValueError("拟合点雪深变化不足 5 cm，无法建立此轮堆雪曲面。")
    return training, holdout, pending


def locations(rows):
    return [[row["along_fence_m"], row["downwind_m"]] for row in rows]
