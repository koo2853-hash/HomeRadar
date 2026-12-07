---
name: homeradar
description: >-
  Use this skill when the user asks to run HomeRadar, check weekly apartment
  real-transaction prices, calculate upgrade gaps (갈아타기 갭), review jeonse
  ratios, or generate a personalized real estate briefing (e.g., "homeradar 실행해줘",
  "이번 주 우리 동네 실거래 브리핑해줘", "갈아타기 필요 현금 계산해줘").
---

# HomeRadar 주간 부동산 브리핑 스킬

보유 아파트(`base_property`)와 관심 단지(`watch_list`)의 실거래가 데이터를 수집·분석해 주간 브리핑 리포트를 생성하고 핵심 의사결정 지표를 요약합니다.

## 실행 절차

1. **데이터 수집 (`scripts/fetch_molit_api.py`)**
   - 프로젝트 루트의 `.env` 파일(또는 환경변수)에 실제 `MOLIT_API_KEY`가 설정되어 있는지 확인합니다.
   - 실제 키가 설정되어 있으면 국토부 Open API에서 수집합니다:
     ```bash
     python3 scripts/fetch_molit_api.py
     ```
     *(매매 API만 신청한 경우 `--skip-rent` 옵션을 사용합니다.)*
   - API 키가 없거나 사용자가 테스트/목업 실행을 요청한 경우 Mock 모드로 실행합니다:
     ```bash
     python3 scripts/fetch_molit_api.py --mock
     ```
     Mock 모드로 실행한 경우, 브리핑 서두에 테스트 데이터 기반임을 반드시 명시합니다.

2. **지표 및 갈아타기 갭 분석 (`scripts/analyze_trades.py`)**
   ```bash
   python3 scripts/analyze_trades.py
   ```
   - `data/weekly_summary.json` 파일이 정상 생성되었는지 확인합니다.

3. **주간 마크다운 리포트 & 웹 대시보드 생성**
   ```bash
   python3 scripts/generate_report.py
   python3 scripts/generate_dashboard.py
   ```
   - `reports/<YYYY-Www>_briefing.md`와 `dashboard/index.html`이 모두 정상 생성되었는지 확인합니다.

4. **에이전트 브리핑 응답 작성**
   - `data/weekly_summary.json`과 생성된 리포트를 읽고, 불필요한 시장 뉴스 노이즈 없이 아래 4가지를 간결하게 보고합니다:
     1. **내 아파트 현황**: 최근 실거래가, 직전 대비 증감, 최근 3개월 중간값, 전세가율
     2. **관심 단지별 갈아타기 갭**: 단순 매매 차액, 부대비용 포함 필요 자금, 현재 자금·대출 여력 대비 진입 가능 여부
     3. **금리 변동 영향**: 기준 금리 ±0.5%p 변동 시 실질 가용 매수 예산 변화
     4. **이번 주 특이 거래 코멘트**: 최근 2주 내 신고가 또는 급매(중간값 대비 -5% 이하) 발생 단지와 실무적 시사점
   - 생성된 주간 리포트 파일(`reports/<YYYY-Www>_briefing.md`)의 클릭 가능한 링크를 함께 제공합니다.

## 타깃 단지 또는 자금 조건 변경 요청 시

- 사용자가 보유 아파트, 관심 단지, 보유 현금, 대출 금리 등을 수정해 달라고 하면 `data/targets.json`을 업데이트한 뒤 위 1~4단계를 다시 실행합니다.
- 국토부 실거래가 수집 시 특정 단지의 거래가 0건으로 잡히면, `data/targets.json`의 `umd_nm`(법정동명) 또는 `match_keywords`(국토부 공식 단지명 표기)와 `area_tolerance_sqm` 값을 점검합니다.
