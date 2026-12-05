---
name: AlphaPilot
description: 국내 주식 자동매매 관제 — 엔진의 하루를 한 판의 기보로 적고, 옆 해설이 이유를 적는 화면
colors:
  canvas: "#eef0ee"
  surface: "#ffffff"
  surface-sunken: "#e3e6e4"
  ink: "#111315"
  ink-secondary: "#3a3f44"
  ink-muted: "#545a60"
  border: "#7a7f85"
  divider: "#dde1de"
  grid-line: "#e3e6e8"
  primary: "#111315"
  primary-hover: "#2a2e32"
  on-primary: "#ffffff"
  secondary: "#e3e6e4"
  secondary-hover: "#d3d7d4"
  accent: "#0f5e63"
  accent-hover: "#0a4a4e"
  accent-subtle: "#e2f0ef"
  rail: "#111315"
  on-rail: "#c9cdd1"
  stone-white: "#ffffff"
  success: "#2b6a2f"
  warning: "#875200"
  danger: "#b3261e"
  up: "#c2272b"
  up-solid: "#d9363a"
  down: "#1d58d0"
  down-solid: "#2f6fed"
  data-2: "#6d737a"
  data-3: "#c9cdd1"
  dark-canvas: "#0f1112"
  dark-surface: "#17191b"
  dark-ink: "#f2f3f2"
  dark-rail: "#08090a"
  dark-accent: "#72c7c3"
  dark-accent-subtle: "#10302f"
typography:
  page-title:
    fontFamily: "Pretendard Variable, Pretendard, Apple SD Gothic Neo, Malgun Gothic, system-ui, sans-serif"
    fontSize: "34px"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.018em"
  section-title:
    fontFamily: "Pretendard Variable, Pretendard, sans-serif"
    fontSize: "16px"
    fontWeight: 600
    lineHeight: 1.5
  body:
    fontFamily: "Pretendard Variable, Pretendard, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.6
  label:
    fontFamily: "Pretendard Variable, Pretendard, sans-serif"
    fontSize: "13px"
    fontWeight: 500
    lineHeight: 1.4
    letterSpacing: "0.005em"
  caption:
    fontFamily: "Pretendard Variable, Pretendard, sans-serif"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.5
  data:
    fontFamily: "IBM Plex Mono, Pretendard Variable, ui-monospace, monospace"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.5
  stat:
    fontFamily: "IBM Plex Mono, Pretendard Variable, ui-monospace, monospace"
    fontSize: "18px"
    fontWeight: 500
    lineHeight: 1.44
  display:
    fontFamily: "Pretendard Variable, Pretendard, sans-serif"
    fontSize: "clamp(34px, 5vw, 68px)"
    fontWeight: 700
    lineHeight: 1.1
    letterSpacing: "-0.028em"
rounded:
  xs: "4px"
  md: "8px"
  lg: "12px"
  xl: "20px"
  full: "999px"
spacing:
  "1": "4px"
  "2": "8px"
  "3": "12px"
  "4": "16px"
  "6": "24px"
  "8": "32px"
  "16": "64px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
    padding: "0 16px"
    height: "40px"
  button-primary-hover:
    backgroundColor: "{colors.primary-hover}"
  button-secondary:
    backgroundColor: "{colors.secondary}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "0 16px"
    height: "40px"
  button-secondary-hover:
    backgroundColor: "{colors.secondary-hover}"
  panel:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.lg}"
    padding: "16px"
  commentary-box:
    backgroundColor: "{colors.accent-subtle}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "10px 12px"
  rail:
    backgroundColor: "{colors.rail}"
    textColor: "{colors.on-rail}"
    width: "200px"
  rail-item-active:
    backgroundColor: "{colors.stone-white}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
  stone-black:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.surface}"
    rounded: "{rounded.full}"
    size: "32px"
  stone-white:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.full}"
    size: "32px"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "0 12px"
    height: "40px"
---

# Design System: AlphaPilot

## Overview

**Creative North Star: "기보와 해설"**

엔진의 하루를 **한 판의 기보**로 적는다.
판단마다 **번호 돌**을 놓는다.
옆의 **해설**이 이유를 적는다.

세계의 출처: 바둑 기보와 해설, `seed:befbeb656d507cf2`.
2026-12-05 개편에서 골랐다.
지난 세계(남색 다크 콘솔, 보라 강조, "통장" 은유)는 버렸다.

밀도는 높고 조용하다.
흰 판 위에 먹색 글자와 돌, 해설에만 청록을 쓴다.
메뉴·표·버튼·폼은 표준 웹 부품이다.
세계는 **색·글꼴·밀도·대표 동작(번호 돌)** 하나만 빌려준다.

거부한 것:
- 총자산 큰 숫자와 카드 격자로 여는 증권 앱 배치.
- 지난 남색 콘솔과 통장 은유.

**Key Characteristics:**
- 차가운 기보지 바탕 + 흰 판 + 돌 검정 메뉴 레일.
- 검은 돌 = 한 일, 흰 돌 = 안 한 일, 빈 교차점 = 기록만.
- 청록은 해설·링크·포커스·선택에만.
- 주 버튼은 먹색으로 채운다. 색으로 채운 버튼은 없다.
- 상승 빨강, 하락 파랑. 항상 부호·▲▼와 함께.
- 그림자는 떠 있는 것(대화상자·시트·메뉴·툴팁·토스트)에만.

## Colors

색은 거의 먹과 판뿐이다. 청록 하나가 해설의 목소리다.

### Primary
- **돌 검정 (Stone Ink)** (`primary` = `ink`): 주 버튼, 검은 돌, 본문 글자, 차트 첫 계열(`--data-1`).
  어두운 화면에서는 밝은 먹(`dark-ink`)으로 뒤집힌다. 그래서 어두운 화면의 주 버튼은 흰 돌처럼 보인다.

### Secondary
- **해설 청록 (Commentary Teal)** (`accent`, 어두운 화면 `dark-accent`): 해설 글, 링크, 포커스 링(`--focus`), 선택.
- **옅은 해설 청록** (`accent-subtle`): 해설 상자 바탕, 글자 선택 바탕, 새 줄이 들어올 때 잠깐 비치는 색.

### Neutral
- **기보지** (`canvas`): 화면 바탕. 어두운 화면은 **밤 대국판** (`dark-canvas`).
- **흰 판** (`surface`): 패널·표·카드 바탕.
- **움푹한 판** (`surface-sunken`): 막대 게이지 바닥, 스켈레톤, 비활성 입력.
- **돌 검정 레일** (`rail`): 왼쪽 메뉴 레일. 어두운 화면은 `dark-rail`.
- **레일 글자** (`on-rail`), **흰 알약** (`stone-white`): 레일 글자와 활성 메뉴 알약.
- **격자 회색** (`border`): 입력칸·외곽선 버튼 테두리, 흰 돌 테두리 대비용.
- **구분선** (`divider`): 패널 테두리, 표 줄.
- **판 격자** (`grid-line`): 기보 표의 돌 뒤로 지나가는 세로·가로 선.
- **보조 데이터** (`data-2`, `data-3`): 비교 계열(코스피 점선), 축·보조선.

### 가격 방향
- **상승 빨강** (`up`, 채움 `up-solid`) / **하락 파랑** (`down`, 채움 `down-solid`). 국내 관례.

### 상태
- **위험** (`danger`), **주의** (`warning`), **정상** (`success`): 실제 위험 상태에만.
  게이지가 50% 이상이면 주의, 80% 이상이면 위험. 오류. 실전 모드 표시(`warning`).
  통과·거부·승인 같은 결과 표시는 ✓·✗ 아이콘이나 낱말과 함께 `success`·`danger`를 쓴다(색만으로 말하지 않는다).

### Named Rules
**해설 한 목소리 규칙.** 청록은 해설 글·링크·포커스·선택에만 쓴다. 승인 카드, 계획 상자, 차트 계열, 상태 표시는 청록으로 칠하지 않는다. `--data-1`은 먹색이다.

**해설 상자 하나 규칙.** `accent-subtle`로 칠한 면은 형세 판단의 **해설 상자** 하나뿐이다.

**먹이 기본 규칙.** 평소 상태(엔진 가동, 손실 50% 미만 막대, 수량 축소 글자, 기법 상태)는 먹색과 돌로 말한다. 초록·호박색은 쓰지 않는다. 상태색은 진짜 위험에만 남긴다.

**방향은 부호와 함께 규칙.** 상승·하락은 색만으로 말하지 않는다. 늘 `+`/`−`와 ▲▼를 붙인다.

## Typography

**본문 글꼴:** Pretendard Variable (Apple SD Gothic Neo, Malgun Gothic, system-ui로 대체)
**숫자·번호 글꼴:** IBM Plex Mono (한글은 Pretendard로 이어짐). 로컬 woff2.

**성격:** 한국어 본문은 담백한 Pretendard. 시각·거래 번호·큰 숫자는 Plex Mono로 자릿수를 맞춘다.

### Hierarchy
- **Page title** (700, 26px → 1024px 이상 34px, 1.2): 관제의 판정 문장, 각 화면 제목.
- **Section title** (600, 16px, 1.5): 패널 머리글("기보", "형세 판단", "승인 대기").
- **Body** (400, 14px, 1.6): 앱 화면 본문. 이 화면들은 Utility 레이어라 본문이 14px이다.
- **Label** (500, 13px, 1.4): 버튼(작은 크기), 배지, 돌 옆 말, 표 머리.
- **Caption** (400, 12px, 1.5): 보조 설명, 축 글자.
- **Data** (Plex Mono 400, 13px): 거래 번호(`.stamp`), 시각.
- **Stat** (Plex Mono 500, 18px): 지표 숫자. 형세 점수는 Plex Mono 26px.
- **Display / h1** (700, `clamp`): 로그인 전 첫 화면(Brand 레이어)에서만.

### Named Rules
**고정폭 숫자 규칙.** 금액·수량·비율은 모두 `.num`(tabular-nums)로 자릿수를 맞춘다.

**낱말을 끊지 않는다 규칙.** 본문은 `word-break: keep-all`. 한국어 낱말 중간에서 줄을 바꾸지 않는다.

## Layout

**뼈대**
- 1024px 이상: 왼쪽 **200px 돌 검정 레일**(고정) + 위 **48px 상태 띠**(sticky, 바탕은 `canvas`).
- 1024px 미만: 레일 대신 아래 **56px 탭 줄**. 포커스가 가리지 않게 아래 스크롤 여백을 둔다.
- 상태 띠: 환경 · 가동 · 기준일 · (1400px 이상에서만) 형세 · 손실 한도 · 승인 대기 · 멈추기.

**관제 화면의 순서** (DOM 순서 = 읽는 순서)
1. 판정 문장 + 오늘의 수(살핀 종목 · 신호 · 후보 · 주문 계획)
2. 손실 한도·위험 게이지
3. 승인 대기 → 형세 판단 → 기보·자산 추이 → 감시 중인 조건

**폭에 따른 변화**

| 폭 | 관제 배치 |
|---|---|
| 1400px 이상 | 왼쪽 기보·자산 추이, 오른쪽 **380px 열**에 승인·형세 판단·감시 |
| 768–1399px | 한 열로 쌓는다. 형세 판단은 **두 칸**(왼쪽 점수·추이, 오른쪽 5항목) |
| 768px 미만 | 한 열. 기보 표는 목록 모양으로 바뀐다 |

- 1400px 미만에서는 상태 띠의 형세를 숨긴다. 대신 판정 제목 아래 **형세 한 줄**이 그 자리를 맡는다.
- 간격은 4px 단위. 패널 사이 16px, 패널 안 12px(좁은 화면) / 16px.
- 확인한 폭: 1920 · 1440 · 1280 · 768 · 390 · 375, 밝은·어두운 화면.

**발굴 화면**
- 기법 고르기 단추를 보유 기간별로 묶는다(관문 → 보유 며칠 → 보유 몇 주 이상 → 가치·참고).
- 신규 매수가 막힌 날에는 결과 목록 위에 흰 돌 + 한 줄("신규 매수가 막혀 있습니다 …반등 후보만")을 둔다.

## Elevation & Depth

판은 평평하다.
패널은 그림자 없이 `divider` 테두리와 흰 바탕으로 기보지 위에 놓인다.
깊이는 바탕색 차이(기보지 → 흰 판 → 움푹한 판)로 낸다.

### Shadow Vocabulary
- **떠 있는 작은 것** (`--shadow-2`): 메뉴, 차트 툴팁, 토스트, 발굴 화면의 떠 있는 상자.
- **대화상자·시트** (`--shadow-3`): 모달, 아래에서 올라오는 시트.
- `--shadow-1`은 정의만 있고 화면에서 쓰지 않는다.

### Named Rules
**평평한 판 규칙.** 판 위에 놓인 것(패널, 승인 카드, 표)은 그림자가 없다. 그림자는 판 위에 떠 있는 것만 가진다.

## Shapes

- **돌**: 완전한 원(`rounded.full`). 큰 돌 32px, 작은 돌 20px, 표시용 12px.
  큰 흰 돌만 테두리 2px. 작은 돌은 1px이어야 속이 비어 보이지 않는다.
- **빈 교차점**: 가는 십자 두 선과 가운데 6px 점.
- **패널·승인 카드**: 12px 모서리(`rounded.lg`).
- **버튼·입력칸·해설 상자·토글**: 8px(`rounded.md`).
- **대화상자**: 20px(`rounded.xl`).
- **게이지 막대**: 6px 높이 알약.
- **절취선**: "여기까지 확인함"은 1px 점선(`.tear`).

## Components

### Buttons
- **모양:** 8px 모서리. 높이 32 / 40 / 48px.
- **Primary:** 먹색 채움(`primary`), 흰 글자. 화면의 목적이 되는 행동 하나(승인)에만.
- **Secondary:** 옅은 회색(`secondary`). 거절·여기까지 확인.
- **Outline / Ghost:** 테두리만 / 글자만.
- **Danger:** 빨강 채움. 멈추기 확인처럼 되돌리기 어려운 행동.
- **누름:** `scale(0.98)`. 비활성은 투명도 40%.

### 번호 돌 (Stone, StoneMark) — 대표 부품
- **검은 돌** (먹 채움): **한 일**. 주문 계획·승인·체결·청산·보호 청산·손절 올림·수량 축소. 기법 "조건 충족". 엔진 가동. 신규 매수 열림.
- **흰 돌** (판 색 + 먹 테두리): **안 한 일**. 걸러짐·막힘·만료·거부·건너뜀·차단. 기법 "해당 없음". 일시정지·정지. 신규 매수 막힘.
- **빈 교차점**: **기록만**. 심의 기록, 위원회 판단 메모, 기법 "돌파 대기".
- 돌 안의 숫자는 그날의 **수순 번호**다.
- 같은 모양이 관제 기보·장부·판단 사슬·종목 차트 표시·엔진 상태·기법 상태에 나온다.
- 색이 아니라 **채움**으로 구분한다. 어두운 화면에서도 검은 돌 = 밝은 먹 채움이다.
- `StoneMark`: 작은 돌 + 짧은 말. 상태색 배지 대신 쓴다.

### 기보 표 (KiboTable)
- 열: 수(돌) · 내용 · **해설**(청록 글자) · 번호(Plex Mono).
- 돌 뒤로 판 격자(`grid-line`)가 세로·가로로 지나간다.
- 날짜 줄로 하루를 나누고, 확인한 지점에 절취선을 둔다.
- 768px 미만에서는 목록 모양(돌 + 내용 + 해설 한 줄).

### 승인 카드 (ApprovalCard, compact)
- 흰 판, `border` 테두리, 12px 모서리, 16px 안쪽 여백.
- 머리에 검은 돌 + "매수 계획" + 종목명.
- 먹색 **승인** 버튼 + 회색 **거절** 버튼. "자세히"는 접는 화살표, "회의 보기"는 청록 링크.

### 형세 판단 패널
- 점수(Plex Mono 26px) + 국면 이름 + 검은/흰 돌로 신규 매수 열림·막힘.
- 최근 20거래일 점수선과 기준 50 점선, 날마다 열림 ● / 막힘 ○.
- 5항목 막대(지수 추세 · 천장 위험 · 시장 폭 · 상승 추세 참여율 · 시장 주기). 막대는 먹색.
- 맨 아래 **해설 상자**(`accent-subtle` 바탕, 청록 "해설" 제목, 먹색 본문).

### 게이지
- 6px 알약 막대. 50% 미만 먹색, 50% 이상 `warning` + "주의" 배지, 80% 이상 `danger` + "위험" 배지.

### Cards / Containers (Panel)
- 흰 판, `divider` 테두리, 12px 모서리, 그림자 없음.
- 머리글 최소 44px, 아래 구분선.

### Inputs / Fields
- 40px 높이, `border` 테두리, 8px 모서리, 흰 바탕.
- 포커스: 청록 2px 외곽선. 오류: `danger` 테두리 + 아이콘 + 글자.

### ToggleGroup
- 32px 높이 알약 단추 줄. 고른 것은 먹 테두리 + 회색 바탕 + 굵은 글자.

### 접는 단추 (SUMMARY + DisclosureIcon)
- 밑줄 없는 굵은 회색 글자 + 오른쪽 화살표. 펼치면 화살표가 90° 돈다.
- 링크(청록 밑줄)와 모양으로 구별한다.

### Navigation (Shell)
- 1024px 이상: 200px 돌 검정 레일. 글자 `on-rail`, 활성 항목은 **흰 알약**(`stone-white` 바탕, 먹 글자).
- 레일 안의 포커스 링은 흰 돌 색으로 바꾼다.
- 1024px 미만: 아래 탭 줄, 활성은 먹색 굵은 글자.

### 종목 차트 (CandleChart)
- 가격 막대는 상승 빨강·하락 파랑.
- 체결 자리에 번호 돌을 찍는다. 손절은 `danger` 점선.

### 모션
- 상태에만 쓴다: 새 줄(360ms, 청록 옅은 바탕이 빠짐), 대화상자(360ms), 메뉴(140ms).
- 기본 전환 140ms, 곡선 `cubic-bezier(0.2, 0, 0, 1)`.
- `prefers-reduced-motion`이면 모두 끈다(로딩 회전만 남김).

## 이미지 출처

첫 화면의 네 장 `frontend/public/landing/console-{desktop,mobile}-{light,dark}.webp`는 **화면 캡처**다.
- 개발 빌드를 개발 DB의 **복사본**에서 돌렸다.
- 시뮬레이션 기준일은 **2026-09-09**다.
- 실제 계좌 데이터가 아니다. AI로 만든 그림이 아니다.

화면이 바뀌면 같은 방법으로 다시 찍는다.

## Do's and Don'ts

### Do:
- **Do** 엔진의 판단은 번호 돌로 적는다: 검은 돌 = 한 일, 흰 돌 = 안 한 일, 빈 교차점 = 기록만.
- **Do** 이유는 해설 열·해설 상자에 청록 글자로 적는다.
- **Do** 주 행동은 먹색(`primary`) 버튼 하나로 둔다.
- **Do** 상승은 빨강, 하락은 파랑, 늘 부호·▲▼와 함께 쓴다.
- **Do** 금액·수량·비율은 `.num`, 번호·시각은 Plex Mono로 쓴다.
- **Do** 어두운 화면은 `[data-theme="dark"]` 하나로만 바꾼다. 기본은 기기 설정을 따른다.
- **Do** 패널은 흰 판 + `divider` 테두리 + 12px 모서리로 둔다.

### Don't:
- **Don't** 청록(`accent`)으로 버튼·승인 카드·계획 상자·차트 계열·상태 표시를 칠하지 않는다.
- **Don't** 해설 상자 말고 다른 면을 `accent-subtle`로 칠하지 않는다.
- **Don't** 평소 상태를 초록·호박색으로 칠하지 않는다. 상태색은 50%·80% 게이지, 오류, 실전 모드, 그리고 ✓·✗ 아이콘이나 낱말이 함께 있는 통과·거부·승인 결과 표시에만.
- **Don't** 판 위에 놓인 패널·카드에 그림자를 주지 않는다.
- **Don't** 총자산 큰 숫자와 같은 카드 격자로 화면을 열지 않는다.
- **Don't** 돌의 뜻을 색으로만 구분하지 않는다. 채움으로 구분한다.
- **Don't** 첫 화면 이미지를 실제 계좌 캡처나 AI 그림으로 바꾸지 않는다.
