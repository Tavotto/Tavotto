<h1 align="center">Tavotto：AI が描いた研究図を、そのまま論文投稿できる品質へ</h1>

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
  <b>日本語</b> ·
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
       alt="macOS 上の Tavotto デスクトップウィンドウ。レイアウトがプロジェクトに保存され、パネル (a) が選択された状態で、右側のプロパティ欄にその位置・サイズ・拡大率が表示されています。">
</p>

**AI が描いた研究図を、Tavotto™ が論文投稿レベルに仕上げます。** Tavotto は、科学論文向けの図表を仕上げるための無料・オープンソースツールです。AI アシスタントやご自身のスクリプトで作成した図（matplotlib に対応、ggplot2 は実験的対応）を開くか、データファイルから直接作図し、キャンバス上でタイトル、凡例、曲線、ページレイアウトを自由に調整できます。元のスクリプトには一切触れず、編集内容はプロジェクトフォルダー内に保存されます。エクスポート前には、出版プロファイル（最小フォントサイズ、カラム幅、dpi）に基づいた検証を行います。

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/demo.gif" width="100%"
       alt="図の内部編集のデモ：パネル (a) をダブルクリックして内部に入り、凡例を選択して別の位置へドラッグし、フォントサイズを 8 pt から 10 pt に上げると図が再描画されます。">
</p>

## ダウンロード

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS.dmg"><img alt="macOS（Apple Silicon）版をダウンロード" src="https://img.shields.io/badge/macOS-Apple%20Silicon-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS-Intel.dmg"><img alt="macOS（Intel）版をダウンロード" src="https://img.shields.io/badge/macOS-Intel-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-Windows-Setup.exe"><img alt="Windows（x64）版をダウンロード" src="https://img.shields.io/badge/Windows-x64-2868b7?style=for-the-badge&logo=windows&logoColor=white&labelColor=1b1b18"></a>
  <br>
  <a href="#pip-および-linux-サーバーでのインストール"><img alt="PyPI からインストール" src="https://img.shields.io/badge/PyPI-pipx%20install-2868b7?style=for-the-badge&logo=pypi&logoColor=white&labelColor=1b1b18"></a>
  <a href="#codex-プラグインとして-tavotto-を使う"><img alt="Codex プラグインをインストール" src="https://img.shields.io/badge/Codex-plugin-2868b7?style=for-the-badge&logo=openai&logoColor=white&labelColor=1b1b18"></a>
  <a href="docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta"><img alt="Claude Code プラグインをインストール" src="https://img.shields.io/badge/Claude%20Code-plugin%20(Beta)-2868b7?style=for-the-badge&logo=claude&logoColor=white&labelColor=1b1b18"></a>
</p>

<p align="center"><sub>動作要件：Apple Silicon では <b>macOS 14</b> 以降、Intel では <b>macOS 15</b> 以降、または Windows x64（Windows on ARM はビルドも検証も行っていません）。Linux は PyPI 経由で動作します（Beta）。サポート対象は <a href="docs/support-matrix.json"><code>docs/support-matrix.json</code></a> にて一元管理しています。</sub></p>

## 主な機能

### データファイルから作図を始める

**「データから作図」**で CSV、TSV、または Excel ファイルを選択すると、大きなプレビュー上に複数の作図候補が表示されます。プレビューの下部には作図の根拠（グループ分け、数値、除外された行とその理由）が明示され、確認が必要な項目（エラーバーが SD・SEM・95% CI のいずれかなど）だけが簡潔なリストで提示されます。**「編集可能な図を作成」**を押すまで図は生成されません。AI を連携している場合（Pro では既定で Tavotto Agent を使用）、データファイルを開いた際に**「データを理解」**が実行され、テーブル名・列名・統計要約がその AI に送信されます（ヘッダーが不明瞭な場合は、実データ値を含む先頭数行を送信することがあります）。**「AI でデータを整形」**はファイル内容を送信して表形式へ整える機能で、シミュレーション軌跡・構造・ログファイルを開いた際に自動起動します。各機能が送信するデータと無効化手順については、[docs/privacy.md](docs/privacy.md) をご覧ください。

**ギャラリー**では、各種グラフの見た目とサンプルデータを確認し、選んだグラフをご自身のデータに差し替えられます。棒・折れ線・散布図・箱ひげ図などに加え、フォレストプロット、ボルケーノプロット、Bland-Altman プロット、ピークフィッティング、サンキー図、レーダーチャート、SHAP ビースウォーム、リッジラインなどの専門的なグラフにも対応します。論文の図を追加し、同じ図の種類と配色でご自身のデータを描くこともできます。参考にした図は接続中の AI にのみ送信され、元の図の数値や有意差の記号は写されません。

### 図の内部を直接編集する

パネルをダブルクリックすると、Tavotto がスクリプトを一度だけ実行し、matplotlib の `Figure` オブジェクトをメモリー上に保持します。左側の要素ツリーまたはキャンバス上からタイトル、目盛り、曲線、凡例、矢印を選び、サイズ・色・破線パターン・位置を変更できます。ドラッグ中はカーソルに追従して移動し、離した時点で matplotlib が一度だけ再描画します。[編集可能な要素の一覧](docs/guide/editing-reference.md)。

群間を比較する図には有意差を表示できます。2 つの群を選んで P 値を入力すると、括弧と星印が描かれます。P 値はご自身で入力するもので、Tavotto は統計検定を行いません。

![図 (a) の内部編集画面：左側に要素ツリー、中央にタイトルが選択されたページ、右側にそのテキスト内容・フォント・サイズ・色が表示されています。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/canvas-edit.png)

### 複数の図を 1 ページにレイアウトする

ミリメートル単位のページ上に、スクリプトが出力した実寸のまま各パネルを配置できます。スナップと整列、行やグリッドへのグループ化、(a)(b)(c) ラベルの付与に加え、図の上から矢印、スケールバー、拡大枠を描き込めます。模式図の作成や最終仕上げ向けに、ペン・鉛筆ツール、アンカーポイント編集、パスファインダー操作、グラデーション、クリッピングマスクも備えています。キャンバス上で描いた内容はすべて、見た目のまま PDF、SVG、EPS、PNG としてエクスポートできます。

![キャンバス画面：150 × 125 mm のページに図 (a)、(b)、(c) が配置され、(a) が選択されて右側に X・Y・幅・高さがミリメートル単位で表示されています。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/layout.png)

### 投稿前チェックとエクスポート

エクスポートでは、本物のベクターテキストを保持した PDF のほか、PNG、TIFF、SVG を書き出せます（PNG と TIFF は 300〜1200 dpi に対応。スクリプト付きの図を単体で書き出す場合は EPS にも対応）。同時に、**最終的な物理サイズ**を基準に出版プロファイルと照合し、最小フォントサイズ未満の文字、カラム幅の不一致、低解像度のラスター画像を検出します。検出結果は「要修正」「要確認」「検証不可」「提案」の 4 段階に分類されますが、**「エクスポート」**ボタンが無効になることはありません。未解消の項目は、出力ファイルと併せて保存される投稿前チェックレポートに記録されます。ページ全体を一括出力した PDF には、パネルごとのしおりとレイヤーが付与されます。[出力形式・重要度・プロファイルの詳細](docs/guide/export-and-preflight.md)。

**「レビュー用に共有」**を使うと、単体の図またはレイアウト全体をリンク化し、共著者が何もインストールせずにブラウザー上で要素ごとのコメントを残せます。寄せられたコメントは**「レビュー」**タブに集約され、アシスタントがそのまま変更プランへと変換できます。

![エクスポートダイアログ：ページ全体または図ごとの個別出力、PDF と 600 dpi の PNG 設定、「一般的な読みやすさ」によるチェックで 1 件の提案が表示されています。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/preflight.png)

### AI に修正を依頼し、変更プランを確認してから適用する

アシスタントに修正内容を伝えます（例：「凡例を左上に移動して 7 pt にして」）。アシスタントはまず**変更プラン**を提示します。修正後の図と具体的な変更点を確認し、前後を比較しながら項目ごとにチェックを外すこともでき、1 回の操作で適用・元に戻すことが可能です。スクリプトの書き換えが必要な依頼はプライベートコピー上で処理され、**「適用」**を押したときに 2 世代のバックアップを自動保存したうえで初めて元のスクリプトへ書き込まれます。ChatGPT サブスクリプション（**Continue with ChatGPT**）や Claude サブスクリプションでのサインインのほか、DeepSeek、Kimi、Zhipu GLM、MiniMax、Alibaba Bailian、OpenAI、Anthropic などの API キー、または互換性のあるカスタムエンドポイントを接続できます。[Pro](#pro) では、ご自身のキーを用意せずに内蔵の Tavotto Agent を利用できます。明示的な書き戻し操作を除き、元のスクリプトを変更し得る経路はこれだけであり、必ずご自身の操作を起点とします。

アシスタントの回答はそのまま選択・調整でき、結果がすぐ図に表示されます。

![設定の「作図アシスタント」画面：最上部に Pro メンバー向けの Tavotto Agent、その下に OpenAI、Claude、MiniMax、Z.AI などのプロバイダーとそれぞれの「関連付け」ボタンが並んでいます。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/connect-ai.png)

### Codex や Claude Code にレイアウト編集を任せる

プラグインまたは**「設定 → 作図アシスタント → AI エディター」**経由で連携すると、エージェントが複数パネルの配置、レイアウト上の矢印・テキスト・図形のスタイル調整と整列、さらには実データ位置に合わせた矢印・ラベル・有意差ブラケットの追加まで実行できます。各バッチ変更は保存前に自動検証され（ページ枠内への収まり、データや文字との重なり回避、投稿誌のフォントサイズと線幅基準の遵守）、開いているレイアウトに 1 ステップで取り消し可能な形で反映されます。[各アシスタントのセットアップ手順](docs/guide/ai-hosts.md)。

### スクリプトが本来動作する環境のまま開く

Tavotto は、スクリプトが前提とする conda、venv、またはシステム Python 環境を自動検出して実行します。不足パッケージがある場合はパッケージ名を明示し、お使いの環境を勝手に変更することは決してありません。ターミナルからは `tavotto run -- python figure.py` を使うことで、普段実行しているコマンドが生成した図をそのまま取り込めます（[Beta](docs/compatibility/tavotto-run.md)）。

![関連付けられたスクリプトの実行後：アセットライブラリーに fig1_kinetics.py（1 件の図を生成）が表示され、出力された図が専用のキャンバスで開かれ、右側に現在サイズと元のサイズが表示されています。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/run-script.png)

### レイアウトをプロジェクトと一緒に保存し、いつでも過去バージョンへ戻す

作業中のレイアウトはプロジェクトフォルダー内に随時保存されるため、フォルダーごと移動・コピーしてもレイアウトがそのまま維持されます。**「タイムライン」**は編集の手を止めたタイミング（最短 2 分間隔）に加え、エクスポート・書き戻し・プロジェクトの開閉時に自動でノードを記録し、⌘S（Ctrl+S）で現在の状態に名前を付けられます。任意のノードを現在のキャンバスと比較して復元でき、復元直前の状態も自動で保存されます。

タイムラインの**変更**ビューには、現在の図に加えたすべての変更と前後の値が並びます。どの変更も個別に取り消せ、ほかの変更はそのまま残ります。

![右側の「タイムライン」タブ：名前付きの 2 つのバージョン「Three panels」「Bottom row 52 mm」と、その下に自動保存バージョンが表示されています。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/timeline.png)

### 11 の言語で使えるインターフェース

English、简体中文、繁體中文、日本語、한국어、Deutsch、Español、Français、Italiano、Português (Brasil)、Русский。初回はシステムの言語で表示され、**設定 → 一般 → 言語**で切り替えられます。

## 選ばれる理由

|  | スクリプト修正と再実行 | ベクター編集ソフトで仕上げる | Tavotto |
|---|---|---|---|
| 凡例を 3 mm 移動する | 数値を変えて実行・確認を繰り返す | ドラッグするだけ | ドラッグするだけ |
| 選んだ対象がパスではなく凡例だと理解する | コード上のみ | 非対応 | 対応（タイトル、凡例、目盛り、データ系列、カラーバー） |
| データ更新後も編集を保持する | 保持される | 失われる（手作業のレイアウトをやり直し） | 保持される（再実行結果へ自動リプレイ） |
| 複数パネルを mm 単位で 1 ページに配置する | コードで手計算して配置 | 対応 | 対応 |
| エクスポート前にジャーナル規定を検査する | なし | なし | あり |

専用のベクター編集ソフトは描画ツール自体は豊富ですが、クリックした対象が凡例であることを理解せず、図と元コードのつながりも断ち切ってしまいます。

## Pro

現在無料で利用できる機能は今後もずっと無料のままです。Pro ではさらに次の機能が追加されます。

| 機能 | 内容 |
| --- | --- |
| **Tavotto Agent** | 利用枠付きの内蔵 AI。API キーは不要です |
| **自動レイアウト** | ページ上の複数の図や、1 つの図の中の複数のプロットを 1 ステップで整えます |
| **スタイルブラシ**（1.1 の新機能） | 図の色・線・フォントを保存し、クリックでほかの図やレイアウト全体に適用します |
| **模式図の作成**（1.1 の新機能、先行体験） | テーマを書くと、編集可能なベクターの模式図を 1 枚まるごと描きます。お使いの AI サブスクリプションを利用します |
| **投稿前チェック** | 投稿誌の執筆要領に沿って全図を点検し、明記された項目を調整して、提出ファイルとレポートを保存します。CMYK のみ受け付ける投稿誌では CMYK で保存できます |
| **メモで再修正** | 変更プランの修正後の図にメモを付けて、さらに修正します |
| **外部レビュー** | レビューリンクを 1 日 20 件まで作成できます（無料版は 1 件） |

買い切り型を含むライセンス体系の詳細は [tavotto.com/premium](https://www.tavotto.com/premium/) をご覧ください。ライセンスコードを有効化するまで、Tavotto がライセンス通信を行うことはありません。

## はじめに

### デスクトップアプリ：3 ステップで開始

1. **インストールします。** 上のボタンから `.dmg` または `.exe` をダウンロードして開きます。インストーラーには numpy、matplotlib、pandas、scipy、seaborn、Pillow を含む Python 環境が同梱されているため、Python を別途インストールする必要はありません。ダウンロードサイズは macOS 版が約 230 MB（Intel 版は約 240 MB）、Windows 版が約 200 MB です。
2. **図またはデータを開きます。** matplotlib スクリプト（`.py`）をウィンドウにドラッグするか、スクリプトを収めたフォルダーを開くか、**「データから作図」**でデータファイルを選択します。実際のワークスペース上でサンプルの複製を使い、データ読み込みからエクスポートまでを一通り体験できる短いガイドツアーも用意しています。
3. **編集してエクスポートします。** パネルをダブルクリックして図の内部を編集し、ページ上に各パネルを配置したら**「エクスポート」**を押します。ファイルを書き出す前に、投稿前チェックが自動で実行されます。

Windows インストーラーおよびインストールされるすべてのプログラムファイルにはコード署名が施されています。署名の評価が十分に蓄積されるまでは、初回実行時に SmartScreen の警告が表示される場合があります。その際は「詳細情報 → 実行」を選択するか、あらかじめリリースページの `SHA256SUMS.txt` とハッシュ値を照合してください。詳細は[インストールの詳細ガイド](docs/guide/install-advanced.md)をご覧ください。

### AI コーディングアシスタントから使う

デスクトップアプリをインストールした状態で、**「設定 → 作図アシスタント → AI エディター」**を開き、お使いのエディターの行にある**「関連付け」**を押します。

| アシスタント | デスクトップアプリあり | デスクトップアプリなし |
| --- | --- | --- |
| Codex | 関連付け | [Codex プラグイン](#codex-プラグインとして-tavotto-を使う) |
| Claude Code、WorkBuddy | 関連付け | [プラグイン（Beta）](docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta) |
| Cursor、VS Code、Trae、ZCode、Claude Desktop | 関連付け | [設定ジェネレーター（実験的）](docs/guide/ai-hosts.md#using-tavotto-from-other-ai-editors-and-clients-experimental) |
| DeepSeek Harness、MiniMax Code | 未対応 | [バンドル（Beta）または設定ジェネレーター](docs/guide/ai-hosts.md#using-tavotto-with-deepseek-harness-beta) |

### pip および Linux サーバーでのインストール

```sh
pipx install "tavotto[worker]"
tavotto
```

ブラウザーで `http://127.0.0.1:5089` が自動的に開きます。Python 3.10 以降が必要です。お使いの Python が古い場合は、`uv tool install --python 3.12 "tavotto[worker]"` を実行すると対応バージョンが自動取得されます。`tavotto --figures <dir>` で図表フォルダーを直接開けます。uv の利用方法、リモートサーバーへの SSH 接続、既存の Python 環境の活用については[インストールの詳細ガイド](docs/guide/install-advanced.md)をご参照ください。

中国本土で PyPI からのダウンロードが停滞する場合は、国内ミラーをご利用ください。

```sh
pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/
```

## AI コーディングアシスタントへのインストール

デスクトップアプリの「関連付け」ボタンを使わずに Codex へ導入する手順です。その他のアシスタントやコマンド以外の詳細は[完全リファレンス](docs/guide/ai-hosts.md)をご覧ください。

### Codex プラグインとして Tavotto を使う

Tavotto アプリの中で AI を使いたいだけの場合、このセクションは不要です。アプリ内の**「設定 → 作図アシスタント」**を開いてください。

> **一般ユーザーの方は、このリポジトリをクローンしたりビルドしたりしないでください。** ソースからのインストールは Tavotto 本体の開発者向けです。

| やりたいこと | インストールするもの |
| --- | --- |
| Codex に作図させ、Tavotto デスクトップウィンドウ上でドラッグ微調整を続ける | Tavotto デスクトップアプリ + Codex プラグイン（Python エンジン不要） |
| Codex の中から Tavotto のキャンバス・投稿前チェック・編集・エクスポートツールを直接呼び出す | Codex プラグイン + Tavotto Python エンジン |
| Tavotto 本体に変更を加える | 下部の「コントリビューター向け：ソースからの開発」を参照 |

#### Codex との完全統合

ターミナルで次のコマンドを 1 行ずつ実行してください。

```sh
codex plugin marketplace add Tavotto/Tavotto --sparse .agents/plugins
codex plugin add tavotto@tavotto
pipx install "tavotto[worker]"
```

中国本土で `pipx` の行が停滞する場合は、代わりに `pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/` を実行してください。

完了後、**現在の Codex セッションを閉じて新しいセッションを開始してください。** プラグインのスキルと MCP ツールは、すでに開いているセッションにはホットリロードされません。`pip` または `pipx` でエンジンをインストール済みであれば、`tavotto codex install` を実行するだけで上記 2 つの `codex plugin` 手順を代行し、正常な項目は自動でスキップされます。`tavotto codex doctor` は診断のみを行います。

<details>
<summary><b>Windows：プラグインが有効なのにツールが表示されない場合、または Codex Desktop のみの場合（Git なし・<code>PATH</code> に <code>codex</code> なし）</b></summary>

プラグインが有効表示にもかかわらずツールが一切現れない場合は、`tavotto codex install` を実行してください。Codex Desktop のみをご利用の場合は、上記 2 行の `codex plugin` コマンドを飛ばして Tavotto に任せることができます。`%LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe` に同梱された CLI を自動検出し、Codex から `git` を実行できない場合はプラグインのリリースブランチを zip でダウンロードして、すべてのファイルをビルドマニフェストと照合・検証します。

```powershell
pipx install "tavotto[worker]"
tavotto codex install
```

Python エンジンを使わない場合は、PowerShell で同じ手順を手動実行できます。

```powershell
$codex = (Get-ChildItem "$env:LOCALAPPDATA\OpenAI\Codex\bin\*\codex.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
$dir = "$env:LOCALAPPDATA\Tavotto\codex-marketplace"
Invoke-WebRequest https://github.com/Tavotto/Tavotto/archive/refs/heads/plugin-stable.zip -OutFile "$env:TEMP\tavotto-plugin-stable.zip"
Expand-Archive "$env:TEMP\tavotto-plugin-stable.zip" $dir -Force
& $codex plugin marketplace add "$dir\Tavotto-plugin-stable"
& $codex plugin add tavotto@tavotto
```

ローカルマーケットプレイスには `codex plugin marketplace upgrade` がないため、更新時は `tavotto codex upgrade` を実行するか、`$dir\Tavotto-plugin-stable` を削除して再ダウンロードしてください。背景と症状の詳細は[完全リファレンス](docs/guide/ai-hosts.md)および [`codex-plugin/README.md`](codex-plugin/README.md) をご参照ください。

</details>

新しいセッションでは、次のように指示できます。

> Tavotto でこの図を描いてください。まず Tavotto のヘルスチェックを実行し、正常なことを確認してから作図し、最後に結果を Tavotto で開いてください。すでに動作しているコンポーネントのインストールやアップグレードは行わないでください。

プラグインはローカルの `~/.codex` 設定にインストールされるため、ローカルプラグインを読み込む Codex 環境（Codex CLI および Codex デスクトップアプリ）でのみ有効になります。ローカルプラグインを読み込まない環境（クラウドホスト型セッションや `~/.codex/plugins` を無視する IDE 統合など）では Tavotto ツールは表示されません。まずターミナルの `codex` セッションで確認してください。

#### デスクトップアプリへの受け渡しのみを行う場合

デスクトップアプリとプラグイン（上記の `codex plugin` コマンド 2 行のみ。`pipx` の行は不要）をインストールします。Codex に「Tavotto で開いて」と頼むと、プラグインのスキルが同梱のハンドオフスクリプト経由でデスクトップアプリ内の CLI を見つけ出して渡します。

```sh
python3 <plugin-dir>/skills/tavotto-figure/scripts/handoff.py path/to/figure.py
```

この構成では、Codex に素の `tavotto open` を実行させないでください。デスクトップ版インストーラーは意図的に `PATH` を書き換えないため、そのコマンドは PyPI インストール環境にのみ存在します。スクリプトと出力ファイルは同じフォルダーに置き、ベクター PDF での出力を推奨します。

#### Codex にインストールを任せる

次のメッセージ全文をそのまま Codex に送信してください。

> README の「Codex プラグインとして Tavotto を使う」（Using Tavotto in Codex (plugin)）セクションに厳密に従い、一般ユーザー向けのインストールを行ってください。ソースのクローンやビルドは行わず、pnpm、npm、cargo、Tauri、テスト、editable install も実行しないでください。Codex プラグインと必要な Tavotto エンジンのみをインストールしてヘルスチェックを実行し、新しいセッションの開始が必要な場合はその旨を明示して停止してください。

## よくある質問

**matplotlib が出力した PDF を直接編集できますか？** はい、その図を生成したスクリプトが同じプロジェクト内にあれば可能です。`tavotto open figures/Fig1.pdf` を実行すると同一プロジェクト内のスクリプトと紐付けて再実行し、平坦化された画像ではなく図そのものを編集できます。プロジェクトフォルダー内にスクリプトが見つからない PDF でも、ページ上への配置・整列・注釈追加・エクスポートは可能ですが、図の内部編集はできません。

**Tavotto が自分のスクリプトを書き換えてしまうことはありますか？** いいえ。編集内容はレイアウト内にオーバーライドとして保存され、再実行時にリプレイされます。**「元のファイルに書き戻す」**は明示的な手動操作であり、プロジェクトごとにロックして無効化することもできます。もう一つの経路はオプションの AI アシスタントですが、これもご自身が依頼したときに限られます。必ず事前に変更プランを提示し、**「適用」**を押したときにのみスクリプトへ書き込みます。

**データは外部にアップロードされますか？** いいえ。描画・レイアウト・エクスポートはすべてローカル環境で完結します。レビューリンクや Tavotto Agent などアップロードを伴う機能を明示的に選ばない限り、図・スクリプト・プロジェクト・データが外部へ送信されることはありません。外部 AI を接続した場合も、リクエストはその AI のコマンドラインツールまたは API へ直接送信されるのみで、他所には送られません。詳しくは[プライバシー](#プライバシー)をご覧ください。

**Claude、Codex、ChatGPT が書いたスクリプトでも使えますか？** はい。seaborn や pandas を含むあらゆる matplotlib スクリプトに対応しています。エージェントに作図させる際は、スクリプトと出力ファイルを同じフォルダーに置き、出力形式をベクター PDF にするのがおすすめです。プラグイン側でエージェントにこの構成を案内します。

**Python を自分でインストールする必要がありますか？** デスクトップアプリを使う場合は不要です（アプリに同梱されています）。PyPI からインストールする場合は Python 3.10〜3.14 が必要です。

**R と ggplot2 には対応していますか？** 実験的に対応しています。単一パネルの ggplot2 グラフを matplotlib の図と同じレイアウト上に並べ、タイトル、軸の範囲・スケール、色、棒、点、線、エラーバーを編集できます。お使いの環境にインストールされている R を **「R で実行」**が自動検出して使用します。対応範囲の詳細は [`docs/support-matrix.json`](docs/support-matrix.json) に記載しています。

**plotly や Pillow で作った図はどうなりますか？** matplotlib オブジェクトではないため図の内部編集はできません。Tavotto はその旨を明示し、元のスクリプトを残したまま、接続中の AI に編集可能な matplotlib 版の新規スクリプト作成を依頼できます。

## プライバシー

描画・レイアウト合成・エクスポートはすべてローカルで実行されます。レビューリンクや Tavotto Agent などアップロードが必要な機能をご自身で選択しない限り、Tavotto が図・スクリプト・プロジェクト・データを外部へ送信することはありません。

Tavotto が自動的に行う通信は次の項目に限られます。
- 起動時のアップデート確認およびバックグラウンドでの新版ダウンロード（タイムゾーンに応じて GitHub Releases または `dl.tavotto.cn` を利用）
- ジャーナル規格カタログの同期（最大 1 日 1 回）
- Pro 有効化中のライセンス更新（1 日 1 回、期限切れから 30 日後に停止）
- Codex 連携時の Codex プラグイン更新
- レビューリンク発行中の新規レビューコメント確認

匿名利用統計は**ご本人が同意するまで常にオフ**であり、図・スクリプト・ファイルパス・テキスト内容を含むことは一切ありません。診断パッケージはローカルに保存され、機密情報をマスクしたうえで、ご本人の確認を得た場合にのみ送信されます。詳細は [docs/privacy.md](docs/privacy.md) と[イベント契約](docs/analytics/telemetry-events.md)、Tavotto のファイル保存先は [docs/guide/files-and-data.md](docs/guide/files-and-data.md) をご覧ください。

Windows インストーラーおよびインストールされるすべてのプログラムファイルは、メンテナーの Certum コード署名証明書または元の発行元（Python、Microsoft）によってコード署名されています。詳細は[コード署名ポリシー](docs/code-signing-policy.md)をご確認ください。セキュリティ上の問題は公開 Issue ではなく[プライベート報告](https://github.com/Tavotto/Tavotto/security/advisories/new)よりご連絡ください。

## コントリビュート

Issue の起票や Pull Request を歓迎します。変更の検証方法、コードベースが守る境界、Contributor License Agreement（CLA）の仕組みは [CONTRIBUTING.md](CONTRIBUTING.md) にまとめています。初回 PR を作成すると、CI から [cla.tavotto.com](https://cla.tavotto.com) にて GitHub アカウントでオンライン署名する案内が表示されます。バグ報告の際は、**「設定 → ヘルプと診断 → 診断情報をエクスポート」**を使うと、キーや個人パスをマスクした状態で必要な情報をまとめて収集できます。デスクトップアプリでは、GitHub アカウントがなくても**「Help → Report an Issue」**から作者へ直接連絡できます。

**コントリビューター向け：ソースからの開発。** これは Tavotto 本体を改修するための手順であり、通常インストールに失敗した際の代替手段ではありません（UI のビルドには node と pnpm が必要です）。

```sh
git clone https://github.com/Tavotto/Tavotto.git && cd Tavotto
python -m venv .venv && .venv/bin/pip install -e ".[worker,dev]"
.venv/bin/python scripts/fetch_fonts.py   # 承認済みフォントを取得（git 管理外）
python scripts/build_frontend.py
.venv/bin/tavotto
```

## Tavotto を基盤とするプロジェクト

以下のプロジェクトは Tavotto のオープンソースコードを基盤に構築されています。それぞれの作者によって保守されており、Tavotto 公式プロジェクトではありません。掲載をご希望の場合は Pull Request をお送りください。

| プロジェクト | 概要 |
| --- | --- |
| [omicverse/tavotto-omicos](https://github.com/omicverse/tavotto-omicos) | Tavotto を改変した OmicOS 向け Figure Studio ランタイム |
| [eveque-dev/fig-weave](https://github.com/eveque-dev/fig-weave) | Python および R 向けの科学図表エディター |
| [hongzhongDaLv/r-tavotto-web](https://github.com/hongzhongDaLv/r-tavotto-web) | WebR を通じてブラウザー上で R を実行する ggplot2 エディター |
| [pawafa666-eng/plot-workbench](https://github.com/pawafa666-eng/plot-workbench) | テンプレートと Excel/CSV インポートを備えた Windows 向けローカル研究作図ワークベンチ |
| [ljpyztd-cyber/BatFig-Public](https://github.com/ljpyztd-cyber/BatFig-Public) | 電池・材料研究向けのローカル Matplotlib 図表エディター |
| [w1-23/WORKBENCH](https://github.com/w1-23/WORKBENCH) | Tavotto の編集モジュールを再利用した独立型図表ワークベンチ |

コードを提供してくださった皆さま、とりわけ計算 SVG チャートに貢献いただいた [kingside33](https://github.com/kingside33) 氏、そして Issue を報告してくださったすべての方に感謝いたします。

## プロジェクトを支援する

Tavotto は無料・オープンソースで、1 人のメンテナーによって開発・保守されています。作業時間の短縮に役立ちましたら、**Ko-fi**（単発・月額）または**愛発電**（afdian、Alipay / WeChat Pay 対応）より継続開発をご支援いただけます。支援は任意であり、特定の機能が解放されるものではありません。資金の使途とサポーター一覧は [tavotto.com/support](https://www.tavotto.com/support/) にて公開しています。

<p>
  <a href="https://ko-fi.com/tavotto"><img alt="Ko-fi で Tavotto を支援" src="https://img.shields.io/badge/Support%20on%20Ko--fi-FF5E5B?style=for-the-badge&logo=kofi&logoColor=white"></a>
  <a href="https://afdian.com/a/Tavotto"><img alt="愛発電で Tavotto を支援" src="https://img.shields.io/badge/%E5%9C%A8%E7%88%B1%E5%8F%91%E7%94%B5%E6%94%AF%E6%8C%81-946CE6?style=for-the-badge"></a>
</p>

### スポンサー

[Ko-fi](https://ko-fi.com/tavotto/tiers) の月額 $50 **Sponsor** プラン（または[愛発電](https://afdian.com/a/tavotto)の「赞助人」プラン）でご支援いただいているサポーターの皆さまのアバターを、スポンサー期間中ここに掲載しています。画像は自動的に更新されます。

<a href="https://www.tavotto.com/support/"><img src="https://www.tavotto.com/api/supporters/sponsors" alt="Tavotto スポンサー" width="720"></a>

## ライセンス

[AGPL-3.0-only](LICENSE)。

Tavotto の利用・改変・研究室内での運用はいずれも自由であり、**Tavotto を用いて作成した図表や PDF の権利は完全にあなたに帰属します**。本ライセンスがあなたの成果物に及ぶことはありません。義務が発生するのは頒布時です。改変した Tavotto を他者に配布する場合、またはネットワークサービスとして他者に提供する場合は、対象ユーザーへ対応するソースコードを提供する必要があります。

### コントリビューション

コントリビューションは Tavotto Contributor License Agreement（CLA）のもとで受け付けています。これにより、**あなたは自身の貢献に関する著作権を保持したまま**、プロジェクトがそれをコミュニティライセンスおよび該当する場合の別途商用ライセンスの下で頒布することを許諾します。Tavotto の著作権者は別ライセンス版を提供する場合があります。

初回 Pull Request の作成時、CI により [cla.tavotto.com](https://cla.tavotto.com) にて GitHub アカウントでの個人 CLA オンライン署名が案内されます。本契約は権利者による連署をもって発効します。法人からのコントリビューションを含む詳細は、[CONTRIBUTING.md](CONTRIBUTING.md) および [docs/legal/](docs/legal/) をご参照ください。

### 商標

**Tavotto™** は Tavotto プロジェクトの未登録商標です。オープンソースの著作権ライセンスは商標ライセンスではありません。フォークの作成および「Tavotto に基づく」旨の記載は歓迎しますが、公式リリースであるかのような表示は避けてください。詳細は [TRADEMARKS.md](TRADEMARKS.md) をご覧ください。

---

次の図表作成で Tavotto が午後の時間を丸ごと節約できたなら、ぜひリポジトリに Star を付けて応援してください。
