from fastapi import APIRouter, HTTPException

from src.config.settings import Session
from src.constants.workflow import Decision, Stage
from src.services import reviews, runs

from .dispatch import work_packets

router = APIRouter()


@router.get("/domain/snow-transect-packets/{run_id}", summary="读取样线补测次序与已签发走线")
def read_transect_packets(run_id: str):
    with Session() as db:
        run = runs.require(db, run_id)
        if run.status != Stage.SUCCEEDED.value or run.result is None:
            raise HTTPException(409, "计算完成后才能读取样线补测包。")
        review = reviews.lookup(db, run_id)
        approved = review.samples if review and review.decision == Decision.APPROVE.value else []
        return {"run_id": run.id, **work_packets(run.result["rows"], approved)}
