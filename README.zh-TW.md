<h1 align="center">Tavotto：將 AI 繪製的研究圖表精修至投稿水準</h1>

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
  <b>繁體中文</b> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ja-JP.md">日本語</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ko-KR.md">한국어</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.de-DE.md">Deutsch</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.es-ES.md">Español</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.fr-FR.md">Français</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.it-IT.md">Italiano</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.pt-BR.md">Português (Brasil)</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ru-RU.md">Русский</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/hero-window.png" width="100%"
       alt="macOS 上的 Tavotto 桌面版視窗：版面已儲存至專案，已選取子圖 (a)，右側屬性欄顯示其位置、尺寸與縮放比例。">
</p>

**AI 繪製了您的研究圖表，Tavotto™ 將其精修至可直接投稿。** Tavotto 是一款免費、開源的學術圖表精修與排版工具。您可以開啟由 AI 助理或個人指令碼繪製的圖表（支援 matplotlib，並實驗性支援 ggplot2），或是直接由資料檔案製圖，並在畫布上調整標題、圖例、曲線與整頁版面。原始指令碼維持原狀，所有修改皆儲存於專案資料夾中；匯出之前，系統會依據出版規範（字級下限、欄寬、dpi）進行檢查。

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/demo.gif" width="100%"
       alt="圖內編輯操作示範：連按兩下圖 (a) 進入圖內，選取圖例並拖曳至新位置，再將字體大小從 8 pt 調高至 10 pt，圖表隨即重繪。">
</p>

## 下載

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS.dmg"><img alt="下載 macOS Apple Silicon 版" src="https://img.shields.io/badge/macOS-Apple%20Silicon-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS-Intel.dmg"><img alt="下載 macOS Intel 版" src="https://img.shields.io/badge/macOS-Intel-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-Windows-Setup.exe"><img alt="下載 Windows x64 版" src="https://img.shields.io/badge/Windows-x64-2868b7?style=for-the-badge&logo=windows&logoColor=white&labelColor=1b1b18"></a>
  <br>
  <a href="#使用-pip-安裝linux-與伺服器"><img alt="從 PyPI 安裝" src="https://img.shields.io/badge/PyPI-pipx%20install-2868b7?style=for-the-badge&logo=pypi&logoColor=white&labelColor=1b1b18"></a>
  <a href="#在-codex-中使用-tavotto外掛"><img alt="安裝 Codex 外掛" src="https://img.shields.io/badge/Codex-plugin-2868b7?style=for-the-badge&logo=openai&logoColor=white&labelColor=1b1b18"></a>
  <a href="docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta"><img alt="安裝 Claude Code 外掛" src="https://img.shields.io/badge/Claude%20Code-plugin%20(Beta)-2868b7?style=for-the-badge&logo=claude&logoColor=white&labelColor=1b1b18"></a>
</p>

<p align="center"><sub>系統需求：Apple Silicon 需 <b>macOS 14+</b>，Intel 需 <b>macOS 15+</b>，或 Windows x64（Windows on ARM 未建置且未經驗證）。Linux 可透過 PyPI 安裝執行（Beta）。支援範圍以唯一權威清單 <a href="docs/support-matrix.json"><code>docs/support-matrix.json</code></a> 為準。</sub></p>

## 核心功能

### 從資料檔案出發

透過**從資料製圖**選取 CSV、TSV 或 Excel 檔案後，Tavotto 會於大型預覽區提供數種繪圖方案。預覽下方會標明成圖依據（分組、數值、略過的資料列及原因），一旁的精簡清單僅詢問需要您確認的細節（例如誤差線代表 SD、SEM 或 95% CI）。在您按下**建立可編輯的圖**之前，不會產生任何圖表。連線至 AI 後（啟用 Pro 後預設採用 Tavotto Agent），開啟資料檔案時會自動執行**理解資料**，將資料表名稱、欄位名稱與統計摘要傳送給該 AI；當表頭不夠明確時，可能會傳送數列包含實際數值的原始資料。**使用 AI 整理資料**則會傳送檔案內容以整理成表格，並於選取模擬軌跡、結構或記錄檔時自動啟動。各項功能所傳送的內容與關閉方式，請參閱 [docs/privacy.md](docs/privacy.md)。

**圖庫**先展示各種圖的樣子與範例資料，選中一種，再換成您自己的資料。除長條、折線、散佈、箱形等常用圖外，還可以繪製森林圖、火山圖、Bland-Altman 圖、分峰擬合圖、桑基圖、雷達圖、SHAP 蜂群圖、山脊圖等專業圖。您也可以加入一張論文圖，讓 Tavotto 以相同的圖形與配色繪製您的資料；這張參考圖只會傳送給您連接的 AI，原圖的數值與顯著性標記不會照抄。

### 進入圖表內部編輯

連按兩下任一子圖，Tavotto 會執行一次您的指令碼，並將該 matplotlib `Figure` 物件保留在記憶體中。從左側元素樹或直接在畫布上選取標題、刻度、曲線、圖例或箭頭，即可調整尺寸、顏色、虛線樣式或位置；拖曳時畫面會即時跟隨游標移動，放開滑鼠後 matplotlib 才會重繪一次。[可編輯項目參考](docs/guide/editing-reference.md)。

比較各組的圖可以標註顯著性：選擇兩組並填寫 P 值，圖上即畫出括號與星號。P 值由您填寫，Tavotto 不做統計檢定。

![在圖 (a) 內部編輯：左側為元素樹，中央顯示頁面並選取標題，右側屬性欄顯示其內容、字型、字體大小與顏色。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/canvas-edit.png)

### 將多張圖表編排於同一頁面

以公釐（mm）為單位，依指令碼原本繪製的實際尺寸將多張子圖置於頁面上，並可進行吸附對齊、編排為列與格線、加上 (a)(b)(c) 標號，以及在圖上疊加箭頭、比例尺與局部放大框。針對示意圖繪製與細節修飾，畫布亦內建鋼筆與鉛筆工具、錨點編輯、路徑管理員、漸層與剪裁遮色片；所有於畫布繪製的內容匯出為 PDF、SVG、EPS 與 PNG 時皆與畫布所見完全一致。

![畫布介面：子圖 (a)、(b) 與 (c) 排列於 150 × 125 mm 的頁面上，已選取 (a)，右側以公釐顯示其 X、Y、寬度與高度。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/layout.png)

### 投稿前檢查與匯出

匯出功能可輸出保留真正向量文字的 PDF，以及 PNG、TIFF 與 SVG（PNG 與 TIFF 支援 300 至 1200 dpi；單獨匯出附有指令碼的圖表時亦支援 EPS）。與此同時，系統會依圖表的**最終實體尺寸**對照出版規範進行檢查，偵測字級低於下限、欄寬不符與低解析度點陣圖等問題。檢查結果分為「必須修正」、「建議複查」、「無法驗證」與「建議」四類，絕不會鎖住**匯出**按鈕；任何尚未處理的項目都會記錄在隨圖輸出的投稿前檢查報告中。整頁匯出的 PDF 則會為每張子圖附加書籤與獨立圖層。[格式、等級與規範說明](docs/guide/export-and-preflight.md)。

透過**分享以供審閱**可將單張圖表或整份版面轉為網址連結，共同作者無須安裝任何軟體，即可於瀏覽器中針對個別元素留下意見。所有意見都會回傳至**審閱**頁籤，讓助理直接彙整為變更計畫。

![匯出對話方塊：可選擇整頁或各圖分別匯出、輸出 PDF 與 600 dpi 的 PNG，並顯示依「一般可讀性」檢查所得的 1 項建議。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/preflight.png)

### 請 AI 協助修改圖表，先審視變更計畫再套用

向助理描述修改需求（例如「將圖例移至左上角，字體改為 7 pt」）。助理會先回傳一份**變更計畫**，呈現修改後的預覽圖與具體異動清單，讓您對照前後差異、逐項取消勾選，並以單一步驟套用且可一鍵復原。若需求涉及修改指令碼，助理會先於私有複本上作業，直到您按下**套用**並自動保存兩份備份後，才會寫入原始指令碼。您可連結 ChatGPT 訂閱（**Continue with ChatGPT**）或 Claude 訂閱，或填入 DeepSeek、Kimi、智譜 GLM、MiniMax、阿里雲百煉、OpenAI、Anthropic 等服務的 API 金鑰，以及任何相容的自訂端點；啟用 [Pro](#pro) 後，即可直接使用內建的 Tavotto Agent 而無須自備金鑰。除了您明確執行的寫回操作外，這是唯一會更動原始指令碼的路徑，且必須由您主動發起。

助理的回答可以直接點選、調整，圖上隨即顯示效果。

![設定中的改圖助理頁面：最上方為 Pro 會員專屬的 Tavotto Agent，下方依序列出 OpenAI、Claude、MiniMax、Z.AI 等供應商，每一列皆附有「連結」按鈕。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/connect-ai.png)

### 讓 Codex 或 Claude Code 直接編排您的版面

透過外掛或**設定 → 改圖助理 → AI 編輯器**完成連結後，代理程式即可協助排列多張子圖，統一調整版面上箭頭、文字與形狀的樣式與對齊方式，並依據實際資料座標加上箭頭、標籤與顯著性括號。每一批操作在儲存前皆會經過檢查（確保未超出頁面邊界、未遮蔽資料或文字，且符合期刊字級與線寬規範），並以單一可復原步驟即時呈現在您開啟的版面中。[各助理設定方式](docs/guide/ai-hosts.md)。

### 在指令碼原本的執行環境中開啟

Tavotto 會自動偵測撰寫指令碼時所用的 conda、venv 或系統 Python 環境並於其中執行。若缺少任何套件會明確列出名稱，且絕不會修改您的既有環境。在終端機中，執行 `tavotto run -- python figure.py` 即可接手您平時以指令產生的圖表（[Beta](docs/compatibility/tavotto-run.md)）。

![執行已連結的指令碼後：素材庫中 fig1_kinetics.py 顯示已產生 1 張圖，產出的圖表於獨立畫布開啟，右側顯示目前尺寸與原始尺寸。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/run-script.png)

### 版面隨專案保存，隨時回到任一歷史版本

編輯過程中版面會持續儲存於專案資料夾內，移動或複製整個資料夾時，版面設定也會一併帶走。**時間軸**會在您暫停編輯後自動留下節點（最多每兩分鐘一次），並於匯出、寫回、開啟與關閉專案時自動記錄；按下 ⌘S（Ctrl+S）即可為目前版本命名。您可以將任一歷史節點與目前畫布進行比對並還原，還原前的狀態也會自動保留。

時間軸的**修改**檢視列出目前圖的每處修改及其前後數值，任意一處都可以單獨復原，其餘修改保持不變。

![右側欄的「時間軸」頁籤，列出「Three panels」與「Bottom row 52 mm」兩個已命名版本，下方為一筆自動儲存版本。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/timeline.png)

### 介面支援十一種語言

English、简体中文、繁體中文、日本語、한국어、Deutsch、Español、Français、Italiano、Português (Brasil)、Русский。首次開啟時跟隨系統語言，之後可在**設定 → 一般 → 語言**中切換。

## 為什麼選擇 Tavotto

|  | 修改指令碼再重新執行 | 匯入向量繪圖軟體收尾 | Tavotto |
|---|---|---|---|
| 將圖例移動 3 mm | 改數值、執行、檢視、反覆微調 | 直接拖曳 | 直接拖曳 |
| 理解選取物件是圖例而非純路徑 | 僅存在程式碼中 | 無法辨識 | 支援：標題、圖例、刻度、資料系列、色條 |
| 資料更新後保留先前的修改 | 保留 | 遺失，手工排版須重做 | 保留，於重新執行時自動重新套用至新產生的圖表 |
| 以公釐編排多張子圖版面 | 須以程式碼手寫定位 | 支援 | 支援 |
| 匯出前依期刊規範檢查 | 無 | 無 | 有 |

專業向量繪圖軟體仍擁有更完整的插畫繪製工具，但它無法理解您點選的物件是一個圖例，也會讓圖表與繪製它的程式碼就此脫鉤。

## Pro

目前所有免費功能將永久維持免費。Pro 在此基礎上增加新功能：

| 功能 | 說明 |
| --- | --- |
| **Tavotto Agent** | 內建 AI 並附帶額度，無須自備 API 金鑰 |
| **自動排版** | 單一步驟排好整頁的多張圖，或單圖內的多個子圖 |
| **樣式筆刷**（1.1 新增） | 儲存一張圖的顏色、線條與字型，點一下即可套用到其他圖或整份版面 |
| **機理圖繪製**（1.1 新增，超前體驗） | 寫下主題，畫出整張可編輯的向量機理圖；使用您自己的 AI 訂閱 |
| **投稿檢查** | 依期刊作者須知檢查每張圖，調整明文規定的項目，並儲存待投稿檔案與檢查報告；期刊只接受 CMYK 時可直接存成 CMYK |
| **附註修改** | 在變更計畫的預覽圖上加入附註，繼續調整 |
| **外部審閱** | 每日可建立 20 個審閱連結（免費版為 1 個） |

授權方案（含買斷制）詳見 [tavotto.com/premium](https://www.tavotto.com/premium/)。在您啟用授權碼之前，Tavotto 不會發出任何授權連線請求。

## 快速開始

### 桌面版三步驟上手

1. **安裝應用程式。** 點選上方按鈕下載並開啟 `.dmg` 或執行 `.exe`。安裝程式已內建 Python 以及 numpy、matplotlib、pandas、scipy、seaborn 與 Pillow，無須自行安裝 Python。下載容量約為 macOS 230 MB（Intel 版為 240 MB）、Windows 200 MB。
2. **開啟圖表或資料。** 將 matplotlib 指令碼（`.py`）拖曳至視窗中、開啟存放繪圖指令碼的資料夾，或透過**從資料製圖**選擇資料檔案。內建的簡短導覽會直接在實際工作區中以範例副本帶您走完從資料到匯出的完整流程。
3. **編輯並匯出。** 連按兩下子圖即可進入圖內編輯，於頁面上排列各子圖後按**匯出**。在寫出任何檔案前，系統會先執行投稿前檢查。

Windows 安裝程式及其安裝的所有程式檔案皆已加上數位簽章。在簽章信譽累積期間，首次執行時 SmartScreen 仍可能顯示提示：請選擇「其他資訊 → 仍要執行」，或先比對發行頁面的 `SHA256SUMS.txt` 驗證下載檔案。詳情請見[安裝進階說明](docs/guide/install-advanced.md)。

### 搭配 AI 程式設計助理使用

安裝桌面版後，開啟**設定 → 改圖助理 → AI 編輯器**，在您使用的編輯器那一列按下**連結**。

| 助理 | 已安裝桌面版 | 未安裝桌面版 |
| --- | --- | --- |
| Codex | 連結 | [Codex 外掛](#在-codex-中使用-tavotto外掛) |
| Claude Code、WorkBuddy | 連結 | [外掛（Beta）](docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta) |
| Cursor、VS Code、Trae、ZCode、Claude Desktop | 連結 | [設定檔產生器（實驗性）](docs/guide/ai-hosts.md#using-tavotto-from-other-ai-editors-and-clients-experimental) |
| DeepSeek Harness、MiniMax Code | 尚未支援 | [Bundle（Beta）或設定檔產生器](docs/guide/ai-hosts.md#using-tavotto-with-deepseek-harness-beta) |

### 使用 pip 安裝（Linux 與伺服器）

```sh
pipx install "tavotto[worker]"
tavotto
```

瀏覽器會自動開啟 `http://127.0.0.1:5089`。此方式需要 Python 3.10 以上版本；若本機 Python 版本較舊，可使用 `uv tool install --python 3.12 "tavotto[worker]"` 自動取得合適版本。執行 `tavotto --figures <dir>` 可直接開啟指定圖表資料夾。更多用法（uv、透過 SSH 連線至遠端伺服器、沿用您既有的 Python 環境）請見[安裝進階說明](docs/guide/install-advanced.md)。

若於中國大陸連線至 PyPI 下載停滯，請改用鏡像站安裝：

```sh
pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/
```

## 在 AI 程式設計助理中安裝

以下為不使用桌面版「連結」按鈕時的 Codex 安裝方式。其餘助理以及指令以外的詳細設定，請參閱[完整參考指南](docs/guide/ai-hosts.md)。

### 在 Codex 中使用 Tavotto（外掛）

若您只想在 Tavotto 內使用 AI 功能，無須閱讀本節：直接在應用程式中開啟**設定 → 改圖助理**即可。

> **一般使用者請勿複製（clone）或建置此儲存庫。** 從原始碼安裝僅供參與開發 Tavotto 本身的貢獻者使用。

| 使用情境 | 需要安裝的元件 |
| --- | --- |
| 由 Codex 繪製圖表，再於 Tavotto 桌面版視窗中持續拖曳微調 | Tavotto 桌面版 + Codex 外掛（無須 Python 引擎） |
| 直接在 Codex 內呼叫 Tavotto 的畫布、投稿前檢查、編輯與匯出工具 | Codex 外掛 + Tavotto Python 引擎 |
| 修改 Tavotto 原始碼 | 請見下方「貢獻者：從原始碼開發」 |

#### 完整 Codex 整合安裝

請於終端機依序執行下列指令：

```sh
codex plugin marketplace add Tavotto/Tavotto --sparse .agents/plugins
codex plugin add tavotto@tavotto
pipx install "tavotto[worker]"
```

若於中國大陸執行 `pipx` 指令停滯，請改執行 `pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/`。

完成後，請**關閉目前的 Codex 工作階段並開啟新的工作階段**。外掛的技能（skill）與 MCP 工具不會在已開啟的工作階段中熱重載。若您是透過 `pip` 或 `pipx` 安裝引擎，執行 `tavotto codex install` 即可代為完成上述兩項 `codex plugin` 步驟並略過已正常運作的項目；`tavotto codex doctor` 則僅執行診斷。

<details>
<summary><b>Windows：外掛已啟用但無工具，或僅安裝 Codex Desktop（無 Git，<code>PATH</code> 中無 <code>codex</code>）</b></summary>

若外掛顯示已啟用卻未出現任何工具，請執行 `tavotto codex install`。若您僅安裝了 Codex Desktop，可略過上述兩條 `codex plugin` 指令，改由 Tavotto 自動處理。它會自動尋得內建於 `%LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe` 的 CLI；當 Codex 無法執行 `git` 時，會自動下載外掛發行分支的 zip 壓縮檔，並逐一比對建置清單驗證所有檔案：

```powershell
pipx install "tavotto[worker]"
tavotto codex install
```

若未安裝 Python 引擎，可於 PowerShell 中手動執行相同步驟：

```powershell
$codex = (Get-ChildItem "$env:LOCALAPPDATA\OpenAI\Codex\bin\*\codex.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
$dir = "$env:LOCALAPPDATA\Tavotto\codex-marketplace"
Invoke-WebRequest https://github.com/Tavotto/Tavotto/archive/refs/heads/plugin-stable.zip -OutFile "$env:TEMP\tavotto-plugin-stable.zip"
Expand-Archive "$env:TEMP\tavotto-plugin-stable.zip" $dir -Force
& $codex plugin marketplace add "$dir\Tavotto-plugin-stable"
& $codex plugin add tavotto@tavotto
```

本機市集沒有 `codex plugin marketplace upgrade` 指令：如需升級，請執行 `tavotto codex upgrade`，或刪除 `$dir\Tavotto-plugin-stable` 後重新下載。成因與排除方式請見[完整參考指南](docs/guide/ai-hosts.md)與 [`codex-plugin/README.md`](codex-plugin/README.md)。

</details>

在新的工作階段中，您可以直接指示：

> 請使用 Tavotto 繪製這張圖。先執行 Tavotto 健康檢查，確認正常後再繪圖，完成後於 Tavotto 中開啟結果。不要重新安裝或升級任何已正常運作的元件。

外掛安裝於本機 `~/.codex` 設定目錄中，因此僅在會讀取本機外掛的 Codex 介面中載入：包含 Codex CLI 與 Codex 桌面應用程式。不讀取本機外掛的介面（例如雲端託管工作階段，或忽略 `~/.codex/plugins` 的 IDE 整合環境）將不會顯示 Tavotto 工具；請先在終端機的 `codex` 工作階段中確認。

#### 僅交接至桌面版收尾

安裝桌面版加上外掛（僅須執行上方兩條 `codex plugin` 指令，無須執行 `pipx` 那一行）。當您請 Codex「在 Tavotto 中開啟」時，外掛技能會透過內建的交接指令碼自動找到桌面版內的 CLI 並完成開啟：

```sh
python3 <plugin-dir>/skills/tavotto-figure/scripts/handoff.py path/to/figure.py
```

採用此方式時，請勿讓 Codex 直接執行裸指令 `tavotto open`：桌面版安裝程式刻意不更動系統 `PATH`，該指令僅在透過 PyPI 安裝後才存在。請將指令碼與輸出檔案置於同一資料夾，並優先輸出向量 PDF。

#### 讓 Codex 代為安裝

將以下完整訊息傳送給 Codex：

> 請嚴格依照 README 的「在 Codex 中使用 Tavotto（外掛）」（Using Tavotto in Codex (plugin)）一節執行一般使用者安裝。請勿複製（clone）或建置原始碼，也不要執行 pnpm、npm、cargo、Tauri、測試或 editable install。僅安裝 Codex 外掛與所需的 Tavotto 引擎，接著執行健康檢查；當需要開啟新工作階段時請明確告知並停止。

## 常見問題

**可以直接編輯 matplotlib 產生的 PDF 嗎？** 可以，只要繪製該圖的指令碼位於同一專案中：執行 `tavotto open figures/Fig1.pdf` 會自動對應同專案內的指令碼並重新執行，讓您直接編輯圖表本身，而非扁平化的靜態影像。若專案資料夾中找不到對應指令碼，該 PDF 仍可置入版面進行排列、標註與匯出，但無法進入圖內編輯。

**Tavotto 會改動我的原始指令碼嗎？** 不會。所有修改均以覆寫規則的形式儲存在版面中，並於重新執行時自動重新套用。**寫回原始檔案**屬於明確的手動操作，且可依專案鎖定停用。選用的 AI 助理是另一條可能改動指令碼的路徑，且僅在您主動要求時才會觸發：系統會先呈現變更計畫，待您按下**套用**後才會寫入指令碼。

**我的資料會被上傳嗎？** 不會。算繪、排版與匯出均於這部電腦上完成。除非您主動使用需要連線的功能（例如審閱連結或 Tavotto Agent），否則 Tavotto 絕不會上傳您的圖表、指令碼、專案或資料。若您連結外部 AI 服務，請求只會透過其命令列工具或直接傳送至該服務的 API，不會流向其他地方。詳情請參閱[隱私權](#隱私權)。

**支援 Claude、Codex 或 ChatGPT 撰寫的繪圖指令碼嗎？** 支援。任何 matplotlib 指令碼皆適用，包含以 seaborn 與 pandas 繪製的圖表。交由 AI 代理程式製圖時，請將指令碼與輸出檔案放在同一個資料夾，並將輸出儲存為向量 PDF；外掛會引導代理程式遵循這項慣例。

**需要自行安裝 Python 嗎？** 桌面版不需要，安裝程式已內建完整環境。若從 PyPI 安裝，則需 Python 3.10 至 3.14。

**支援 R 與 ggplot2 嗎？** 目前提供實驗性支援。單一面板的 ggplot2 圖表可與 matplotlib 圖表共同編排於同一版面，並可編輯標題、座標軸範圍與刻度尺度、顏色、長條、資料點、線條與誤差線。此功能會呼叫您本機既有的 R 安裝環境，由**以 R 執行**自動偵測。詳細支援範圍請見 [`docs/support-matrix.json`](docs/support-matrix.json)。

**plotly 或 Pillow 繪製的圖表呢？** 它們並非 matplotlib 物件，因此無法進入圖內編輯。Tavotto 會明確提示此情況，並可請您連結的 AI 另行撰寫一份可編輯的 matplotlib 版本新指令碼，同時保持原檔案不動。

## 隱私權

算繪、版面編排與匯出皆於這部電腦上執行；除非您主動選用需要上傳的功能（例如審閱連結或 Tavotto Agent），否則 Tavotto 絕不會上傳您的圖表、指令碼、專案或資料。

Tavotto 會自動執行的網路作業僅限於：
- 啟動時檢查更新並於背景下載新版（依時區從 GitHub Releases 或 `dl.tavotto.cn` 下載）；
- 每日至多同步一次期刊規範目錄；
- 啟用 Pro 期間每日更新一次授權狀態（於到期後 30 天停止）；
- 已連結 Codex 時自動更新 Codex 外掛；
- 存在有效審閱連結時，檢查是否有新的審閱意見。

匿名使用統計在您明確同意前**一律保持關閉**，且絕不包含圖表、指令碼、檔案路徑或文字內容。診斷資訊會先儲存於本機並去除敏感資訊，僅在您確認後才會傳送。詳情請參閱 [docs/privacy.md](docs/privacy.md) 與[事件契約](docs/analytics/telemetry-events.md)。Tavotto 檔案存放位置請見 [docs/guide/files-and-data.md](docs/guide/files-and-data.md)。

Windows 安裝程式及其安裝的所有程式檔案皆已加上程式碼簽章，由維護者的 Certum 程式碼簽章憑證或原始發行商（Python、Microsoft）簽署；詳情請見[程式碼簽章政策](docs/code-signing-policy.md)。若發現資安問題，請透過[私密回報管道](https://github.com/Tavotto/Tavotto/security/advisories/new)通報，切勿建立公開 issue。

## 參與貢獻

歡迎提出 issue 與 pull request。變更驗證方式、程式碼庫維護的架構邊界，以及貢獻者授權協議（CLA）運作說明皆詳載於 [CONTRIBUTING.md](CONTRIBUTING.md)。當您首次建立 PR 時，CI 會引導您前往 [cla.tavotto.com](https://cla.tavotto.com) 使用 GitHub 帳號線上簽署。回報錯誤時，透過**設定 → 說明與診斷 → 匯出診斷資訊**即可一次收集常見排查資料（已自動去除金鑰與個人路徑）。在桌面版中，也可經由**Help → Report an Issue**直接聯繫作者，無須 GitHub 帳號。

**貢獻者：從原始碼開發。** 此流程僅供修改 Tavotto 本身，絕非一般安裝失敗時的替代方案（建置前端介面需要 node 與 pnpm）：

```sh
git clone https://github.com/Tavotto/Tavotto.git && cd Tavotto
python -m venv .venv && .venv/bin/pip install -e ".[worker,dev]"
.venv/bin/python scripts/fetch_fonts.py   # 取得核准字型（未納入 git）
python scripts/build_frontend.py
.venv/bin/tavotto
```

## 基於 Tavotto 的專案

以下專案皆基於 Tavotto 的開源程式碼打造，由各自作者獨立維護，並非 Tavotto 官方專案。若希望收錄您的專案，歡迎提交 pull request。

| 專案 | 說明 |
| --- | --- |
| [omicverse/tavotto-omicos](https://github.com/omicverse/tavotto-omicos) | OmicOS 的 Figure Studio 執行環境，基於 Tavotto 修改而成 |
| [eveque-dev/fig-weave](https://github.com/eveque-dev/fig-weave) | 適用於 Python 與 R 的學術圖表編輯工具 |
| [hongzhongDaLv/r-tavotto-web](https://github.com/hongzhongDaLv/r-tavotto-web) | 透過 WebR 在瀏覽器中執行 R 的 ggplot2 編輯器 |
| [pawafa666-eng/plot-workbench](https://github.com/pawafa666-eng/plot-workbench) | 具備範本與 Excel/CSV 匯入功能的 Windows 本機研究繪圖工作台 |
| [ljpyztd-cyber/BatFig-Public](https://github.com/ljpyztd-cyber/BatFig-Public) | 專為電池與材料研究打造的本機 Matplotlib 圖表編輯器 |
| [w1-23/WORKBENCH](https://github.com/w1-23/WORKBENCH) | 重用 Tavotto 編輯模組的獨立圖表工作台 |

同時誠摯感謝所有貢獻程式碼的夥伴，特別是打造運算式 SVG 圖表的 [kingside33](https://github.com/kingside33)，以及每一位協助回報問題的使用者。

## 贊助本專案

Tavotto 免費開源，目前由單一維護者獨立維護。如果它替您省下寶貴時間，歡迎透過 **Ko-fi** 單次或按月贊助，或於**愛發電**（afdian）使用支付寶／微信支付支持持續開發。贊助完全出於自願，不會解鎖任何專屬功能；資金用途與支持者名錄請見 [tavotto.com/support](https://www.tavotto.com/support/)。

<p>
  <a href="https://ko-fi.com/tavotto"><img alt="在 Ko-fi 贊助 Tavotto" src="https://img.shields.io/badge/Support%20on%20Ko--fi-FF5E5B?style=for-the-badge&logo=kofi&logoColor=white"></a>
  <a href="https://afdian.com/a/Tavotto"><img alt="在愛發電贊助 Tavotto" src="https://img.shields.io/badge/%E5%9C%A8%E7%88%B1%E5%8F%91%E7%94%B5%E6%94%AF%E6%8C%81-946CE6?style=for-the-badge"></a>
</p>

### 贊助者

於 [Ko-fi](https://ko-fi.com/tavotto/tiers) 訂閱每月 $50 **Sponsor** 方案（或於[愛發電](https://afdian.com/a/tavotto)選擇「贊助人」方案）的支持者，在贊助期間其頭像將自動顯示於此。此圖片會自動更新。

<a href="https://www.tavotto.com/support/"><img src="https://www.tavotto.com/api/supporters/sponsors" alt="Tavotto 贊助者" width="720"></a>

## 授權條款

[AGPL-3.0-only](LICENSE)。

您可以不受限制地使用、修改 Tavotto 並於實驗室內部部署；**您使用 Tavotto 製作的圖表與 PDF 完全歸您所有**，授權條款不會及於您的作品。授權義務僅適用於散布行為：若您將修改後的 Tavotto 散布予他人，或將其架設為網路服務供他人使用，即須向這些使用者提供對應的原始碼。

### 貢獻條款

本專案依據《Tavotto 貢獻者授權協議（CLA）》接受貢獻：**您仍保有自身貢獻的著作權**，同時授權專案依社群授權條款以及（於適用情況下）另行約定的商業條款進行散布。Tavotto 著作權人得提供另行授權之版本。

當您首次提交 pull request 時，CI 會提示您前往 [cla.tavotto.com](https://cla.tavotto.com) 以 GitHub 帳號線上簽署個人 CLA；協議將於著作權人會簽後生效。企業貢獻等詳細規範請參閱 [CONTRIBUTING.md](CONTRIBUTING.md) 與 [docs/legal/](docs/legal/)。

### 商標聲明

**Tavotto™** 為 Tavotto 專案之未註冊商標。開源著作權授權並不等同於商標授權：我們歡迎分支（fork）並說明係基於 Tavotto 開發，但不得使其外觀或表述令人誤認為官方發行版本。詳情請見 [TRADEMARKS.md](TRADEMARKS.md)。

---

如果 Tavotto 在您繪製下一張圖表時省下了一整個下午，歡迎為這個儲存庫點顆 Star。
