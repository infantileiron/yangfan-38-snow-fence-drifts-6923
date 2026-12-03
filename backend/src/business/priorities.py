CONFIRMED_DRIFT = "深雪走廊核验"
INTERVAL_CROSSES = "补测阈值过渡"
WIDE_INTERVAL = "补测空白样带"
ROUTINE = "常规巡点"

WIDTH_LIMIT_CM = 44
PRIORITY = {CONFIRMED_DRIFT: 0, INTERVAL_CROSSES: 1, WIDE_INTERVAL: 2, ROUTINE: 3}


def prioritize(point, interval, threshold):
    estimated, lower, upper = map(float, interval)
    width = upper - lower
    if lower >= threshold:
        action = CONFIRMED_DRIFT
    elif width >= WIDTH_LIMIT_CM:
        action = WIDE_INTERVAL
    elif lower < threshold <= upper:
        action = INTERVAL_CROSSES
    else:
        action = ROUTINE
    return {
        "sample_id": point["sample_id"],
        "transect": point["transect"],
        "along_fence_m": point["along_fence_m"],
        "downwind_m": point["downwind_m"],
        "depth_estimate_cm": round(estimated, 3),
        "p95_low_cm": round(lower, 3),
        "p95_high_cm": round(upper, 3),
        "interval_width_cm": round(width, 3),
        "decision": action,
    }
