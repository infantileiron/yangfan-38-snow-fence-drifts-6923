"""端到端业务规则核验：FastAPI TestClient + SQLite + 真实 executor。

覆盖：仪器/校准登记与导入前核对、偏移换算与重合点保留、区间偏移误差、
校准更新即时失效、旧任务落盘拦截、新校准重算过盲测后发布/签发/导出、
旧格式 CSV 兼容、别名路径、角色权限与审计。
"""
import os
import shutil
import sys
from pathlib import Path

ROOT = Path("/workspace/backend")
VERIFY = Path("/workspace/verify")
DB_PATH = VERIFY / "e2e.db"
ART = VERIFY / "artifacts"

shutil.rmtree(ART, ignore_errors=True)
DB_PATH.unlink(missing_ok=True)
ART.mkdir(parents=True, exist_ok=True)

os.environ.setdefault("DATABASE_URL", f"sqlite:///{DB_PATH}")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6399/0")
os.environ["JWT_SECRET"] = "e2e-local-secret-at-least-32-characters-long-0123456789"
os.environ["JWT_ISSUER"] = "yangfan-e2e"
os.environ["ARTIFACTS_DIR"] = str(ART)
os.environ["SEED_DEMO"] = "true"
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from src.business.demo import demo_rows  # noqa: E402
from src.business.profile import PROFILE  # noqa: E402
from src.config.settings import Session  # noqa: E402
from src.main import app  # noqa: E402
from src.services import calibrations, executor  # noqa: E402
from src.utils.csv_data import render_csv  # noqa: E402

PASS = []


def check(name, condition, detail=""):
    if condition:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        print(f"  ❌ {name} {detail}")
        raise AssertionError(f"检查失败: {name} {detail}")


def login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": "Yangfan-demo-2026"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def drain_worker():
    """在本进程内把队列中的计算单全部用真实 claim/execute 跑完。"""
    jobs = 0
    while True:
        job = executor.claim()
        if job is None:
            break
        executor.execute(job)
        jobs += 1
    return jobs


def calibrated_csv(codes_offsets, *, extra_coincident=False, legacy=False):
    if legacy:
        # 原始快照口径：7 列、无仪器列，坐标即换算坐标。
        keys = ["sample_id", "survey_round", "transect", "along_fence_m",
                "downwind_m", "split", "depth_cm"]
        return render_csv(demo_rows(), keys)
    rows = demo_rows()
    mapping = {"YL-RF-01": "E2E-A", "YL-RF-02": "E2E-B"}
    for row in rows:
        old = row["instrument_id"]
        new_code = mapping[old]
        row["instrument_id"] = new_code
        row["downwind_m"] = round(row["downwind_m"] + codes_offsets[new_code], 6)
    if extra_coincident:
        base = next(r for r in rows if r["sample_id"] == "YL-T00-04")
        rows.append({
            "sample_id": "YL-T00-04-X", "survey_round": base["survey_round"],
            "transect": "YL-T00", "along_fence_m": 0.0,
            "downwind_m": round(4.0 + codes_offsets["E2E-B"], 6),
            "split": "实测拟合", "depth_cm": base["depth_cm"] + 0.4,
            "instrument_id": "E2E-B",
        })
    keys = [c["key"] for c in PROFILE["columns"]]
    return render_csv(rows, keys)


with TestClient(app) as client:
    analyst = login(client, "analyst@demo.local")
    reviewer = login(client, "reviewer@demo.local")
    viewer = login(client, "viewer@demo.local")
    print("1) 启动种子与台账核对")
    r = client.get("/api/instruments", headers=analyst)
    check("种子仪器列表 200", r.status_code == 200, r.text)
    codes = {i["code"]: i for i in r.json()}
    check("两台演示测距仪已登记", {"YL-RF-01", "YL-RF-02"} <= set(codes), str(codes.keys()))
    check("种子校准零偏移", codes["YL-RF-01"]["active_calibration"]["offset_m"] == 0.0)
    state = client.get("/api/calibration-state", headers=analyst).json()
    check("初始校准版本=2（两条种子记录）", state["revision"] == 2, str(state["revision"]))

    print("2) 导入前核对：未登记仪器 / 无校准 / 越界偏移全部拒收")
    bad_csv = render_csv([{
        "sample_id": "X1", "survey_round": "R1", "transect": "T1",
        "along_fence_m": 0, "downwind_m": 10, "split": "实测拟合",
        "depth_cm": 10, "instrument_id": "GHOST-9",
    }], [c["key"] for c in PROFILE["columns"]])
    r = client.post("/api/datasets", headers=analyst, json={"name": "坏数据-未知仪器", "csv": bad_csv})
    check("未知仪器导入 422", r.status_code == 422 and "未登记" in r.text, r.text)

    r = client.post("/api/instruments", headers=analyst, json={"code": "E2E-A", "name": "E2E甲机"})
    check("登记 E2E-A 201", r.status_code == 201, r.text)
    bad_csv2 = bad_csv.replace("GHOST-9", "E2E-A").replace("X1", "X2")
    r = client.post("/api/datasets", headers=analyst, json={"name": "坏数据-无校准", "csv": bad_csv2})
    check("无校准记录导入 422", r.status_code == 422 and "缺少校准记录" in r.text, r.text)

    r = client.post("/api/calibrations", headers=analyst,
                    json={"instrument_id": "E2E-A", "offset_m": 9.9,
                          "range_min_m": -1, "range_max_m": 1})
    check("偏移超出校准范围 422", r.status_code == 422 and "超出校准范围" in r.text, r.text)

    r = client.post("/api/calibrations", headers=analyst,
                    json={"instrument_id": "E2E-A", "offset_m": 0.8,
                          "range_min_m": -3, "range_max_m": 3, "offset_std_m": 0.1})
    check("E2E-A 校准录入 rev3", r.status_code == 201 and r.json()["revision"] == 3, r.text)
    r = client.post("/api/instruments", headers=analyst, json={"code": "E2E-B", "name": "E2E乙机"})
    check("登记 E2E-B 201", r.status_code == 201, r.text)
    r = client.post("/api/calibrations", headers=analyst,
                    json={"instrument_id": "E2E-B", "offset_m": -0.6,
                          "range_min_m": -3, "range_max_m": 3, "offset_std_m": 0.15})
    check("E2E-B 校准录入 rev4", r.status_code == 201 and r.json()["revision"] == 4, r.text)

    print("3) 导入带偏移的原始测点（raw = true + offset）")
    csv_text = calibrated_csv({"E2E-A": 0.8, "E2E-B": -0.6}, extra_coincident=True)
    r = client.post("/api/datasets", headers=analyst,
                    json={"name": "E2E-两台测距仪偏移数据", "csv": csv_text})
    check("校准后数据导入 200", r.status_code == 200 and r.json()["created"] is True, r.text)
    dataset_id = r.json()["id"]
    detail = client.get(f"/api/datasets/{dataset_id}", headers=analyst).json()
    first_a = next(row for row in detail["rows"] if row["sample_id"] == "YL-T00-04")
    check("库存保留原始读数 4.8（未被换算覆盖）", abs(first_a["downwind_m"] - 4.8) < 1e-9, str(first_a))
    check("重合复测原始行已收入", any(row["sample_id"] == "YL-T00-04-X" for row in detail["rows"]))

    print("4) 提交 R1 并由真实 worker 执行（绑定 rev4）")
    r = client.post("/api/runs", headers=analyst,
                    json={"dataset_id": dataset_id, "label": "E2E-R1-旧校准", "parameter": 57})
    check("提交 R1 202", r.status_code == 202, r.text)
    r1 = r.json()
    check("R1 绑定校准版本 4", r1["calibration_revision"] == 4, str(r1))
    drained = drain_worker()
    check("worker 至少执行 1 个任务", drained >= 1, str(drained))
    r = client.get(f"/api/runs/{r1['id']}", headers=analyst)
    run1 = r.json()
    check("R1 成功", run1["status"] == "succeeded", str(run1.get("error")))
    check("R1 校准仍新鲜", run1["calibration_fresh"] is True)
    rows1 = {row["sample_id"]: row for row in run1["result"]["rows"]}
    p01 = rows1["YL-P01"]
    check("P01 换算回 29.0 / offset=0.8 / raw=29.8",
          p01["downwind_m"] == 29.0 and p01["offset_m"] == 0.8 and p01["raw_downwind_m"] == 29.8,
          str(p01))
    p04 = rows1["YL-P04"]
    check("P04 属 E2E-B：换算 32.0 / offset=-0.6 / raw=31.4",
          p04["downwind_m"] == 32.0 and p04["offset_m"] == -0.6 and p04["raw_downwind_m"] == 31.4,
          str(p04))
    metrics1 = {m["label"]: m["value"] for m in run1["result"]["metrics"]}
    check("重合实测位置计数 >=1 且汇入 49 点",
          metrics1["换算后坐标重合且保留的实测位置"] >= 1
          and metrics1["拟合与盲测通过后汇入的实测点"] == 49, str(metrics1))
    check("R1 过盲测门槛（MAE 远低于基线 90%）", metrics1["独立样线盲测 MAE（cm）"] < metrics1["中位数基线 MAE（cm）"] * 0.9)
    check("P01 业务断言保持（深雪核验/区间）",
          p01["decision"] == "深雪走廊核验" and 68 <= p01["p95_low_cm"] <= 78
          and 82 <= p01["depth_estimate_cm"] <= 92, str(p01))
    check("偏移误差已计入区间（存在 offset_interval_cm>0）",
          any(row["offset_interval_cm"] > 0 for row in run1["result"]["rows"]))

    print("5) R1 发布面可用：样线包 / 明细 CSV")
    r = client.get(f"/api/domain/snow-transect-packets/{r1['id']}", headers=analyst)
    check("样线包 200", r.status_code == 200, r.text[:300])
    packets = r.json()["transect_packets"]
    t35 = next(p for p in packets if p["transect"] == "YL-T35")
    check("YL-T35 包内含推荐次序", "YL-P01" in t35["recommended_order"])
    r = client.get(f"/api/runs/{r1['id']}/csv", headers=analyst)
    check("结果 CSV 200 且含偏移列", r.status_code == 200 and "offset_m" in r.text and "YL-P01" in r.text,
          r.text[:200])

    print("6) 校准更新（E2E-A 0.8→1.2，rev5）：旧预测立即失效")
    r = client.post("/api/calibrations", headers=analyst,
                    json={"instrument_id": "E2E-A", "offset_m": 1.2,
                          "range_min_m": -3, "range_max_m": 3, "offset_std_m": 0.2,
                          "note": "现场复核后更新零点偏差"})
    check("校准更新 rev5", r.status_code == 201 and r.json()["revision"] == 5, r.text)
    r = client.get(f"/api/runs/{r1['id']}", headers=analyst)
    run1b = r.json()
    check("R1 详情标记校准失效", run1b["calibration_fresh"] is False
          and run1b["calibration_current_revision"] == 5 and run1b["status"] == "succeeded",
          str({k: run1b.get(k) for k in ("status", "calibration_fresh", "calibration_current_revision")}))
    r = client.get(f"/api/domain/snow-transect-packets/{r1['id']}", headers=analyst)
    check("旧运行样线包 409", r.status_code == 409 and "校准" in r.text, r.text)
    r = client.get(f"/api/runs/{r1['id']}/csv", headers=analyst)
    check("旧运行 CSV 导出 409", r.status_code == 409, r.text)
    r = client.post(f"/api/runs/{r1['id']}/review", headers=reviewer,
                    json={"decision": "approve", "samples": ["YL-P01"], "note": "试图签发已失效旧预测"})
    check("旧运行签审 409", r.status_code == 409 and "校准" in r.text, r.text)
    r = client.get("/api/audit", headers=viewer)
    actions = [e["action"] for e in r.json()]
    check("审计含校准记录与旧预测失效事件",
          "calibration_recorded" in actions and "run_prediction_invalidated" in actions, str(actions))

    print("7) 按新校准重算 R2（绑定 rev5）并发布")
    r = client.post("/api/runs", headers=analyst,
                    json={"dataset_id": dataset_id, "label": "E2E-R2-新校准", "parameter": 57})
    r2 = r.json()
    check("R2 绑定 rev5", r2["calibration_revision"] == 5)
    drain_worker()
    run2 = client.get(f"/api/runs/{r2['id']}", headers=analyst).json()
    check("R2 重算成功（过盲测）", run2["status"] == "succeeded", str(run2.get("error")))
    check("R2 校准新鲜", run2["calibration_fresh"] is True)
    p01r2 = {row["sample_id"]: row for row in run2["result"]["rows"]}["YL-P01"]
    check("R2 使用新偏移 1.2：P01 offset=1.2 / 换算 28.6",
          p01r2["offset_m"] == 1.2 and abs(p01r2["downwind_m"] - 28.6) < 1e-9
          and abs(p01r2["raw_downwind_m"] - 29.8) < 1e-9, str(p01r2))
    r = client.get(f"/api/domain/snow-transect-packets/{r2['id']}", headers=analyst)
    check("R2 样线包 200（重算后可发布）", r.status_code == 200, r.text[:300])

    print("8) 算到一半校准再更新（rev6）：已认领旧任务落盘被拦截")
    r = client.post("/api/runs", headers=analyst,
                    json={"dataset_id": dataset_id, "label": "E2E-R3-中途过期", "parameter": 57})
    r3 = r.json()
    job = executor.claim()
    check("R3 已被 worker 认领（job 对应 R3）", job is not None and job[0] == r3["id"], str(job[:2] if job else None))
    r = client.post("/api/calibrations", headers=analyst,
                    json={"instrument_id": "E2E-B", "offset_m": -0.9,
                          "range_min_m": -3, "range_max_m": 3, "offset_std_m": 0.2})
    check("中途校准更新 rev6", r.status_code == 201 and r.json()["revision"] == 6, r.text)
    executor.execute(job)  # 模拟旧任务算完落盘
    run3 = client.get(f"/api/runs/{r3['id']}", headers=analyst).json()
    check("R3 被判定 failed 且说明校准过期",
          run3["status"] == "failed" and "校准" in (run3["error"] or "") and run3["result"] is None,
          str(run3.get("error")))
    r = client.get(f"/api/domain/snow-transect-packets/{r3['id']}", headers=analyst)
    check("R3 样线包 409（半成品不发布）", r.status_code == 409, r.text)

    print("9) 最新校准下重算 R4，过盲测后签发并导出交接单")
    r = client.post("/api/runs", headers=analyst,
                    json={"dataset_id": dataset_id, "label": "E2E-R4-最新校准", "parameter": 57})
    r4 = r.json()
    check("R4 绑定 rev6", r4["calibration_revision"] == 6)
    drain_worker()
    run4 = client.get(f"/api/runs/{r4['id']}", headers=analyst).json()
    check("R4 重算成功", run4["status"] == "succeeded", str(run4.get("error")))
    r4_rows = {row["sample_id"]: row for row in run4["result"]["rows"]}
    check("R4 E2E-B 新偏移 -0.9 生效（P04 raw31.4 换算 32.3）",
          abs(r4_rows["YL-P04"]["downwind_m"] - 32.3) < 1e-9
          and r4_rows["YL-P04"]["offset_m"] == -0.9, str(r4_rows["YL-P04"]))
    r = client.post(f"/api/runs/{r4['id']}/review", headers=reviewer,
                    json={"decision": "approve", "samples": ["YL-P01"], "note": "新校准重算盲测通过，签发 YL-P01"})
    check("R4 复核签发 201", r.status_code == 201, r.text)
    r = client.get(f"/api/runs/{r4['id']}/handoff.csv", headers=reviewer)
    check("交接单 200 且含 YL-P01", r.status_code == 200 and "YL-P01" in r.text, r.text[:300])
    import csv as _csv
    import io as _io
    handoff_rows = list(_csv.DictReader(_io.StringIO(r.text.lstrip("\ufeff"))))
    hp01 = next((x for x in handoff_rows if x["sample_id"] == "YL-P01"), None)
    check("交接单 YL-P01 坐标为新校准换算值 28.6",
          hp01 is not None and abs(float(hp01["downwind_m"]) - 28.6) < 1e-6, str(hp01))

    print("10) 旧版 7 列 CSV 兼容（无仪器列 -> 零偏移直通，基线数值不变）")
    legacy_csv = calibrated_csv({}, legacy=True)
    r = client.post("/api/datasets", headers=analyst, json={"name": "E2E-旧格式CSV", "csv": legacy_csv})
    check("旧格式导入 200", r.status_code == 200, r.text)
    legacy_ds = r.json()["id"]
    r = client.post("/api/runs", headers=analyst,
                    json={"dataset_id": legacy_ds, "label": "E2E-R5-旧格式", "parameter": 57})
    r5 = r.json()
    drain_worker()
    run5 = client.get(f"/api/runs/{r5['id']}", headers=analyst).json()
    check("旧格式运行成功", run5["status"] == "succeeded", str(run5.get("error")))
    p01r5 = {row["sample_id"]: row for row in run5["result"]["rows"]}["YL-P01"]
    check("旧格式 P01 保持基线 87.434/29.0",
          p01r5["depth_estimate_cm"] == 87.434 and p01r5["downwind_m"] == 29.0
          and p01r5["instrument_id"] == "", str(p01r5))

    print("11) 别名路径与角色权限")
    check("GET /api/rangefinders 别名 200", client.get("/api/rangefinders", headers=analyst).status_code == 200)
    r = client.post("/api/devices", headers=analyst, json={"code": "ALIAS-1", "name": "别名仪器"})
    check("POST /api/devices 别名 201", r.status_code == 201, r.text)
    r = client.post("/api/calibration-records", headers=analyst,
                    json={"instrument_id": "ALIAS-1", "offset_m": 0.1, "range_min_m": -2, "range_max_m": 2})
    check("POST /api/calibration-records 别名 201", r.status_code == 201, r.text)
    r = client.post("/api/instruments", headers=viewer, json={"code": "VIEWER-X", "name": "x"})
    check("viewer 不能登记仪器 403", r.status_code == 403, r.text)
    r = client.get("/api/instruments")
    check("未登录访问 401", r.status_code == 401)

print(f"\n全部 {len(PASS)} 项端到端检查通过 ✅")
