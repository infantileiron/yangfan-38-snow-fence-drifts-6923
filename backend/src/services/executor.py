import json
import logging
import math
from datetime import timedelta

from sqlalchemy import and_, or_, select

from src.business.algorithm import analyze
from src.business.profile import PROFILE
from src.config.settings import ARTIFACTS, Session
from src.constants.workflow import Stage
from src.models.base import new_id, utcnow
from src.models.dataset import Dataset
from src.models.run import Run
from src.services import calibrations
from src.services.audit import record
from src.services.exports import result_keys
from src.utils.csv_data import render_csv

log = logging.getLogger(__name__)
LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = 3


def claim():
    expired = utcnow() - LEASE
    stale = and_(Run.status == Stage.RUNNING.value, Run.started_at < expired)
    available = or_(Run.status == Stage.QUEUED.value, stale)
    with Session.begin() as db:
        exhausted = db.scalars(select(Run).where(stale, Run.attempts >= MAX_ATTEMPTS).with_for_update(skip_locked=True))
        for run in exhausted:
            run.status = Stage.FAILED.value
            run.error = "后台任务多次中断。请提交新的计算单。"
            run.finished_at = utcnow()
            record(db, "worker", "run_failed", run.id)
        run = db.scalar(
            select(Run).where(available, Run.attempts < MAX_ATTEMPTS)
            .order_by(Run.created_at, Run.id).limit(1).with_for_update(skip_locked=True)
        )
        if run is None:
            return None
        run.status = Stage.RUNNING.value
        run.lease = new_id()
        run.started_at = utcnow()
        run.attempts += 1
        dataset = db.get(Dataset, run.dataset_id)
        return run.id, run.lease, run.parameter, dataset.rows, run.calibration_revision


def verify_result(result):
    if not result["rows"]:
        raise ValueError("当前参数没有得到可交接的结果。请检查数据并调整参数。")
    samples = set()
    chart = PROFILE["chart"]["key"]
    required = set(result_keys())
    for row in result["rows"]:
        if not required.issubset(row) or row["sample_id"] in samples:
            raise ValueError("算法结果包含重复样本或缺少导出列。")
        if not isinstance(row[chart], (float, int)) or not math.isfinite(row[chart]):
            raise ValueError("算法结果包含无效的图表数值。")
        samples.add(row["sample_id"])
    json.dumps(result, ensure_ascii=False, allow_nan=False)
    return result


def _discard_artifact(artifact):
    if artifact:
        (ARTIFACTS / artifact).unlink(missing_ok=True)


def execute(job):
    run_id, lease, parameter, rows, revision = job
    artifact = f"{run_id}-{lease}.csv"
    result = None
    error = None
    stale_calibration = False
    try:
        # 按计算单绑定的校准版本重建偏移上下文（旧版本记录仍保留，可复现）。
        context = calibrations.build_context(revision)
        result = verify_result(analyze(rows, parameter, calibration=context))
        path = ARTIFACTS / artifact
        temporary = path.with_suffix(".tmp")
        temporary.write_text("\ufeff" + render_csv(result["rows"], result_keys(), protect=True), encoding="utf-8")
        temporary.replace(path)
    except ValueError as exc:
        error = str(exc)
    except Exception:
        log.exception("Run %s failed", run_id)
        error = "计算或导出失败。请检查输入并重新提交。"

    with Session.begin() as db:
        run = db.get(Run, run_id)
        owned = (
            run is not None
            and run.lease == lease
            and run.status == Stage.RUNNING.value
        )
        if not owned:
            # 租约已过期并被其他 worker 接管，或计算单已不存在：本执行结果不得落盘发布。
            _discard_artifact(artifact)
            return
        if error:
            run.status = Stage.FAILED.value
            run.result = None
            run.artifact = None
            run.error = error
            run.finished_at = utcnow()
            record(db, "worker", f"run_{Stage.FAILED.value}", run_id)
            _discard_artifact(artifact)
            return
        current_revision = calibrations.current_revision(db)
        if run.calibration_revision is not None and run.calibration_revision < current_revision:
            # 算到一半校准记录更新：旧任务即使算完也不能发布。
            stale_calibration = True
            run.status = Stage.FAILED.value
            run.result = None
            run.artifact = None
            run.error = (
                f"校准记录已从版本 {run.calibration_revision} 更新到版本 {current_revision}，"
                "本任务基于旧校准计算，按规则不予发布；请按新校准重新提交计算并通过盲测。"
            )
            run.finished_at = utcnow()
            record(db, "worker", "run_stale_calibration", run_id)
            record(db, "worker", f"run_{Stage.FAILED.value}", run_id)
            _discard_artifact(artifact)
            return
        run.status = Stage.SUCCEEDED.value
        run.result = result
        run.artifact = artifact
        run.error = None
        run.finished_at = utcnow()
        record(db, "worker", f"run_{Stage.SUCCEEDED.value}", run_id)

    if stale_calibration:
        log.warning("Run %s discarded because calibration revision advanced", run_id)
