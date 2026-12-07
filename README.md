# HomeRadar (홈레이더)

내 보유 주택을 기준으로 현실적으로 진입 가능한 관심 단지의 **실거래가, 전세가율, 갈아타기 갭(필요 현금), 금리 기반 가용 예산**을 자동 추적·브리핑하는 Antigravity 맞춤형 부동산 트래커입니다.

## 디렉토리 구조

```text
HomeRadar/
├── .agents/
│   └── skills/
│       └── homeradar/
│           └── SKILL.md            # Antigravity 에이전트 브리핑 스킬
├── data/
│   ├── targets.json                # 보유 단지, 관심 단지, 자금/대출 조건 설정
│   ├── latest_trades.json          # 수집된 매매·전세 실거래가 데이터
│   └── weekly_summary.json         # 정규화된 분석 요약 (에이전트/리포트 입력)
├── scripts/
│   ├── common.py                   # 공통 설정, .env 로더, 단지명 매칭, 금액 포맷
│   ├── fetch_molit_api.py          # 국토부 실거래가 Open API 수집기 (+ --mock 모드)
│   ├── analyze_trades.py           # 중간값, 평당가, 전세가율, 갭, 가용 예산 산출
│   ├── generate_report.py          # 주간 마크다운 브리핑 리포트 생성기
│   └── generate_dashboard.py       # 인터랙티브 웹 대시보드(dashboard/index.html) 생성기
├── dashboard/
│   └── index.html                  # 브라우저에서 바로 여는 독립 웹 대시보드
├── reports/
│   └── YYYY-Www_briefing.md        # 자동 생성된 주간 리포트
├── .env.example                    # 공공데이터포털 API 키 설정 템플릿
└── README.md
```

## 빠른 시작 (Mock 데이터 테스트)

API 키 없이도 전체 파이프라인을 바로 검증할 수 있습니다. (Python 3.9+ 표준 라이브러리만 사용)

```bash
python3 scripts/fetch_molit_api.py --mock
python3 scripts/analyze_trades.py
python3 scripts/generate_report.py
```

또는 Antigravity 채팅에서 다음과 같이 요청하면 등록된 스킬(`homeradar`)이 자동으로 실행됩니다.

- `"homeradar 실행해줘"`
- `"이번 주 우리 동네 실거래 브리핑해줘"`

## 실제 국토부 API 연동 방법

1. [공공데이터포털(data.go.kr)](https://www.data.go.kr/) 로그인 후 아래 2개 API 활용 신청:
   - **국토교통부_아파트 매매 실거래가 상세 자료** (`RTMSDataSvcAptTradeDev`)
   - **국토교통부_아파트 전월세 실거래가 자료** (`RTMSDataSvcAptRent`)
2. `.env.example`을 복사해 `.env` 파일을 생성하고 발급받은 인증키를 입력:
   ```bash
   cp .env.example .env
   # .env 내부의 MOLIT_API_KEY 값을 실제 인증키로 교체
   ```
3. 실데이터 수집 및 분석 실행:
   ```bash
   python3 scripts/fetch_molit_api.py
   python3 scripts/analyze_trades.py
   python3 scripts/generate_report.py
   ```

## 내 단지 및 자금 조건으로 커스터마이징

`data/targets.json`에서 다음 항목을 수정하면 됩니다.

- `base_property`: 보유(또는 기준) 아파트의 법정동 5자리 코드(`lawd_cd`), 법정동명(`umd_nm`), 단지명(`apt_name`), 전용면적(`area`)
- `watch_list`: 갈아타기 관심 단지 3~5곳
- `financial_profile`: 추가 가용 현금, 기존 주담대 잔액, 연소득, 예상 대출 금리, LTV/DSR 한도

> **참고**: 국토부 실거래가 DB의 단지명은 네이버 부동산 명칭과 띄어쓰기·접두사가 다를 수 있습니다. `match_keywords` 배열에 실제 국토부 표기 키워드를 추가하면 정확하게 매칭됩니다.
