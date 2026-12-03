"""真实进程栈冒烟：HTTP 提交 -> Redis 唤醒 -> 独立 worker 计算 -> 轮询 -> 发布面。"""
import sys
import time

import httpx

BASE = "http://127.0.0.1:19528"


def main():
    with httpx.Client(base_url=BASE, timeout=30) as http:
        r = http.post("/api/auth/login", json={
            "email": "analyst@demo.local", "password": "Yangfan-demo-2026"})
        assert r.status_code == 200, r.text
        headers = {"Authorization": f"Bearer {r.json()['token']}"}

        state = http.get("/api/calibration-state", headers=headers).json()
        print("calibration revision:", state["revision"],
              "instruments:", [i["code"] for i in state["instruments"]])
        assert {i["code"] for i in state["instruments"]} >= {"YL-RF-01", "YL-RF-02"}

        datasets = http.get("/api/datasets", headers=headers).json()
        seed = next(d for d in datasets if "S09" in d["name"])
        print("seed dataset:", seed["id"], seed["name"], "rows:", seed["count"])

        r = http.post("/api/runs", headers=headers,
                      json={"dataset_id": seed["id"], "label": "live-smoke", "parameter": 57})
        assert r.status_code == 202, r.text
        run_id = r.json()["id"]
        print("queued run:", run_id, "binding rev:", r.json()["calibration_revision"])

        final = None
        for _ in range(90):
            run = http.get(f"/api/runs/{run_id}", headers=headers).json()
            if run["status"] in ("succeeded", "failed"):
                final = run
                break
            time.sleep(1)
        assert final is not None, "run did not finish in time"
        print("final status:", final["status"], "error:", final.get("error"))
        assert final["status"] == "succeeded", final.get("error")

        rows = {row["sample_id"]: row for row in final["result"]["rows"]}
        p01 = rows["YL-P01"]
        print("YL-P01:", {k: p01[k] for k in ("downwind_m", "instrument_id", "offset_m",
                                               "depth_estimate_cm", "p95_low_cm", "decision")})
        assert p01["decision"] == "深雪走廊核验"
        assert 68 <= p01["p95_low_cm"] <= 78
        assert 82 <= p01["depth_estimate_cm"] <= 92
        assert rows["YL-P04"]["decision"] == "补测空白样带"
        assert rows["YL-P06"]["decision"] == "补测阈值过渡"
        assert rows["YL-P03"]["decision"] == "常规巡点"

        packets = http.get(f"/api/domain/snow-transect-packets/{run_id}", headers=headers)
        assert packets.status_code == 200, packets.text
        print("packets transects:", [p["transect"] for p in packets.json()["transect_packets"]])

        csv_resp = http.get(f"/api/runs/{run_id}/csv", headers=headers)
        assert csv_resp.status_code == 200 and "offset_m" in csv_resp.text
        print("run csv bytes:", len(csv_resp.content))

        # 校准更新后，真实 HTTP 发布面立即拦截旧运行。
        inst = http.get("/api/instruments", headers=headers).json()
        code = next(i["id"] for i in inst if i["code"] == "YL-RF-01")
        r = http.post("/api/calibrations", headers=headers, json={
            "instrument_id": code, "offset_m": 0.05,
            "range_min_m": -2.0, "range_max_m": 2.0, "offset_std_m": 0.05,
            "note": "live smoke 更新"})
        assert r.status_code == 201, r.text
        new_rev = r.json()["revision"]
        print("calibration advanced to rev", new_rev)
        stale = http.get(f"/api/runs/{run_id}", headers=headers).json()
        assert stale["calibration_fresh"] is False
        blocked = http.get(f"/api/domain/snow-transect-packets/{run_id}", headers=headers)
        assert blocked.status_code == 409, blocked.text
        print("stale packets blocked:", blocked.status_code, blocked.json()["detail"])

    print("LIVE SMOKE PASSED ✅")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        sys.exit(1)
