# 주식 브리핑 (stock-briefing)

평일 16:00(한국 시간)에 GitHub Actions가 관심종목을 분석해서
- 텔레그램으로 요약(매수/매도 검토 구간, 신호, 과거 성과)을 보내고
- 차트 웹페이지(GitHub Pages)를 갱신하고
- 결과를 `results/날짜/summary.json`에 쌓아요.

> 매수/매도 구간은 정해진 규칙으로 계산한 참고 수치이며 투자 권유가 아닙니다.

## 파일 구조

| 파일 | 역할 |
|---|---|
| `config.yaml` | 관심종목, 지표 설정 (대부분 여기만 고치면 됨) |
| `main.py` | 전체 실행 |
| `src/data.py` | 주가 수집, 종목명→코드 변환 |
| `src/indicators.py` | 지표 (이동평균, RSI, 볼린저밴드, ATR) |
| `src/levels.py` | 매수/매도 검토 구간, 손절 기준, 오늘의 신호 |
| `src/backtest.py` | 매수 규칙의 과거 성과 |
| `src/notify.py` | 텔레그램 메시지 |
| `src/export.py` | 웹 차트용 JSON 저장 |
| `src/fundamentals.py` | 재무 건전성 점수 + 실적 발표(어닝 서프라이즈/쇼크) 판정 |
| `whispers.json` | 직접 입력한 실적 기대치(위스퍼 넘버). 앱의 ✏️ 버튼으로도 수정 |
| `scripts/publish_fund.sh` | 재무·실적 결과만 앱(gh-pages)에 빠르게 반영 |
| `.github/workflows/fundamentals.yml` | 📊 버튼으로 실행하는 재무·실적 분석 |
| `docs/index.html` | 차트 웹페이지 |
| `.github/workflows/daily.yml` | 자동 실행 설정 |

## 처음 설정

1. 이 폴더의 파일을 GitHub **공개 저장소**에 올린다.
2. 저장소 **Settings → Secrets and variables → Actions → New repository secret**
   - `TELEGRAM_TOKEN`: BotFather 토큰
   - `TELEGRAM_CHAT_ID`: 내 채팅 ID
3. **Settings → Pages**: Source = `Deploy from a branch`, Branch = `main`, 폴더 = `/docs` → Save
4. **Actions** 탭 → `daily-analysis` → **Run workflow**로 수동 실행해서 테스트
5. 차트 주소: `https://<내아이디>.github.io/<저장소이름>/`

## 내 PC에서 테스트 (선택)

```bash
pip install -r requirements.txt
python main.py --demo   # 인터넷 없이 가짜 데이터
python main.py          # 실제 데이터 (텔레그램 환경변수가 없으면 화면에만 출력)
```

## 지표 추가하는 법

1. `src/indicators.py`에 `@register("이름")` 함수 추가
2. `config.yaml`의 `indicators:` 아래에 `이름: 설정값` 추가

## 재무 건전성 · 실적 발표 분석 (버튼으로 실행)

- **실행**: 앱 종목 화면의 **📊 재무·실적 분석** 버튼 → `fundamentals` 워크플로가 그 종목만 분석 (보통 1~2분)
  → 결과 `docs/data/fin/종목코드.json` 저장, 앱 화면 자동 갱신, 텔레그램으로 결과 한 통.
  Actions 화면에서 `fundamentals` → Run workflow 에 종목코드(예: `005930,AAPL`)를 넣어도 돼요.
- **매일 하는 일은 하나뿐**: 국내 관심종목의 발표 전 컨센서스 기록 (`config.yaml`의 `fundamentals.snapshot`).
  분석·알림은 없어요. 국내 컨센서스는 발표 뒤 사라져서 미리 기록해 둬야 서프라이즈/쇼크를 판정할 수 있기 때문이에요.
  실적이 나오면 앱에 '🔔 ○○ 분기 실적이 나왔어요'가 표시되니 그때 버튼을 누르면 돼요.
- 데이터: 국내 = 네이버 금융 '기업실적분석'(FnGuide 컨센서스) + 잠정실적 공시일, 미국 = 야후 파이낸스(yfinance)
- **재무 해석 (점수 없음)**: 네 가지 질문에 숫자·기준이 담긴 문장으로 답해요. 비교 대상은 고정된 선이 아니라 그 회사 자신의 과거예요.
  - 🛡️ 망할 위험이 있나? → 통과/주의/위험 (부채비율·당좌비율·이자보상배율·순이익·연속 영업적자·영업현금흐름, 항목마다 기준 표시)
  - 🔁 업황은 어디쯤인가? → 최근 4분기 영업이익률을 과거 연간 평균과 비교 (1.5배 이상 호황, 절반 이하 부진)
  - 📈 이익은 늘어나는 중인가? → 다음 분기 컨센서스를 1년 전 같은 분기와, 올해 추정을 작년 실적과 비교 + 컨센서스 변화
  - 💰 지금 가격은 비싼가? → 현재 PER(최근 4분기 이익)·PBR을 과거 연말 평균과 비교 (20% 이상 낮으면 낮음, 25% 이상 높으면 높음)
- **실적 판정**: 국내는 영업이익, 미국은 EPS를 기대치와 비교 (`surprise_pct`: 국내 ±10%, 미국 ±5%)
  - 기대치(위스퍼 넘버) 우선순위: ① `whispers.json`에 직접 입력한 값(앱의 ✏️ 버튼) ② `EW_API_KEY`가 있으면 Earnings Whispers(미국)
    ③ 둘 다 없으면 '추정 기대치' = 컨센서스 × (1 + 최근 4번 서프라이즈 중앙값). ③은 실제 위스퍼가 아니라서 대표 판정은 컨센서스 기준으로 하고 참고로만 보여줘요.
  - 발표 전후 주가 반응(발표 전 종가 → 발표 반영 거래일 종가)도 함께 기록
- 선택 키 (저장소 Secrets, 없으면 그 출처만 건너뜀):
  - `DART_API_KEY` (오픈DART): 국내 영업현금흐름·잉여현금흐름·이자보상배율(사업보고서), 잠정실적 공시일 → `src/dart.py`
  - `KIS_APP_KEY`, `KIS_APP_SECRET` (한국투자증권 실전투자 키, 조회만 사용): 증권사 목표주가 평균·범위 → `src/kis.py`.
    목표주가는 참고 줄로만 보여주고, 가격 판정은 회사 자신의 과거 PER·PBR로만 내려요
- 선택: Earnings Whispers API 키가 있으면 저장소 Secret `EW_API_KEY`로 등록 (fundamentals 워크플로가 자동으로 사용)
