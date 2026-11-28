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
