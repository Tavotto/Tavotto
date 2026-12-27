<h1 align="center">Tavotto: AI가 그린 연구 그림을 논문 투고 수준으로</h1>

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/Tavotto/Tavotto?label=release&color=111111"></a>
  <a href="https://github.com/Tavotto/Tavotto/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/Tavotto/Tavotto?style=flat&label=stars&color=111111"></a>
  <a href="https://pypi.org/project/tavotto/"><img alt="PyPI" src="https://img.shields.io/pypi/v/tavotto?label=PyPI&color=3775A9&logo=pypi&logoColor=white"></a>
  <a href="https://github.com/Tavotto/Tavotto/blob/main/LICENSE"><img alt="License" src="https://img.shields.io/badge/license-AGPL--3.0-111111"></a>
  <br>
  <img alt="macOS" src="https://img.shields.io/badge/macOS-000000?logo=apple&logoColor=white">
  <img alt="Windows" src="https://img.shields.io/badge/Windows-0078D4?logo=windows&logoColor=white">
  <img alt="Linux (beta)" src="https://img.shields.io/badge/Linux%20(beta)-FCC624?logo=linux&logoColor=black">
  <img alt="Codex" src="https://img.shields.io/badge/Codex-412991?logo=openai&logoColor=white">
  <img alt="Claude Code (beta)" src="https://img.shields.io/badge/Claude%20Code%20(beta)-D97757?logo=claude&logoColor=white">
</p>

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.md">English</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.zh-CN.md">简体中文</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.zh-TW.md">繁體中文</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ja-JP.md">日本語</a> ·
  <b>한국어</b> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.de-DE.md">Deutsch</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.es-ES.md">Español</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.fr-FR.md">Français</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.it-IT.md">Italiano</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.pt-BR.md">Português (Brasil)</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ru-RU.md">Русский</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/hero-window.png" width="100%"
       alt="macOS의 Tavotto 데스크톱 창: 레이아웃이 프로젝트에 저장되고 패널 (a)가 선택되어 있으며, 오른쪽 속성 열에 위치, 크기, 배율이 표시되어 있습니다.">
</p>

**AI가 연구 그림을 그렸다면, Tavotto™가 이를 논문 투고 수준으로 다듬어 드립니다.** Tavotto는 과학 논문의 그림을 마무리하는 무료 오픈소스 도구입니다. AI 어시스턴트나 직접 작성한 스크립트로 생성한 그림(matplotlib 지원, ggplot2 실험적 지원)을 열거나 데이터 파일에서 바로 그림을 그린 뒤, 캔버스 위에서 제목, 범례, 곡선 및 페이지 레이아웃을 조정할 수 있습니다. 원본 스크립트는 전혀 건드리지 않으며 모든 편집 내역은 프로젝트 폴더에 저장됩니다. 내보내기 전에는 출판 프로필(최소 글꼴 크기, 단 너비, dpi)에 맞춰 그림을 점검합니다.

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/demo.gif" width="100%"
       alt="그림 내부 편집 시연: 패널 (a)를 두 번 클릭해 안으로 들어가 범례를 선택한 뒤 새 위치로 끌어다 놓고, 글꼴 크기를 8 pt에서 10 pt로 키우면 그림이 다시 그려집니다.">
</p>

## 다운로드

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS.dmg"><img alt="macOS Apple Silicon용 다운로드" src="https://img.shields.io/badge/macOS-Apple%20Silicon-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS-Intel.dmg"><img alt="macOS Intel용 다운로드" src="https://img.shields.io/badge/macOS-Intel-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-Windows-Setup.exe"><img alt="Windows x64용 다운로드" src="https://img.shields.io/badge/Windows-x64-2868b7?style=for-the-badge&logo=windows&logoColor=white&labelColor=1b1b18"></a>
  <br>
  <a href="#pip-설치-및-linux-서버-환경"><img alt="PyPI에서 설치" src="https://img.shields.io/badge/PyPI-pipx%20install-2868b7?style=for-the-badge&logo=pypi&logoColor=white&labelColor=1b1b18"></a>
  <a href="#codex-플러그인으로-tavotto-사용하기"><img alt="Codex 플러그인 설치" src="https://img.shields.io/badge/Codex-plugin-2868b7?style=for-the-badge&logo=openai&logoColor=white&labelColor=1b1b18"></a>
  <a href="docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta"><img alt="Claude Code 플러그인 설치" src="https://img.shields.io/badge/Claude%20Code-plugin%20(Beta)-2868b7?style=for-the-badge&logo=claude&logoColor=white&labelColor=1b1b18"></a>
</p>

<p align="center"><sub>시스템 요구 사항: Apple Silicon은 <b>macOS 14</b> 이상, Intel은 <b>macOS 15</b> 이상 또는 Windows x64(Windows on ARM은 빌드되지 않았으며 검증되지 않았습니다)가 필요합니다. Linux는 PyPI를 통해 실행합니다(Beta). 지원 범위는 단일 기준 문서인 <a href="docs/support-matrix.json"><code>docs/support-matrix.json</code></a>에서 관리합니다.</sub></p>

## 주요 기능

### 데이터 파일에서 바로 시작하기

**데이터로 그림 만들기**에서 CSV, TSV 또는 Excel 파일을 선택하면 Tavotto가 큼직한 미리 보기 화면에 여러 가지 시각화 방안을 제시합니다. 미리 보기 하단에는 그림의 구성 근거(그룹, 값, 제외된 행 및 사유)가 명시되며, 오차 막대가 SD, SEM, 95% CI 중 무엇을 뜻하는지 등 사용자의 확인이 필요한 항목만 간결하게 질문합니다. **편집 가능한 그림 만들기**를 누르기 전까지는 어떤 그림도 생성되지 않습니다. AI가 연결되어 있으면(Pro에서는 기본값으로 Tavotto Agent 사용) 데이터 파일을 열 때 **데이터 이해**가 실행되어 표 이름, 열 이름, 요약 통계를 해당 AI로 전송하며, 헤더가 불명확할 경우 실제 데이터 값이 포함된 몇 줄의 원시 데이터를 함께 보낼 수 있습니다. **AI로 데이터 정리**는 파일 내용을 전송해 표 형태로 정돈하는 기능으로, 시뮬레이션 궤적·구조·로그 파일의 경우 자동으로 시작됩니다. 각 기능이 전송하는 항목과 비활성화 방법은 [docs/privacy.md](docs/privacy.md)에서 확인할 수 있습니다.

**갤러리**에서 여러 차트의 모양과 예시 데이터를 먼저 보고, 하나를 골라 내 데이터로 바꿀 수 있습니다. 막대, 선, 산점도, 상자 그림 외에도 포레스트 플롯, 볼케이노 플롯, Bland-Altman 플롯, 피크 피팅, 산키 다이어그램, 레이더 차트, SHAP 비스웜, 능선 플롯 같은 전문 차트를 지원합니다. 논문 그림을 추가해 같은 차트 유형과 색으로 내 데이터를 그릴 수도 있습니다. 참고 그림은 연결한 AI에만 전송되며, 원본의 수치와 유의성 표시는 옮기지 않습니다.

### 그림 내부 직접 편집하기

패널을 두 번 클릭하면 Tavotto가 스크립트를 한 번 실행하고 matplotlib `Figure` 객체를 메모리에 유지합니다. 왼쪽 요소 트리나 캔버스에서 제목, 눈금, 곡선, 범례, 화살표를 선택한 뒤 크기, 색상, 점선 패턴, 위치를 변경할 수 있습니다. 요소를 끌면 커서를 따라 실시간으로 움직이고, 마우스를 놓을 때 matplotlib이 한 번만 다시 그립니다. [편집 가능한 요소 안내](docs/guide/editing-reference.md).

그룹을 비교하는 그림에는 유의성을 표시할 수 있습니다. 두 그룹을 고르고 P 값을 입력하면 괄호와 별표가 그려집니다. P 값은 직접 입력하며, Tavotto는 통계 검정을 하지 않습니다.

![그림 (a) 내부 편집 화면: 왼쪽에 요소 트리가 있고, 중앙 페이지에서 제목이 선택되어 있으며, 오른쪽에 제목 내용, 글꼴, 크기, 색상이 표시되어 있습니다.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/canvas-edit.png)

### 여러 그림을 한 페이지에 배치하기

스크립트가 그린 실제 크기 그대로 밀리미터(mm) 단위의 페이지 위에 여러 패널을 배치하고, 스냅 및 정렬, 행과 격자 묶기, (a)(b)(c) 라벨 추가는 물론 그림 위에 화살표, 스케일 바, 확대 상자를 덧붙일 수 있습니다. 모식도 작성과 마무리를 위해 캔버스에는 펜과 연필 도구, 앵커 편집, 패스파인더 연산, 그라데이션, 클리핑 마스크도 갖추고 있으며, 캔버스에 그린 모든 요소는 화면에 보이는 그대로 PDF, SVG, EPS, PNG로 내보내집니다.

![캔버스 화면: 150 × 125 mm 페이지에 그림 (a), (b), (c)가 배치되어 있고, (a)가 선택되어 오른쪽에 X, Y, 너비, 높이가 밀리미터 단위로 표시되어 있습니다.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/layout.png)

### 투고 전 검사 및 내보내기

내보내기를 통해 실제 벡터 텍스트가 유지되는 PDF와 PNG, TIFF, SVG 파일을 생성할 수 있습니다(PNG와 TIFF는 300~1200 dpi 지원, 스크립트가 연결된 단일 그림 내보내기 시 EPS도 지원). 이와 동시에 최종 물리적 크기를 기준으로 출판 프로필과 대조해 최소 글꼴 크기 미달, 단 너비 불일치, 저해상도 래스터 이미지를 점검합니다. 점검 결과는 수정 필요, 확인 필요, 검증 불가, 제안의 네 단계로 분류되며 **내보내기** 버튼을 막지 않습니다. 해결되지 않은 항목은 출력 파일과 함께 저장되는 투고 전 검사 보고서에 기록됩니다. 전체 캔버스를 내보낸 PDF에는 패널별 책갈피와 레이어가 포함됩니다. [형식, 등급 및 프로필 안내](docs/guide/export-and-preflight.md).

**검토용으로 공유**를 사용하면 단일 그림이나 전체 레이아웃을 링크로 만들어 공동 저자가 별도 설치 없이 브라우저에서 개별 요소에 의견을 남길 수 있습니다. 남겨진 의견은 **검토** 탭으로 돌아오며, 도우미가 이를 곧바로 변경 계획으로 전환할 수 있습니다.

![내보내기 대화 상자: 전체 페이지 또는 개별 그림 내보내기 선택, PDF 및 600 dpi PNG 설정, '일반 가독성' 기준 검사 결과 제안 1건이 표시되어 있습니다.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/preflight.png)

### AI에게 그림 수정을 요청하고 변경 계획을 먼저 검토하기

도우미에게 수정할 내용을 자연어로 지시합니다(예: "범례를 왼쪽 위로 옮기고 글꼴을 7 pt로 맞춰 주세요"). 도우미는 먼저 **변경 계획**을 반환하여 수정된 그림과 구체적인 변경 항목을 보여 주므로, 전후를 비교하고 항목별로 선택 해제한 뒤 한 번에 실행 취소할 수 있는 단일 단계로 적용할 수 있습니다. 스크립트 수정이 필요한 요청은 별도의 비공개 사본에서 작업하며, **적용**을 누를 때 백업본 두 개를 먼저 저장한 뒤에야 원본 스크립트에 기록합니다. ChatGPT 구독(**Continue with ChatGPT**)이나 Claude 구독으로 연결할 수 있으며, DeepSeek, Kimi, Zhipu GLM, MiniMax, Alibaba Bailian, OpenAI, Anthropic 등의 API 키나 호환되는 사용자 지정 엔드포인트도 지원합니다. [Pro](#pro)에서는 별도 API 키 없이 내장된 Tavotto Agent를 바로 사용할 수 있습니다. 명시적인 원본 반영 기능을 제외하면 스크립트를 수정할 수 있는 유일한 경로이며, 반드시 사용자가 직접 시작해야 합니다.

도우미의 답변은 바로 선택하고 조정할 수 있으며, 결과가 곧바로 그림에 표시됩니다.

![설정의 '그림 도우미' 화면: 최상단에 Pro 회원을 위한 Tavotto Agent가 있고, 그 아래에 OpenAI, Claude, MiniMax, Z.AI 등의 제공업체와 각각의 '연결' 버튼이 표시되어 있습니다.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/connect-ai.png)

### Codex 또는 Claude Code로 레이아웃 직접 편집하기

플러그인 또는 **설정 → 그림 도우미 → AI 편집기**를 통해 연결하면, 에이전트가 여러 그림을 배치하고 레이아웃 위의 화살표, 텍스트, 도형의 스타일과 정렬을 정리하며 실제 데이터 좌표에 맞춰 화살표, 라벨, 유의성 괄호를 추가할 수 있습니다. 각 일괄 작업은 저장 전에 자동 검사(페이지 범위 준수, 데이터 및 텍스트 가림 방지, 저널의 글꼴 크기 및 선 두께 규정 준수)를 거치며, 열려 있는 레이아웃에 한 번에 실행 취소할 수 있는 단일 단계로 반영됩니다. [어시스턴트별 설정 방법](docs/guide/ai-hosts.md).

### 스크립트가 원래 실행되던 환경 그대로 열기

Tavotto는 해당 스크립트가 작성된 conda, venv 또는 시스템 Python 환경을 찾아 그대로 실행합니다. 누락된 종속성 패키지가 있으면 이름을 정확히 알려 주며, 사용자의 기존 환경은 절대 변경하지 않습니다. 터미널에서는 `tavotto run -- python figure.py` 명령으로 평소 사용하던 명령이 생성한 그림을 그대로 연결할 수 있습니다([Beta](docs/compatibility/tavotto-run.md)).

![연결된 스크립트 실행 후 화면: 자산 라이브러리에 fig1_kinetics.py(그림 1개 생성됨)가 표시되고, 생성된 그림이 별도 캔버스에 열려 오른쪽에 현재 크기와 원본 크기가 표시되어 있습니다.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/run-script.png)

### 레이아웃을 프로젝트와 함께 보관하고 이전 버전으로 되돌리기

작업하는 동안 레이아웃이 프로젝트 폴더 내부에 저장되므로 폴더를 이동하거나 복사해도 레이아웃이 그대로 따라옵니다. **타임라인**은 편집을 멈춘 시점(최대 2분 간격)과 내보내기, 원본 반영, 프로젝트 열기 및 닫기 시 자동으로 노드를 기록하며, ⌘S(Ctrl+S)를 눌러 현재 버전에 이름을 붙일 수 있습니다. 원하는 노드를 현재 캔버스와 비교하고 복원할 수 있으며, 복원 직전의 상태 역시 함께 저장됩니다.

타임라인의 **편집 내용** 보기에는 현재 그림의 모든 편집과 전후 값이 표시됩니다. 어떤 편집이든 따로 되돌릴 수 있고, 나머지는 그대로 유지됩니다.

![오른쪽 열의 '타임라인' 탭: 자동 저장 버전 위에 이름이 지정된 두 버전 'Three panels'와 'Bottom row 52 mm'가 나열되어 있습니다.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/timeline.png)

### 11개 언어로 사용하기

English, 简体中文, 繁體中文, 日本語, 한국어, Deutsch, Español, Français, Italiano, Português (Brasil), Русский. 처음에는 시스템 언어를 따르며, **설정 → 일반 → 언어**에서 바꿀 수 있습니다.

## Tavotto를 선택하는 이유

|  | 스크립트 수정 후 재실행 | 벡터 편집기에서 마무리 | Tavotto |
|---|---|---|---|
| 범례를 3 mm 이동하기 | 숫자 수정, 실행, 확인을 반복 | 끌어다 놓기 | 끌어다 놓기 |
| 패스가 아닌 범례임을 인식 | 코드상에서만 가능 | 불가 | 가능: 제목, 범례, 눈금, 데이터 계열, 컬러바 |
| 데이터 갱신 후 편집 유지 | 유지됨 | 유실됨(수동 레이아웃 재작업 필요) | 유지됨(새 실행 결과에 자동 재적용) |
| 여러 패널을 mm 단위로 배치 | 코드로 수동 배치 | 가능 | 가능 |
| 내보내기 전 저널 규정 검사 | 없음 | 없음 | 있음 |

전용 벡터 편집기는 여전히 더 다양한 드로잉 도구를 제공합니다. 하지만 클릭한 대상이 범례라는 사실을 알지 못하며, 그림을 만들어 낸 코드와의 연결도 끊어 버립니다.

## Pro

현재 무료로 제공되는 모든 기능은 앞으로도 계속 무료로 유지됩니다. Pro는 여기에 다음 기능을 추가합니다.

| 기능 | 설명 |
| --- | --- |
| **Tavotto Agent** | 사용량이 포함된 내장 AI로, 별도의 API 키가 필요 없습니다 |
| **자동 레이아웃** | 페이지의 여러 그림이나 한 그림 안의 여러 플롯을 한 번에 정리합니다 |
| **스타일 브러시** (1.1 신규) | 그림의 색, 선, 글꼴을 저장해 클릭 한 번으로 다른 그림이나 레이아웃 전체에 적용합니다 |
| **모식도 그리기** (1.1 신규, 미리 체험) | 주제를 적으면 편집 가능한 벡터 모식도 전체를 그립니다. 사용 중인 AI 구독을 이용합니다 |
| **투고 전 검사** | 학술지 투고 규정에 맞춰 모든 그림을 검사하고 명시된 항목을 조정한 뒤 제출용 파일과 보고서를 저장합니다. CMYK만 받는 학술지라면 CMYK로 저장할 수 있습니다 |
| **메모로 다시 수정** | 변경 계획의 수정된 그림에 메모를 남겨 이어서 수정합니다 |
| **외부 검토** | 하루에 검토 링크 20개를 새로 만들 수 있습니다(무료 버전은 1개) |

평생 라이선스를 포함한 요금제 안내는 [tavotto.com/premium](https://www.tavotto.com/premium/)에서 확인할 수 있습니다. 라이선스 코드를 활성화하기 전까지 Tavotto는 어떠한 라이선스 인증 요청도 보내지 않습니다.

## 시작하기

### 3단계로 시작하는 데스크톱 앱

1. **설치합니다.** 위 버튼에서 `.dmg` 파일을 열거나 `.exe` 설치 프로그램을 실행합니다. 설치 프로그램에는 numpy, matplotlib, pandas, scipy, seaborn, Pillow가 포함된 자체 Python 환경이 들어 있으므로 Python을 별도로 설치할 필요가 없습니다. 다운로드 용량은 macOS 약 230 MB(Intel 버전 240 MB), Windows 약 200 MB입니다.
2. **그림이나 데이터를 엽니다.** matplotlib 스크립트(`.py`)를 창으로 끌어다 놓거나 그림 스크립트가 담긴 폴더를 열고, 또는 **데이터로 그림 만들기**로 데이터 파일을 선택합니다. 실제 작업 공간에서 예제 사본을 활용해 데이터 불러오기부터 내보내기까지 한 번에 익히는 짧은 안내 투어도 제공합니다.
3. **편집하고 내보냅니다.** 패널을 두 번 클릭해 그림 내부를 편집하고 페이지 위에 패널을 배치한 뒤 **내보내기**를 누릅니다. 파일이 기록되기 전에 투고 전 검사가 먼저 실행됩니다.

Windows 설치 프로그램과 설치되는 모든 프로그램 파일에는 코드 서명이 적용되어 있습니다. 서명 평판이 쌓이는 동안 첫 실행 시 SmartScreen 경고가 표시될 수 있습니다. 이 경우 *추가 정보 → 실행*을 선택하거나, 먼저 릴리스 페이지의 `SHA256SUMS.txt`로 파일 무결성을 확인하시기 바랍니다. 자세한 내용은 [고급 설치 안내](docs/guide/install-advanced.md)를 참고하십시오.

### AI 코딩 어시스턴트에서 사용하기

데스크톱 앱이 설치되어 있다면 **설정 → 그림 도우미 → AI 편집기**를 열고 사용 중인 편집기 행에서 **연결**을 누릅니다.

| 어시스턴트 | 데스크톱 앱 사용 시 | 데스크톱 앱 미사용 시 |
| --- | --- | --- |
| Codex | 연결 | [Codex 플러그인](#codex-플러그인으로-tavotto-사용하기) |
| Claude Code, WorkBuddy | 연결 | [플러그인 (Beta)](docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta) |
| Cursor, VS Code, Trae, ZCode, Claude Desktop | 연결 | [설정 생성기 (실험적)](docs/guide/ai-hosts.md#using-tavotto-from-other-ai-editors-and-clients-experimental) |
| DeepSeek Harness, MiniMax Code | 미지원 | [번들 (Beta) 또는 설정 생성기](docs/guide/ai-hosts.md#using-tavotto-with-deepseek-harness-beta) |

### pip 설치 및 Linux 서버 환경

```sh
pipx install "tavotto[worker]"
tavotto
```

브라우저에서 `http://127.0.0.1:5089` 주소가 자동으로 열립니다. Python 3.10 이상이 필요하며, 구버전 Python 환경에서는 `uv tool install --python 3.12 "tavotto[worker]"` 명령으로 필요한 버전을 함께 내려받을 수 있습니다. `tavotto --figures <dir>` 명령을 실행하면 지정한 그림 폴더를 바로 엽니다. uv 활용, 원격 서버 SSH 접속, 기존 Python 환경 사용법 등은 [고급 설치 안내](docs/guide/install-advanced.md)를 확인하십시오.

중국 본토에서 PyPI 다운로드가 지연되는 경우 아래 미러를 통해 설치할 수 있습니다.

```sh
pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/
```

## AI 코딩 어시스턴트에 설치하기

데스크톱 앱의 '연결' 버튼 없이 Codex에 직접 설치하는 방법입니다. 다른 모든 어시스턴트와 명령어 외 상세 설정은 [전체 참고 문서](docs/guide/ai-hosts.md)에서 확인할 수 있습니다.

### Codex 플러그인으로 Tavotto 사용하기

Tavotto 앱 안에서 AI만 사용하려는 경우에는 이 섹션이 필요하지 않습니다. 앱에서 **설정 → 그림 도우미**를 열어 설정하십시오.

> **일반 사용자는 이 저장소를 클론(clone)하거나 빌드하지 마십시오.** 소스 설치는 Tavotto 자체를 개발하는 기여자만을 위한 절차입니다.

| 원하는 작업 | 설치할 항목 |
| --- | --- |
| Codex가 그림을 그리고, 사용자는 Tavotto 데스크톱 창에서 계속 끌어다 다듬기 | Tavotto 데스크톱 앱 + Codex 플러그인(Python 엔진 불필요) |
| Codex 내부에서 Tavotto의 캔버스, 투고 전 검사, 편집, 내보내기 도구를 직접 사용 | Codex 플러그인 + Tavotto Python 엔진 |
| Tavotto 자체를 수정 | 아래 '기여자 안내: 소스에서 개발하기' 참고 |

#### 전체 Codex 연동 설치

터미널에서 아래 명령을 한 줄씩 차례대로 실행합니다.

```sh
codex plugin marketplace add Tavotto/Tavotto --sparse .agents/plugins
codex plugin add tavotto@tavotto
pipx install "tavotto[worker]"
```

중국 본토에서 `pipx` 명령이 지연될 경우 대신 `pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/` 명령을 실행하십시오.

설치를 마친 뒤에는 **현재 Codex 세션을 닫고 새 세션을 시작해야 합니다.** 플러그인의 스킬과 MCP 도구는 이미 열려 있는 세션에 핫 리로드되지 않습니다. `pip` 또는 `pipx`로 엔진을 설치했다면 `tavotto codex install` 명령이 위의 `codex plugin` 두 단계를 대신 수행하고 이미 정상인 항목은 건너뜁니다. `tavotto codex doctor`는 진단만 수행합니다.

<details>
<summary><b>Windows: 플러그인이 활성화되었는데 도구가 보이지 않거나, Codex Desktop만 설치된 경우(Git 없음, <code>PATH</code>에 <code>codex</code> 없음)</b></summary>

플러그인이 활성화되어 있는데도 도구가 전혀 나타나지 않으면 `tavotto codex install`을 실행하십시오. Codex Desktop만 사용 중이라면 위의 `codex plugin` 두 줄을 건너뛰고 Tavotto에 맡길 수 있습니다. Tavotto가 `%LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe`에 번들된 CLI를 자동으로 찾으며, Codex가 `git`을 실행하지 못하는 경우 플러그인 릴리스 브랜치를 zip 파일로 내려받아 모든 파일을 빌드 매니페스트와 대조 검증합니다.

```powershell
pipx install "tavotto[worker]"
tavotto codex install
```

Python 엔진 없이 사용하려면 PowerShell에서 동일한 작업을 수동으로 실행합니다.

```powershell
$codex = (Get-ChildItem "$env:LOCALAPPDATA\OpenAI\Codex\bin\*\codex.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
$dir = "$env:LOCALAPPDATA\Tavotto\codex-marketplace"
Invoke-WebRequest https://github.com/Tavotto/Tavotto/archive/refs/heads/plugin-stable.zip -OutFile "$env:TEMP\tavotto-plugin-stable.zip"
Expand-Archive "$env:TEMP\tavotto-plugin-stable.zip" $dir -Force
& $codex plugin marketplace add "$dir\Tavotto-plugin-stable"
& $codex plugin add tavotto@tavotto
```

로컬 마켓플레이스에는 `codex plugin marketplace upgrade`가 없으므로, 업그레이드할 때는 `tavotto codex upgrade`를 실행하거나 `$dir\Tavotto-plugin-stable`을 삭제한 뒤 다시 내려받으십시오. 원인 및 증상별 안내는 [전체 참고 문서](docs/guide/ai-hosts.md)와 [`codex-plugin/README.md`](codex-plugin/README.md)를 참고하십시오.

</details>

새 세션에서 다음과 같이 요청할 수 있습니다.

> 이 그림을 Tavotto로 그려 주세요. 먼저 Tavotto 상태 점검을 실행하고 정상일 때만 그림을 그린 뒤, 마지막에 결과를 Tavotto에서 열어 주세요. 이미 정상 작동하는 구성 요소는 설치하거나 업그레이드하지 마세요.

플러그인은 로컬 `~/.codex` 구성에 설치되므로, 로컬 플러그인을 불러오는 Codex 환경(Codex CLI 및 Codex 데스크톱 앱)에서만 로드됩니다. 로컬 플러그인을 읽지 않는 환경(클라우드 호스팅 세션이나 `~/.codex/plugins`를 무시하는 IDE 통합 등)에서는 Tavotto 도구가 표시되지 않습니다. 먼저 터미널의 `codex` 세션에서 확인하십시오.

#### 데스크톱 앱으로 넘기기만 사용하는 경우

데스크톱 앱과 플러그인을 설치합니다(위의 `codex plugin` 명령 두 줄만 실행하며 `pipx` 줄은 필요하지 않습니다). Codex에게 "Tavotto에서 열어 주세요"라고 요청하면 플러그인 스킬이 자체 전달 스크립트를 사용해 데스크톱 앱 내부의 CLI를 찾아 연결합니다.

```sh
python3 <plugin-dir>/skills/tavotto-figure/scripts/handoff.py path/to/figure.py
```

이 경로에서는 Codex에게 `tavotto open` 명령을 단독으로 실행하도록 지시하지 마십시오. 데스크톱 설치 프로그램은 의도적으로 시스템 `PATH`를 수정하지 않으므로 해당 명령은 PyPI 설치 후에만 존재합니다. 스크립트와 출력 파일은 같은 디렉터리에 보관하고 벡터 PDF 형식을 권장합니다.

#### Codex에게 설치 맡기기

아래 메시지 전체를 그대로 Codex에 보내십시오.

> README의 "Codex 플러그인으로 Tavotto 사용하기"(Using Tavotto in Codex (plugin)) 섹션을 일반 사용자 설치 절차 그대로 정확히 따라 진행해 주세요. 소스 코드를 클론하거나 빌드하지 말고, pnpm, npm, cargo, Tauri, 테스트 또는 editable install도 실행하지 마세요. Codex 플러그인과 필요한 Tavotto 엔진만 설치한 뒤 상태 점검을 실행하고, 새 세션이 필요하면 명확히 안내하고 멈춰 주세요.

## 자주 묻는 질문

**matplotlib이 생성한 PDF를 편집할 수 있습니까?** 예, 해당 PDF를 만든 스크립트가 같은 프로젝트에 함께 있다면 가능합니다. `tavotto open figures/Fig1.pdf`를 실행하면 동일 프로젝트의 스크립트와 연결해 다시 실행하므로, 평면화된 이미지가 아니라 그림 자체를 편집할 수 있습니다. 프로젝트 폴더에 스크립트가 없는 PDF도 페이지에 배치해 정렬, 주석 추가, 내보내기를 할 수 있지만 그림 내부 편집은 지원되지 않습니다.

**Tavotto가 내 스크립트를 변경합니까?** 아니요. 편집 내용은 레이아웃에 오버라이드 형태로 저장되며, 스크립트를 다시 실행할 때 자동으로 재적용됩니다. **원본 파일에 반영**은 사용자가 명시적으로 실행해야 하는 동작이며 프로젝트별로 잠가 둘 수도 있습니다. 선택 사항인 AI 도우미가 스크립트를 수정할 수 있는 또 다른 경로이지만, 이 역시 사용자가 요청한 경우에만 동작하며 변경 계획을 먼저 보여 준 뒤 **적용**을 눌러야만 스크립트에 기록합니다.

**내 데이터가 외부로 업로드됩니까?** 아니요. 렌더링, 레이아웃 구성, 내보내기는 모두 사용자 컴퓨터에서 로컬로 실행됩니다. 검토 링크나 Tavotto Agent처럼 업로드가 필수인 기능을 직접 선택하지 않는 한, Tavotto는 그림, 스크립트, 프로젝트, 데이터를 업로드하지 않습니다. 외부 AI를 연결한 경우에도 요청은 해당 AI의 명령줄 도구 또는 API로 직접 전달될 뿐 다른 곳으로 전송되지 않습니다. 자세한 내용은 [개인정보 보호](#개인정보-보호)를 참고하십시오.

**Claude, Codex 또는 ChatGPT가 작성한 그림 스크립트도 사용할 수 있습니까?** 예. seaborn과 pandas 그래프를 포함한 모든 matplotlib 스크립트가 동작합니다. 에이전트로 그림을 그릴 때는 스크립트와 출력 파일을 같은 폴더에 두고 출력 형식을 벡터 PDF로 저장하는 것이 좋으며, 플러그인이 에이전트에게 이 구성을 안내합니다.

**Python을 별도로 설치해야 합니까?** 데스크톱 앱에는 자체 Python이 포함되어 있어 설치할 필요가 없습니다. PyPI로 설치하는 경우에는 Python 3.10~3.14가 필요합니다.

**R과 ggplot2도 지원합니까?** 실험적으로 지원합니다. 단일 패널 ggplot2 그림을 matplotlib 그림과 같은 레이아웃에 배치할 수 있으며, 제목, 축 범위 및 스케일, 색상, 막대, 점, 선, 오차 막대를 편집할 수 있습니다. 사용자 컴퓨터에 설치된 R을 **R로 실행** 기능이 자동으로 찾아 사용합니다. 세부 지원 범위는 [`docs/support-matrix.json`](docs/support-matrix.json)에 정리되어 있습니다.

**plotly나 Pillow로 만든 그림은 어떻게 됩니까?** matplotlib 객체가 아니므로 그림 내부 편집은 불가능합니다. Tavotto가 이를 명확히 안내하며, 원본 스크립트는 그대로 둔 채 연결된 AI에게 편집 가능한 matplotlib 버전의 새 스크립트를 작성하도록 요청할 수 있습니다.

## 개인정보 보호

렌더링, 레이아웃 합성 및 내보내기는 모두 로컬에서 처리됩니다. 검토 링크나 Tavotto Agent처럼 업로드가 필요한 기능을 직접 선택하지 않는 한, Tavotto는 그림, 스크립트, 프로젝트 또는 데이터를 외부로 업로드하지 않습니다.

Tavotto가 자체적으로 수행하는 네트워크 동작은 다음과 같습니다.
- 시작 시 업데이트를 확인하고 백그라운드에서 새 버전을 내려받습니다(시간대에 따라 GitHub Releases 또는 `dl.tavotto.cn` 사용).
- 저널 규격 카탈로그를 하루 최대 1회 동기화합니다.
- Pro가 활성화되어 있는 동안 하루 1회 라이선스를 갱신합니다(만료 후 30일이 지나면 중단됩니다).
- Codex가 연결되어 있을 때 Codex 플러그인을 업데이트합니다.
- 활성화된 검토 링크가 있을 때 새 검토 의견을 확인합니다.

익명 사용 통계는 **사용자가 동의하기 전까지 항상 꺼져 있으며**, 그림, 스크립트, 파일 경로 또는 텍스트를 절대 포함하지 않습니다. 진단 번들은 로컬에 저장되고 민감 정보가 마스킹되며, 사용자가 직접 확인한 경우에만 전송됩니다. 자세한 내용은 [docs/privacy.md](docs/privacy.md) 및 [이벤트 규약](docs/analytics/telemetry-events.md)을, Tavotto의 파일 저장 위치는 [docs/guide/files-and-data.md](docs/guide/files-and-data.md)를 참고하십시오.

Windows 설치 프로그램과 설치되는 모든 프로그램 파일은 유지 관리자의 Certum 코드 서명 인증서 또는 원래 게시자(Python, Microsoft)의 서명이 적용되어 있습니다. 자세한 내용은 [코드 서명 정책](docs/code-signing-policy.md)을 확인하십시오. 보안 취약점은 공개 이슈가 아닌 [비공개 보고](https://github.com/Tavotto/Tavotto/security/advisories/new)를 통해 제보해 주시기 바랍니다.

## 기여하기

이슈 제보와 풀 리퀘스트를 환영합니다. 변경 사항 검증 방법, 코드베이스가 유지하는 경계, 기여자 라이선스 동의서(CLA) 운영 방식은 [CONTRIBUTING.md](CONTRIBUTING.md)에 안내되어 있습니다. 첫 PR을 열면 CI가 [cla.tavotto.com](https://cla.tavotto.com)에서 GitHub 계정으로 온라인 서명하도록 안내합니다. 버그를 제보할 때는 **설정 → 도움말 및 진단 → 진단 정보 내보내기**를 사용하면 키와 개인 경로가 마스킹된 상태로 필요한 정보를 한 번에 수집할 수 있습니다. 데스크톱 앱에서는 GitHub 계정 없이도 **Help → Report an Issue**를 통해 개발자에게 직접 연락할 수 있습니다.

**기여자 안내: 소스에서 개발하기.** 이 절차는 Tavotto 자체를 수정하기 위한 것이며, 일반 설치가 실패했을 때의 대안이 아닙니다(인터페이스 빌드에는 node와 pnpm이 필요합니다).

```sh
git clone https://github.com/Tavotto/Tavotto.git && cd Tavotto
python -m venv .venv && .venv/bin/pip install -e ".[worker,dev]"
.venv/bin/python scripts/fetch_fonts.py   # 승인된 글꼴 내려받기 (git에 미포함)
python scripts/build_frontend.py
.venv/bin/tavotto
```

## Tavotto 기반 프로젝트

아래 프로젝트들은 Tavotto의 오픈소스 코드를 바탕으로 구축되었으며, 각 프로젝트의 저자가 독자적으로 유지 관리합니다(Tavotto 공식 프로젝트가 아닙니다). 목록에 프로젝트를 추가하려면 풀 리퀘스트를 열어 주십시오.

| 프로젝트 | 설명 |
| --- | --- |
| [omicverse/tavotto-omicos](https://github.com/omicverse/tavotto-omicos) | Tavotto를 기반으로 수정된 OmicOS의 Figure Studio 런타임 |
| [eveque-dev/fig-weave](https://github.com/eveque-dev/fig-weave) | Python 및 R용 과학 그림 편집 도구 |
| [hongzhongDaLv/r-tavotto-web](https://github.com/hongzhongDaLv/r-tavotto-web) | WebR을 통해 브라우저에서 R을 실행하는 ggplot2 편집기 |
| [pawafa666-eng/plot-workbench](https://github.com/pawafa666-eng/plot-workbench) | 템플릿과 Excel/CSV 가져오기를 지원하는 Windows 로컬 연구 그래프 워크벤치 |
| [ljpyztd-cyber/BatFig-Public](https://github.com/ljpyztd-cyber/BatFig-Public) | 배터리 및 소재 연구를 위한 로컬 Matplotlib 그림 편집기 |
| [w1-23/WORKBENCH](https://github.com/w1-23/WORKBENCH) | Tavotto의 편집 모듈을 재사용하는 독립형 그림 워크벤치 |

코드를 기여해 주신 모든 분, 특히 연산형 SVG 차트에 기여해 주신 [kingside33](https://github.com/kingside33)님과 이슈를 제보해 주신 모든 사용자분께 감사드립니다.

## 프로젝트 후원

Tavotto는 1인이 유지 관리하는 무료 오픈소스 프로젝트입니다. 작업 시간을 아끼는 데 도움이 되었다면 **Ko-fi**(일회성 또는 월간)나 **아이파뎬(afdian)**(Alipay / WeChat Pay 지원)을 통해 개발을 후원하실 수 있습니다. 후원은 전적으로 자발적이며 별도의 기능을 잠금 해제하지 않습니다. 후원금 사용처와 후원자 명단은 [tavotto.com/support](https://www.tavotto.com/support/)에서 확인할 수 있습니다.

<p>
  <a href="https://ko-fi.com/tavotto"><img alt="Ko-fi에서 Tavotto 후원하기" src="https://img.shields.io/badge/Support%20on%20Ko--fi-FF5E5B?style=for-the-badge&logo=kofi&logoColor=white"></a>
  <a href="https://afdian.com/a/Tavotto"><img alt="아이파뎬에서 Tavotto 후원하기" src="https://img.shields.io/badge/%E5%9C%A8%E7%88%B1%E5%8F%91%E7%94%B5%E6%94%AF%E6%8C%81-946CE6?style=for-the-badge"></a>
</p>

### 스폰서

[Ko-fi](https://ko-fi.com/tavotto/tiers)의 월 $50 **Sponsor** 등급(또는 [아이파뎬(afdian)](https://afdian.com/a/tavotto)의 赞助人 플랜) 후원자분들은 후원 기간 동안 아바타가 이곳에 표시됩니다. 이미지는 자동으로 업데이트됩니다.

<a href="https://www.tavotto.com/support/"><img src="https://www.tavotto.com/api/supporters/sponsors" alt="Tavotto 스폰서" width="720"></a>

## 라이선스

[AGPL-3.0-only](LICENSE).

Tavotto를 사용하거나 수정하고 연구실 내부에서 운영하는 것은 모두 자유로우며, **Tavotto로 제작한 그림과 PDF는 전적으로 사용자의 소유**입니다. 라이선스는 사용자의 결과물에 영향을 미치지 않습니다. 의무 사항은 배포 시에 적용됩니다. 수정한 Tavotto를 타인에게 배포하거나 타인이 이용할 수 있는 네트워크 서비스로 운영하는 경우, 해당 사용자들에게 대응하는 소스 코드를 제공해야 합니다.

### 기여

기여는 Tavotto 기여자 라이선스 동의서(CLA)에 따라 수락됩니다. 이에 따라 **기여자는 본인 기여분에 대한 저작권을 유지**하면서, 프로젝트가 해당 기여분을 커뮤니티 라이선스 및(해당되는 경우) 별도의 상업적 조건에 따라 배포할 수 있도록 허가하게 됩니다. Tavotto 저작권자는 별도로 라이선스된 버전을 제공할 수 있습니다.

첫 풀 리퀘스트를 열면 CI가 [cla.tavotto.com](https://cla.tavotto.com)에서 GitHub 계정으로 개인 CLA에 온라인 서명하도록 안내합니다. 동의서는 권리자의 연서가 완료된 시점에 효력이 발생합니다. 기업 기여를 포함한 자세한 내용은 [CONTRIBUTING.md](CONTRIBUTING.md)와 [docs/legal/](docs/legal/)을 참고하십시오.

### 상표

**Tavotto™**는 Tavotto 프로젝트의 미등록 상표입니다. 오픈소스 저작권 라이선스는 상표 라이선스가 아닙니다. 포크(fork)는 환영하며 Tavotto를 기반으로 한다는 사실을 밝힐 수 있으나, 공식 릴리스인 것처럼 표시해서는 안 됩니다. 자세한 내용은 [TRADEMARKS.md](TRADEMARKS.md)를 참고하십시오.

---

다음 그림 작업에서 Tavotto가 오후 한나절을 아껴 주었다면, 이 저장소에 Star를 눌러 응원해 주시기 바랍니다.
