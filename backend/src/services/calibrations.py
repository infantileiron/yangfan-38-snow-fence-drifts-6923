"""仪器台账与校准记录服务：登记、核对、版本化与失效判定。"""

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func, select

from src.business.calibration import (
    CalibrationContext,
    CalibrationSpec,
    fit_bias_from_checks,
)
from src.config.settings import Session
from src.models.audit import Event
from src.models.calibration import AppMeta, CalibrationRecord
from src.models.instrument import Instrument
from src.models.run import Run
from src.services.audit import record

REVISION_KEY = "calibration_revision"

#: 校准范围缺省值（米），仅在调用方未给定时使用；显式范围始终优先。
DEFAULT_RANGE_MIN_M = -10.0
DEFAULT_RANGE_MAX_M = 10.0


# ---------------------------------------------------------------------------
# 版本号
# ---------------------------------------------------------------------------

def current_revision(db) -> int:
    row = db.get(AppMeta, REVISION_KEY)
    return int(row.value) if row is not None and row.value else 0


def _bump_revision(db) -> int:
    row = db.get(AppMeta, REVISION_KEY)
    if row is None:
        db.add(AppMeta(key=REVISION_KEY, value="1"))
        db.flush()
        return 1
    row.value = str(int(row.value or 0) + 1)
    db.flush()
    return int(row.value)


# ---------------------------------------------------------------------------
# 视图
# ---------------------------------------------------------------------------

def _utc(value):
    return value.replace(tzinfo=None).isoformat() if value else None


def instrument_view(item: Instrument, active: CalibrationRecord | None = None) -> dict:
    return {
        "id": item.id,
        "code": item.code,
        "name": item.name,
        "model": item.model,
        "status": item.status,
        "note": item.note,
        "created_at": _utc(item.created_at),
        "active_calibration": calibration_view(active) if active is not None else None,
    }


def calibration_view(item: CalibrationRecord, instrument_code: str | None = None,
                       active: bool | None = None) -> dict:
    return {
        "id": item.id,
        "instrument_id": item.instrument_id,
        "instrument_code": instrument_code,
        "revision": item.revision,
        "offset_m": item.offset_m,
        "range_min_m": item.range_min_m,
        "range_max_m": item.range_max_m,
        "offset_std_m": item.offset_std_m,
        "calibrated_at": _utc(item.calibrated_at),
        "note": item.note,
        "actor": item.actor,
        "created_at": _utc(item.created_at),
        "active": active,
    }


def _active_record_ids(db) -> dict[str, str]:
    """每台仪器当前生效（全局版本最大）的校准记录 id。"""
    latest_rev = dict(
        db.execute(
            select(CalibrationRecord.instrument_id, func.max(CalibrationRecord.revision))
            .group_by(CalibrationRecord.instrument_id)
        ).all()
    )
    if not latest_rev:
        return {}
    rows = db.scalars(
        select(CalibrationRecord).where(
            (CalibrationRecord.instrument_id.in_(list(latest_rev)))
        )
    ).all()
    return {
        r.instrument_id: r.id
        for r in rows
        if latest_rev.get(r.instrument_id) == r.revision
    }


def list_instruments() -> list[dict]:
    with Session() as db:
        active_ids = _active_record_ids(db)
        items = db.scalars(select(Instrument).order_by(Instrument.code)).all()
        records = {
            r.id: r
            for r in db.scalars(select(CalibrationRecord)).all()
        }
        return [
            instrument_view(item, records.get(active_ids[item.id]))
            for item in items
        ]


def list_calibrations() -> list[dict]:
    with Session() as db:
        active_ids = _active_record_ids(db)
        instruments = {i.id: i.code for i in db.scalars(select(Instrument)).all()}
        items = db.scalars(
            select(CalibrationRecord).order_by(
                CalibrationRecord.revision.desc(), CalibrationRecord.created_at.desc()
            )
        ).all()
        return [
            calibration_view(
                item,
                instrument_code=instruments.get(item.instrument_id),
                active=active_ids.get(item.instrument_id) == item.id,
            )
            for item in items
        ]


def calibration_state() -> dict:
    with Session() as db:
        return {
            "revision": current_revision(db),
            "instruments": list_instruments(),
            "calibrations": list_calibrations(),
        }


# ---------------------------------------------------------------------------
# 载荷解析（兼容多种字段命名与厘米单位）
# ---------------------------------------------------------------------------

def _pick(payload: dict, names, default=None):
    for name in names:
        if name in payload and payload[name] is not None and payload[name] != "":
            return payload[name]
    return default


def _as_float(value, label: str, *, allow_none=False) -> float | None:
    if value is None or value == "":
        if allow_none:
            return None
        raise HTTPException(422, f"校准记录的「{label}」必须是数字。")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, f"校准记录的「{label}」必须是数字。") from exc
    if number != number or number in (float("inf"), float("-inf")):
        raise HTTPException(422, f"校准记录的「{label}」必须是有限数字。")
    return number


def _parse_datetime(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
        return parsed.replace(tzinfo=None) if parsed.tzinfo is not None else parsed
    except ValueError:
        return None


def _resolve_instrument(db, ref) -> Instrument:
    if ref is None or (isinstance(ref, str) and not ref.strip()):
        raise HTTPException(422, "校准记录必须指定测距仪编号（instrument_id）。")
    if isinstance(ref, dict):
        ref = _pick(ref, ("code", "instrument_id", "id", "instrument_code"))
    text = str(ref).strip()
    instrument = db.get(Instrument, text) if len(text) == 36 else None
    if instrument is None:
        instrument = db.scalar(select(Instrument).where(Instrument.code == text))
    if instrument is None:
        raise HTTPException(
            422,
            f"测距仪「{text}」尚未在仪器台账登记；请先调用仪器登记接口核对仪器。",
        )
    return instrument


def _parse_offset(payload: dict) -> tuple[float, float]:
    """返回 (offset_m, offset_std_m)。"""
    checks = _pick(payload, ("checks", "calibration_checks", "points", "readings", "核对点"))
    offset = None
    std = None
    raw_offset = _pick(
        payload,
        ("offset_m", "offset", "zero_offset_m", "bias_m", "offset_value_m", "zero_bias_m"),
    )
    raw_offset_cm = _pick(payload, ("offset_cm", "bias_cm", "offset_value_cm", "零点偏差_cm"))
    if raw_offset is not None:
        offset = _as_float(raw_offset, "零点偏移量（m）")
    elif raw_offset_cm is not None:
        offset = _as_float(raw_offset_cm, "零点偏移量（cm）") / 100.0
    elif checks:
        offset, std = fit_bias_from_checks(checks)

    raw_std = _pick(
        payload,
        ("offset_std_m", "offset_uncertainty_m", "offset_error_m", "std_m",
         "sigma_m", "uncertainty_m", "offset_sigma_m", "偏移误差_m"),
    )
    raw_std_cm = _pick(payload, ("offset_std_cm", "offset_uncertainty_cm", "offset_error_cm", "sigma_cm"))
    if raw_std is not None:
        std = _as_float(raw_std, "偏移误差（m）")
    elif raw_std_cm is not None:
        std = _as_float(raw_std_cm, "偏移误差（cm）") / 100.0
    if std is None:
        std = 0.0
    if std < 0:
        raise HTTPException(422, "偏移误差不能为负。")
    if offset is None:
        raise HTTPException(422, "校准记录必须给出 offset_m（或校准核对点 checks）。")
    return float(offset), float(std)


def _parse_range(payload: dict, offset: float) -> tuple[float, float]:
    lo = _pick(payload, ("range_min_m", "min_offset_m", "offset_min_m", "lower_m", "min_m", "range_low_m"))
    hi = _pick(payload, ("range_max_m", "max_offset_m", "offset_max_m", "upper_m", "max_m", "range_high_m"))
    lo_cm = _pick(payload, ("range_min_cm", "min_offset_cm", "offset_min_cm"))
    hi_cm = _pick(payload, ("range_max_cm", "max_offset_cm", "offset_max_cm"))
    bound = _pick(payload, ("offset_range", "range", "calibration_range"))
    if isinstance(bound, (list, tuple)) and len(bound) == 2:
        lo, hi = bound[0], bound[1]
    elif isinstance(bound, dict):
        lo = _pick(bound, ("min_m", "min", "lower", "下限"))
        hi = _pick(bound, ("max_m", "max", "upper", "上限"))
    if lo is None and lo_cm is not None:
        lo = float(_as_float(lo_cm, "校准范围下限（cm）")) / 100.0
    if hi is None and hi_cm is not None:
        hi = float(_as_float(hi_cm, "校准范围上限（cm）")) / 100.0
    lo = DEFAULT_RANGE_MIN_M if lo is None else float(_as_float(lo, "校准范围下限（m）"))
    hi = DEFAULT_RANGE_MAX_M if hi is None else float(_as_float(hi, "校准范围上限（m）"))
    if lo > hi:
        raise HTTPException(422, f"校准范围无效：下限 {lo:g} m 大于上限 {hi:g} m。")
    if not (lo <= offset <= hi):
        raise HTTPException(
            422,
            f"偏移量 {offset:g} m 取值超出校准范围 [{lo:g}, {hi:g}] m；"
            "偏移量必须限定在校准范围内。",
        )
    return lo, hi


# ---------------------------------------------------------------------------
# 写入
# ---------------------------------------------------------------------------

def create_instrument(payload: dict, actor: str) -> dict:
    if not isinstance(payload, dict):
        raise HTTPException(422, "仪器登记请求体必须是 JSON 对象。")
    code = _pick(payload, ("code", "instrument_id", "instrument_code", "device_id",
                           "ranger_id", "meter_id", "instrument_no"))
    code = str(code).strip() if code is not None else ""
    if not code:
        raise HTTPException(422, "测距仪编号不能为空。")
    name = str(_pick(payload, ("name", "label", "title"), default=code)).strip() or code
    model = _pick(payload, ("model", "kind", "type", "model_name"))
    note = _pick(payload, ("note", "description", "remarks"))
    with Session.begin() as db:
        item = db.scalar(select(Instrument).where(Instrument.code == code))
        created = item is None
        if item is None:
            item = Instrument(
                code=code, name=name,
                model=str(model) if model else None,
                note=str(note) if note else None,
            )
            db.add(item)
            db.flush()
            record(db, actor, "instrument_registered", item.id)
        else:
            # 幂等登记：补齐名称/型号等元数据，但不改变编号与校准历史。
            item.name = name or item.name
            if model:
                item.model = str(model)
            if note:
                item.note = str(note)
        active_id = _active_record_ids(db).get(item.id)
        active = db.get(CalibrationRecord, active_id) if active_id else None
        view = instrument_view(item, active)
        view["created"] = created
        return view


def create_calibration(payload: dict, actor: str) -> dict:
    if not isinstance(payload, dict):
        raise HTTPException(422, "校准记录请求体必须是 JSON 对象。")
    with Session.begin() as db:
        instrument = _resolve_instrument(db, _pick(
            payload, ("instrument_id", "instrument_code", "code", "instrument",
                      "device_id", "ranger_id", "meter_id")))
        offset, std = _parse_offset(payload)
        lo, hi = _parse_range(payload, offset)
        revision = _bump_revision(db)
        calibrated_at = _parse_datetime(_pick(
            payload, ("calibrated_at", "calibration_date", "recorded_at", "checked_at", "date")))
        note = _pick(payload, ("note", "remarks", "description"))
        item = CalibrationRecord(
            instrument_id=instrument.id, revision=revision,
            offset_m=offset, range_min_m=lo, range_max_m=hi, offset_std_m=std,
            calibrated_at=calibrated_at,
            note=str(note) if note else None, actor=actor,
        )
        db.add(item)
        db.flush()
        record(db, actor, "calibration_recorded", item.id)

        # 校准版本前进：已成功的旧运行立即标记失效（读取侧按版本拦截发布），
        # 并留审计痕迹；排队/计算中的旧任务由执行器在落盘前拦截。
        stale_runs = db.scalars(
            select(Run).where(
                Run.status == "succeeded",
                Run.calibration_revision.is_not(None),
                Run.calibration_revision < revision,
            )
        ).all()
        for run in stale_runs:
            record(db, actor, "run_prediction_invalidated", run.id)

        view = calibration_view(item, instrument_code=instrument.code, active=True)
        view["created"] = True
        view["current_revision"] = revision
        return view


def revise_calibration(record_id: str, payload: dict, actor: str) -> dict:
    """对既有校准记录发起“更新”：以新版本追加一条记录（保留历史与可复现性）。"""
    with Session() as db:
        previous = db.get(CalibrationRecord, record_id)
        if previous is None:
            raise HTTPException(404, "校准记录不存在。")
        merged = dict(payload or {})
        merged.setdefault("instrument_id", previous.instrument_id)
        merged.setdefault("offset_m", previous.offset_m)
        merged.setdefault("range_min_m", previous.range_min_m)
        merged.setdefault("range_max_m", previous.range_max_m)
        merged.setdefault("offset_std_m", previous.offset_std_m)
        merged.setdefault("note", previous.note)
    return create_calibration(merged, actor)


# ---------------------------------------------------------------------------
# 导入前核对 & 运行时版本上下文
# ---------------------------------------------------------------------------

def verify_import_registry(db, rows) -> None:
    """收原始测点之前，逐台核对仪器台账与生效校准记录。"""
    codes = []
    for row in rows:
        code = row.get("instrument_id")
        code = str(code).strip() if code else ""
        if code and code not in codes:
            codes.append(code)
    for code in codes:
        instrument = db.scalar(select(Instrument).where(Instrument.code == code))
        if instrument is None:
            raise HTTPException(
                422,
                f"导入核对未通过：测距仪「{code}」未登记。请先在仪器台账登记并录入校准记录，再导入测点。",
            )
        latest = db.scalar(
            select(CalibrationRecord)
            .where(CalibrationRecord.instrument_id == instrument.id)
            .order_by(CalibrationRecord.revision.desc(), CalibrationRecord.created_at.desc())
            .limit(1)
        )
        if latest is None:
            raise HTTPException(
                422,
                f"导入核对未通过：测距仪「{code}」缺少校准记录。请先录入偏移量与校准范围。",
            )
        spec = CalibrationSpec(
            instrument_code=code, record_id=latest.id, revision=latest.revision,
            offset_m=latest.offset_m, range_min_m=latest.range_min_m,
            range_max_m=latest.range_max_m, offset_std_m=latest.offset_std_m,
        )
        try:
            spec.validate()
        except ValueError as exc:
            raise HTTPException(422, f"导入核对未通过：{exc}") from exc


def active_specs(db, revision: int | None = None) -> dict[str, CalibrationSpec]:
    """重建某个校准版本时点每台仪器的生效偏移（版本号 <= revision 的最新记录）。"""
    target = current_revision(db) if revision is None else int(revision)
    records = db.scalars(
        select(CalibrationRecord)
        .where(CalibrationRecord.revision <= target)
        .order_by(CalibrationRecord.revision.asc(), CalibrationRecord.created_at.asc())
    ).all()
    latest_by_instrument: dict[str, CalibrationRecord] = {}
    for item in records:
        latest_by_instrument[item.instrument_id] = item  # 升序遍历，后者覆盖
    if not latest_by_instrument:
        return {}
    instruments = {
        i.id: i.code
        for i in db.scalars(select(Instrument).where(Instrument.id.in_(list(latest_by_instrument)))).all()
    }
    specs: dict[str, CalibrationSpec] = {}
    for instrument_id, item in latest_by_instrument.items():
        code = instruments.get(instrument_id)
        if code is None:
            continue
        spec = CalibrationSpec(
            instrument_code=code, record_id=item.id, revision=item.revision,
            offset_m=item.offset_m, range_min_m=item.range_min_m,
            range_max_m=item.range_max_m, offset_std_m=item.offset_std_m,
        )
        spec.validate()
        specs[code] = spec
    return specs


def build_context(revision: int | None = None) -> CalibrationContext:
    with Session() as db:
        target = current_revision(db) if revision is None else int(revision)
        return CalibrationContext(revision=target, specs=active_specs(db, target))


def import_calibration_csv(contents: str, actor: str) -> dict:
    """批量导入校准记录 CSV（表头按列名匹配，支持常见别名）。"""
    import csv
    import io

    reader = csv.DictReader(io.StringIO(contents.lstrip("\ufeff"), newline=""), strict=True)
    created = []
    for line, record in enumerate(reader, start=2):
        if None in record or None in record.values():
            raise HTTPException(422, f"校准 CSV 第 {line} 行列数与表头不符。")
        payload = {k: (v.strip() if isinstance(v, str) else v) for k, v in record.items() if k}
        created.append(create_calibration(payload, actor))
    if not created:
        raise HTTPException(422, "校准 CSV 至少需要一条记录。")
    return {"count": len(created), "records": created}
