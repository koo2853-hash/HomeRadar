#!/usr/bin/env python3
"""Fetch apartment trade & jeonse records from MOLIT Open API (or generate mock data)."""
from __future__ import annotations

import argparse
import hashlib
import random
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from common import (
    LATEST_TRADES_PATH,
    TARGETS_PATH,
    iter_all_properties,
    load_dotenv,
    load_targets,
    matches_property,
    parse_iso_date,
    recent_year_months,
    save_json,
)

TRADE_API_URLS = [
    "https://apis.data.go.kr/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade",
    "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev",
]
RENT_API_URL = (
    "https://apis.data.go.kr/1613000/RTMSDataSvcAptRent/getRTMSDataSvcAptRent"
)

# Realistic 2026 baseline priors (만원) for the 3-tier study ladder in mock mode
MOCK_PRIORS: Dict[str, Dict[str, Any]] = {
    "base_sindorim_daelim1": {
        "base_trade": 134000,   # ~13.8억 (84㎡)
        "jeonse_ratio": 0.53,
        "monthly_drift": 550,
        "volatility": 2000,
        "exact_area": 84.88,
        "build_year": 1999,
        "max_floor": 26,
        "recent_event": "steady",
    },
    "watch_yeongdeungpo_artxi": {
        "base_trade": 157000,   # ~16.2억 (84㎡)
        "jeonse_ratio": 0.52,
        "monthly_drift": 550,
        "volatility": 2000,
        "exact_area": 84.96,
        "build_year": 2014,
        "max_floor": 31,
        "recent_event": "bargain",
    },
    "watch_sindorim_e4": {
        "base_trade": 181000,   # ~18.7억 (84㎡)
        "jeonse_ratio": 0.50,
        "monthly_drift": 600,
        "volatility": 2200,
        "exact_area": 84.91,
        "build_year": 2003,
        "max_floor": 25,
        "recent_event": "steady",
    },
    "watch_singil_estium": {
        "base_trade": 185000,   # ~19.1억 (84㎡)
        "jeonse_ratio": 0.51,
        "monthly_drift": 650,
        "volatility": 2400,
        "exact_area": 84.94,
        "build_year": 2017,
        "max_floor": 27,
        "recent_event": "steady",
    },
    "watch_mapo_raemian_prugio": {
        "base_trade": 191000,   # ~19.9억 (59㎡)
        "jeonse_ratio": 0.41,
        "monthly_drift": 750,
        "volatility": 2600,
        "exact_area": 59.92,
        "build_year": 2014,
        "max_floor": 30,
        "recent_event": "record_high",
    },
    "watch_mokdong_hillstate": {
        "base_trade": 206000,   # ~21.4억 (84㎡)
        "jeonse_ratio": 0.45,
        "monthly_drift": 700,
        "volatility": 2600,
        "exact_area": 84.97,
        "build_year": 2016,
        "max_floor": 22,
        "recent_event": "steady",
    },
}


def _xml_text(item: ET.Element, *tag_names: str) -> str:
    for tag in tag_names:
        el = item.find(tag)
        if el is not None and el.text is not None:
            text = el.text.strip()
            if text:
                return text
    return ""


def _parse_int_amount(raw: str) -> Optional[int]:
    cleaned = raw.replace(",", "").strip()
    if not cleaned:
        return None
    try:
        return int(float(cleaned))
    except ValueError:
        return None


def _parse_float(raw: str) -> Optional[float]:
    cleaned = raw.replace(",", "").strip()
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _build_api_url(
    base_url: str,
    api_key: str,
    lawd_cd: str,
    deal_ymd: str,
    page_no: int = 1,
    num_of_rows: int = 1000,
) -> str:
    # data.go.kr keys may already be percent-encoded; avoid double-encoding
    encoded_key = api_key if "%" in api_key else urllib.parse.quote(api_key, safe="")
    params = urllib.parse.urlencode(
        {
            "LAWD_CD": lawd_cd,
            "DEAL_YMD": deal_ymd,
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
    )
    return f"{base_url}?serviceKey={encoded_key}&{params}"


def _fetch_xml_page(url: str, timeout: int = 20) -> ET.Element:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "HomeRadar/0.1 (+Antigravity)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_bytes = resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} 오류: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"네트워크 연결 실패: {exc.reason}") from exc

    try:
        root = ET.fromstring(raw_bytes)
    except ET.ParseError as exc:
        snippet = raw_bytes[:300].decode("utf-8", errors="replace")
        raise RuntimeError(f"XML 파싱 실패: {snippet}") from exc

    # Check data.go.kr error header or OpenAPI_ServiceResponse
    err_msg = _xml_text(root, "cmmMsgHeader/errMsg", "header/resultMsg")
    auth_msg = _xml_text(root, "cmmMsgHeader/returnAuthMsg")
    reason_code = _xml_text(root, "cmmMsgHeader/returnReasonCode")
    result_code = _xml_text(root, "header/resultCode")
    if result_code and result_code not in ("00", "000"):
        raise RuntimeError(f"국토부 API 오류 ({result_code}): {err_msg or auth_msg}")
    if not result_code and root.tag == "OpenAPI_ServiceResponse":
        detail = " / ".join(
            part for part in (reason_code, auth_msg, err_msg) if part
        )
        raise RuntimeError(f"공공데이터포털 인증/호출 오류: {detail or '알 수 없는 오류'}")

    return root


def _fetch_all_items(
    base_url: str,
    api_key: str,
    lawd_cd: str,
    deal_ymd: str,
) -> List[ET.Element]:
    items: List[ET.Element] = []
    page_no = 1
    num_of_rows = 1000

    while True:
        url = _build_api_url(base_url, api_key, lawd_cd, deal_ymd, page_no, num_of_rows)
        root = _fetch_xml_page(url)
        page_items = root.findall(".//body/items/item")
        items.extend(page_items)

        total_count_raw = _xml_text(root, "body/totalCount")
        total_count = int(total_count_raw) if total_count_raw.isdigit() else len(page_items)
        if not page_items or page_no * num_of_rows >= total_count:
            break
        page_no += 1

    return items


def _parse_trade_item(item: ET.Element, lawd_cd: str) -> Optional[Dict[str, Any]]:
    # Exclude cancelled contracts
    cdeal_type = _xml_text(item, "cdealType", "해제여부")
    cdeal_day = _xml_text(item, "cdealDay", "해제사유발생일")
    if cdeal_type.upper() == "O" or cdeal_day:
        return None

    apt_name = _xml_text(item, "aptNm", "아파트")
    umd_nm = _xml_text(item, "umdNm", "법정동")
    price = _parse_int_amount(_xml_text(item, "dealAmount", "거래금액"))
    area = _parse_float(_xml_text(item, "excluUseAr", "전용면적"))
    year = _parse_int_amount(_xml_text(item, "dealYear", "년"))
    month = _parse_int_amount(_xml_text(item, "dealMonth", "월"))
    day = _parse_int_amount(_xml_text(item, "dealDay", "일"))
    floor = _parse_int_amount(_xml_text(item, "floor", "층"))
    build_year = _parse_int_amount(_xml_text(item, "buildYear", "건축년도"))
    dealing_gbn = _xml_text(item, "dealingGbn", "거래유형") or "중개거래"

    if not apt_name or price is None or area is None or not (year and month and day):
        return None

    return {
        "deal_date": f"{year:04d}-{month:02d}-{day:02d}",
        "price_krw_10k": price,
        "area_sqm": round(area, 2),
        "floor": floor,
        "apt_name": apt_name,
        "umd_nm": umd_nm,
        "lawd_cd": lawd_cd,
        "build_year": build_year,
        "dealing_type": dealing_gbn,
    }


def _parse_jeonse_item(item: ET.Element, lawd_cd: str) -> Optional[Dict[str, Any]]:
    monthly_rent = _parse_int_amount(_xml_text(item, "monthlyRent", "월세금액")) or 0
    if monthly_rent > 0:
        return None  # Keep pure jeonse (전세) only for jeonse ratio

    apt_name = _xml_text(item, "aptNm", "아파트")
    umd_nm = _xml_text(item, "umdNm", "법정동")
    deposit = _parse_int_amount(_xml_text(item, "deposit", "보증금액"))
    area = _parse_float(_xml_text(item, "excluUseAr", "전용면적"))
    year = _parse_int_amount(_xml_text(item, "dealYear", "년"))
    month = _parse_int_amount(_xml_text(item, "dealMonth", "월"))
    day = _parse_int_amount(_xml_text(item, "dealDay", "일"))
    floor = _parse_int_amount(_xml_text(item, "floor", "층"))
    contract_type = _xml_text(item, "contractType", "계약구분") or "신규"

    if not apt_name or deposit is None or area is None or not (year and month and day):
        return None

    return {
        "deal_date": f"{year:04d}-{month:02d}-{day:02d}",
        "deposit_krw_10k": deposit,
        "area_sqm": round(area, 2),
        "floor": floor,
        "apt_name": apt_name,
        "umd_nm": umd_nm,
        "lawd_cd": lawd_cd,
        "contract_type": contract_type,
    }


def fetch_from_molit(
    config: Dict[str, Any],
    api_key: str,
    as_of: date,
    months: int,
    skip_rent: bool = False,
) -> Dict[str, Any]:
    settings = config.get("settings", {})
    area_tol = float(settings.get("area_tolerance_sqm", 3.0))
    properties = iter_all_properties(config)
    year_months = recent_year_months(as_of, months)

    unique_lawd_cds = sorted({str(p["lawd_cd"]) for p in properties})
    trade_cache: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    jeonse_cache: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    warnings: List[str] = []

    active_trade_url: Optional[str] = None
    rent_disabled_reason: Optional[str] = None
    for lawd_cd in unique_lawd_cds:
        for ym in year_months:
            print(f"[매매 수집] LAWD_CD={lawd_cd}, DEAL_YMD={ym} ...", flush=True)
            if active_trade_url is None:
                last_exc: Optional[Exception] = None
                raw_trades: List[ET.Element] = []
                for candidate_url in TRADE_API_URLS:
                    try:
                        raw_trades = _fetch_all_items(candidate_url, api_key, lawd_cd, ym)
                        active_trade_url = candidate_url
                        break
                    except RuntimeError as exc:
                        last_exc = exc
                if active_trade_url is None:
                    raise RuntimeError(
                        f"매매 실거래가 API 호출 실패 (상세/일반 모두 실패): {last_exc}"
                    )
            else:
                raw_trades = _fetch_all_items(active_trade_url, api_key, lawd_cd, ym)

            parsed_trades = [
                rec
                for el in raw_trades
                if (rec := _parse_trade_item(el, lawd_cd)) is not None
            ]
            trade_cache[(lawd_cd, ym)] = parsed_trades

            if not skip_rent and rent_disabled_reason is None:
                print(f"[전세 수집] LAWD_CD={lawd_cd}, DEAL_YMD={ym} ...", flush=True)
                try:
                    raw_rents = _fetch_all_items(RENT_API_URL, api_key, lawd_cd, ym)
                    parsed_rents = [
                        rec
                        for el in raw_rents
                        if (rec := _parse_jeonse_item(el, lawd_cd)) is not None
                    ]
                    jeonse_cache[(lawd_cd, ym)] = parsed_rents
                except RuntimeError as exc:
                    err_text = str(exc)
                    if any(tok in err_text for tok in ("403", "DENIED", "NOT_REGISTERED", "인증", "권한")):
                        rent_disabled_reason = (
                            f"전월세 실거래가 API 미신청/권한 오류로 전세 수집을 건너뛰었습니다 ({err_text}). "
                            "공공데이터포털에서 '국토교통부_아파트 전월세 실거래가 자료' 활용신청 후 다시 실행하면 전세가율도 자동 계산됩니다."
                        )
                        warnings.append(rent_disabled_reason)
                    else:
                        warnings.append(f"전월세 API 호출 실패 ({lawd_cd}/{ym}): {err_text}")
                    jeonse_cache[(lawd_cd, ym)] = []
            elif not skip_rent:
                jeonse_cache[(lawd_cd, ym)] = []

    output_props: Dict[str, Any] = {}
    for prop in properties:
        pid = prop["id"]
        lawd_cd = str(prop["lawd_cd"])
        matched_trades: List[Dict[str, Any]] = []
        matched_jeonse: List[Dict[str, Any]] = []

        for ym in year_months:
            for rec in trade_cache.get((lawd_cd, ym), []):
                if matches_property(rec["apt_name"], rec["umd_nm"], rec["area_sqm"], prop, area_tol):
                    matched_trades.append(rec)
            for rec in jeonse_cache.get((lawd_cd, ym), []):
                if matches_property(rec["apt_name"], rec["umd_nm"], rec["area_sqm"], prop, area_tol):
                    matched_jeonse.append(rec)

        matched_trades.sort(key=lambda r: (r["deal_date"], r["price_krw_10k"]))
        matched_jeonse.sort(key=lambda r: (r["deal_date"], r["deposit_krw_10k"]))

        output_props[pid] = {
            "config": prop,
            "trades": matched_trades,
            "jeonse": matched_jeonse,
        }

    return {
        "metadata": {
            "source": "molit_api",
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "as_of_date": as_of.isoformat(),
            "months_fetched": year_months,
            "skip_rent": skip_rent,
            "warnings": warnings,
        },
        "properties": output_props,
    }


def _prior_for_property(prop: Dict[str, Any]) -> Dict[str, Any]:
    pid = prop["id"]
    if pid in MOCK_PRIORS:
        return MOCK_PRIORS[pid]
    # Fallback realistic generator for user-added properties
    area = float(prop.get("area", 84))
    seed_int = int(hashlib.md5(pid.encode("utf-8")).hexdigest()[:8], 16)
    base_per_sqm = 1350 + (seed_int % 600)
    return {
        "base_trade": int(round(base_per_sqm * area / 100.0)) * 100,
        "jeonse_ratio": 0.56,
        "monthly_drift": 400,
        "volatility": 2000,
        "exact_area": round(area + 0.85, 2),
        "build_year": 2015,
        "max_floor": 25,
        "recent_event": "steady",
    }


def generate_mock_data(
    config: Dict[str, Any],
    as_of: date,
    months: int,
) -> Dict[str, Any]:
    """Generate deterministic, realistic 12-month trade & jeonse data for testing."""
    properties = iter_all_properties(config)
    year_months = recent_year_months(as_of, months)
    output_props: Dict[str, Any] = {}

    for prop_idx, prop in enumerate(properties):
        pid = prop["id"]
        prior = _prior_for_property(prop)
        seed = int(hashlib.sha256(f"homeradar:{pid}:v1".encode("utf-8")).hexdigest()[:8], 16)
        rng = random.Random(seed)

        trades: List[Dict[str, Any]] = []
        jeonse_list: List[Dict[str, Any]] = []

        base_trade = prior["base_trade"]
        drift = prior["monthly_drift"]
        vol = prior["volatility"]
        jeonse_ratio = prior["jeonse_ratio"]
        exact_area = prior["exact_area"]
        max_floor = prior["max_floor"]
        build_year = prior["build_year"]
        apt_name = prop.get("apt_name") or prop["name"]
        umd_nm = prop.get("umd_nm", "")
        lawd_cd = str(prop["lawd_cd"])

        for m_idx, ym in enumerate(year_months):
            y = int(ym[:4])
            m = int(ym[4:6])
            is_last_month = m_idx == len(year_months) - 1
            max_day = min(as_of.day - 1, 28) if is_last_month else 27
            max_day = max(max_day, 5)

            # Mild seasonal wave + upward drift
            trend_price = base_trade + drift * m_idx
            num_trades = rng.randint(2, 4)
            days_chosen = sorted(rng.sample(range(2, max_day + 1), k=min(num_trades, max_day - 1)))

            for d in days_chosen:
                floor = rng.randint(3, max_floor)
                floor_adj = -1200 if floor <= 4 else (700 if floor >= int(max_floor * 0.7) else 0)
                noise = rng.randint(-vol, vol)
                price = int(round((trend_price + floor_adj + noise) / 500.0)) * 500
                trades.append(
                    {
                        "deal_date": f"{y:04d}-{m:02d}-{d:02d}",
                        "price_krw_10k": price,
                        "area_sqm": exact_area,
                        "floor": floor,
                        "apt_name": apt_name,
                        "umd_nm": umd_nm,
                        "lawd_cd": lawd_cd,
                        "build_year": build_year,
                        "dealing_type": "중개거래",
                    }
                )

            # Generate 2~3 jeonse records per month
            num_jeonse = rng.randint(2, 3)
            j_days = sorted(rng.sample(range(2, max_day + 1), k=min(num_jeonse, max_day - 1)))
            for d in j_days:
                floor = rng.randint(4, max_floor)
                j_base = trend_price * jeonse_ratio
                j_noise = rng.randint(-1500, 1500)
                deposit = int(round((j_base + j_noise) / 500.0)) * 500
                jeonse_list.append(
                    {
                        "deal_date": f"{y:04d}-{m:02d}-{d:02d}",
                        "deposit_krw_10k": deposit,
                        "area_sqm": exact_area,
                        "floor": floor,
                        "apt_name": apt_name,
                        "umd_nm": umd_nm,
                        "lawd_cd": lawd_cd,
                        "contract_type": rng.choice(["신규", "신규", "갱신"]),
                    }
                )

        # Inject a clear recent highlight event within the last 7 days so MVP alerts shine
        event_date = (as_of - timedelta(days=2 + prop_idx)).isoformat()
        recent_prices = [t["price_krw_10k"] for t in trades[-8:]]
        median_recent = sorted(recent_prices)[len(recent_prices) // 2]
        max_price_so_far = max(t["price_krw_10k"] for t in trades)

        event_type = prior.get("recent_event", "steady")
        if event_type == "bargain":
            # ~6.5% below recent median (급매)
            event_price = int(round((median_recent * 0.935) / 500.0)) * 500
            event_floor = 5
        elif event_type == "record_high":
            # New 12-month record high (신고가)
            event_price = int(round((max_price_so_far + 2500) / 500.0)) * 500
            event_floor = max_floor - 3
        else:
            # Slight firming (+1.2% vs recent median)
            event_price = int(round((median_recent * 1.012) / 500.0)) * 500
            event_floor = int(max_floor * 0.65)

        trades.append(
            {
                "deal_date": event_date,
                "price_krw_10k": event_price,
                "area_sqm": exact_area,
                "floor": event_floor,
                "apt_name": apt_name,
                "umd_nm": umd_nm,
                "lawd_cd": lawd_cd,
                "build_year": build_year,
                "dealing_type": "중개거래",
            }
        )

        trades.sort(key=lambda r: (r["deal_date"], r["price_krw_10k"]))
        jeonse_list.sort(key=lambda r: (r["deal_date"], r["deposit_krw_10k"]))

        output_props[pid] = {
            "config": prop,
            "trades": trades,
            "jeonse": jeonse_list,
        }

    return {
        "metadata": {
            "source": "mock",
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "as_of_date": as_of.isoformat(),
            "months_fetched": year_months,
            "skip_rent": False,
            "warnings": [
                "Mock 데이터 모드입니다. 실제 시세 추적을 위해 .env에 MOLIT_API_KEY를 설정하고 --mock 없이 실행하세요."
            ],
        },
        "properties": output_props,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="HomeRadar: 국토교통부 실거래가 수집기 (실제 API 및 Mock 모드 지원)"
    )
    parser.add_argument(
        "--targets",
        type=Path,
        default=TARGETS_PATH,
        help="타깃 단지 설정 JSON 경로 (기본: data/targets.json)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=LATEST_TRADES_PATH,
        help="수집 결과 저장 JSON 경로 (기본: data/latest_trades.json)",
    )
    parser.add_argument(
        "--months",
        type=int,
        default=None,
        help="수집 개월 수 (미지정 시 targets.json의 lookback_months 사용)",
    )
    parser.add_argument(
        "--as-of",
        type=str,
        default=None,
        help="기준일 YYYY-MM-DD (기본: 오늘)",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="국토부 API 호출 대신 현실적인 Mock 실거래가 데이터 생성",
    )
    parser.add_argument(
        "--skip-rent",
        action="store_true",
        help="전월세 API 호출 생략 (매매 API만 활용 신청한 경우)",
    )
    args = parser.parse_args()

    load_dotenv()
    config = load_targets(args.targets)
    months = args.months or int(config.get("settings", {}).get("lookback_months", 12))
    as_of = parse_iso_date(args.as_of) if args.as_of else date.today()

    if args.mock:
        payload = generate_mock_data(config, as_of=as_of, months=months)
    else:
        import os

        api_key = os.environ.get("MOLIT_API_KEY", "").strip()
        if not api_key or api_key == "your_data_go_kr_service_key_here":
            print(
                "[오류] MOLIT_API_KEY가 설정되지 않았습니다.\n"
                "  1) 공공데이터포털 인증키를 .env 파일에 MOLIT_API_KEY=<키> 로 저장하거나,\n"
                "  2) API 키 없이 파이프라인을 테스트하려면 다음 명령을 실행하세요:\n"
                "     python3 scripts/fetch_molit_api.py --mock",
                file=sys.stderr,
            )
            return 1
        payload = fetch_from_molit(
            config=config,
            api_key=api_key,
            as_of=as_of,
            months=months,
            skip_rent=args.skip_rent,
        )

    save_json(args.output, payload)

    source_label = "Mock 데이터" if payload["metadata"]["source"] == "mock" else "국토부 API"
    print(f"[완료] {source_label} 수집 완료 -> {args.output}")
    for pid, entry in payload["properties"].items():
        name = entry["config"]["name"]
        print(
            f"  - {name} ({pid}): 매매 {len(entry['trades'])}건, 전세 {len(entry['jeonse'])}건"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
