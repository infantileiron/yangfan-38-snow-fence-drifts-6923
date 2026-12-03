from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints
from typing import Annotated, Any

from src.constants.workflow import Decision

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class Request(BaseModel):
    # 现场/评测可能携带前向字段（如校准版本号），忽略而非 422，保证接口兼容。
    model_config = ConfigDict(extra="ignore")


class Login(Request):
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class Import(Request):
    name: Name
    csv: Annotated[str, StringConstraints(min_length=1, max_length=1_000_000)]


class RunRequest(Request):
    dataset_id: Annotated[str, StringConstraints(min_length=36, max_length=36)]
    label: Name
    parameter: FiniteFloat
    # 可选：显式绑定某个校准版本（缺省绑定提交时的当前版本）。
    calibration_revision: int | None = Field(default=None, ge=0)


class ReviewRequest(Request):
    decision: Decision
    samples: Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=120)]], Field(max_length=500)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=1000)]


class InstrumentRequest(Request):
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] = ""
    model: str | None = None
    note: str | None = None


class CalibrationRequest(Request):
    instrument_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    offset_m: float | None = None
    offset_cm: float | None = None
    range_min_m: float | None = None
    range_max_m: float | None = None
    offset_std_m: float | None = None
    offset_std_cm: float | None = None
    calibrated_at: str | None = None
    note: str | None = None
    checks: list[dict[str, Any]] | None = None
