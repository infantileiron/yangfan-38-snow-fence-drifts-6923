from datetime import datetime

from sqlalchemy import Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, new_id, utcnow


class CalibrationRecord(Base):
    """测距仪校准记录（版本化，只追加）。

    每写入一条记录，全局校准版本 ``revision`` 加一；计算单在提交时绑定
    当时的版本，执行时按“该版本之前每台仪器最新一条记录”重建偏移，
    从而保证旧任务可复现、校准更新后旧预测可判定失效。
    """

    __tablename__ = "calibration_records"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer, index=True)
    # 零点偏差 δ = 仪器读数 - 真值（米）；换算坐标 = 读数 - offset_m。
    offset_m: Mapped[float] = mapped_column(Float)
    # 偏移量允许取值的校准范围（米）。
    range_min_m: Mapped[float] = mapped_column(Float)
    range_max_m: Mapped[float] = mapped_column(Float)
    # 偏移估计误差（1σ，米），用于预测区间传播。
    offset_std_m: Mapped[float] = mapped_column(Float, default=0.0)
    calibrated_at: Mapped[datetime | None] = mapped_column(nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor: Mapped[str] = mapped_column(String(160), default="system")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AppMeta(Base):
    """单行键值元数据，目前用于全局校准版本号。"""

    __tablename__ = "app_meta"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))
