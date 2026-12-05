# 자동매매 분석 기법 조사: 약세·고변동 국면에서도 거래하는 방법 (2026-12-05)

- 범위: 국면 판단, 약세장 종목 선별, 매일 거래하는 단기 전략, 한국 고유 데이터, 포지션 크기, 검증, AI 활용.
- 표기: **[확인]** 출처에서 직접 확인. **[계산]** 출처의 공식으로 내가 계산. **[추정]** 근거 없는 내 판단. **[코드]** 저장소 코드에서 확인.
- 특정 종목 추천이나 투자 조언은 없다. 기법과 근거만 정리한다.
- 대부분 출처는 초록·요약으로 읽었다. 원문 전체를 읽은 것은 Daniel·Moskowitz(2016)와 Bailey 외(2014) 두 편뿐이다.

---

## 0. 먼저: 지금 코드가 왜 두 달 동안 0건이었나 [코드]

`D:\alphapilot\backend\app\regime\regime.py`, `app\techniques\momentum.py`, `app\risk\gate.py`를 읽었다.

| 관찰 | 코드 위치 | 영향 |
|---|---|---|
| 신규 매수 허용 = 점수 ≥ 50 **그리고** M점수 > 0 | `regime.py` 217행 | 둘 중 하나만 걸려도 전면 금지 |
| 코스피가 50일 EMA보다 5% 넘게 아래면 M점수 = 0 | `momentum.py` 46~58행 | 폭락 뒤 반등해도 EMA가 위에 남아 있는 동안 금지 |
| 노출 상한은 점수에 따라 연속으로 줄어든다(점수 30 → 25%) | `regime.py` 167~177행 | **단계적 노출 장치가 이미 있다.** 그런데 위의 허용 플래그가 이를 0으로 덮는다 |
| FTD(시장 주기)의 가중치는 0.10뿐이다(가중치 합 0.85) | `regime.py` 201~214행 | 조정(20점) → FTD 확인(75점)으로 바뀌어도 결합 점수는 약 6.5점 오른다 [계산]. 느린 지표(200일선 비율 등)를 뒤집지 못한다 |
| 국면 차단은 모든 기법에 똑같이 걸린다 | `gate.py` 127행 | 하루 보유인 변동성 돌파도 추세 추종과 같은 기준으로 막힌다 |

- 시사점: 문제의 큰 부분은 "국면을 본다"가 아니라 **"국면을 켜고 끄는 스위치 하나로 모든 기법을 막는다"**는 구조다.

---

## 1. 국면 판단 기법 비교

**핵심**
- 이동평균·시장 폭 필터는 긴 하락장의 낙폭은 줄이지만, V자 반등에서는 늦게 켜진다.
- 오닐·미너비니 원래 방법도 "켜기/끄기"가 아니라 **시험 매수 → 단계적 증액**이다.
- 고변동 국면은 "모든 매수 금지"가 아니라 **전략마다 기대수익이 달라지는 국면**이다(모멘텀↓, 단기 반전↑).

| 기법 | 언제 통하나 | 언제 안 통하나 | 출처 |
|---|---|---|---|
| 10개월선·200일선 필터 | 길게 이어지는 하락장에서 낙폭을 줄인다 [확인] | V자 반등에 늦다. 2020년 3월 이탈 뒤 회복의 상당 부분이 지난 다음 재진입 [확인]. 횡보장에서 S&P 500이 1994~2019년 연평균 약 7번 200일선을 교차(휩쏘) [확인] | [Faber SSRN 962461](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=962461), [Of Dollars and Data](https://ofdollarsanddata.com/why-trend-following-is-harder-than-it-looks/), [StockCharts](https://stockcharts.com/articles/arthurhill/2019/02/just-how-effective-is-the-200-day-moving-average.html) |
| 분산일 + FTD (오닐) | IBD 주장: 큰 상승장은 모두 FTD로 시작했다. 4~7일째 FTD가 가장 강하다 [확인·2차 출처] | 실패가 잦다. 실패율은 출처마다 다르다(약 1/5 ~ 1/3~1/2) [확인·2차 출처]. 그래서 IBD도 FTD 뒤 노출을 20~40% → 40~60%로 나눠 올린다 [확인·2차 출처] | [LuxAlgo](https://www.luxalgo.com/library/concept/follow-through-day/), [StockCharts](https://articles.stockcharts.com/article/a-proven-technique-that-identifies-every-market-bottom/), [TheStreet](https://pro.thestreet.com/market-commentary/bulls-got-a-green-light-but-heres-why-they-shouldnt-floor-it) |
| 시장 폭: 200일선 위 비율 | 상승장 지속 여부 확인에 쓸모 있다 [추정] | 구조적으로 가장 느리다. 34% 폭락 뒤에는 종목들이 200일선을 다시 넘을 때까지 몇 달이 걸린다 [추정] | (근거 수치 없음) |
| 시장 폭: 브레드스 스러스트(Zweig) | 10일 평균 상승 종목 비율이 10일 안에 40% 미만 → 61.5% 초과. 과거 약 19회 발생 뒤 6·12개월 수익이 모두 양(+)이었다는 집계 [확인·비학술] | 드물다. 발생 뒤 1년 안에 20~30% 되밀림도 있었다 [확인·비학술]. 미국 NYSE 기준이라 한국 143종목에 그대로 옮기면 표본이 작다 [추정] | [Nasdaq/Motley Fool](https://www.nasdaq.com/articles/rare-zweig-breadth-thrust-indicator-suggests-hefty-gains-ahead) |
| 변동성 국면(실현변동성·ATR 백분위) | 최근 변동성이 높을 때 노출을 줄이면 시장 샤프가 약 25% 오른다(미국) [확인]. 꼬리 위험이 준다 [확인] | 표본을 넓히면 효과가 약하다는 반론이 있다 [확인]. 변동성은 바닥 근처에서 가장 높아서 반등 초기 노출을 줄인다 [추정] | [Moreira·Muir NBER](https://www.nber.org/papers/w22208), [Harvey 외 2018](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf), [DeMiguel 외 2024](https://lbsresearch.london.edu/id/eprint/3716/1/The%20Journal%20of%20Finance%20-%202024%20-%20DeMIGUEL%20-%20A%20Multifactor%20Perspective%20on%20Volatility%E2%80%90Managed%20Portfolios.pdf) |
| HMM·마르코프 전환 | "정상/이벤트" 두 국면을 찾고, 큰 손실을 피하려는 투자자에게 정적 배분보다 낫다(표본 밖 검증) [확인] | 모델 추정·지정 오류에 민감하다 [확인]. 국면 전환을 사후에야 확신한다 [추정] | [Kritzman 외 2012 FAJ](https://rpc.cfainstitute.org/research/financial-analysts-journal/2012/regime-shifts-implications-for-dynamic-strategies-corrected), [arXiv 2402.05272](https://www.arxiv.org/pdf/2402.05272) |
| 국면별로 다른 전략 켜기 | 폭락 뒤 고변동 "패닉 국면"에서 모멘텀은 기대수익이 낮고 손실 위험이 크다 [확인]. 같은 국면에서 단기 반전 전략의 기대수익·샤프는 VIX와 함께 오른다 [확인] | 반전 전략은 위기 때 수익이 크지만 그만큼 위험도 크다(유동성 공급 대가) [확인] | [Daniel·Moskowitz 2016](https://www.nber.org/papers/w20439), [Nagel 2012](https://www.nber.org/papers/w17653) |

**늦게 켜지는 문제의 보완법 (근거 있는 것만)**
- 연속 노출: 점수를 금지 스위치가 아니라 노출 비율로만 쓴다. Moreira·Muir, Barroso·Santa-Clara 모두 연속 조절이다 [확인].
- 시험 매수: IBD는 FTD 뒤 20~40%부터, 미너비니는 평소의 일부 크기 "시험 매수"로 시작하고 결과가 좋으면 늘린다 [확인·2차 출처]. [미너비니 요약](https://tintintrading.substack.com/p/maximizing-profits-with-progressive?open=false)
- 전략 전환: 패닉 국면에서는 모멘텀 비중을 줄이고 반전 계열을 켠다 [확인: 위 두 논문의 결과에서 나온 방향].

**이 시스템에 주는 시사점**
- `allow_new_buys`를 없애거나 "노출 상한 0%"일 때만 금지로 바꾸면, 이미 있는 `exposure_from_score` 곡선이 단계적 노출을 맡는다.
- FTD 가중치를 올리거나, FTD 확인 뒤 일정 기간은 노출 하한(예: 20%)을 두는 방식을 검증해 볼 만하다. 수치는 백테스트로 정해야 한다.

---

## 2. 약세·고변동 국면의 종목 선별·전략

**핵심**
- "조정 중 버틴 주도주"는 반등 초기에 시장보다 덜 오른다. 2009년 3~5월 미국: 시장 +26%, 과거 승자 +8%, 과거 패자 +163% [확인].
- 단기 반전(과매도 반등)은 고변동 국면에서 기대수익이 가장 크다 [확인]. 한국에도 단기 반전이 있다 [확인].
- ORB·갭 전략의 한국 개별 종목 실증은 찾지 못했다.

| 기법 | 언제 통하나 | 언제 안 통하나 | 출처 |
|---|---|---|---|
| 상대강도 주도주(오닐: RS선이 가격보다 먼저 신고가) | 조정 중에 다음 상승장 주도주 후보를 미리 고르는 실무 방법 [확인·실무 출처] | 학술 실증은 찾지 못했다. 조정 중 버틴 종목은 베타가 낮아 급반등 때 덜 오른다(위 2009년 수치) [확인] | [IBD 기사(inkl)](https://inkl.com/news/how-to-prepare-for-a-new-stock-market-rally-5-top-stocks-with-strong-rs-lines), [Daniel·Moskowitz](https://www.nber.org/papers/w20439) |
| 저변동성·퀄리티 | 한국 2000~2016년 고위험 종목 포트폴리오는 약 70% 손실 [확인]. 저위험 관점을 넣은 포트폴리오가 시장을 앞섰다 [확인] | 한국 이상현상 147개 이상 재현 연구는 "이상현상 기반 전술 배분은 매우 신중히"라고 결론 [확인]. 급반등 때 뒤처진다 [추정] | [Pyo·Lee 2018](https://econpapers.repec.org/RePEc:eee:pacfin:v:51:y:2018:i:c:p:1-12), [Han 외 2020](https://doaj.org/article/918206c9d4184501a62872ed66451135) |
| 단기 평균회귀: RSI(2) | 코너스 규칙: 200일선 위에서 RSI(2) ≤ 5 매수, 5일선 위에서 청산 [확인] | S&P 500 지수 단일 종목 2016~2026 테스트: 연 1.7%로 보유보다 낮다. 승률 71%지만 평균 이익 1.22% < 평균 손실 2.10% [확인·업체 백테스트]. 200일선 필터 때문에 하락장에서는 신호가 거의 없다 [확인] | [Backtrex](https://backtrex.com/en/backtests/connors-rsi-2-sp-500), [StockCharts](https://chartschool.stockcharts.com/table-of-contents/trading-strategies-and-models/trading-strategies/rsi-2) |
| 단기 평균회귀: IBS(종가가 당일 범위 어디인가) | 국가 ETF 2009~2019년, IBS 최저 매수·최고 매도가 보유 전략을 앞섰다 [확인] | 비용 반영이 약하다고 저자가 밝힘 [확인]. 개별 종목 실증은 아니다 | [arXiv 2306.12434](https://arxiv.org/abs/2306.12434) |
| 단기 반전(한국) | 한국에 단기 반전이 있다는 연구가 여럿(Yun·Cho 2006, Kim·Song 2013, Kang·Jeong 2018). 약 2개월 반전이 모멘텀 수익 구조를 설명 [확인]. 하루 최고 수익(MAX) 상위 종목은 다음 달 월 −1.51% [확인] | 유동성 공급 대가라서 위기 때 손실도 크다 [확인] | [Sim·Kim](https://emerald.com/insight/content/doi/10.1108/JDQS-02-2021-0005/full/html), [재무관리연구 2017](https://koreascience.kr/article/JAKO201734574170500.page?lang=en), [Nagel](https://www.nber.org/papers/w17653) |
| 갭(시가 급등락) 되돌림 | 미국 약 9,700종목: 야간 급등락 뒤 최대 5일 되돌림 [확인]. 거래비용이 낮은 종목에서 더 크다 [확인] | 한국 실증은 찾지 못했다. 총수익 기준이라 비용 뒤에는 작다 [확인] | [Bahcivan 외 2023](https://www.rug.nl/feb/research/febri-research-reports/docs-2023/2023002-eef-def.pdf) |
| 시가 범위 돌파(ORB) | 미국 2016~2023 "Stocks in Play" 상위 20종목, 샤프 2.81(백테스트) [확인]. 다른 사람이 재현해도 샤프 2.2 [확인] | 뉴스·거래량 급증 종목에 한정. 5분봉 데이터·장중 실행이 필요하다 [확인]. 한국 실증 없음 | [Zarattini 외](https://ideas.repec.org/p/chf/rpseri/rp2498.html), [QuantConnect](https://www.quantconnect.com/research/18444/opening-range-breakout-for-stocks-in-play/) |
| 코스피 지수 장중 모멘텀 | 30분봉 10년 이상, 스프레드 비용 뒤에도 수익 유지 [확인] | 지수 전략이다. 개별 종목·변동성 국면별 결과는 확인 못 함 | [Lai 외 2022 JRFM](https://ideas.repec.org/a/gam/jjrfmx/v15y2022i11p523-d966717.html) |

**이 시스템에 주는 시사점**
- 국면 점수가 낮을 때 켜는 별도 슬리브로 "과매도 반등(단기 반전)"을 검증할 근거가 가장 많다. 대형·중형 143종목은 부도 위험이 작아 반전 전략의 꼬리 위험이 덜하다 [추정].
- 주도주 후보(RS 강세) 목록은 약세장에서도 계속 계산해 두고, 국면이 풀릴 때 바로 쓰는 "대기 목록"으로 둔다.
- ORB는 일봉 엔진 범위 밖이다. 분봉(ka10080)과 장중 실행이 갖춰진 뒤의 일이다.

---

## 3. 매일 거래하는 단기 전략의 한국 시장 실증

**핵심**
- 변동성 돌파를 한국 개별 종목에 적용한 학술 검증은 찾지 못했다. 실무 글과 스크립트뿐이다.
- 2026년 매도 세금은 코스피·코스닥 모두 0.20%다. 키움 수수료를 더하면 왕복 약 0.23% + 슬리피지다.
- 하루 보유 전략은 이 비용을 매일 낸다. 비용이 수익의 대부분을 먹을 수 있다.

| 항목 | 내용 | 출처 |
|---|---|---|
| 증권거래세(2026-01-01~) | 코스피: 거래세 0.05% + 농특세 0.15% = 0.20%. 코스닥: 0.20%(농특세 없음). 매도 때만 [확인] | [세정일보(기재부 책자 인용)](https://www.taxtimes.co.kr/news/article.html?no=273069), [이코노미스트](https://economist.co.kr/article/view/ecn202512220061) |
| 키움 수수료 | 온라인 0.0145%~0.015%(KRX·NXT, 대표 수수료) [확인]. 유관기관 제비용 KRX 0.0036396%는 할인에서 빠진다 [확인] | [키움 국내주식](https://www.kiwoom.com/h/domestic/stock/VStockMainView), [키움 이벤트 안내](https://www.kiwoom.com/e/home/event/VEvent20260001View?dummyVal=0) |
| 왕복 비용 | 0.015% × 2 + 0.20% = 0.23%, 여기에 슬리피지 [계산] | 위 두 출처 |
| 비용 규모 감 | 한 슬리브를 매일 100% 회전하면 연 250회 × 0.23% ≈ 연 57.5%의 비용(슬리피지 제외) [계산] | 위 수치로 계산 |
| 변동성 돌파 변형 | 매수 기준 = 당일 시가 + 전일 범위 × k. k는 0.5 또는 "20일 평균 노이즈 비율"(노이즈 = 1 − \|종가−시가\|/(고가−저가)) [확인·실무 글] | [실무 글](https://sangmandu.gitbook.io/til/2021/may/3), [TradingView 스크립트](https://kr.tradingview.com/script/v0CkCrbY/) |
| 변동성 돌파 실증 | 한국 개별 종목·코스피200 선물 대상 학술 검증을 찾지 못했다 [확인: 검색 결과 없음] | (없음) |
| 단기 이상현상의 소멸 | 코스피200 선물의 과잉반응 전략은 초기에는 비용 뒤에도 수익이었으나 2009년 야간 선물 도입 뒤 사라졌다 [확인] | [Durham 저장소](https://dro.dur.ac.uk/15895) |
| 한국 단기 반전 | 있다(2절 표). 다만 주 단위 반전을 직접 검증한 KCI 논문은 찾지 못했다 [확인] | [Sim·Kim](https://emerald.com/insight/content/doi/10.1108/JDQS-02-2021-0005/full/html) |

**이 시스템에 주는 시사점**
- 변동성 돌파(k=0.5, 다음 날 시가 청산)는 거래당 평균 총수익이 0.23%+슬리피지를 넘는지부터 우리 데이터로 확인해야 한다.
- 노이즈 비율 k, 이동평균 필터는 "거래 수를 줄여 비용을 아끼는" 변형으로 볼 수 있다. 효과는 검증 전에는 모른다.
- "매일 거래"는 목표가 아니라 결과여야 한다. 비용을 넘는 신호가 있는 날만 거래한다.

---

## 4. 한국 시장 고유 데이터

**핵심**
- 외국인·기관 순매수의 예측력은 연구마다 엇갈린다. 대체로 다음 날 **시가에 빨리 반영**된다.
- 실적 발표 후 표류(PEAD)는 한국에도 있고, 미국과 크기가 비슷하다 [확인].
- 키움 REST API로 투자자별·프로그램·공매도·대차·신용 데이터를 받을 수 있다(공식 스펙 JSON에서 확인). 공매도 **잔고**와 VKOSPI는 목록에 없다.

| 데이터 | 언제 통하나 | 언제 안 통하나 | 출처 |
|---|---|---|---|
| 외국인·기관 순매수 | 전일 순매수 → 다음 날 시가~종가 수익 양(+) [확인]. 기관 순매수 → 다음 날 수익 양(+), 개인은 반대(VAR, 2020) [확인]. 외국인 영향은 상승장에서 크고 하락장에서 작다(2000~2007) [확인] | 전일 순매수 → 종가~종가 수익은 음(−). 정보가 시가 형성 뒤 사라진다(2003~2011) [확인] | [경영과정보연구](https://koreascience.kr/article/JAKO201103750648232.page), [IJMF 2020](https://emerald.com/insight/content/doi/10.1108/IJMF-01-2020-0022), [Strathclyde](https://pureportal.strath.ac.uk/en/publications/momentum-and-foreign-investors-evidence-from-the-korean-stock-mar/) |
| 실적 발표·공시(PEAD) | 2000년 이후 한국에 PEAD가 있고 크기·지속성이 미국과 비슷 [확인]. 개인의 뉴스 역행 매매가 원인, 외국인은 표류를 이용 [확인] | 검색량이 많은(관심 높은) 종목은 표류가 약하다 [확인] | [Eom·Hahn·Sohn 2019](https://econpapers.repec.org/RePEc:eee:pacfin:v:53:y:2019:i:c:p:379-398), [MDPI 2020](https://mdpi.com/2071-1050/12/22/9358) |
| 공매도 | 공매도 비중이 큰 포트폴리오일수록 고유수익률이 낮다(2005~2016) [확인] | 공매도·신용 전략이 유의한 수익을 못 냈다(2014~2017), 비정상 공매도량이 시장 수익을 예측 못 했다(2016~2020) [확인·석사논문]. **2023-11-06~2025-03-30 전면 금지** → 2~3년 표본 안에 구조 단절 [확인] | [유시용 2016](https://www.koreascience.or.kr/article/JAKO201623562837921.page), [KAIST](https://koasas.kaist.ac.kr/handle/10203/265749), [재개 기사](https://v.daum.net/v/20250331055304342) |
| 대차잔고 | — | 대차잔고가 늘어도 외국인 차입거래 수익은 음(−)(2011~2016) [확인]. 대차잔고 ≠ 공매도 잔고 [확인] | [한양대 저장소](https://scholarworks.bwise.kr/hanyang/bitstream/2021.sw.hanyang/32823/1/%ec%a3%bc%ec%8b%9d%20%eb%8c%80%ec%b0%a8%ea%b1%b0%eb%9e%98%20%ec%a3%bc%ec%b2%b4%eb%b3%84%20%ec%88%98%ec%9d%b5%ec%84%b1%20%eb%b6%84%ec%84%9d.pdf), [AlgoLab ka10014](https://algolab.co.kr/blog/kiwoom-rest-api-short-sale-trend-ka10014-2026) |
| 신용잔고 | 코로나 때 신용잔고가 높던 종목의 하락폭이 컸다 [확인]. 하락장 위험 필터 후보 [추정] | 미래 수익률을 낮춘다는 정량 학술 근거는 찾지 못했다 | [자본시장연구원](https://www.kcmi.re.kr/report/report_view?report_no=1479) |
| 프로그램 매매 | — | 수익 예측력 연구를 찾지 못했다 | (없음) |

**키움 REST API로 받을 수 있는 것** [확인: [공식 스펙 JSON](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/main/kiwoom/_data/kiwoom_api_spec.json) 337개 API 목록을 직접 검색]

| 데이터 | TR | 주요 응답 | 비고 |
|---|---|---|---|
| 종목 일자별 투자자 순매수 | ka10059 (`/api/dostk/stkinfo`), 차트형 ka10060, 기간합계 ka10061 | 개인·외국인·기관계·금융투자·보험·투신·은행·연기금·사모·국가·기타법인 | 금액은 백만원 단위 [확인·AlgoLab] |
| 외국인 보유·한도소진 | ka10008 (`/api/dostk/frgnistt`) | 보유주식수, 비중, 한도소진률 | |
| 기관·외국인 연속 순매수 순위 | ka10131 | 연속 순매수 일수·금액 | 시장 전체 순위형 |
| 업종별 투자자 순매수 | ka10051 | 업종별 외국인·기관·개인 | |
| 장중 투자자 잠정치 | ka10063, ka10064, ka10065 / 장마감 뒤 ka10066 | | 장중 값의 확정 여부는 명세에 없다 [불확실] |
| 종목 프로그램 매매 | ka90013(일별), ka90004(현황), ka90008(시간별), 실시간 0w | 프로그램 매수·매도·순매수 | |
| 공매도 | ka10014 (`/api/dostk/shsa`) | 일별 공매도량·거래대금·평균가·매매비중 | **공매도 잔고 없음** [확인] |
| 대차 | ka20068(종목별), ka10068(전체), ka90012 | 체결·상환·증감·잔고 주수·잔고 금액 | |
| 신용 | ka10013(`qry_tp` 1 융자, 2 대주), ka10033(신용비율 상위), ka10001 `crd_rt` | 신규·상환·잔고·잔고율·공여율 | |
| 지수 일봉 | ka20006 (`inds_cd` 001 코스피, 101 코스닥, 201 코스피200) | | VKOSPI·선물·옵션 TR은 목록에 없다 → 실현변동성·ATR로 대신 계산 [확인] |
| 변동성 완화장치 발동 | ka10054 | | |

- 과거 조회 깊이(몇 년 전까지 되는지)는 문서에 없다 [불확실]. 키를 받은 뒤 확인해야 한다.
- 공시는 키움에 없다. OpenDART `list.json`의 `rcept_dt`는 날짜만 있고 시각이 없다 [확인·2차 출처]. 장중 사용·백테스트에는 "처음 본 시각"을 직접 저장해야 한다. [AlgoLab DART](https://algolab.co.kr/blog/dart-preliminary-earnings-disclosure-bot-filter-2026)

**이 시스템에 주는 시사점**
- 외국인·기관 순매수는 "다음 날 시가 이후" 효과가 약하므로, 종가 판단·다음 날 시가 체결 구조에서는 **진입 신호보다 보조 필터**로 시험하는 편이 맞다 [추정].
- 실적 발표 뒤 급등 종목(PEAD) 감지는 약세장에서도 쓸 수 있는 종목 단위 신호다. DART 발표 시각 저장부터 시작해야 한다.
- 공매도 데이터는 금지 기간 때문에 2~3년 백테스트에 넣기 어렵다.

---

## 5. 포지션 크기·위험 관리

**핵심**
- 근거가 있는 위험 조절은 대부분 **연속 조절**(변동성에 반비례해 줄이기)이다. 0/1 금지가 아니다.
- 모멘텀은 변동성 조절로 폭락을 거의 피하고 샤프가 거의 두 배가 됐다(미국 1927~2011) [확인].
- "전면 금지 대 작게 거래"를 이 구조 그대로 직접 비교한 연구는 찾지 못했다.

| 기법 | 언제 통하나 | 언제 안 통하나 | 출처 |
|---|---|---|---|
| 변동성 목표화(vol targeting) | 위험자산에서 샤프 개선, 극단 손익 확률 감소 [확인] | 채권·통화·원자재에서는 샤프 개선이 거의 없다 [확인]. 원 연구의 배율이 사후 정보로 만들어졌다는 비판 [확인] | [Harvey 외 2018](https://people.duke.edu/~charvey/Research/Published_Papers/P135_The_impact_of.pdf), [Moreira·Muir](https://www.nber.org/papers/w22208) |
| 모멘텀 위험 관리 | 지난 6개월 일간 분산으로 노출 조절 → 샤프 0.53 → 0.97, 폭락 거의 제거(1927~2011), 영국·프랑스·독일·일본에서도 [확인·2차 요약] | 패닉 국면 뒤 급반등에서 노출이 작아 반등을 덜 먹는다 [추정] | [Barroso·Santa-Clara 2015](https://econpapers.repec.org/RePEc:eee:jfinec:v:116:y:2015:i:1:p:111-120), [Daniel·Moskowitz](https://www.nber.org/papers/w20439) |
| ATR 기반 크기(터틀) | N = 20일 ATR. 1단위 = 계좌의 1% ÷ (N × 원/틱) → 종목마다 하루 위험을 같게 [확인·2차 출처] | 갭으로 손절가를 건너뛰는 위험은 못 막는다 [추정] | [터틀 규칙 요약](https://takeprofitapp.com/en/learn/turtle-trading-system) |
| 켈리 일부 적용 | 추정 오차 때문에 전액 켈리는 과대 베팅·파산 위험. 일부(분수) 켈리로 완화 [확인] | 승률·손익비 추정이 불안정하면(거래 수 적음) 분수 켈리도 과대 [추정] | [MacLean·Thorp·Ziemba](https://www.stat.berkeley.edu/~aldous/157/Papers/Good_Bad_Kelly.pdf) |
| 국면별 노출(시험 매수 → 증액) | IBD 0~20% → 20~40% → 40~60%, 미너비니 시험 매수 [확인·2차 출처] | 실패 FTD 때 작은 손실이 여러 번 난다 [확인] | [TheStreet](https://pro.thestreet.com/market-commentary/bulls-got-a-green-light-but-heres-why-they-shouldnt-floor-it), [미너비니 요약](https://tintintrading.substack.com/p/maximizing-profits-with-progressive?open=false) |

**이 시스템에 주는 시사점**
- 하락장에서 "작게 거래"는 근거 쪽으로 기운다. 단 모멘텀 계열은 정말 작게, 반전 계열은 상대적으로 크게 — 전략마다 다른 크기가 근거에 맞다 [추정: 1·2절 근거의 조합].
- 종목 크기는 ATR(또는 실현변동성)로, 전체 노출은 국면 점수 곡선으로 — 두 단계를 나누면 지금 코드 구조(`gate.py`의 `exposure_room`)와 맞는다 [코드].

---

## 6. 검증 방법

**핵심**
- 800거래일(약 3.2년)로는 서로 독립적인 설정을 **약 15개**만 시험해도 표본 안 샤프 1이 우연히 나올 수 있다 [계산].
- 같은 기간에 연 샤프 1을 얻어도 표준오차가 약 0.68이라 "0과 다르다"고 말하기 어렵다 [계산].
- 지금 143종목(현재 대형·중형)만 쓰면 생존 편향 + "지금 큰 종목 = 과거 승자" 편향이 겹친다.

| 기법 | 언제 통하나 | 언제 안 통하나 | 출처 |
|---|---|---|---|
| 최소 백테스트 길이(MinBTL) | 5년이면 독립 설정 45개까지, 2년이면 7개만 시험해도 표본 안 샤프 1·표본 밖 0이 기대된다 [확인]. 같은 식으로 3.2년 → 약 15개 [계산] | 시험한 설정 수를 기록하지 않으면 과최적화 정도를 알 수 없다 [확인] | [Bailey 외 2014](https://carmamaths.org/jon/backtest.pdf) |
| Deflated Sharpe Ratio | 다중검정 선택 편향과 비정규 수익을 함께 보정 [확인] | 시험 횟수 N을 정직하게 세야 한다 [추정] | [Bailey·López de Prado 2014](https://papers.ssrn.com/abstract=2460551) |
| PBO(백테스트 과최적화 확률) | 조합 대칭 교차검증(CSCV)으로 모델과 무관하게 추정 [확인] | 표본이 짧으면 조합 수가 적다 [추정] | [Bailey 외 PBO](https://papers.ssrn.com/abstract=2326253) |
| 다중검정 기준 t > 3 | 새 요인은 t 2가 아니라 3을 넘어야 한다 [확인] | — | [Harvey·Liu·Zhu](https://www.nber.org/papers/w20592) |
| 샤프 표준오차 | i.i.d. 근사 SE ≈ √((1 + SR²/2)/T) [확인·2차]. 3.2년·SR 1 → SE ≈ 0.68 [계산]. 자기상관을 무시하면 연 샤프가 최대 65% 부풀 수 있다 [확인] | — | [Lo 2002](https://rpc.cfainstitute.org/research/financial-analysts-journal/2002/the-statistics-of-sharpe-ratios) |
| 워크포워드 / CPCV | 워크포워드는 실전과 같은 순서. CPCV는 여러 경로로 표본 밖 샤프 분포와 PBO를 준다 [확인] | 워크포워드는 경로가 하나라 운을 못 가린다 [확인]. CPCV 우위 근거는 연구 수가 적다 [확인] | [Purged CV](https://en.wikipedia.org/wiki/Purged_cross-validation) |
| 생존 편향 | 상장폐지 종목을 빼면 소형·부실주 수익이 과대 [확인]. 현재 지수 편입 종목만 쓰면 성과가 크게 과대(신흥시장 소형주) [확인] | 대형주만이면 상장폐지 편향은 작다 [추정]. 하지만 "지금 대형·중형"을 과거에 적용하면 미래 정보다 [추정] | [arXiv 2603.19380](https://arxiv.org/abs/2603.19380), [Alpha Architect](https://alphaarchitect.com/dealing-with-delistings-a-critical-aspect-for-stock-selection-research/) |

**최소 거래 수 계산 예** [계산, 수치는 설명용 가정]
- 거래당 평균 수익 μ, 표준편차 σ, 거래 수 n이면 t ≈ (μ/σ)·√n.
- t > 3을 원하면 n > 9·(σ/μ)².
- 가정: μ = 0.3%, σ = 3% → n > 900거래.

**이 시스템에 주는 시사점**
- 800일 안에 이번 폭락 같은 국면은 한두 번뿐이다. "국면별 성과"는 통계가 아니라 사례로 읽어야 한다 [추정].
- 파라미터(k, 국면 문턱 50점 등)를 바꿀 때마다 시험 횟수를 기록하고 DSR로 보고한다.
- 유니버스는 "그날 기준 시가총액 상위"로 날짜마다 다시 뽑아야 편향이 준다. 상장폐지 종목 자료가 필요하다.

---

## 7. AI(LLM) 활용

**핵심**
- LLM 헤드라인 점수가 다음 날 수익을 예측한다는 연구가 있다(미국) [확인]. 하나하나는 약하고 많이 모아야 보인다 [확인].
- 학습 기간 안의 데이터로 백테스트하면 "이미 결과를 아는" 문제가 생긴다 [확인].
- 공시 시각이 날짜 단위라 시점 정합 백테스트 자체가 어렵다 [확인·2차].

| 기법 | 언제 통하나 | 언제 안 통하나 | 출처 |
|---|---|---|---|
| 뉴스 헤드라인 호재/악재 분류 | GPT 점수가 다음 날 수익과 양(+)의 상관, 기존 감성 분석보다 낫다. 큰 모델일수록 낫다 [확인] | 개별 판단 정확도는 낮다(저자 인터뷰 51%) [확인]. 쓰는 사람이 늘면 예측력이 줄 것이라고 저자 스스로 예상 [확인] | [Lopez-Lira·Tang](https://arxiv.org/abs/2304.07619), [Fortune](https://fortune.com/2023/04/21/chat-gpt-market-predicting-stock-price-movements/) |
| 미래 정보 누설 점검 | 회사명을 지운 헤드라인과 비교해 누설을 잰다. 학습 기간 안에서는 "회사 이름에 끌리는 효과"가 누설보다 컸다 [확인] | 기억(암기)이 예측력을 크게 부풀린다는 검정 결과 [확인]. 학습 기간 안 백테스트는 믿을 수 없다 [확인] | [Glasserman·Lin](https://arxiv.org/abs/2309.17322), [Gao 외](https://arxiv.org/html/2512.23847v1) |
| 한국어 뉴스 LLM 감성 | LLM 기반 자본시장 심리지수가 2010~2025년 국내 주식 수익과 유의하게 연동 [확인] | ChatGPT-3.5로 네이버 헤드라인 15만 개를 본 연구에서 지수와 상관은 약했다(석사논문) [확인] | [자본시장연구원](https://www.kcmi.re.kr/report/report_view?report_no=2229), [서강대](https://dcollection.sogang.ac.kr/dcollection/srch/srchDetail/000000079223) |

**이 시스템에 주는 시사점**
- LLM은 "매수 신호"보다 **거부권(유상증자·소송·감사의견 같은 악재 공시 걸러내기)**과 이벤트 분류에 먼저 쓴다. 틀려도 손실이 작은 쪽이다 [추정].
- LLM 판단은 백테스트할 수 없다고 보고, 모델 학습 종료일 이후 데이터로 모의투자(앞으로의 검증)만 신뢰한다.
- 프롬프트·모델 버전·입력·출력을 모두 기록해야 나중에 재현할 수 있다.

---

## 8. 종합 (우선순위, 모두 검증 전 가설)

1. **국면을 스위치에서 다이얼로**: `allow_new_buys`의 전면 금지를 없애고 `exposure_from_score`의 연속 노출만 남긴 버전을 백테스트로 비교한다. [근거: 1·5절]
2. **국면별 전략 묶음**: 점수 낮음·고변동 → 단기 반전(과매도 반등) 슬리브를 켜고 모멘텀 계열은 작게. [근거: Daniel·Moskowitz, Nagel, 한국 단기 반전]
3. **비용 먼저**: 변동성 돌파의 거래당 총수익이 왕복 0.23%+슬리피지를 넘는지부터 본다. [근거: 3절]
4. **검증 규율**: 시험 횟수 기록, DSR·PBO 보고, 날짜별 유니버스 재구성. [근거: 6절]
5. **새 데이터는 필터부터**: 외국인·기관 순매수(ka10059), 실적 발표(DART) 순서로 넣고, 신호 기여를 따로 잰다. [근거: 4절]

## 확인하지 못한 것
- 변동성 돌파·ORB·갭 전략의 한국 개별 종목 학술 실증.
- 프로그램 매매·신용잔고의 수익 예측력(정량 연구).
- 키움 수급·공매도·대차 TR의 과거 조회 깊이.
- Barroso·Santa-Clara, Harvey 외, Moreira·Muir의 수치는 원문이 아니라 초록·2차 요약에서 읽었다.
