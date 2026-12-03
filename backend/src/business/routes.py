from fastapi import APIRouter, HTTPException

from src.config.settings import Session
from src.constants.workflow import Decision
from src.services import reviews, runs

from .dispatch import work_packets

router = APIRouter()


@router.get("/domain/snow-transect-packets/{run_id}", summary="读取样线补测次序与已签发走线")
def read_transect_packets(run_id: str):
    with Session() as db:
        run = runs.require(db, run_id)
        # 发布闸门：必须成功、通过盲测，且所绑校准仍是当前版本。
        runs.ensure_publishable(db, run)
        review = reviews.lookup(db, run_id)
        approved = review.samples if review and review.decision == Decision.APPROVE.value else []
        return {"run_id": run.id, **work_packets(run.result["rows"], approved)}
