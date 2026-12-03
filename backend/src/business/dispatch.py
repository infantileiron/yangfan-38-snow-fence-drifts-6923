from collections import defaultdict

from .priorities import PRIORITY, ROUTINE


def work_packets(rows, approved):
    by_transect = defaultdict(list)
    for row in rows:
        by_transect[row["transect"]].append(row)
    authorized = set(approved)
    packets = []
    for name, points in sorted(by_transect.items()):
        urgent = [point for point in points if point["decision"] != ROUTINE]
        ranked = sorted(urgent, key=lambda row: (PRIORITY[row["decision"]], -row["interval_width_cm"], row["sample_id"]))
        route = [point for point in urgent if point["sample_id"] in authorized]
        route.sort(key=lambda point: point["downwind_m"])
        packets.append({
            "transect": name,
            "along_fence_m": points[0]["along_fence_m"],
            "recommended_order": [point["sample_id"] for point in ranked],
            "signed_route": [
                {"sample_id": point["sample_id"], "downwind_m": point["downwind_m"], "task": point["decision"]}
                for point in route
            ],
            "route_reach_m": route[-1]["downwind_m"] if route else 0,
        })
    return {"rows": rows, "transect_packets": packets}
