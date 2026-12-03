import json

from sqlalchemy import func, select

from migrations.bootstrap import migrate
from src.business.demo import DEMO_INSTRUMENTS, demo_rows
from src.business.profile import PROFILE
from src.config.settings import Session, engine
from src.constants.workflow import Role
from src.models.account import Account
from src.models.calibration import CalibrationRecord
from src.models.dataset import Dataset
from src.models.instrument import Instrument
from src.services.calibrations import _bump_revision
from src.services.datasets import save_in
from src.utils.csv_data import parse_csv, render_csv
from src.utils.passwords import hash_password

PASSWORD = "Yangfan-demo-2026"

DEMO_INSTRUMENT_META = {
    "YL-RF-01": ("垣岭一号激光测距仪", "YL-RF-A"),
    "YL-RF-02": ("垣岭二号激光测距仪", "YL-RF-B"),
}


def seed_registry(db):
    """幂等登记两台演示测距仪及其零偏差校准（范围 ±2 m，偏移误差 0）。"""
    for code in DEMO_INSTRUMENTS:
        name, model = DEMO_INSTRUMENT_META[code]
        instrument = db.scalar(select(Instrument).where(Instrument.code == code))
        if instrument is None:
            instrument = Instrument(code=code, name=name, model=model, status="active",
                                    note="演示班次两台测距仪之一")
            db.add(instrument)
            db.flush()
        has_calibration = db.scalar(
            select(func.count()).select_from(CalibrationRecord)
            .where(CalibrationRecord.instrument_id == instrument.id)
        )
        if not has_calibration:
            revision = _bump_revision(db)
            db.add(CalibrationRecord(
                instrument_id=instrument.id, revision=revision,
                offset_m=0.0, range_min_m=-2.0, range_max_m=2.0, offset_std_m=0.0,
                note="演示初始校准：零点偏差 0 m", actor="seed",
            ))


def seed():
    columns = PROFILE["columns"]
    rows = parse_csv(render_csv(demo_rows(), [column["key"] for column in columns]), columns)
    with Session.begin() as db:
        for role in Role:
            email = f"{role.value}@demo.local"
            if db.get(Account, email) is None:
                db.add(Account(email=email, role=role.value, password_hash=hash_password(PASSWORD)))
        db.flush()
        seed_registry(db)
        item, created = save_in(db, PROFILE["seed_name"], rows, "seed", audit=False)
        return {
            "accounts": db.scalar(select(func.count()).select_from(Account)),
            "datasets": db.scalar(select(func.count()).select_from(Dataset)),
            "instruments": db.scalar(select(func.count()).select_from(Instrument)),
            "calibrations": db.scalar(select(func.count()).select_from(CalibrationRecord)),
            "rows": len(item.rows), "checksum": item.checksum, "created": created,
        }


if __name__ == "__main__":
    migrate(engine)
    print(json.dumps(seed(), ensure_ascii=False))
