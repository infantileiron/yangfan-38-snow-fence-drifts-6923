# 垣岭风雪·导雪栅堆雪走廊补测

用沿栅与下风向的两维坐标估计堆雪深度，把区间跨线和空白样带交给测深队。

垣岭风雪观测站导雪栅试验组 · 5 人，以独立样线记录一场风雪后的堆雪形状。测深员沿导雪栅设置样线，逐桩登记下风向距离和雪深。站员在等距纸上画雪峰，用相邻读数猜未测区，再电话交代待补测点。

- 堆雪边界沿栅和下风向变化速率不同，等距最近点常把狭窄的峰区涂宽。
- 离测点较远的区域也会得到一个估计深度，缺少不确定性时容易被当成已实测。
- 补测点按紧急程度选取，同一条样线交给测深员时又需要按行进顺序排站。

**上游** 输入同轮风雪后的测点相对于导雪栅的桩号坐标。整条样线划为拟合、盲测或待补测。候选点只记录坐标。

**下游** 给试验员输出深雪走廊与需要补测的点，给下班测深员输出按样线分组并按距离排序的已签路线。

## 业务接口

| 模块 | 接口 |
|---|---|
| 导雪栅样线批 | `GET /api/datasets` 查询，`POST /api/datasets` 按内容哈希登记 CSV |
| 雪深曲面重建 | `POST /api/runs` 提交异步计算，`GET /api/runs/{id}` 读取状态、结果和指标 |
| 补测坐标预测 | `GET /api/domain/snow-transect-packets/{run_id}` 提供下游结构化数据，`GET /api/runs/{id}/csv` 导出明细 |
| 样线补测包 | `POST /api/runs/{id}/review` 复核签发，`GET /api/runs/{id}/handoff.csv` 导出已签发项目 |
| 审计 | `GET /api/audit` 读取导入、计算、签发、退回记录 |

## 模型与输入

**各向异性 Matérn 高斯过程与预测区间补测分流**

Matérn 3/2 核以沿栅 19 m、下风 11 m 缩放距离，模型标准化后加入 0.008 噪声方差。先以三条以上拟合样线拟合，在独立盲测样线上要求 MAE 至少比中位数基线低 10%，且 95% 区间覆盖达到 50%。通过后用同轮全体实测点重建雪深场。按 μ ± 1.96σ 生成预测区间并截断非负。先核验下界达到阈值的深雪点，再把宽度至少 44 cm 的点视为待补空白，剩余区间穿越阈值的点用于确认边界。

| CSV 字段 | 含义 | 格式 |
|---|---|---|
| `sample_id` | 测点编号 | text |
| `survey_round` | 观测轮次 | text |
| `transect` | 样线编号 | text |
| `along_fence_m` | 沿栅桩距（m） | 0–300 |
| `downwind_m` | 下风向距离（m） | 0–150 |
| `split` | 测点用途 | 实测拟合 / 实测盲测 / 待补测 |
| `depth_cm` | 实测雪深（cm） | 0–600 · 可空 |

运行参数 `drift_threshold_cm` 默认 57，范围 20–130。比较模型区间下界、宽度和阈值覆盖，生成实地补测建议。

数据不足或输入口径不成立时，任务返回 `failed` 及诊断信息。演示使用固定种子；可用数据版本 SHA-256、运行参数与依赖版本复现。

## 启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19527/healthz
```

API `http://127.0.0.1:19527`，OpenAPI 入口 `/docs`，数据库端口 `18027`（loopback）。
网关、FastAPI、计算 worker、MySQL 8、Redis 均由 Compose 管理。SQLAlchemy 负责持久化，scikit-learn/NumPy 与 SciPy 用于计算。

默认演示账号的邮箱为 `analyst@demo.local`、`reviewer@demo.local` 和 `viewer@demo.local`，统一密码 `Yangfan-demo-2026`。

| 角色 | 权限 |
|---|---|
| 分析员 `analyst` | 导入 CSV、提交计算、读取结果与导出 |
| 复核员 `reviewer` | 检查业务结果、签发或退回复核 |
| 观察员 `viewer` | 读取数据、计算、交接与审计 |

```bash
curl -fsS http://127.0.0.1:19527/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"analyst@demo.local","password":"Yangfan-demo-2026"}'
```

携带返回的 `token`，以 `Authorization: Bearer <token>` 访问业务接口。

## 演示班次

种子数据 `垣岭_试验导雪栅S09样线_2026-11-29.csv` 的文件可从数据版本接口导出。

1. 07:38 录入垣岭_试验导雪栅S09样线_2026-11-29.csv，保留两条整样线盲测。
2. 07:55 汇总 32 点拟合、16 点盲测、10 点待补测，输入 57 cm 走廊深度线。
3. 08:04 核对独立样线 MAE 与区间覆盖，过门槛后重建曲面。
4. 08:12 核对 YL-P01 在 35 m 样线下风 29 m，预测下界超过 70 cm。
5. 08:20 将离开已测范围的 YL-P04 放入空白样带，YL-P03 维持巡点。
6. 08:32 签发 YL-P01，测深员的 YL-T35 样线包中出现下风向 29 m 测点。

## 维护

- 在容器内重播 seed，执行 `docker compose exec -T backend python -m scripts.seed_demo`。同内容只登记一次。
- 本地开发可安装 `backend/requirements.txt`，进入 `backend/` 后为 API 与 worker 设置相同的数据库和 Redis 连接，再分别运行 `uvicorn src.main:app` 和 `python -m src.worker`。
- `backend/src/business` 存放数据生成、核心算法和业务交接，`models/routes/services` 管理存储、认证、任务和复核，`scripts/seed_demo.py` 与 `migrations` 负责初始化。
- `BACKEND_PORT`、`DB_PORT` 控制本机端口，`SEED_DEMO` 控制启动演示数据，`DB_PASSWORD` 和 `JWT_SECRET` 配置连接与签名。部署时使用独立签名密钥及数据库密码，并关闭演示数据。
- `Role`、`Stage`、`Decision` 位于 `src/constants/workflow.py`，用于 JWT、运行响应和复核接口。
- 停止本项目用 `docker compose down`，保留数据库与计算产物命名卷。

本项目采用 MIT 许可，详见 LICENSE。
