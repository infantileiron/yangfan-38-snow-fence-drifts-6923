import csv
import hashlib
import io
import json
import math


#: 新口径列名之外，兼容任务现场可能出现的表头别名。
HEADER_ALIASES = {
    "instrument_id": {
        "instrument_id", "instrument", "instrument_code", "instrument_no",
        "device_id", "ranger_id", "rangefinder_id", "meter_id",
        "instrumentid", "instrumentcode", "device", "ranger",
        "测距仪编号", "测距仪", "仪器编号", "仪器", "测距仪号",
    },
}


def _header_key(header, columns):
    text = (header or "").strip().lower().replace(" ", "_")
    by_key = {field["key"]: field["key"] for field in columns}
    if text in by_key:
        return text
    for field in columns:
        aliases = HEADER_ALIASES.get(field["key"], set())
        if text in {alias.strip().lower().replace(" ", "_") for alias in aliases}:
            return field["key"]
    # 中文表头原样匹配（别名表中保留中文）。
    raw = (header or "").strip()
    for field in columns:
        if raw == field["key"]:
            return field["key"]
        if raw in HEADER_ALIASES.get(field["key"], set()):
            return field["key"]
    return None


def parse_csv(contents, columns):
    keys = [field["key"] for field in columns]
    optional_headers = {field["key"] for field in columns if field.get("header_optional")}
    try:
        reader = csv.DictReader(io.StringIO(contents.lstrip("\ufeff"), newline=""), strict=True)
        raw_headers = reader.fieldnames or []
        header_map = {}  # 原始表头 -> 规范 key
        unknown = []
        for header in raw_headers:
            key = _header_key(header, columns)
            if key is None:
                unknown.append(header.strip())
            else:
                header_map[header] = key
        if unknown:
            raise ValueError(
                "CSV 表头包含无法识别的列：" + "、".join(unknown)
                + f"。应包含列：{', '.join(keys)}"
            )
        present = set(header_map.values())
        missing = [key for key in keys if key not in present and key not in optional_headers]
        if missing:
            labels = {field["key"]: field["label"] for field in columns}
            raise ValueError(
                "CSV 表头缺少必需列：" + "、".join(f"{key}（{labels.get(key, key)}）" for key in missing)
                + f"。表头应包含：{', '.join(keys)}"
            )
        rows = []
        seen = set()
        for line, record in enumerate(reader, start=2):
            if len(rows) == 5000:
                raise ValueError("每份数据最多 5,000 条。")
            if None in record or None in record.values():
                raise ValueError(f"第 {line} 行列数与表头不符。")
            converted = {field["key"]: None for field in columns}
            for header, key in header_map.items():
                field = next(item for item in columns if item["key"] == key)
                value = record.get(header)
                converted[key] = coerce((value or "").strip(), field, line)
            sample = converted["sample_id"]
            if sample in seen:
                raise ValueError(f"第 {line} 行样本编号重复：{sample}")
            seen.add(sample)
            rows.append(converted)
    except csv.Error as exc:
        raise ValueError(f"CSV 格式错误：{exc}") from exc
    if not rows:
        raise ValueError("CSV 至少需要一条记录。")
    return rows


def coerce(value, field, line):
    label = f"第 {line} 行「{field['label']}」"
    if not value:
        if field.get("optional"):
            return None
        raise ValueError(f"{label}不能为空。")
    if field["type"] == "text":
        if len(value) > 120:
            raise ValueError(f"{label}最多 120 字符。")
        if field.get("choices") and value not in field["choices"]:
            raise ValueError(f"{label}应为 {' / '.join(field['choices'])}。")
        return value
    try:
        number = float(value)
    except ValueError as exc:
        raise ValueError(f"{label}应为数字。") from exc
    if not math.isfinite(number) or number < field.get("min", -math.inf) or number > field.get("max", math.inf):
        raise ValueError(f"{label}超出允许范围。")
    return 0.0 if number == 0 else number


def digest(rows):
    payload = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def spreadsheet_safe(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def render_csv(rows, keys, protect=False):
    target = io.StringIO(newline="")
    writer = csv.DictWriter(target, keys)
    writer.writeheader()
    for row in rows:
        writer.writerow({key: spreadsheet_safe(row[key]) if protect else row.get(key, "") for key in keys})
    return target.getvalue()
