import logging

from sqlalchemy import inspect, text

from src.models.account import Account
from src.models.audit import Event
from src.models.calibration import AppMeta, CalibrationRecord
from src.models.dataset import Dataset
from src.models.instrument import Instrument
from src.models.review import Review
from src.models.run import Run

logger = logging.getLogger(__name__)

SCHEMA = (Account, Dataset, Run, Review, Event, Instrument, CalibrationRecord, AppMeta)

# 早期快照库可能已存在 runs 表；create_all 不会补列，这里按需要加列。
ADDED_COLUMNS = {
    "runs": [
        ("calibration_revision", "INTEGER NULL"),
    ],
}


def migrate(engine):
    tables = [model.__table__ for model in SCHEMA]
    Account.metadata.create_all(engine, tables=tables)
    with engine.begin() as conn:
        inspector = inspect(conn)
        existing = set(inspector.get_table_names())
        for table, columns in ADDED_COLUMNS.items():
            if table not in existing:
                continue
            have = {column["name"] for column in inspector.get_columns(table)}
            for name, ddl_type in columns:
                if name not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl_type}"))
                    logger.info("已为表 %s 补充列 %s", table, name)
