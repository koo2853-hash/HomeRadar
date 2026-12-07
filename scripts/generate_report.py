#!/usr/bin/env python3
"""Render weekly_summary.json into a 1-page Markdown briefing report."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Dict, List, Optional

from common import (
    REPORTS_DIR,
    WEEKLY_SUMMARY_PATH,
    format_eok_decimal,
    format_krw_10k,
    format_pct,
    load_json,
)


def _format_trade_brief(trade: Optional[Dict[str, Any]]) -> str:
    if not trade:
        return "거래 없음"
    floor_txt = f"{trade['floor']}층" if trade.get("floor") is not None else "-"
    return f"{format_krw_10k(trade['price_krw_10k'])} ({trade['deal_date'][5:]}, {floor_txt})"


def _build_mermaid_trend(props: List[Dict[str, Any]]) -> str:
    months = sorted(
        {m["month"] for p in props for m in p.get("monthly_trend", [])}
    )
    if len(months) < 2:
        return ""

    all_vals = [
        m["median_price_10k"] / 10000.0
        for p in props
        for m in p.get("monthly_trend", [])
    ]
    if not all_vals:
        return ""
    y_min = max(0, int(min(all_vals)) - 1)
    y_max = int(max(all_vals)) + 2

    lines: List[str] = [
        "```mermaid",
        "xychart-beta",
        '    title "최근 6개월 실거래가 중간값 추이 (억원)"',
        "    x-axis [" + ", ".join(f'"{m[2:]}"' for m in months) + "]",
        f'    y-axis "억원" {y_min} --> {y_max}',
    ]

    for prop in props:
        by_m = {
            m["month"]: m["median_price_10k"] / 10000.0
            for m in prop.get("monthly_trend", [])
        }
        series_vals: List[str] = []
        last_val = next(iter(by_m.values()), 0.0)
        for m in months:
            if m in by_m:
                last_val = by_m[m]
            series_vals.append(f"{last_val:.2f}")
        lines.append(f"    line [{', '.join(series_vals)}]")

    lines.append("```")
    legend = " / ".join(
        f"**라인 {i}**: {p['name']} ({p.get('target_area_sqm')}㎡)"
        for i, p in enumerate(props, start=1)
    )
    lines.append(f"> {legend}")
    return "\n".join(lines)


def render_markdown(summary: Dict[str, Any]) -> str:
    meta = summary["metadata"]
    base = summary["base_property"]
    watch_list = summary["watch_list"]
    fin = summary["financial_summary"]
    gaps = summary["gap_analysis"]
    notables = summary["notable_trades"]

    all_props = [base] + watch_list
    iso_week = meta["iso_week"]
    as_of_date = meta["as_of_date"]
    source = meta.get("data_source", "unknown")
    budget_enabled = bool(fin.get("enabled", False))

    lines: List[str] = []
    lines.append(f"# HomeRadar 주간 부동산 브리핑 ({iso_week})")
    lines.append("")
    lines.append(
        f"- **기준일**: {as_of_date} | **데이터 출처**: "
        + ("`Mock 테스트 데이터`" if source == "mock" else "`국토교통부 실거래가 Open API`")
        + " | **자금 모드**: "
        + ("`예산 연동`" if budget_enabled else "`시세·갭 학습 모드 (자금 조건 미정)`")
    )
    if meta.get("warnings"):
        lines.append("")
        for warn in meta["warnings"]:
            lines.append(f"> [!NOTE]\n> {warn}")
    lines.append("")

    # 1. Executive Summary
    lines.append("## 1. 핵심 요약")
    lines.append("")
    base_med = format_krw_10k(base.get("median_3m_price_10k"))
    base_jr = format_pct(base.get("jeonse_ratio_pct"))
    lines.append(
        f"- **내 아파트 ({base['name']} {base.get('target_area_sqm')}㎡)**: "
        f"최근 3개월 중간값 **{base_med}** / 최근 실거래 **{_format_trade_brief(base.get('latest_trade'))}** "
        f"/ 전세가율 **{base_jr}**"
    )

    valid_gaps = [g for g in gaps if g.get("raw_gap_median_10k") is not None]
    if valid_gaps:
        min_gap = min(valid_gaps, key=lambda g: g["raw_gap_median_10k"])
        max_gap = max(valid_gaps, key=lambda g: g["raw_gap_median_10k"])
        lines.append(
            f"- **갈아타기 사다리 갭 범위 ({len(valid_gaps)}곳)**: "
            f"최소 **{min_gap['property_name']} {format_krw_10k(min_gap['raw_gap_median_10k'], signed=True)}** "
            f"~ 최대 **{max_gap['property_name']} {format_krw_10k(max_gap['raw_gap_median_10k'], signed=True)}** "
            f"(단순 매매가 기준)"
        )

    if budget_enabled:
        feasible = [g for g in valid_gaps if g.get("feasibility") == "진입 가능"]
        lines.append(
            f"- **현재 실질 가용 매수 예산**: 최대 **{format_krw_10k(fin['max_purchasable_price_10k'])}** "
            f"(자기자본 {format_krw_10k(fin['total_own_capital_10k'])} + "
            f"DSR {fin['dsr_limit_pct']:.0f}% 한도 {format_krw_10k(fin['dsr_max_loan_10k'])}, "
            f"금리 {fin['expected_mortgage_rate_pct']:.2f}% / 진입 가능 {len(feasible)}/{len(valid_gaps)}곳)"
        )
    else:
        lines.append(
            "- **자금·대출 조건**: 현재 `미정(보류)` 상태 — 우선 단계별 시세 흐름과 갭 축소/확대 추이를 추적 중"
        )

    if notables:
        top_tags = ", ".join(
            f"{n['property_name']} [{'/'.join(n['tags'])} {format_krw_10k(n['price_krw_10k'])}]"
            for n in notables[:3]
        )
        lines.append(f"- **최근 2주 특이 거래**: {top_tags}")
    else:
        lines.append("- **최근 2주 특이 거래**: 급매/신고가 특이 거래 없음")
    lines.append("")

    # 2. Property Price & Jeonse Ratio Table
    lines.append("## 2. 단지별 실거래가 & 전세가율 현황")
    lines.append("")
    lines.append(
        "| 단계 | 단지명 (전용) | 최근 실거래 | 직전 대비 | 3개월 중간값 | 12M 최고가 대비 | 전용 평당가 | 전세가율 |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")

    for p in all_props:
        tier_label = p.get("tier") or ("기준" if p["role"] == "base" else "관심")
        title = f"{p['name']} ({p.get('target_area_sqm')}㎡)"
        latest_txt = _format_trade_brief(p.get("latest_trade"))
        if p.get("trade_change_10k") is not None:
            chg_txt = (
                f"{format_krw_10k(p['trade_change_10k'], signed=True)} "
                f"({format_pct(p.get('trade_change_pct'), signed=True)})"
            )
        else:
            chg_txt = "-"
        med_txt = format_krw_10k(p.get("median_3m_price_10k"))
        peak = p.get("peak_12m_trade")
        if peak:
            peak_txt = (
                f"{format_pct(p.get('drawdown_from_peak_pct'), signed=True)} "
                f"(최고 {format_eok_decimal(peak['price_krw_10k'])})"
            )
        else:
            peak_txt = "-"
        py_txt = (
            f"{p['price_per_pyeong_exclu_10k']:,}만"
            if p.get("price_per_pyeong_exclu_10k") is not None
            else "-"
        )
        jr_txt = (
            f"{format_pct(p.get('jeonse_ratio_pct'))} "
            f"(전세 {format_eok_decimal(p.get('median_3m_jeonse_10k'))})"
            if p.get("jeonse_ratio_pct") is not None
            else "-"
        )
        lines.append(
            f"| {tier_label} | {title} | {latest_txt} | {chg_txt} | {med_txt} | {peak_txt} | {py_txt} | {jr_txt} |"
        )
    lines.append("")

    # 3. Upgrade Ladder & Gap Analysis
    lines.append("## 3. 갈아타기 사다리별 갭(Gap) 분석")
    lines.append("")
    if budget_enabled:
        lines.append(
            f"> 자기자본 산정: 내 집 3개월 중간값({format_krw_10k(fin['base_property_median_10k'])}) "
            f"- 기존 주담대({format_krw_10k(fin['existing_mortgage_10k'])}) "
            f"+ 보유 현금({format_krw_10k(fin['available_cash_10k'])}) = "
            f"**{format_krw_10k(fin['total_own_capital_10k'])}** | "
            f"부대비용 {fin['transaction_cost_pct']:.1f}% 가정"
        )
        lines.append("")
        lines.append(
            "| 단계 | 관심 단지 | 3개월 중간값 | 단순 매매 갭 | 부대비용 포함 갭 | 필요 신규 주담대 | 예상 월 원리금 | 예산 여유/부족 | 판정 |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for g in gaps:
            if g.get("raw_gap_median_10k") is None:
                lines.append(f"| {g.get('tier', '-')} | {g['property_name']} | - | - | - | - | - | - | 데이터 부족 |")
                continue
            lines.append(
                f"| {g.get('tier', '-')} "
                f"| {g['property_name']} ({g.get('target_area_sqm')}㎡) "
                f"| {format_krw_10k(g['target_median_10k'])} "
                f"| {format_krw_10k(g['raw_gap_median_10k'], signed=True)} "
                f"| {format_krw_10k(g['total_upgrade_cost_10k'], signed=True)} "
                f"| {format_krw_10k(g['required_new_mortgage_10k'])} "
                f"| 월 {g['estimated_monthly_payment_10k']:,.0f}만 "
                f"| {format_krw_10k(g['budget_surplus_10k'], signed=True)} "
                f"| **{g['feasibility']}** |"
            )
    else:
        lines.append(
            f"> 기준: 내 아파트 3개월 중간값({format_krw_10k(fin['base_property_median_10k'])}) 대비 "
            f"단순 매매가 차액 및 부대비용(취득세·중개보수·이사 약 {fin['transaction_cost_pct']:.1f}% 가정) 합산"
        )
        lines.append("")
        lines.append(
            "| 단계 | 관심 단지 | 3개월 중간값 | 단순 매매 갭 | 부대비용 포함 총 필요액 | 갭 구간 | 학습 포인트 |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for g in gaps:
            if g.get("raw_gap_median_10k") is None:
                lines.append(f"| {g.get('tier', '-')} | {g['property_name']} | - | - | - | - | 데이터 부족 |")
                continue
            lines.append(
                f"| {g.get('tier', '-')} "
                f"| {g['property_name']} ({g.get('target_area_sqm')}㎡) "
                f"| {format_krw_10k(g['target_median_10k'])} "
                f"| **{format_krw_10k(g['raw_gap_median_10k'], signed=True)}** "
                f"| {format_krw_10k(g['total_upgrade_cost_10k'], signed=True)} "
                f"| `{g['gap_band']}` "
                f"| {g.get('study_note', '-')} |"
            )
    lines.append("")

    # 4. Interest Rate / Budget Section
    if budget_enabled:
        lines.append("## 4. 금리 변동 시나리오별 실질 가용 예산 (참고용 단순 모델)")
        lines.append("")
        income_prefix = (
            f"연소득 {format_krw_10k(fin['annual_income_10k'])} · "
            if fin.get("annual_income_10k")
            else ""
        )
        lines.append(
            f"{income_prefix}DSR {fin['dsr_limit_pct']:.0f}% / LTV {fin['ltv_limit_pct']:.0f}% / "
            f"{fin['loan_term_years']}년 원리금균등 상환 기준 (스트레스 DSR 가산금리 미반영 단순 추정치)"
        )
        lines.append("")
        lines.append("| 시나리오 | 적용 금리 | DSR 최대 주담대 한도 | 최대 가용 매수가 | 한도 대출 시 월 원리금 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for sc in fin.get("rate_scenarios", []):
            lines.append(
                f"| {sc['label']} | {sc['rate_pct']:.2f}% "
                f"| {format_krw_10k(sc['dsr_max_loan_10k'])} "
                f"| **{format_krw_10k(sc['max_purchasable_price_10k'])}** "
                f"| 월 {sc['max_loan_monthly_pmt_10k']:,.0f}만 |"
            )
    else:
        lines.append("## 4. 자금·금리 감각 가이드 (자금 조건 정리 대기 중)")
        lines.append("")
        lines.append(
            f"자금 조건을 아직 입력하지 않아 **추가 대출 1억 원당 월 원리금 기준표**({fin['loan_term_years']}년 원리금균등)를 함께 제공합니다. "
            "추후 `data/targets.json`의 `financial_profile.enabled`를 `true`로 켜고 **기존 주담대·추가 현금·연소득**을 입력하면 단지별 진입 가능 여부가 자동 판정됩니다."
        )
        lines.append("")
        lines.append("| 금리 시나리오 | 적용 금리 | 추가 대출 1억당 월 원리금 | +3억 추가 대출 시 | +5억 추가 대출 시 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for g in fin.get("per_1eok_monthly_guide", []):
            per_1 = g["monthly_pmt_per_1eok_10k"]
            lines.append(
                f"| {g['label']} | {g['rate_pct']:.2f}% "
                f"| 월 {per_1:,.1f}만 "
                f"| 월 {per_1 * 3:,.0f}만 "
                f"| 월 {per_1 * 5:,.0f}만 |"
            )
    lines.append("")

    # 5. Trend Chart
    chart_md = _build_mermaid_trend(all_props)
    if chart_md:
        lines.append("## 5. 최근 6개월 실거래가 추이")
        lines.append("")
        lines.append(chart_md)
        lines.append("")

    # 6. Notable Trades Comment
    lines.append("## 6. 이번 주 주요 특이 거래 (급매 / 신고가)")
    lines.append("")
    if not notables:
        lines.append("- 최근 2주 내 신고가 경신 또는 3개월 중간값 대비 급매 거래가 감지되지 않았습니다.")
    else:
        for n in notables:
            tag_str = " · ".join(n["tags"])
            vs_txt = format_pct(n.get("vs_median_pct"), signed=True)
            floor_txt = f"{n['floor']}층" if n.get("floor") is not None else "-"
            tier_prefix = f"{n['tier']} · " if n.get("tier") else ""
            lines.append(
                f"- **[{tag_str}] {tier_prefix}{n['property_name']}** — "
                f"{n['deal_date']} / **{format_krw_10k(n['price_krw_10k'])}** ({floor_txt}, "
                f"3개월 중간값 대비 {vs_txt})"
            )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="HomeRadar: 주간 마크다운 브리핑 리포트 생성기"
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=WEEKLY_SUMMARY_PATH,
        help="입력 분석 요약 JSON 경로 (기본: data/weekly_summary.json)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="출력 리포트 경로 (기본: reports/<YYYY-Www>_briefing.md)",
    )
    args = parser.parse_args()

    summary = load_json(args.summary)
    iso_week = summary["metadata"]["iso_week"]
    out_path = args.output or (REPORTS_DIR / f"{iso_week}_briefing.md")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    markdown = render_markdown(summary)
    out_path.write_text(markdown, encoding="utf-8")
    print(f"[완료] 주간 브리핑 리포트 생성 -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
