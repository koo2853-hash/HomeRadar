from __future__ import annotations

import json
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
REPORTS_DIR = ROOT_DIR / "reports"
TARGETS_PATH = DATA_DIR / "targets.json"
LATEST_TRADES_PATH = DATA_DIR / "latest_trades.json"
WEEKLY_SUMMARY_PATH = DATA_DIR / "weekly_summary.json"
ENV_PATH = ROOT_DIR / ".env"

PYEONG_SQM = 3.305785


def load_dotenv(env_path: Path = ENV_PATH) -> Dict[str, str]:
    """Load simple KEY=VALUE pairs from .env without overriding existing env vars."""
    loaded: Dict[str, str] = {}
    if not env_path.exists():
        return loaded
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
        if key:
            loaded[key] = value
    return loaded


def load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def save_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)


def load_targets(path: Path = TARGETS_PATH) -> Dict[str, Any]:
    config = load_json(path)
    if "base_property" not in config:
        raise ValueError("targets.json에 'base_property' 항목이 없습니다.")
    return config


def iter_all_properties(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return [base_property, *watch_list] with normalized ids and roles."""
    props: List[Dict[str, Any]] = []
    base = dict(config["base_property"])
    base.setdefault("id", "base_property")
    base["role"] = "base"
    props.append(base)

    for idx, item in enumerate(config.get("watch_list", []), start=1):
        prop = dict(item)
        prop.setdefault("id", f"watch_{idx}")
        prop["role"] = "watch"
        props.append(prop)
    return props


def normalize_name(text: str) -> str:
    """Strip whitespace and punctuation for flexible Korean complex name matching."""
    return re.sub(r"[\s\-_()\[\]·.,]+", "", text or "").lower()


def matches_property(
    record_apt_name: str,
    record_umd_nm: str,
    record_area: float,
    prop: Dict[str, Any],
    area_tolerance_sqm: float = 3.0,
) -> bool:
    """Check whether a MOLIT trade/rent record belongs to the target property and area."""
    target_area = float(prop.get("area", 0))
    if target_area > 0 and abs(record_area - target_area) > area_tolerance_sqm:
        return False

    target_umd = normalize_name(prop.get("umd_nm", ""))
    if target_umd and record_umd_nm:
        norm_rec_umd = normalize_name(record_umd_nm)
        if target_umd not in norm_rec_umd and norm_rec_umd not in target_umd:
            return False

    norm_rec_apt = normalize_name(record_apt_name)
    if not norm_rec_apt:
        return False

    candidates: List[str] = []
    if prop.get("apt_name"):
        candidates.append(str(prop["apt_name"]))
    if prop.get("name"):
        candidates.append(str(prop["name"]))
    for kw in prop.get("match_keywords", []):
        candidates.append(str(kw))

    for candidate in candidates:
        norm_cand = normalize_name(candidate)
        if not norm_cand:
            continue
        if norm_cand in norm_rec_apt or norm_rec_apt in norm_cand:
            return True
    return False


def format_krw_10k(amount_10k: Optional[float], signed: bool = False) -> str:
    """Format 만원 amount into human-friendly Korean 억/만 representation."""
    if amount_10k is None:
        return "N/A"
    rounded = int(round(amount_10k))
    sign = ""
    if rounded < 0:
        sign = "-"
        rounded = abs(rounded)
    elif signed and rounded > 0:
        sign = "+"

    eok = rounded // 10000
    man = rounded % 10000
    if eok > 0 and man > 0:
        return f"{sign}{eok}억 {man:,}만"
    if eok > 0:
        return f"{sign}{eok}억"
    return f"{sign}{man:,}만"


def format_eok_decimal(amount_10k: Optional[float], signed: bool = False) -> str:
    """Format 만원 amount as concise 억 decimal (e.g. 11.45억)."""
    if amount_10k is None:
        return "N/A"
    eok = amount_10k / 10000.0
    if signed:
        return f"{eok:+.2f}억"
    return f"{eok:.2f}억"


def format_pct(value: Optional[float], signed: bool = False) -> str:
    if value is None:
        return "N/A"
    if signed:
        return f"{value:+.1f}%"
    return f"{value:.1f}%"


def parse_iso_date(date_str: str) -> date:
    return datetime.strptime(date_str, "%Y-%m-%d").date()


def iso_week_label(target_date: date) -> str:
    iso_year, iso_week, _ = target_date.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def recent_year_months(as_of: date, months: int) -> List[str]:
    """Return YYYYMM strings for the trailing N months ending at as_of (ascending)."""
    result: List[str] = []
    year = as_of.year
    month = as_of.month
    for _ in range(months):
        result.append(f"{year:04d}{month:02d}")
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    result.reverse()
    return result
