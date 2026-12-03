import logging

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import select

from src.business.profile import PROFILE
from src.config.settings import Session, redis
from src.models.run import Run
from src.schemas.resources import run_view
from src.services import calibrations, datasets
from src.services.audit import record

WAKE_KEY = "workbench:wake"
logger = logging.getLogger(__name__)


def require(db, run_id):
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "计算单不存在。")
    return run


def calibration_fresh(db, run) -> bool:
    """计算单绑定的校准版本是否仍是当前版本（历史无版本单视为有效）。"""
    if run.calibration_revision is None:
        return True
    return run.calibration_revision >= calibrations.current_revision(db)


def ensure_publishable(db, run):
    """发布闸门：成功且所绑校准未被更新取代，否则一律 409。"""
    if run.status != "succeeded" or run.result is None:
        raise HTTPException(409, "计算尚未成功并通过盲测门槛，结果不能发布。")
    if not calibration_fresh(db, run):
        raise HTTPException(
            409,
            "校准记录已更新，该运行基于旧校准，预测已立即失效；"
            "请按新校准重新提交计算，重算通过盲测后再发布。",
        )
    return run


def list_runs():
    with Session() as db:
        current_revision = calibrations.current_revision(db)
        runs = db.scalars(select(Run).order_by(Run.created_at.desc(), Run.id.desc())).all()
        views = []
        for run in runs:
            view = run_view(run)
            view["calibration_current_revision"] = current_revision
            view["calibration_fresh"] = (
                run.calibration_revision is None or run.calibration_revision >= current_revision
            )
            views.append(view)
        return views


def submit(body, actor):
    control = PROFILE["parameter"]
    if not control["min"] <= body.parameter <= control["max"]:
        raise HTTPException(422, f"「{control['label']}」超出允许范围。")
    with Session.begin() as db:
        datasets.require(db, body.dataset_id)
        # 计算单在提交瞬间绑定当前校准版本；之后校准更新不影响本单的
        # 版本判定（执行时按该版本重建偏移，落盘前再核对是否已被取代）。
        revision = calibrations.current_revision(db)
        run = Run(dataset_id=body.dataset_id, label=body.label, parameter=body.parameter,
                  actor=actor, calibration_revision=revision)
        db.add(run)
        db.flush()
        record(db, actor, "run_queued", run.id)
        response = run_view(run)
        response["calibration_current_revision"] = revision
        response["calibration_fresh"] = True
    try:
        with redis.pipeline() as commands:
            commands.lpush(WAKE_KEY, run.id)
            commands.ltrim(WAKE_KEY, 0, 99)
            commands.execute()
    except RedisError:
        logger.warning("Redis wake signal failed for %s. Worker will poll the database.", run.id)
    return response
