#!/usr/bin/env python3
"""Analyze collected MOLIT trade/jeonse data into weekly_summary.json."""
from __future__ import annotations

import argparse
import math
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

from common import (
    LATEST_TRADES_PATH,
    PYEONG_SQM,
    TARGETS_PATH,
    WEEKLY_SUMMARY_PATH,
    iso_week_label,
    load_json,
    load_targets,
    parse_iso_date,
    save_json,
)


def _calc_dsr_max_loan_10k(
    annual_income_10k: float,
    dsr_limit_pct: float,
    annual_rate_pct: float,
    term_years: int,
) -> float:
    """Estimate maximum mortgage principal (만원) under equal-payment DSR cap."""
    max_monthly_pmt = (annual_income_10k * (dsr_limit_pct / 100.0)) / 12.0
    n_months = term_years * 12
    if n_months <= 0 or max_monthly_pmt <= 0:
        return 0.0
    monthly_rate = (annual_rate_pct / 100.0) / 12.0
    if monthly_rate <= 0:
        return round(max_monthly_pmt * n_months, 1)
    factor = (1.0 - (1.0 + monthly_rate) ** (-n_months)) / monthly_rate
    return round(max_monthly_pmt * factor, 1)


def _calc_monthly_payment_10k(
    principal_10k: float,
    annual_rate_pct: float,
    term_years: int,
) -> float:
    """Compute monthly equal-payment installment (만원) for a mortgage principal."""
    if principal_10k <= 0 or term_years <= 0:
        return 0.0
    n_months = term_years * 12
    monthly_rate = (annual_rate_pct / 100.0) / 12.0
    if monthly_rate <= 0:
        return round(principal_10k / n_months, 1)
    pmt = principal_10k * (monthly_rate * (1.0 + monthly_rate) ** n_months) / (
        (1.0 + monthly_rate) ** n_months - 1.0
    )
    return round(pmt, 1)


def _classify_gap_band(raw_gap_10k: float) -> str:
    if raw_gap_10k <= 0:
        return "동급/하향"
    eok = raw_gap_10k / 10000.0
    lower = int(math.floor(eok))
    if lower < 1:
        return "+1억 미만"
    return f"+{lower}~{lower + 1}억대"


def _analyze_property(
    prop_entry: Dict[str, Any],
    as_of: date,
    median_window_months: int,
    recent_highlight_days: int,
    bargain_threshold_pct: float,
) -> Dict[str, Any]:
    cfg = prop_entry["config"]
    trades = sorted(
        prop_entry.get("trades", []),
        key=lambda r: (r["deal_date"], r["price_krw_10k"]),
    )
    jeonse = sorted(
        prop_entry.get("jeonse", []),
        key=lambda r: (r["deal_date"], r["deposit_krw_10k"]),
    )

    window_cutoff = as_of - timedelta(days=median_window_months * 31)
    highlight_cutoff = as_of - timedelta(days=recent_highlight_days)

    latest_trade = trades[-1] if trades else None
    prev_trade = trades[-2] if len(trades) >= 2 else None

    trade_change_10k: Optional[int] = None
    trade_change_pct: Optional[float] = None
    if latest_trade and prev_trade and prev_trade["price_krw_10k"] > 0:
        trade_change_10k = latest_trade["price_krw_10k"] - prev_trade["price_krw_10k"]
        trade_change_pct = round(
            (trade_change_10k / prev_trade["price_krw_10k"]) * 100.0, 2
        )

    recent_trades = [
        t for t in trades if parse_iso_date(t["deal_date"]) >= window_cutoff
    ]
    if recent_trades:
        median_source = f"최근 {median_window_months}개월 ({len(recent_trades)}건)"
        median_3m_price = round(float(median(t["price_krw_10k"] for t in recent_trades)), 1)
    elif trades:
        fallback_slice = trades[-3:]
        median_source = f"최근 {len(fallback_slice)}건 대체"
        median_3m_price = round(float(median(t["price_krw_10k"] for t in fallback_slice)), 1)
    else:
        median_source = "거래 없음"
        median_3m_price = None

    peak_trade = max(trades, key=lambda t: t["price_krw_10k"]) if trades else None
    drawdown_from_peak_pct: Optional[float] = None
    if peak_trade and latest_trade and peak_trade["price_krw_10k"] > 0:
        drawdown_from_peak_pct = round(
            ((latest_trade["price_krw_10k"] - peak_trade["price_krw_10k"])
             / peak_trade["price_krw_10k"]) * 100.0,
            2,
        )

    ref_area = (
        float(latest_trade["area_sqm"])
        if latest_trade
        else float(cfg.get("area", 84))
    )
    price_per_pyeong_10k: Optional[int] = None
    if median_3m_price is not None and ref_area > 0:
        price_per_pyeong_10k = int(round(median_3m_price / (ref_area / PYEONG_SQM)))

    recent_jeonse = [
        j for j in jeonse if parse_iso_date(j["deal_date"]) >= window_cutoff
    ]
    if recent_jeonse:
        median_3m_jeonse = round(
            float(median(j["deposit_krw_10k"] for j in recent_jeonse)), 1
        )
    elif jeonse:
        median_3m_jeonse = round(
            float(median(j["deposit_krw_10k"] for j in jeonse[-3:])), 1
        )
    else:
        median_3m_jeonse = None

    jeonse_ratio_pct: Optional[float] = None
    if median_3m_jeonse is not None and median_3m_price and median_3m_price > 0:
        jeonse_ratio_pct = round((median_3m_jeonse / median_3m_price) * 100.0, 1)

    by_month: Dict[str, List[int]] = defaultdict(list)
    for t in trades:
        ym = t["deal_date"][:7]
        by_month[ym].append(t["price_krw_10k"])
    monthly_trend = [
        {
            "month": ym,
            "median_price_10k": round(float(median(prices)), 1),
            "trade_count": len(prices),
        }
        for ym, prices in sorted(by_month.items())[-6:]
    ]

    notable_trades: List[Dict[str, Any]] = []
    running_max = 0
    for t in trades:
        t_date = parse_iso_date(t["deal_date"])
        price = t["price_krw_10k"]
        is_new_high = running_max > 0 and price > running_max
        if price > running_max:
            running_max = price

        if t_date < highlight_cutoff:
            continue

        tags: List[str] = []
        vs_median_pct: Optional[float] = None
        if median_3m_price and median_3m_price > 0:
            vs_median_pct = round(((price - median_3m_price) / median_3m_price) * 100.0, 1)

        if is_new_high:
            tags.append("신고가")
        if vs_median_pct is not None and vs_median_pct <= bargain_threshold_pct:
            tags.append("급매")
        elif vs_median_pct is not None and vs_median_pct >= 3.0 and not is_new_high:
            tags.append("강세")

        if tags:
            notable_trades.append(
                {
                    "property_id": cfg["id"],
                    "property_name": cfg["name"],
                    "tier": cfg.get("tier", ""),
                    "deal_date": t["deal_date"],
                    "price_krw_10k": price,
                    "floor": t.get("floor"),
                    "area_sqm": t.get("area_sqm"),
                    "tags": tags,
                    "vs_median_pct": vs_median_pct,
                }
            )

    # Same-complex sibling-area signal (detects stale target area, smaller-area price inversion & trend estimate)
    sibling_trades = sorted(
        prop_entry.get("sibling_trades", []),
        key=lambda r: (r["deal_date"], r["price_krw_10k"]),
    )
    days_since_latest: Optional[int] = None
    is_stale = False
    if latest_trade:
        days_since_latest = (as_of - parse_iso_date(latest_trade["deal_date"])).days
        is_stale = days_since_latest >= 60

    sibling_signal: Dict[str, Any] = {
        "days_since_latest_trade": days_since_latest,
        "is_stale": is_stale,
        "newer_areas": [],
        "smaller_area_inversion": False,
        "inversion_note": "",
        "estimated_price_10k": None,
        "sibling_growth_pct": None,
        "estimation_basis": "",
    }
    if latest_trade and sibling_trades and median_3m_price:
        target_area_num = float(cfg.get("area") or ref_area)
        latest_dt = parse_iso_date(latest_trade["deal_date"])
        by_bucket_all: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
        by_bucket_newer: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
        for st_rec in sibling_trades:
            bkt = int(round(float(st_rec["area_sqm"])))
            by_bucket_all[bkt].append(st_rec)
            if parse_iso_date(st_rec["deal_date"]) > latest_dt:
                by_bucket_newer[bkt].append(st_rec)

        newer_areas_list: List[Dict[str, Any]] = []
        best_est_candidate: Optional[Tuple[int, float, float, float, float]] = None
        for bkt, newer_list in sorted(by_bucket_newer.items()):
            avg_area = round(sum(float(x["area_sqm"]) for x in newer_list) / len(newer_list), 1)
            relation = "작은 평수" if avg_area < target_area_num else "큰 평수"
            rec_90 = [x for x in newer_list if parse_iso_date(x["deal_date"]) >= window_cutoff]
            recent_slice = rec_90 if rec_90 else newer_list[-3:]
            recent_med = round(float(median(x["price_krw_10k"] for x in recent_slice)), 1)
            max_newer = max(x["price_krw_10k"] for x in newer_list)
            last_sib = newer_list[-1]

            # Check growth vs baseline around target's latest trade date (±60 days)
            all_bkt = by_bucket_all[bkt]
            base_window = [
                x for x in all_bkt
                if abs((parse_iso_date(x["deal_date"]) - latest_dt).days) <= 60
            ]
            growth_pct: Optional[float] = None
            if len(base_window) >= 2 and len(recent_slice) >= 2:
                base_med_sib = float(median(x["price_krw_10k"] for x in base_window))
                if base_med_sib > 0:
                    growth_pct = round(((recent_med - base_med_sib) / base_med_sib) * 100.0, 1)
                    if is_stale and (best_est_candidate is None or len(all_bkt) > best_est_candidate[0]):
                        best_est_candidate = (len(all_bkt), avg_area, base_med_sib, recent_med, growth_pct)

            newer_areas_list.append(
                {
                    "area_sqm": avg_area,
                    "relation": relation,
                    "newer_count": len(newer_list),
                    "latest_deal_date": last_sib["deal_date"],
                    "latest_price_10k": last_sib["price_krw_10k"],
                    "latest_floor": last_sib.get("floor"),
                    "recent_median_10k": recent_med,
                    "max_newer_price_10k": max_newer,
                    "growth_since_target_pct": growth_pct,
                }
            )

            if relation == "작은 평수" and max_newer >= median_3m_price * 0.96:
                sibling_signal["smaller_area_inversion"] = True
                sibling_signal["inversion_note"] = (
                    f"작은 평수({avg_area}㎡) 최근 최고 {max_newer/10000:.2f}억(3M중간 {recent_med/10000:.2f}억)이 "
                    f"타깃({target_area_num:.0f}㎡) 과거 실거래({median_3m_price/10000:.2f}억, {latest_trade['deal_date'][5:]})에 근접/추월"
                )

        sibling_signal["newer_areas"] = newer_areas_list
        if best_est_candidate is not None:
            _, b_area, b_base, b_rec, b_growth = best_est_candidate
            est_val = int(round((median_3m_price * (b_rec / b_base)) / 100.0)) * 100
            sibling_signal["estimated_price_10k"] = est_val
            sibling_signal["sibling_growth_pct"] = b_growth
            sibling_signal["estimation_basis"] = (
                f"같은 단지 {b_area}㎡ 추세({latest_trade['deal_date'][5:7]}월 {b_base/10000:.2f}억→최근 {b_rec/10000:.2f}억, {b_growth:+.1f}%) 반영 추정"
            )

    return {
        "id": cfg["id"],
        "role": cfg.get("role", "watch"),
        "tier": cfg.get("tier", "기준" if cfg.get("role") == "base" else "관심"),
        "name": cfg["name"],
        "lawd_cd": cfg["lawd_cd"],
        "umd_nm": cfg.get("umd_nm", ""),
        "target_area_sqm": cfg.get("area"),
        "reference_area_sqm": ref_area,
        "study_note": cfg.get("study_note", ""),
        "trade_count_12m": len(trades),
        "jeonse_count_12m": len(jeonse),
        "latest_trade": latest_trade,
        "prev_trade": prev_trade,
        "trade_change_10k": trade_change_10k,
        "trade_change_pct": trade_change_pct,
        "median_3m_price_10k": median_3m_price,
        "median_source": median_source,
        "peak_12m_trade": peak_trade,
        "drawdown_from_peak_pct": drawdown_from_peak_pct,
        "price_per_pyeong_exclu_10k": price_per_pyeong_10k,
        "sibling_signal": sibling_signal,
        "median_3m_jeonse_10k": median_3m_jeonse,
        "jeonse_ratio_pct": jeonse_ratio_pct,
        "monthly_trend": monthly_trend,
        "notable_trades": notable_trades,
    }


def _is_budget_enabled(fin: Dict[str, Any]) -> bool:
    if fin.get("enabled") is False:
        return False
    required = (
        fin.get("available_cash_krw_10k"),
        fin.get("existing_mortgage_krw_10k"),
        fin.get("annual_income_krw_10k"),
    )
    return all(v is not None for v in required)


def _analyze_budget_and_gaps(
    base_metrics: Dict[str, Any],
    watch_metrics_list: List[Dict[str, Any]],
    fin: Dict[str, Any],
) -> Dict[str, Any]:
    base_median = base_metrics.get("median_3m_price_10k") or 0.0
    base_latest = (base_metrics.get("latest_trade") or {}).get("price_krw_10k") or base_median

    rate_pct = float(fin.get("expected_mortgage_rate_pct", 4.2))
    term_years = int(fin.get("loan_term_years", 30))
    ltv_pct = float(fin.get("ltv_limit_pct", 70.0))
    dsr_pct = float(fin.get("dsr_limit_pct", 40.0))
    tx_cost_pct = float(fin.get("transaction_cost_pct", 3.5))
    tx_rate = tx_cost_pct / 100.0
    ltv_rate = ltv_pct / 100.0

    budget_enabled = _is_budget_enabled(fin)

    # Universal per-1억 monthly payment guide (useful even in deferred budget mode)
    per_1eok_monthly_guide = [
        {
            "label": "기준 금리" if delta == 0 else f"{delta:+.1f}%p",
            "rate_pct": round(max(1.0, rate_pct + delta), 2),
            "monthly_pmt_per_1eok_10k": _calc_monthly_payment_10k(
                10000.0, max(1.0, rate_pct + delta), term_years
            ),
        }
        for delta in (-0.5, 0.0, 0.5)
    ]

    if budget_enabled:
        avail_cash = float(fin["available_cash_krw_10k"])
        existing_mortgage = float(fin["existing_mortgage_krw_10k"])
        annual_income = float(fin["annual_income_krw_10k"])
        home_equity = max(0.0, round(base_median - existing_mortgage, 1))
        total_own_capital = round(home_equity + avail_cash, 1)
        dsr_max_loan = _calc_dsr_max_loan_10k(annual_income, dsr_pct, rate_pct, term_years)

        v_dsr = (total_own_capital + dsr_max_loan) / (1.0 + tx_rate)
        v_ltv = (
            total_own_capital / (1.0 + tx_rate - ltv_rate)
            if (1.0 + tx_rate - ltv_rate) > 0
            else float("inf")
        )
        max_purchasable_price = round(min(v_dsr, v_ltv), 1)
        binding_constraint = "DSR" if v_dsr <= v_ltv else "LTV"

        rate_scenarios: List[Dict[str, Any]] = []
        for delta in (-0.5, 0.0, 0.5):
            scen_rate = round(max(1.0, rate_pct + delta), 2)
            scen_dsr_loan = _calc_dsr_max_loan_10k(annual_income, dsr_pct, scen_rate, term_years)
            scen_v_dsr = (total_own_capital + scen_dsr_loan) / (1.0 + tx_rate)
            scen_max_price = round(min(scen_v_dsr, v_ltv), 1)
            scen_pmt = _calc_monthly_payment_10k(scen_dsr_loan, scen_rate, term_years)
            rate_scenarios.append(
                {
                    "label": "기준 금리" if delta == 0 else f"{delta:+.1f}%p",
                    "rate_pct": scen_rate,
                    "dsr_max_loan_10k": scen_dsr_loan,
                    "max_purchasable_price_10k": scen_max_price,
                    "max_loan_monthly_pmt_10k": scen_pmt,
                }
            )
    else:
        avail_cash = None
        existing_mortgage = None
        annual_income = None
        home_equity = None
        total_own_capital = None
        dsr_max_loan = None
        max_purchasable_price = None
        binding_constraint = None
        rate_scenarios = []

    gap_analysis: List[Dict[str, Any]] = []
    for wm in watch_metrics_list:
        target_median = wm.get("median_3m_price_10k")
        target_latest = (wm.get("latest_trade") or {}).get("price_krw_10k")
        if target_median is None:
            gap_analysis.append(
                {
                    "property_id": wm["id"],
                    "tier": wm.get("tier", ""),
                    "property_name": wm["name"],
                    "study_note": wm.get("study_note", ""),
                    "status": "데이터 부족",
                }
            )
            continue

        raw_gap_median = round(target_median - base_median, 1)
        raw_gap_latest = (
            round(target_latest - base_latest, 1) if target_latest is not None else None
        )
        tx_cost = round(target_median * tx_rate, 1)
        total_upgrade_cost = round(raw_gap_median + tx_cost, 1)
        gap_band = _classify_gap_band(raw_gap_median)

        entry: Dict[str, Any] = {
            "property_id": wm["id"],
            "tier": wm.get("tier", ""),
            "property_name": wm["name"],
            "target_area_sqm": wm.get("target_area_sqm"),
            "study_note": wm.get("study_note", ""),
            "target_median_10k": target_median,
            "raw_gap_median_10k": raw_gap_median,
            "raw_gap_latest_10k": raw_gap_latest,
            "gap_band": gap_band,
            "estimated_tx_cost_10k": tx_cost,
            "total_upgrade_cost_10k": total_upgrade_cost,
            "required_new_mortgage_10k": None,
            "max_loan_for_target_10k": None,
            "budget_surplus_10k": None,
            "estimated_monthly_payment_10k": None,
            "feasibility": None,
        }

        if budget_enabled and total_own_capital is not None and dsr_max_loan is not None:
            required_new_mortgage = max(
                0.0, round(target_median + tx_cost - total_own_capital, 1)
            )
            ltv_cap_for_target = round(target_median * ltv_rate, 1)
            max_loan_for_target = round(min(ltv_cap_for_target, dsr_max_loan), 1)
            budget_surplus = round(max_loan_for_target - required_new_mortgage, 1)
            est_monthly_pmt = _calc_monthly_payment_10k(
                required_new_mortgage, rate_pct, term_years
            )
            if budget_surplus >= 0:
                feasibility = "진입 가능"
            elif budget_surplus >= -5000:
                feasibility = "소폭 부족"
            else:
                feasibility = "시드 추가 필요"

            entry.update(
                {
                    "required_new_mortgage_10k": required_new_mortgage,
                    "max_loan_for_target_10k": max_loan_for_target,
                    "budget_surplus_10k": budget_surplus,
                    "estimated_monthly_payment_10k": est_monthly_pmt,
                    "feasibility": feasibility,
                }
            )

        gap_analysis.append(entry)

    return {
        "financial_summary": {
            "enabled": budget_enabled,
            "base_property_median_10k": base_median,
            "existing_mortgage_10k": existing_mortgage,
            "home_equity_10k": home_equity,
            "available_cash_10k": avail_cash,
            "annual_income_10k": annual_income,
            "total_own_capital_10k": total_own_capital,
            "expected_mortgage_rate_pct": rate_pct,
            "loan_term_years": term_years,
            "ltv_limit_pct": ltv_pct,
            "dsr_limit_pct": dsr_pct,
            "transaction_cost_pct": tx_cost_pct,
            "dsr_max_loan_10k": dsr_max_loan,
            "max_purchasable_price_10k": max_purchasable_price,
            "binding_constraint": binding_constraint,
            "rate_scenarios": rate_scenarios,
            "per_1eok_monthly_guide": per_1eok_monthly_guide,
        },
        "gap_analysis": gap_analysis,
    }


def analyze(
    trades_payload: Dict[str, Any],
    config: Dict[str, Any],
) -> Dict[str, Any]:
    meta = trades_payload.get("metadata", {})
    as_of = parse_iso_date(meta.get("as_of_date") or date.today().isoformat())
    settings = config.get("settings", {})
    median_window = int(settings.get("median_window_months", 3))
    highlight_days = int(settings.get("recent_highlight_days", 14))
    bargain_pct = float(settings.get("bargain_threshold_pct", -5.0))

    props_map = trades_payload.get("properties", {})
    base_metrics: Optional[Dict[str, Any]] = None
    watch_metrics: List[Dict[str, Any]] = []
    all_notables: List[Dict[str, Any]] = []

    for pid, prop_entry in props_map.items():
        metrics = _analyze_property(
            prop_entry=prop_entry,
            as_of=as_of,
            median_window_months=median_window,
            recent_highlight_days=highlight_days,
            bargain_threshold_pct=bargain_pct,
        )
        all_notables.extend(metrics["notable_trades"])
        if metrics["role"] == "base" and base_metrics is None:
            base_metrics = metrics
        else:
            watch_metrics.append(metrics)

    if base_metrics is None:
        raise ValueError("수집된 데이터에서 기준 아파트(base_property)를 찾을 수 없습니다.")

    all_notables.sort(key=lambda x: x["deal_date"], reverse=True)
    budget_and_gaps = _analyze_budget_and_gaps(
        base_metrics=base_metrics,
        watch_metrics_list=watch_metrics,
        fin=config.get("financial_profile", {}),
    )

    return {
        "metadata": {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "as_of_date": as_of.isoformat(),
            "iso_week": iso_week_label(as_of),
            "data_source": meta.get("source", "unknown"),
            "months_covered": meta.get("months_fetched", []),
            "warnings": meta.get("warnings", []),
        },
        "base_property": base_metrics,
        "watch_list": watch_metrics,
        "financial_summary": budget_and_gaps["financial_summary"],
        "gap_analysis": budget_and_gaps["gap_analysis"],
        "notable_trades": all_notables,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="HomeRadar: 실거래가 지표, 갈아타기 갭, 가용 예산 분석기"
    )
    parser.add_argument(
        "--trades",
        type=Path,
        default=LATEST_TRADES_PATH,
        help="입력 실거래가 JSON 경로 (기본: data/latest_trades.json)",
    )
    parser.add_argument(
        "--targets",
        type=Path,
        default=TARGETS_PATH,
        help="타깃 설정 JSON 경로 (기본: data/targets.json)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=WEEKLY_SUMMARY_PATH,
        help="분석 결과 JSON 저장 경로 (기본: data/weekly_summary.json)",
    )
    args = parser.parse_args()

    trades_payload = load_json(args.trades)
    config = load_targets(args.targets)
    summary = analyze(trades_payload, config)
    save_json(args.output, summary)

    budget_state = "활성" if summary["financial_summary"]["enabled"] else "미정(보류)"
    print(f"[완료] 분석 요약 생성 -> {args.output} ({summary['metadata']['iso_week']})")
    print(f"  - 기준 단지: {summary['base_property']['name']}")
    print(f"  - 관심 단지: {len(summary['watch_list'])}곳 | 자금 조건: {budget_state}")
    print(f"  - 특이 거래(최근): {len(summary['notable_trades'])}건")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
