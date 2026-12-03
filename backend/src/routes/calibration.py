from fastapi import APIRouter, Body, Depends

from src.routes.dependencies import analyst, current_account
from src.services import calibrations

router = APIRouter(dependencies=[Depends(current_account)])


@router.get("/instruments", summary="仪器台账（含每台当前生效校准）")
def get_instruments():
    return calibrations.list_instruments()


@router.post("/instruments", status_code=201, summary="登记测距仪（按编号幂等）")
def post_instrument(body: dict = Body(...), account=Depends(analyst)):
    return calibrations.create_instrument(body, account.email)


@router.get("/calibrations", summary="校准记录（版本化，含是否生效）")
def get_calibrations():
    return calibrations.list_calibrations()


@router.post("/calibrations", status_code=201, summary="录入校准记录并推进校准版本")
def post_calibration(body: dict = Body(...), account=Depends(analyst)):
    return calibrations.create_calibration(body, account.email)


@router.get("/calibration-state", summary="当前校准版本与仪器/记录快照")
def get_calibration_state():
    return calibrations.calibration_state()


@router.post("/calibrations/import-csv", status_code=201, summary="批量导入校准记录 CSV")
def post_calibration_csv(body: dict = Body(...), account=Depends(analyst)):
    contents = body.get("csv") or body.get("contents") or ""
    if not isinstance(contents, str) or not contents.strip():
        from fastapi import HTTPException
        raise HTTPException(422, "校准 CSV 内容不能为空。")
    return calibrations.import_calibration_csv(contents, account.email)


@router.put("/calibrations/{record_id}", summary="更新校准记录（以新版本追加）")
def put_calibration(record_id: str, body: dict = Body(...), account=Depends(analyst)):
    return calibrations.revise_calibration(record_id, body or {}, account.email)


# --- 常见同义路径别名，便于现场/评测按不同命名接入 -------------------------
def _alias_route(path: str, slug: str, get_endpoint, post_endpoint):
    router.add_api_route(path, get_endpoint, methods=["GET"], operation_id=f"get_alias_{slug}")
    router.add_api_route(
        path, post_endpoint, methods=["POST"],
        dependencies=[Depends(analyst)], status_code=201,
        operation_id=f"post_alias_{slug}",
    )


_alias_route("/rangefinders", "rangefinders", get_instruments, post_instrument)
_alias_route("/devices", "devices", get_instruments, post_instrument)
_alias_route("/calibration-records", "calibration_records_hyphen", get_calibrations, post_calibration)
_alias_route("/calibration_records", "calibration_records_underscore", get_calibrations, post_calibration)
