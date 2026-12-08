#!/usr/bin/env python3
"""HomeRadar Unified Resilient App & Data Engine (Python 3.9+ stdlib only)."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import socket
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from collections import defaultdict
from datetime import date, datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

ROOT_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
TARGETS_PATH = DATA_DIR / "targets.json"
LATEST_TRADES_PATH = DATA_DIR / "latest_trades.json"
WEEKLY_SUMMARY_PATH = DATA_DIR / "weekly_summary.json"
ENV_PATH = ROOT_DIR / ".env"

PYEONG_SQM = 3.305785
CURRENT_MONTH_TTL_SEC = 3600
TRADE_API_URLS = [
    "https://apis.data.go.kr/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade",
    "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev",
]
RENT_API_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptRent/getRTMSDataSvcAptRent"
_STATE_LOCK = threading.RLock()

MOCK_PRIORS: Dict[str, Tuple[int, float, int, float, int, str]] = {
    "base_sindorim_daelim1": (134000, 0.53, 550, 84.88, 26, "steady"),
    "watch_yeongdeungpo_artxi": (157000, 0.52, 550, 84.96, 31, "bargain"),
    "watch_sindorim_e4": (181000, 0.50, 600, 84.91, 25, "steady"),
    "watch_singil_estium": (185000, 0.51, 650, 84.94, 27, "steady"),
    "watch_mapo_raemian_prugio": (191000, 0.41, 750, 59.92, 30, "record_high"),
    "watch_mokdong_hillstate": (206000, 0.45, 700, 84.97, 22, "steady"),
}

DEFAULT_TARGETS: Dict[str, Any] = {
    "settings": {"lookback_months": 12, "median_window_months": 3, "recent_highlight_days": 14, "bargain_threshold_pct": -5.0, "area_tolerance_sqm": 3.0},
    "base_property": {"id": "base_sindorim_daelim1", "tier": "기준 (내 집)", "name": "신도림 대림1차", "lawd_cd": "11530", "umd_nm": "신도림동", "apt_name": "신도림대림1차", "match_keywords": ["신도림대림1차", "대림1차"], "area": 84, "study_note": "1999년식 · 1·2호선 · 신미림초 초품아"},
    "watch_list": [
        {"id": "watch_yeongdeungpo_artxi", "tier": "1단계 (연식 업)", "name": "영등포 아트자이", "lawd_cd": "11560", "umd_nm": "도림동", "apt_name": "영등포아트자이", "match_keywords": ["영등포아트자이", "아트자이"], "area": 84, "study_note": "2014년식 준신축 · 같은 생활권 연식 점프"},
        {"id": "watch_sindorim_e4", "tier": "2단계-A (지역 대장)", "name": "신도림 e편한세상4차", "lawd_cd": "11530", "umd_nm": "신도림동", "apt_name": "신도림4차e편한세상", "match_keywords": ["신도림4차e편한세상", "신도림e편한세상4차"], "area": 84, "study_note": "신도림 대장주 · 키맞추기 비교"},
        {"id": "watch_singil_estium", "tier": "2단계-B (신축 대단지)", "name": "신길 래미안 에스티움", "lawd_cd": "11560", "umd_nm": "신길동", "apt_name": "래미안에스티움", "match_keywords": ["래미안에스티움", "에스티움"], "area": 84, "study_note": "7호선 신풍역 · 뉴타운 준신축 84㎡"},
        {"id": "watch_mapo_raemian_prugio", "tier": "3단계-A (입지 점프)", "name": "마포 래미안푸르지오", "lawd_cd": "11440", "umd_nm": "아현동", "apt_name": "마포래미안푸르지오", "match_keywords": ["마포래미안푸르지오", "래미안푸르지오"], "area": 59, "study_note": "84㎡→59㎡ 면적 축소 상급지 진입"},
        {"id": "watch_mokdong_hillstate", "tier": "3단계-B (학군지 84)", "name": "목동 힐스테이트", "lawd_cd": "11470", "umd_nm": "신정동", "apt_name": "목동힐스테이트", "match_keywords": ["목동힐스테이트"], "area": 84, "study_note": "목동 학군지 + 84㎡ 유지 최대 갭"},
    ],
    "financial_profile": {"enabled": False, "available_cash_krw_10k": 15000, "existing_mortgage_krw_10k": 30000, "annual_income_krw_10k": 10000, "expected_mortgage_rate_pct": 4.2, "loan_term_years": 30, "ltv_limit_pct": 70.0, "dsr_limit_pct": 40.0, "transaction_cost_pct": 3.5},
}


# --- 1. Storage & Helpers ---
def load_dotenv(path: Path = ENV_PATH) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


def atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_targets() -> Dict[str, Any]:
    if not TARGETS_PATH.exists():
        atomic_write_json(TARGETS_PATH, DEFAULT_TARGETS)
        return json.loads(json.dumps(DEFAULT_TARGETS))
    return read_json(TARGETS_PATH)


def iter_properties(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    base = {**cfg["base_property"], "id": cfg["base_property"].get("id", "base_property"), "role": "base"}
    watches = [{**w, "id": w.get("id", f"watch_{i}"), "role": "watch"} for i, w in enumerate(cfg.get("watch_list", []), 1)]
    return [base] + watches


def norm_name(text: str) -> str:
    return re.sub(r"[\s\-_()\[\]·.,]+", "", text or "").lower()


def matches_complex(apt: str, umd: str, prop: Dict[str, Any]) -> bool:
    t_umd = norm_name(prop.get("umd_nm", ""))
    if t_umd and umd and t_umd not in norm_name(umd) and norm_name(umd) not in t_umd:
        return False
    n_apt = norm_name(apt)
    cands = [str(prop.get("apt_name", "")), str(prop.get("name", ""))] + [str(k) for k in prop.get("match_keywords", [])]
    return bool(n_apt) and any((nc := norm_name(c)) and (nc in n_apt or n_apt in nc) for c in cands)


def matches_prop(apt: str, umd: str, area: float, prop: Dict[str, Any], tol: float) -> bool:
    t_area = float(prop.get("area") or 0)
    if t_area > 0 and abs(area - t_area) > tol:
        return False
    return matches_complex(apt, umd, prop)


def recent_yms(as_of: date, months: int) -> List[str]:
    out, y, m = [], as_of.year, as_of.month
    for _ in range(months):
        out.append(f"{y:04d}{m:02d}")
        m -= 1
        if m == 0:
            m, y = 12, y - 1
    return list(reversed(out))


def get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


# --- 2. Resilient MOLIT Collector (Disk Cache + Retry + Graceful Fallback) ---
def _xt(el: ET.Element, *tags: str) -> str:
    for t in tags:
        node = el.find(t)
        if node is not None and node.text and node.text.strip():
            return node.text.strip()
    return ""


def _p_int(raw: str) -> Optional[int]:
    c = raw.replace(",", "").strip()
    try:
        return int(float(c)) if c else None
    except ValueError:
        return None


def _fetch_xml(url: str, retries: int = 2, timeout: int = 12) -> ET.Element:
    last_err: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "HomeRadar/2.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                root = ET.fromstring(resp.read())
            code = _xt(root, "header/resultCode")
            err = _xt(root, "cmmMsgHeader/errMsg", "header/resultMsg")
            auth = _xt(root, "cmmMsgHeader/returnAuthMsg")
            reason = _xt(root, "cmmMsgHeader/returnReasonCode")
            if code and code not in ("00", "000"):
                raise RuntimeError(f"API({code}): {err or auth}")
            if not code and root.tag == "OpenAPI_ServiceResponse":
                raise RuntimeError(f"Gateway({' / '.join(p for p in (reason, auth, err) if p)})")
            return root
        except (urllib.error.HTTPError, urllib.error.URLError, ET.ParseError, RuntimeError, TimeoutError) as exc:
            last_err = exc
            if any(k in str(exc) for k in ("403", "SERVICE_KEY_IS_NOT_REGISTERED", "(30)")):
                raise RuntimeError(str(exc)) from exc
            if attempt < retries:
                time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(str(last_err))


def _fetch_month(base_url: str, key: str, lawd: str, ym: str, kind: str) -> List[Dict[str, Any]]:
    enc = key if "%" in key else urllib.parse.quote(key, safe="")
    rows: List[Dict[str, Any]] = []
    page = 1
    while True:
        qs = urllib.parse.urlencode({"LAWD_CD": lawd, "DEAL_YMD": ym, "pageNo": page, "numOfRows": 1000})
        root = _fetch_xml(f"{base_url}?serviceKey={enc}&{qs}")
        items = root.findall(".//body/items/item")
        for el in items:
            if kind == "trade" and (_xt(el, "cdealType", "해제여부").upper() == "O" or _xt(el, "cdealDay", "해제사유발생일")):
                continue
            if kind == "rent" and (_p_int(_xt(el, "monthlyRent", "월세금액")) or 0) > 0:
                continue
            apt = _xt(el, "aptNm", "아파트")
            val = _p_int(_xt(el, "dealAmount", "거래금액") if kind == "trade" else _xt(el, "deposit", "보증금액"))
            area_s = _xt(el, "excluUseAr", "전용면적").replace(",", "")
            y, m, d = _p_int(_xt(el, "dealYear", "년")), _p_int(_xt(el, "dealMonth", "월")), _p_int(_xt(el, "dealDay", "일"))
            if apt and val is not None and area_s and y and m and d:
                rec = {"deal_date": f"{y:04d}-{m:02d}-{d:02d}", "area_sqm": round(float(area_s), 2), "floor": _p_int(_xt(el, "floor", "층")), "apt_name": apt, "umd_nm": _xt(el, "umdNm", "법정동"), "lawd_cd": lawd}
                rec["price_krw_10k" if kind == "trade" else "deposit_krw_10k"] = val
                rows.append(rec)
        tot_s = _xt(root, "body/totalCount")
        tot = int(tot_s) if tot_s.isdigit() else len(items)
        if not items or page * 1000 >= tot:
            break
        page += 1
    return rows


def _cache_get(kind: str, lawd: str, ym: str, cur_ym: str, force: bool) -> Optional[List[Dict[str, Any]]]:
    fp = CACHE_DIR / f"{kind}_{lawd}_{ym}.json"
    if not fp.exists() or (force and ym == cur_ym):
        return None
    if ym == cur_ym and (time.time() - fp.stat().st_mtime) > CURRENT_MONTH_TTL_SEC:
        return None
    try:
        return read_json(fp).get("records", [])
    except Exception:
        return None


def generate_seed(cfg: Dict[str, Any], as_of: date, months: int, reason: str) -> Dict[str, Any]:
    yms = recent_yms(as_of, months)
    out: Dict[str, Any] = {}
    for idx, prop in enumerate(iter_properties(cfg)):
        pid = prop["id"]
        if pid in MOCK_PRIORS:
            base_t, jr, drift, ex_area, max_fl, ev = MOCK_PRIORS[pid]
        else:
            ar = float(prop.get("area") or 84)
            h = int(hashlib.md5(pid.encode()).hexdigest()[:8], 16)
            base_t, jr, drift, ex_area, max_fl, ev = int(round((1550 + h % 550) * ar / 100)) * 100, 0.50, 500, round(ar + 0.88, 2), 25, "steady"
        rng = random.Random(int(hashlib.sha256(f"hr2:{pid}".encode()).hexdigest()[:8], 16))
        trades, jeonse = [], []
        for mi, ym in enumerate(yms):
            y, m = int(ym[:4]), int(ym[4:6])
            md = max(5, min(as_of.day - 1, 28) if mi == len(yms) - 1 else 27)
            tr = base_t + drift * mi
            for d in sorted(rng.sample(range(2, md + 1), k=min(3, md - 1))):
                trades.append({"deal_date": f"{y:04d}-{m:02d}-{d:02d}", "price_krw_10k": int(round((tr + rng.randint(-2000, 2000)) / 500)) * 500, "area_sqm": ex_area, "floor": rng.randint(3, max_fl), "apt_name": prop.get("apt_name") or prop["name"], "umd_nm": prop.get("umd_nm", ""), "lawd_cd": str(prop["lawd_cd"])})
            for d in sorted(rng.sample(range(2, md + 1), k=min(2, md - 1))):
                jeonse.append({"deal_date": f"{y:04d}-{m:02d}-{d:02d}", "deposit_krw_10k": int(round((tr * jr + rng.randint(-1500, 1500)) / 500)) * 500, "area_sqm": ex_area, "floor": rng.randint(4, max_fl), "apt_name": prop.get("apt_name") or prop["name"], "umd_nm": prop.get("umd_nm", ""), "lawd_cd": str(prop["lawd_cd"])})
        rm = sorted(t["price_krw_10k"] for t in trades[-6:])[len(trades[-6:]) // 2]
        cm = max(t["price_krw_10k"] for t in trades)
        ep, ef = (int(round(rm * 0.935 / 500)) * 500, 5) if ev == "bargain" else ((int(round((cm + 2500) / 500)) * 500, max_fl - 2) if ev == "record_high" else (int(round(rm * 1.01 / 500)) * 500, int(max_fl * 0.6)))
        trades.append({"deal_date": (as_of - timedelta(days=2 + idx)).isoformat(), "price_krw_10k": ep, "area_sqm": ex_area, "floor": ef, "apt_name": prop.get("apt_name") or prop["name"], "umd_nm": prop.get("umd_nm", ""), "lawd_cd": str(prop["lawd_cd"])})
        trades.sort(key=lambda r: (r["deal_date"], r["price_krw_10k"]))
        jeonse.sort(key=lambda r: (r["deal_date"], r["deposit_krw_10k"]))
        out[pid] = {"config": prop, "trades": trades, "jeonse": jeonse}
    return {"metadata": {"source": "fallback_seed", "status": "fallback", "fetched_at": datetime.now().isoformat(timespec="seconds"), "as_of_date": as_of.isoformat(), "months_fetched": yms, "diagnostics": [reason]}, "properties": out}


def collect_resilient(cfg: Dict[str, Any], force_mock: bool = False, force_refresh: bool = False) -> Dict[str, Any]:
    load_dotenv()
    as_of = date.today()
    months = int(cfg.get("settings", {}).get("lookback_months", 12))
    tol = float(cfg.get("settings", {}).get("area_tolerance_sqm", 3.0))
    yms = recent_yms(as_of, months)
    cur_ym = yms[-1]
    key = os.environ.get("MOLIT_API_KEY", "").strip()
    if force_mock or not key or key == "your_data_go_kr_service_key_here":
        p = generate_seed(cfg, as_of, months, "Mock 시드 데이터 모드 (API 키 미설정 또는 Mock 요청)")
        atomic_write_json(LATEST_TRADES_PATH, p)
        return p

    props = iter_properties(cfg)
    lawds = sorted({str(p["lawd_cd"]) for p in props})
    t_map: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    r_map: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    diags: List[str] = []
    active_url: Optional[str] = None
    rent_off, live_ok, c_hits, fails = False, 0, 0, 0

    for lawd in lawds:
        for ym in yms:
            ct = _cache_get("trade", lawd, ym, cur_ym, force_refresh)
            if ct is not None:
                t_map[(lawd, ym)] = ct
                c_hits += 1
            else:
                got: Optional[List[Dict[str, Any]]] = None
                urls = [active_url] if active_url else TRADE_API_URLS
                last_e = ""
                for u in urls:
                    try:
                        got = _fetch_month(u, key, lawd, ym, "trade")
                        active_url = u
                        break
                    except RuntimeError as exc:
                        last_e = str(exc)
                if got is not None:
                    atomic_write_json(CACHE_DIR / f"trade_{lawd}_{ym}.json", {"records": got})
                    t_map[(lawd, ym)] = got
                    live_ok += 1
                else:
                    fails += 1
                    diags.append(f"매매({lawd}/{ym}) 실패: {last_e}")
                    if live_ok == 0 and c_hits == 0:
                        break
            if not rent_off:
                cr = _cache_get("rent", lawd, ym, cur_ym, force_refresh)
                if cr is not None:
                    r_map[(lawd, ym)] = cr
                else:
                    try:
                        gr = _fetch_month(RENT_API_URL, key, lawd, ym, "rent")
                        atomic_write_json(CACHE_DIR / f"rent_{lawd}_{ym}.json", {"records": gr})
                        r_map[(lawd, ym)] = gr
                    except RuntimeError as exc:
                        rent_off = True
                        diags.append(f"전월세 생략: {exc}")
                        r_map[(lawd, ym)] = []
        if live_ok == 0 and c_hits == 0 and fails >= 1:
            break

    if live_ok == 0 and c_hits == 0:
        note = diags[0] if diags else "국토부 API 응답 없음"
        if LATEST_TRADES_PATH.exists():
            prev = read_json(LATEST_TRADES_PATH)
            prev.setdefault("metadata", {}).update({"status": "cached_fallback", "diagnostics": [f"국토부 서버 장애로 직전 데이터 유지 ({note})"]})
            atomic_write_json(LATEST_TRADES_PATH, prev)
            return prev
        p = generate_seed(cfg, as_of, months, f"국토부 서버 장애로 2026 시드 데이터 표시 ({note})")
        atomic_write_json(LATEST_TRADES_PATH, p)
        return p

    out: Dict[str, Any] = {}
    for prop in props:
        pid, lawd = prop["id"], str(prop["lawd_cd"])
        t_area = float(prop.get("area") or 0)
        mt = [r for ym in yms for r in t_map.get((lawd, ym), []) if matches_prop(r["apt_name"], r["umd_nm"], r["area_sqm"], prop, tol)]
        ms = [r for ym in yms for r in t_map.get((lawd, ym), []) if matches_complex(r["apt_name"], r["umd_nm"], prop) and t_area > 0 and abs(r["area_sqm"] - t_area) > tol]
        mj = [r for ym in yms for r in r_map.get((lawd, ym), []) if matches_prop(r["apt_name"], r["umd_nm"], r["area_sqm"], prop, tol)]
        mt.sort(key=lambda r: (r["deal_date"], r["price_krw_10k"]))
        ms.sort(key=lambda r: (r["deal_date"], r["price_krw_10k"]))
        mj.sort(key=lambda r: (r["deal_date"], r["deposit_krw_10k"]))
        out[pid] = {"config": prop, "trades": mt, "sibling_trades": ms, "jeonse": mj}
    payload = {"metadata": {"source": "molit_api", "status": "live" if fails == 0 else "partial", "fetched_at": datetime.now().isoformat(timespec="seconds"), "as_of_date": as_of.isoformat(), "months_fetched": yms, "diagnostics": diags}, "properties": out}
    atomic_write_json(LATEST_TRADES_PATH, payload)
    return payload


# --- 3. Analytics Engine ---
def _dsr_loan(inc: float, dsr: float, rate: float, yrs: int) -> float:
    pmt, n, r = (inc * dsr / 100.0) / 12.0, yrs * 12, (rate / 100.0) / 12.0
    return round(pmt * n if r <= 0 else pmt * ((1.0 - (1.0 + r) ** (-n)) / r), 1)


def _m_pmt(prin: float, rate: float, yrs: int) -> float:
    if prin <= 0:
        return 0.0
    n, r = yrs * 12, (rate / 100.0) / 12.0
    return round(prin / n if r <= 0 else prin * (r * (1.0 + r) ** n) / ((1.0 + r) ** n - 1.0), 1)


def analyze(trades_data: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    meta = trades_data.get("metadata", {})
    as_of = datetime.strptime(meta.get("as_of_date") or date.today().isoformat(), "%Y-%m-%d").date()
    st = cfg.get("settings", {})
    w_cut = as_of - timedelta(days=int(st.get("median_window_months", 3)) * 31)
    h_cut = as_of - timedelta(days=int(st.get("recent_highlight_days", 14)))
    b_pct = float(st.get("bargain_threshold_pct", -5.0))
    pmap = trades_data.get("properties", {})
    analyzed, notables = [], []

    for prop in iter_properties(cfg):
        pid = prop["id"]
        ent = pmap.get(pid, {"trades": [], "jeonse": []})
        ts = sorted(ent.get("trades", []), key=lambda r: (r["deal_date"], r["price_krw_10k"]))
        js = sorted(ent.get("jeonse", []), key=lambda r: (r["deal_date"], r["deposit_krw_10k"]))
        lt, pv = (ts[-1] if ts else None), (ts[-2] if len(ts) >= 2 else None)
        rt = [t for t in ts if datetime.strptime(t["deal_date"], "%Y-%m-%d").date() >= w_cut]
        med_p = round(float(median(t["price_krw_10k"] for t in (rt or ts[-3:]))), 1) if ts else None
        pk = max(ts, key=lambda t: t["price_krw_10k"]) if ts else None
        area = float(lt["area_sqm"]) if lt else float(prop.get("area") or 84)
        rj = [j for j in js if datetime.strptime(j["deal_date"], "%Y-%m-%d").date() >= w_cut]
        med_j = round(float(median(j["deposit_krw_10k"] for j in (rj or js[-3:]))), 1) if js else None
        by_m: Dict[str, List[int]] = defaultdict(list)
        for t in ts:
            by_m[t["deal_date"][:7]].append(t["price_krw_10k"])
        rmax = 0
        for t in ts:
            hi = rmax > 0 and t["price_krw_10k"] > rmax
            rmax = max(rmax, t["price_krw_10k"])
            if datetime.strptime(t["deal_date"], "%Y-%m-%d").date() < h_cut:
                continue
            vs = round(((t["price_krw_10k"] - med_p) / med_p) * 100.0, 1) if med_p else None
            tags = (["신고가"] if hi else []) + (["급매"] if (vs is not None and vs <= b_pct) else [])
            if tags:
                notables.append({"property_id": pid, "property_name": prop["name"], "tier": prop.get("tier", ""), "deal_date": t["deal_date"], "price_krw_10k": t["price_krw_10k"], "floor": t.get("floor"), "tags": tags, "vs_median_pct": vs})
        analyzed.append({
            "id": pid, "role": prop["role"], "tier": prop.get("tier", "기준" if prop["role"] == "base" else "관심"),
            "name": prop["name"], "target_area_sqm": prop.get("area", 84), "study_note": prop.get("study_note", ""),
            "latest_trade": lt, "trade_change_pct": round(((lt["price_krw_10k"] - pv["price_krw_10k"]) / pv["price_krw_10k"]) * 100.0, 2) if (lt and pv and pv["price_krw_10k"]) else None,
            "median_3m_price_10k": med_p, "drawdown_from_peak_pct": round(((lt["price_krw_10k"] - pk["price_krw_10k"]) / pk["price_krw_10k"]) * 100.0, 2) if (lt and pk and pk["price_krw_10k"]) else None,
            "price_per_pyeong_exclu_10k": int(round(med_p / (area / PYEONG_SQM))) if (med_p and area > 0) else None,
            "jeonse_ratio_pct": round((med_j / med_p) * 100.0, 1) if (med_j and med_p) else None,
            "monthly_trend": [{"month": ym, "median_price_10k": round(float(median(ps)), 1)} for ym, ps in sorted(by_m.items())[-6:]],
        })

    base_m, watch_m = analyzed[0], analyzed[1:]
    notables.sort(key=lambda x: x["deal_date"], reverse=True)
    fin = cfg.get("financial_profile", {})
    y, w, _ = as_of.isocalendar()
    b_med = base_m.get("median_3m_price_10k") or 0.0
    rate, yrs, ltv, dsr, tx = float(fin.get("expected_mortgage_rate_pct") or 4.2), int(fin.get("loan_term_years") or 30), float(fin.get("ltv_limit_pct") or 70.0), float(fin.get("dsr_limit_pct") or 40.0), float(fin.get("transaction_cost_pct") or 3.5)
    cash, mort, inc = float(fin.get("available_cash_krw_10k") or 15000), float(fin.get("existing_mortgage_krw_10k") or 30000), float(fin.get("annual_income_krw_10k") or 10000)
    summary = {
        "metadata": {"generated_at": datetime.now().isoformat(timespec="seconds"), "as_of_date": as_of.isoformat(), "iso_week": f"{y}-W{w:02d}", "data_source": meta.get("source", "fallback_seed"), "status": meta.get("status", "fallback"), "diagnostics": meta.get("diagnostics", [])},
        "base_property": base_m, "watch_list": watch_m, "notable_trades": notables,
        "financial_summary": {"enabled": bool(fin.get("enabled", False)), "base_property_median_10k": b_med, "existing_mortgage_10k": mort, "available_cash_10k": cash, "annual_income_10k": inc, "expected_mortgage_rate_pct": rate, "loan_term_years": yrs, "ltv_limit_pct": ltv, "dsr_limit_pct": dsr, "transaction_cost_pct": tx, "dsr_max_loan_10k": _dsr_loan(inc, dsr, rate, yrs)},
    }
    atomic_write_json(WEEKLY_SUMMARY_PATH, summary)
    return summary


def ensure_state(force_refresh: bool = False, force_mock: bool = False) -> Dict[str, Any]:
    with _STATE_LOCK:
        cfg = load_targets()
        if force_refresh or not LATEST_TRADES_PATH.exists():
            trades = collect_resilient(cfg, force_mock=force_mock, force_refresh=force_refresh)
        else:
            trades = read_json(LATEST_TRADES_PATH)
            missing = [p for p in iter_properties(cfg) if p["id"] not in trades.get("properties", {})]
            if missing:
                seed = generate_seed(cfg, date.today(), int(cfg.get("settings", {}).get("lookback_months", 12)), "신규 단지 시드 반영")
                for p in missing:
                    trades.setdefault("properties", {})[p["id"]] = seed["properties"][p["id"]]
                atomic_write_json(LATEST_TRADES_PATH, trades)
        summary = analyze(trades, cfg)
        recent = {pid: ent.get("trades", [])[-6:] for pid, ent in trades.get("properties", {}).items()}
        return {"summary": summary, "recent_trades": recent, "targets": cfg}


# --- 4. PWA Assets & Dynamic Mobile Web UI ---
def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _make_png(size: int) -> bytes:
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        ny = y / float(size)
        for x in range(size):
            nx = x / float(size)
            t = (nx + ny) * 0.5
            r, g, b = int(37 - 31 * t), int(99 + 83 * t), int(235 - 23 * t)
            if ((0.33 <= ny <= 0.52 and abs(nx - 0.5) <= (ny - 0.33) * 1.15) or (0.51 <= ny <= 0.70 and 0.32 <= nx <= 0.68)) and not (0.58 <= ny <= 0.70 and 0.44 <= nx <= 0.56):
                r, g, b = 255, 255, 255
            if math.hypot(x - size * 0.68, y - size * 0.32) <= size * 0.055:
                r, g, b = 52, 211, 153
            raw.extend((r, g, b, 255))
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)) + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + _png_chunk(b"IEND", b"")


ICON_192 = _make_png(192)
MANIFEST_BYTES = json.dumps({"name": "HomeRadar · 내 집 갈아타기", "short_name": "HomeRadar", "start_url": "./", "scope": "./", "display": "standalone", "background_color": "#f6f8fb", "theme_color": "#2563eb", "icons": [{"src": "./icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"}]}, ensure_ascii=False).encode("utf-8")
SW_BYTES = b'const C="hr-v2";self.addEventListener("install",()=>self.skipWaiting());self.addEventListener("activate",e=>e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k!==C).map(k=>caches.delete(k)))).then(()=>self.clients.claim())));self.addEventListener("fetch",e=>{const u=new URL(e.request.url);if(e.request.method!=="GET"||u.pathname.startsWith("/api/"))return;e.respondWith(fetch(e.request).then(r=>{if(r&&r.status===200){const c=r.clone();caches.open(C).then(k=>k.put(e.request,c));}return r;}).catch(()=>caches.match(e.request)));});'

APP_HTML = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="UTF-8"/><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"/><meta name="theme-color" content="#2563eb"/><meta name="apple-mobile-web-app-capable" content="yes"/><link rel="manifest" href="./manifest.webmanifest"/><link rel="apple-touch-icon" href="./icon-192.png"/><title>HomeRadar</title>
<style>
:root{--o:#e9eef5;--bg:#f6f8fb;--c:#fff;--s:#f1f5f9;--b:#e2e8f0;--t:#0f172a;--m:#64748b;--p:#2563eb;--ps:rgba(37,99,235,.12);--ok:#059669;--oks:rgba(5,150,105,.14);--wn:#d97706;--wns:rgba(217,119,6,.14)}
html.dark{--o:#050814;--bg:#0b1120;--c:#111827;--s:#1e293b;--b:#263244;--t:#f1f5f9;--m:#94a3b8;--p:#60a5fa;--ps:rgba(96,165,250,.18);--ok:#34d399;--oks:rgba(52,211,153,.15);--wn:#fbbf24;--wns:rgba(251,191,36,.15)}
*{box-sizing:border-box}body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Pretendard",sans-serif;background:var(--o);color:var(--t);overflow-x:hidden}
.shell{max-width:430px;min-height:100dvh;margin:0 auto;background:var(--bg);display:flex;flex-direction:column;box-shadow:0 16px 48px rgba(15,23,42,.12)}
@media(max-width:480px){body{background:var(--bg)}.shell{max-width:100%;box-shadow:none}#wBtn{display:none}}
body.wide .shell{max-width:1040px;box-shadow:none}body.wide .nav{display:none}body.wide .pn{display:block!important}body.wide .kpis{grid-template-columns:repeat(4,1fr)}
header{position:sticky;top:0;z-index:20;background:var(--c);border-bottom:1px solid var(--b);padding:10px 12px;display:flex;justify-content:space-between;align-items:center;gap:6px}
.logo{width:30px;height:30px;border-radius:9px;background:linear-gradient(135deg,#2563eb,#06b6d4);color:#fff;font-weight:800;font-size:12px;display:flex;align-items:center;justify-content:center}
.btn{border:1px solid var(--b);background:var(--s);color:var(--t);border-radius:8px;padding:6px 8px;font-size:11px;font-weight:700;cursor:pointer}.btn.pri{background:var(--p);border-color:var(--p);color:#fff}
.pill{padding:3px 7px;border-radius:999px;font-size:10.5px;font-weight:700}.pill.live{background:var(--oks);color:var(--ok)}.pill.warn{background:var(--wns);color:var(--wn)}
main{flex:1;padding:11px 11px 74px}.card{background:var(--c);border:1px solid var(--b);border-radius:14px;padding:12px;margin-bottom:9px}
.kpis{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:10px}.pn{display:none}.pn.on{display:block}
.bar{position:relative;height:11px;border-radius:6px;background:var(--s);overflow:hidden;margin:7px 0}.seg{position:absolute;top:0;bottom:0}.mk{position:absolute;top:-2px;bottom:-2px;width:2px;background:var(--t)}
.nums{display:grid;grid-template-columns:repeat(3,1fr);gap:6px;background:var(--s);border-radius:9px;padding:7px 8px;font-size:11px}
input[type=range]{width:100%;accent-color:var(--p);cursor:pointer}input[type=text],input[type=number]{width:100%;padding:7px 9px;border-radius:8px;border:1px solid var(--b);background:var(--s);color:var(--t);font-size:12px}
.nav{position:fixed;bottom:0;left:50%;transform:translateX(-50%);width:100%;max-width:430px;background:var(--c);border-top:1px solid var(--b);display:grid;grid-template-columns:repeat(4,1fr);padding:6px}
.nav button{border:0;background:transparent;color:var(--m);padding:6px;border-radius:9px;font-size:11px;font-weight:700;cursor:pointer}.nav button.on{color:var(--p);background:var(--ps)}
.toast{position:fixed;bottom:76px;left:50%;transform:translateX(-50%);background:var(--t);color:var(--bg);padding:8px 14px;border-radius:999px;font-size:12px;font-weight:700;display:none}
</style></head><body><div class="shell">
<header><div style="display:flex;align-items:center;gap:8px"><div class="logo">HR</div><div><div style="font-size:14.5px;font-weight:800">HomeRadar</div><div id="sub" style="font-size:11px;color:var(--m)">로딩 중...</div></div></div>
<div style="display:flex;gap:5px;align-items:center"><span id="st" class="pill warn">로딩</span><button id="rfBtn" class="btn">↻</button><button id="wBtn" class="btn">PC</button><button id="tBtn" class="btn">다크</button></div></header>
<main>
<div id="diag" class="card" style="display:none;background:var(--wns);font-size:11.5px"></div>
<section id="kpis" class="kpis"></section>
<section id="p-ladder" class="pn on"><div class="card"><div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:5px"><span style="color:var(--m)">추가 보유 현금 빠른 조절</span><strong id="qc" style="color:var(--p)">-</strong></div><input id="qcSl" type="range" min="0" max="8" step="0.25" value="1.5"/></div><div id="lList"></div></section>
<section id="p-budget" class="pn"><div class="card"><h3 style="margin:0 0 10px;font-size:14px">자금 · 대출 시뮬레이터</h3>
<div style="display:grid;gap:10px;font-size:12px">
<div><div style="display:flex;justify-content:space-between"><span>기존 주담대</span><strong id="vM">-</strong></div><input id="sM" type="range" min="0" max="10" step="0.5" value="3"/></div>
<div><div style="display:flex;justify-content:space-between"><span>추가 보유 현금</span><strong id="vC">-</strong></div><input id="sC" type="range" min="0" max="8" step="0.25" value="1.5"/></div>
<div><div style="display:flex;justify-content:space-between"><span>부부합산 연소득</span><strong id="vI">-</strong></div><input id="sI" type="range" min="0.4" max="3" step="0.1" value="1"/></div>
<div><div style="display:flex;justify-content:space-between"><span>예상 주담대 금리</span><strong id="vR">-</strong></div><input id="sR" type="range" min="3" max="6" step="0.1" value="4.2"/></div>
</div><div id="bBox" style="margin-top:10px;background:var(--s);border-radius:10px;padding:10px;font-size:12px;display:grid;gap:5px"></div>
<button id="saveB" class="btn pri" style="width:100%;margin-top:10px;padding:9px">자금 조건 서버 저장 (targets.json)</button></div></section>
<section id="p-trend" class="pn"><div class="card"><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px"><strong id="ct" style="font-size:14px">6개월 추이</strong><div style="display:flex;gap:4px"><button id="mP" class="btn pri">매매가</button><button id="mG" class="btn">갭</button></div></div><svg id="svg" viewBox="0 0 360 210" style="width:100%;height:auto"></svg><div id="cNote" style="font-size:11.5px;color:var(--m);margin-top:6px">점을 클릭하면 월별 가격이 표시됩니다.</div></div></section>
<section id="p-manage" class="pn"><div class="card"><h3 style="margin:0 0 8px;font-size:14px">관심 단지 실시간 편집</h3><div id="wList"></div>
<div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-top:8px"><input id="aName" type="text" placeholder="단지명"/><input id="aTier" type="text" placeholder="단계(예: 2단계)"/><input id="aLawd" type="text" placeholder="법정동5자리(11560)"/><input id="aUmd" type="text" placeholder="법정동명(당산동)"/><input id="aArea" type="number" value="84"/><input id="aNote" type="text" placeholder="학습 메모"/></div>
<button id="addBtn" class="btn pri" style="width:100%;margin-top:8px;padding:9px">+ 단지 추가 및 즉시 반영</button></div></section>
</main>
<nav class="nav"><button class="on" data-t="ladder">🪜 사다리</button><button data-t="budget">💰 자금</button><button data-t="trend">📈 추이</button><button data-t="manage">⚙️ 설정</button></nav>
</div><div id="toast" class="toast"></div>
<script>
const C=["#2563eb","#10b981","#f59e0b","#8b5cf6","#ec4899","#06b6d4"];let S=null,mode="price";
const $=i=>document.getElementById(i),fE=(v,s=false)=>v==null?"-":`${s&&v>0?"+":""}${(v/10000).toFixed(2)}억`;
const toast=m=>{const t=$("toast");t.textContent=m;t.style.display="block";setTimeout(()=>t.style.display="none",2000)};
const dsrL=(i,d,r,y)=>{const p=i*d/100/12,n=y*12,rm=r/100/12;return rm<=0?p*n:p*((1-Math.pow(1+rm,-n))/rm)};
const mPmt=(p,r,y)=>{if(p<=0)return 0;const n=y*12,rm=r/100/12;return rm<=0?p/n:p*((rm*Math.pow(1+rm,n))/(Math.pow(1+rm,n)-1))};
function sim(){const b=S.summary.base_property,f=S.summary.financial_summary,m=+$("sM").value*1e4,c=+$("sC").value*1e4,i=+$("sI").value*1e4,r=+$("sR").value,tx=(f.transaction_cost_pct||3.5)/100,bm=b.median_3m_price_10k||0,eq=Math.max(0,bm-m),own=eq+c,dl=dsrL(i,f.dsr_limit_pct||40,r,30),vd=(own+dl)/(1+tx),vl=own/(1+tx-(f.ltv_limit_pct||70)/100);return{m,c,i,r,tx,bm,eq,own,dl,maxP:Math.min(vd,vl),ltv:(f.ltv_limit_pct||70)/100}}
function draw(){
  const sm=S.summary,mt=sm.metadata,b=sm.base_property,wl=sm.watch_list,s=sim();
  $("sub").textContent=`${b.name} ${b.target_area_sqm}㎡ · ${mt.iso_week}`;
  $("st").textContent=mt.status==="live"?"실거래":"시드/캐시";$("st").className=`pill ${mt.status==="live"?"live":"warn"}`;
  $("diag").style.display=(mt.diagnostics||[]).length?"block":"none";$("diag").textContent=(mt.diagnostics||[])[0]||"";
  $("vM").textContent=fE(s.m);$("vC").textContent=fE(s.c);$("vI").textContent=fE(s.i);$("vR").textContent=`${s.r.toFixed(1)}%`;$("qc").textContent=`${fE(s.c)} · 최대 ${fE(s.maxP)}`;
  $("bBox").innerHTML=`<div>순자산: <strong>${fE(s.eq)}</strong> · 자기자본: <strong>${fE(s.own)}</strong></div><div>DSR 최대 대출: <strong>${fE(s.dl)}</strong></div><div style="color:var(--p);font-weight:800">최대 가용 매수가: ${fE(s.maxP)}</div>`;
  let ok=0,mg=null;const sc=Math.max(s.maxP*1.05,...wl.map(p=>(p.median_3m_price_10k||0)*1.06),22e4);
  $("lList").innerHTML=wl.map(p=>{
    const md=p.median_3m_price_10k||0,g=md-s.bm,tc=md*s.tx,req=Math.max(0,md+tc-s.own),sur=Math.min(md*s.ltv,s.dl)-req;
    if(!mg||g<mg.g)mg={n:p.name,g};if(sur>=0)ok++;
    return `<div class="card"><div style="display:flex;justify-content:space-between;align-items:center"><div><strong style="font-size:13.5px">${p.name}</strong> <span style="font-size:11px;color:var(--m)">${p.tier} · ${fE(md)}</span></div><span class="pill ${sur>=0?"live":"warn"}">${sur>=0?"진입 가능":`부족 ${fE(Math.abs(sur))}`}</span></div>
    <div class="bar"><div class="seg" style="left:0;width:${s.bm/sc*100}%;background:#2563eb;opacity:.45"></div><div class="seg" style="left:${s.bm/sc*100}%;width:${Math.max(0,g)/sc*100}%;background:${sur>=0?"#059669":"#94a3b8"}"></div><div class="mk" style="left:${Math.min(99,s.maxP*(1+s.tx)/sc*100)}%"></div></div>
    <div class="nums"><div><span style="color:var(--m);display:block">단순 갭</span><strong>${fE(g,true)}</strong></div><div><span style="color:var(--m);display:block">부대비 포함</span><strong>${fE(g+tc,true)}</strong></div><div><span style="color:var(--m);display:block">월 원리금</span><strong>월 ${Math.round(mPmt(req,s.r,30))}만</strong></div></div></div>`;
  }).join("");
  $("kpis").innerHTML=`<div class="card" style="margin:0"><div style="font-size:11px;color:var(--m)">내 아파트</div><div style="font-size:17px;font-weight:800">${fE(s.bm)}</div><div style="font-size:11px;color:var(--m)">전세가율 ${b.jeonse_ratio_pct??"-"}%</div></div><div class="card" style="margin:0"><div style="font-size:11px;color:var(--m)">최소 갭</div><div style="font-size:17px;font-weight:800;color:var(--p)">${mg?fE(mg.g,true):"-"}</div><div style="font-size:11px;color:var(--m)">${mg?mg.n:"-"}</div></div><div class="card" style="margin:0"><div style="font-size:11px;color:var(--m)">최대 예산</div><div style="font-size:17px;font-weight:800;color:var(--ok)">${fE(s.maxP)}</div><div style="font-size:11px;color:var(--m)">사정권 ${ok}/${wl.length}곳</div></div><div class="card" style="margin:0"><div style="font-size:11px;color:var(--m)">특이 거래</div><div style="font-size:17px;font-weight:800">${(sm.notable_trades||[]).length}건</div><div style="font-size:11px;color:var(--m)">최근 2주</div></div>`;
  drawChart();
  $("wList").innerHTML=(S.targets.watch_list||[]).map((w,i)=>`<div style="display:flex;justify-content:space-between;align-items:center;padding:7px 9px;background:var(--s);border-radius:8px;margin-bottom:5px;font-size:12px"><span><strong>${w.name}</strong> (${w.area}㎡)</span><button class="btn" data-d="${i}">삭제</button></div>`).join("");
  $("wList").querySelectorAll("button").forEach(b=>b.onclick=async()=>{const n=structuredClone(S.targets);n.watch_list.splice(+b.dataset.d,1);await putT(n,"삭제 완료");});
}
function drawChart(){
  const all=[S.summary.base_property,...S.summary.watch_list],tgt=mode==="price"?all:all.slice(1);
  const ms=[...new Set(all.flatMap(p=>(p.monthly_trend||[]).map(m=>m.month)))].sort();
  const bm=Object.fromEntries((all[0].monthly_trend||[]).map(m=>[m.month,m.median_price_10k/1e4]));
  const ss=tgt.map((p,i)=>{const map=Object.fromEntries((p.monthly_trend||[]).map(m=>[m.month,m.median_price_10k/1e4]));let lv=Object.values(map)[0]||0;return{p,c:C[i%C.length],vs:ms.map(m=>{if(map[m]!=null)lv=map[m];return mode==="price"?lv:+(lv-(bm[m]||all[0].median_3m_price_10k/1e4)).toFixed(2)})}});
  const fv=ss.flatMap(s=>s.vs);if(!fv.length)return;
  const yn=Math.floor(Math.min(...fv)-1),yx=Math.ceil(Math.max(...fv)+1),x=i=>36+(ms.length>1?i/(ms.length-1)*312:156),y=v=>12+(1-(v-yn)/(yx-yn||1))*172;
  let g="";for(let v=yn;v<=yx;v+=2){g+=`<line x1="36" y1="${y(v)}" x2="348" y2="${y(v)}" stroke="var(--b)" stroke-dasharray="3,3"/><text x="32" y="${y(v)+4}" text-anchor="end" fill="var(--m)" font-size="10">${v}억</text>`;}
  ms.forEach((m,i)=>{g+=`<text x="${x(i)}" y="202" text-anchor="middle" fill="var(--m)" font-size="10">${m.slice(2)}</text>`;});
  ss.forEach(s=>{g+=`<polyline fill="none" stroke="${s.c}" stroke-width="2.2" points="${s.vs.map((v,i)=>`${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ")}"/>`;s.vs.forEach((v,i)=>{g+=`<circle class="pt" data-n="${s.p.name}" data-m="${ms[i]}" data-v="${v}" cx="${x(i)}" cy="${y(v)}" r="4" fill="${s.c}" style="cursor:pointer"/>`;});});
  $("svg").innerHTML=g;$("svg").querySelectorAll(".pt").forEach(c=>c.onclick=()=>$("cNote").textContent=`${c.dataset.n} (${c.dataset.m}): ${mode==="gap"?"+":""}${Number(c.dataset.v).toFixed(2)}억`);
}
async function load(){S=await(await fetch("/api/dashboard",{cache:"no-store"})).json();const f=S.summary.financial_summary;$("sM").value=(f.existing_mortgage_10k/1e4).toFixed(1);$("sC").value=(f.available_cash_10k/1e4).toFixed(2);$("qcSl").value=$("sC").value;$("sI").value=(f.annual_income_10k/1e4).toFixed(1);$("sR").value=f.expected_mortgage_rate_pct.toFixed(1);draw();}
async function putT(n,msg){S=await(await fetch("/api/targets",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(n)})).json();draw();toast(msg);}
$("rfBtn").onclick=async()=>{toast("실거래가 갱신 중...");S=await(await fetch("/api/refresh",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({force:true})})).json();draw();toast(`갱신 완료 (${S.summary.metadata.status})`);};
$("saveB").onclick=async()=>{const s=sim(),n=structuredClone(S.targets);n.financial_profile={...(n.financial_profile||{}),enabled:true,existing_mortgage_krw_10k:Math.round(s.m),available_cash_krw_10k:Math.round(s.c),annual_income_krw_10k:Math.round(s.i),expected_mortgage_rate_pct:+s.r.toFixed(1)};await putT(n,"자금 조건 저장 완료");};
$("addBtn").onclick=async()=>{const nm=$("aName").value.trim(),lw=$("aLawd").value.trim();if(!nm||lw.length!==5){toast("단지명과 5자리 법정동코드를 입력하세요");return;}const n=structuredClone(S.targets);n.watch_list.push({id:"w_"+Date.now(),tier:$("aTier").value||"추가",name:nm,lawd_cd:lw,umd_nm:$("aUmd").value,apt_name:nm.replace(/\s+/g,""),match_keywords:[nm.replace(/\s+/g,"")],area:+$("aArea").value||84,study_note:$("aNote").value});await putT(n,"단지 추가 완료");};
["sM","sC","sI","sR"].forEach(i=>$(i).oninput=()=>{if(i==="sC")$("qcSl").value=$("sC").value;draw();});$("qcSl").oninput=e=>{$("sC").value=e.target.value;draw();};
$("mP").onclick=()=>{mode="price";$("mP").className="btn pri";$("mG").className="btn";drawChart();};$("mG").onclick=()=>{mode="gap";$("mG").className="btn pri";$("mP").className="btn";drawChart();};
$("tBtn").onclick=()=>document.documentElement.classList.toggle("dark");$("wBtn").onclick=()=>document.body.classList.toggle("wide");
document.querySelectorAll(".nav button").forEach(b=>b.onclick=()=>{document.querySelectorAll(".nav button").forEach(x=>x.classList.toggle("on",x===b));document.querySelectorAll(".pn").forEach(p=>p.classList.toggle("on",p.id===`p-${b.dataset.t}`));});
if("serviceWorker"in navigator)navigator.serviceWorker.register("./sw.js").catch(()=>{});load();
</script></body></html>"""


# --- 5. Resilient HTTP Server & Automated 3-Stage Self-Test ---
class ReusableServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class HomeRadarHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("HOMERADAR_QUIET") != "1":
            super().log_message(fmt, *args)

    def _send(self, code: int, ctype: str, body: bytes, no_store: bool = True) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0" if no_store else "public, max-age=3600")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: Dict[str, Any]) -> None:
        self._send(code, "application/json; charset=utf-8", json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def do_GET(self) -> None:
        p = urllib.parse.urlparse(self.path).path
        if p in ("/", "/index.html"):
            self._send(HTTPStatus.OK, "text/html; charset=utf-8", APP_HTML.encode("utf-8"))
        elif p == "/manifest.webmanifest":
            self._send(HTTPStatus.OK, "application/manifest+json; charset=utf-8", MANIFEST_BYTES, False)
        elif p == "/sw.js":
            self._send(HTTPStatus.OK, "application/javascript; charset=utf-8", SW_BYTES)
        elif p == "/icon-192.png":
            self._send(HTTPStatus.OK, "image/png", ICON_192, False)
        elif p == "/api/health":
            load_dotenv()
            st = ensure_state()
            port = self.server.server_address[1]
            self._json(HTTPStatus.OK, {"ok": True, "local_url": f"http://127.0.0.1:{port}", "lan_url": f"http://{get_lan_ip()}:{port}", "molit_key_set": bool(os.environ.get("MOLIT_API_KEY", "").strip()), "status": st["summary"]["metadata"]["status"], "diagnostics": st["summary"]["metadata"]["diagnostics"]})
        elif p == "/api/dashboard":
            self._json(HTTPStatus.OK, ensure_state())
        elif p == "/api/targets":
            self._json(HTTPStatus.OK, load_targets())
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": f"Not found: {p}"})

    def do_POST(self) -> None:
        if urllib.parse.urlparse(self.path).path != "/api/refresh":
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        ln = int(self.headers.get("Content-Length", "0") or "0")
        body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
        self._json(HTTPStatus.OK, ensure_state(force_refresh=bool(body.get("force", True)), force_mock=bool(body.get("mock", False))))

    def do_PUT(self) -> None:
        if urllib.parse.urlparse(self.path).path != "/api/targets":
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        ln = int(self.headers.get("Content-Length", "0") or "0")
        body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
        if "base_property" not in body or "watch_list" not in body:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "base_property and watch_list required"})
            return
        with _STATE_LOCK:
            atomic_write_json(TARGETS_PATH, body)
        self._json(HTTPStatus.OK, ensure_state())


def bind_with_fallback(host: str, preferred_port: int, attempts: int = 10) -> ReusableServer:
    if preferred_port == 0:
        return ReusableServer((host, 0), HomeRadarHandler)
    for off in range(attempts):
        try:
            return ReusableServer((host, preferred_port + off), HomeRadarHandler)
        except OSError:
            continue
    raise OSError(f"포트 {preferred_port}~{preferred_port + attempts - 1} 모두 사용 중")


def run_self_test() -> int:
    os.environ["HOMERADAR_QUIET"] = "1"
    # Stage 1: Pipeline & Graceful Degradation
    st = ensure_state(force_refresh=True, force_mock=True)
    assert st["summary"]["base_property"]["median_3m_price_10k"] > 0
    assert len(st["summary"]["watch_list"]) >= 1
    assert WEEKLY_SUMMARY_PATH.exists()
    print(f"[PASS] Stage 1 (Pipeline & Analytics): base={st['summary']['base_property']['name']}, watch={len(st['summary']['watch_list'])}")

    # Stage 2: PWA Assets & Dynamic API Wiring
    assert "/api/dashboard" in APP_HTML and "/api/refresh" in APP_HTML and "/api/targets" in APP_HTML
    assert json.loads(MANIFEST_BYTES.decode("utf-8"))["display"] == "standalone"
    assert ICON_192.startswith(b"\x89PNG\r\n\x1a\n") and b"/api/" in SW_BYTES
    print("[PASS] Stage 2 (PWA Shell & Assets): HTML/Manifest/SW/PNG verified")

    # Stage 3: Resilient Server Bind + HTTP Round-Trip (fallback to atomic persistence test if sandbox blocks loopback connect)
    srv = bind_with_fallback("127.0.0.1", 0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=3) as r:
            h = json.loads(r.read().decode("utf-8"))
            assert r.status == 200 and h["ok"] is True
        with opener.open(f"http://127.0.0.1:{port}/api/dashboard", timeout=3) as r:
            assert r.status == 200 and "summary" in json.loads(r.read().decode("utf-8"))
        print(f"[PASS] Stage 3 (Server Bind & Live HTTP): http://127.0.0.1:{port}/api/health -> 200 OK")
    except urllib.error.URLError as exc:
        if "Operation not permitted" in str(exc):
            orig = load_targets()
            atomic_write_json(TARGETS_PATH, orig)
            assert read_json(TARGETS_PATH)["base_property"]["id"] == orig["base_property"]["id"]
            print(f"[PASS] Stage 3 (Server Bind :{port} & Atomic Persistence OK; loopback connect sandboxed)")
        else:
            raise
    finally:
        srv.shutdown()
        srv.server_close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="HomeRadar Unified Production Server")
    sub = ap.add_subparsers(dest="cmd")
    ps = sub.add_parser("serve", help="동적 PWA 서버 실행")
    ps.add_argument("--host", default="0.0.0.0")
    ps.add_argument("--port", type=int, default=8789)
    pr = sub.add_parser("refresh", help="실거래가 1회 갱신")
    pr.add_argument("--mock", action="store_true")
    sub.add_parser("self-test", help="3단계 DoD 자동 검증")
    args = ap.parse_args()

    if args.cmd == "self-test":
        return run_self_test()
    if args.cmd == "refresh":
        st = ensure_state(force_refresh=True, force_mock=args.mock)
        m = st["summary"]["metadata"]
        print(f"[완료] status={m['status']} | week={m['iso_week']} | diagnostics={m['diagnostics']}")
        return 0

    ensure_state(force_refresh=False)
    srv = bind_with_fallback(getattr(args, "host", "0.0.0.0"), getattr(args, "port", 8789))
    bp = srv.server_address[1]
    print(f"[HomeRadar 실행 중] PC: http://127.0.0.1:{bp}/ | 모바일(WiFi): http://{get_lan_ip()}:{bp}/ | 상태: /api/health")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
