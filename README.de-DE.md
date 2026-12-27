<h1 align="center">Tavotto: KI-erstellte Forschungsabbildungen publikationsreif ausarbeiten</h1>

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
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ko-KR.md">한국어</a> ·
  <b>Deutsch</b> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.es-ES.md">Español</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.fr-FR.md">Français</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.it-IT.md">Italiano</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.pt-BR.md">Português (Brasil)</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ru-RU.md">Русский</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/hero-window.png" width="100%"
       alt="Das Tavotto-Desktopfenster unter macOS mit dem im Projekt gespeicherten Layout, ausgewählter Teilabbildung (a) sowie Position, Größe und Skalierung in der Eigenschaftenspalte.">
</p>

**KI hat Ihre Forschungsabbildung erstellt. Tavotto™ macht sie publikationsreif.** Tavotto ist ein kostenloses Open-Source-Werkzeug für den Feinschliff wissenschaftlicher Abbildungen. Es öffnet die Abbildung, die ein KI-Assistent oder Ihr eigenes Skript bereits gezeichnet hat (matplotlib sowie experimentell ggplot2), oder erstellt eine direkt aus Ihrer Datendatei – und Sie passen Titel, Legenden, Kurven und das Seitenlayout unmittelbar auf einer Zeichenfläche an. Ihr Skript bleibt unberührt, sämtliche Änderungen werden im Projektordner gespeichert, und vor dem Export wird die Abbildung gegen ein Publikationsprofil (Mindestschriftgröße, Spaltenbreite, dpi) geprüft.

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/demo.gif" width="100%"
       alt="Ablauf der Bearbeitung innerhalb einer Abbildung: Doppelklick auf Abbildung (a) zum Öffnen, Auswahl der Legende, Verschieben an eine neue Position und anschließendes Vergrößern der Schriftgröße von 8 auf 10 pt, während die Abbildung neu gerendert wird.">
</p>

## Herunterladen

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS.dmg"><img alt="Für macOS (Apple Silicon) herunterladen" src="https://img.shields.io/badge/macOS-Apple%20Silicon-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS-Intel.dmg"><img alt="Für macOS (Intel) herunterladen" src="https://img.shields.io/badge/macOS-Intel-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-Windows-Setup.exe"><img alt="Für Windows (x64) herunterladen" src="https://img.shields.io/badge/Windows-x64-2868b7?style=for-the-badge&logo=windows&logoColor=white&labelColor=1b1b18"></a>
  <br>
  <a href="#pip-linux-und-server"><img alt="Über PyPI installieren" src="https://img.shields.io/badge/PyPI-pipx%20install-2868b7?style=for-the-badge&logo=pypi&logoColor=white&labelColor=1b1b18"></a>
  <a href="#tavotto-in-codex-verwenden-plugin"><img alt="Codex-Plugin installieren" src="https://img.shields.io/badge/Codex-plugin-2868b7?style=for-the-badge&logo=openai&logoColor=white&labelColor=1b1b18"></a>
  <a href="docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta"><img alt="Claude-Code-Plugin installieren" src="https://img.shields.io/badge/Claude%20Code-plugin%20(Beta)-2868b7?style=for-the-badge&logo=claude&logoColor=white&labelColor=1b1b18"></a>
</p>

<p align="center"><sub>Erfordert <b>macOS 14+</b> auf Apple Silicon, <b>macOS 15+</b> auf Intel oder Windows x64 (Windows on ARM wird weder gebaut noch verifiziert). Linux läuft über PyPI (Beta). Maßgeblich für die Plattformunterstützung ist ausschließlich <a href="docs/support-matrix.json"><code>docs/support-matrix.json</code></a>.</sub></p>

## Funktionsumfang

### Direkt mit einer Datendatei starten

Wählen Sie über **Abbildung aus Daten** eine CSV-, TSV- oder Excel-Datei aus – Tavotto zeigt Ihnen mehrere Darstellungsformen in einer großen Vorschau. Eine Zeile unter der Vorschau dokumentiert transparent, woraus die Abbildung erstellt wurde (Gruppen, Werte, ausgeschlossene Zeilen samt Begründung), und eine kompakte Liste fragt nur das ab, was Ihre Bestätigung erfordert – etwa ob Fehlerbalken SD, SEM oder 95-%-KI darstellen. Erst wenn Sie auf **Bearbeitbare Abbildung erstellen** klicken, wird tatsächlich eine Abbildung erzeugt. Ist eine KI verbunden (mit Pro standardmäßig Tavotto Agent), läuft beim Öffnen einer Datendatei **Daten verstehen** und übermittelt Tabellenname, Spaltennamen und statistische Kennzahlen an diese KI; bei unklarer Kopfzeile können zusätzlich einige Rohzeilen mit Datenwerten gesendet werden. **Daten mit KI aufbereiten** übermittelt den Dateiinhalt, um ihn in eine saubere Tabelle zu überführen, und startet bei Simulationstrajektorien, Struktur- und Protokolldateien automatisch. Was genau übermittelt wird und wie Sie dies abschalten: [docs/privacy.md](docs/privacy.md).

Die **Galerie** zeigt jede Diagrammart mit Beispieldaten; wählen Sie eine aus und setzen Sie Ihre eigenen Daten ein. Neben Balken-, Linien-, Streu- und Boxdiagrammen stehen Fachdiagramme bereit, darunter Forest-, Volcano- und Bland-Altman-Plots, Peak-Anpassungen, Sankey- und Netzdiagramme, SHAP-Beeswarm- und Ridgeline-Plots. Sie können auch eine Abbildung aus einem Artikel hinzufügen und Ihre Daten mit derselben Diagrammart und denselben Farben zeichnen lassen. Diese Vorlage geht nur an die von Ihnen verbundene KI; ihre Werte und Signifikanzmarken werden nicht übernommen.

### Direkt in der Abbildung bearbeiten

Doppelklicken Sie auf eine Teilabbildung: Tavotto führt Ihr Skript einmal aus und hält das matplotlib-`Figure`-Objekt im Speicher. Wählen Sie Titel, Teilstriche, Kurve, Legende oder Pfeil im Elementbaum oder direkt auf der Zeichenfläche aus und ändern Sie Größe, Farbe, Strichmuster oder Position; beim Ziehen folgt das Element dem Mauszeiger, und matplotlib rendert erst beim Loslassen einmal neu. [Was bearbeitet werden kann](docs/guide/editing-reference.md).

Gruppenvergleiche lassen sich mit Signifikanzmarken versehen: Wählen Sie zwei Gruppen und geben Sie einen P-Wert ein, dann werden Klammer und Sterne gezeichnet. Den P-Wert liefern Sie; Tavotto führt keinen statistischen Test durch.

![Bearbeitung innerhalb von Abbildung (a): links der Elementbaum, in der Mitte die Seite mit ausgewähltem Titel und rechts dessen Text, Schriftart, Schriftgröße und Farbe.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/canvas-edit.png)

### Mehrere Abbildungen auf einer Seite anordnen

Platzieren Sie Teilabbildungen auf einer in Millimetern bemaßten Seite exakt in der vom Skript gezeichneten Größe, richten Sie sie mit Einrasten aus, gruppieren Sie sie zu Zeilen und Rastern, fügen Sie (a)(b)(c)-Kennzeichnungen hinzu und zeichnen Sie Pfeile, Maßstabsbalken und Ausschnittsvergrößerungen darüber. Für Schemazeichnungen und letzte Feinarbeiten bietet die Zeichenfläche zudem Zeichenstift und Bleistift, Ankerpunktbearbeitung, Pathfinder-Operationen, Farbverläufe und Schnittmasken – alles Gezeichnete wird genau so nach PDF, SVG, EPS und PNG exportiert, wie es auf der Zeichenfläche erscheint.

![Die Zeichenfläche: die Abbildungen (a), (b) und (c) auf einer 150 × 125 mm großen Seite, wobei (a) ausgewählt ist und rechts X, Y, B und H in Millimetern angezeigt werden.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/layout.png)

### Vor der Einreichung prüfen und exportieren

**Exportieren** erzeugt PDFs mit echtem Vektortext sowie PNG, TIFF und SVG (PNG und TIFF mit 300 bis 1200 dpi; zusätzlich EPS beim Export einer einzelnen skriptbasierten Abbildung). Gleichzeitig wird die Abbildung in ihrer endgültigen physischen Druckgröße gegen ein Publikationsprofil geprüft: Unterschreitung der Mindestschriftgröße, falsche Spaltenbreite, zu niedrig aufgelöste Rasterbilder. Die Befunde gliedern sich in „zu beheben“, „zu prüfen“, „nicht überprüfbar“ und „Vorschläge“. Sie sperren niemals die Schaltfläche **Exportieren**; alle offenen Punkte werden im begleitenden Bericht zur Einreichungsprüfung festgehalten. Ein Export der gesamten Zeichenfläche als PDF enthält für jede Teilabbildung ein eigenes Lesezeichen und eine eigene Ebene. [Formate, Prüfstufen und Profile](docs/guide/export-and-preflight.md).

**Zur Durchsicht teilen** erstellt aus einer einzelnen Abbildung oder einem gesamten Layout einen Link, den Co-Autorinnen und Co-Autoren ohne Installation direkt im Browser öffnen können, um einzelne Elemente zu kommentieren. Die Kommentare erscheinen im Tab **Durchsicht**, wo der Assistent daraus einen Änderungsplan erstellen kann.

![Der Exportdialog: gesamte Seite oder jede Abbildung einzeln, PDF und PNG mit 600 dpi sowie die Prüfung gegen „Allgemeine Lesbarkeit“ mit 1 Vorschlag.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/preflight.png)

### Änderungen per KI anfordern – und zuerst den Änderungsplan prüfen

Beschreiben Sie dem Assistenten, was geändert werden soll („Legende nach oben links verschieben, 7 pt“). Zunächst erhalten Sie einen **Änderungsplan**: die überarbeitete Abbildung samt genauer Liste aller Eingriffe, die Sie im Vorher-Nachher-Vergleich prüfen, Punkt für Punkt abwählen und als einen einzigen rückgängig machbaren Schritt anwenden können. Erfordert ein Wunsch Änderungen an Ihrem Skript, arbeitet der Assistent auf einer isolierten Kopie; Ihre Originaldatei wird erst beschrieben, wenn Sie auf **Anwenden** klicken – und erst, nachdem zuvor zwei Sicherungskopien angelegt wurden. Sie können ein ChatGPT-Abonnement (**Continue with ChatGPT**) oder ein Claude-Abonnement verbinden, einen API-Schlüssel von DeepSeek, Kimi, Zhipu GLM, MiniMax, Alibaba Bailian, OpenAI, Anthropic und weiteren Anbietern hinterlegen oder jeden kompatiblen benutzerdefinierten Endpunkt nutzen; mit [Pro](#pro) steht der integrierte Tavotto Agent ohne eigenen Schlüssel bereit. Abgesehen vom ausdrücklichen Zurückschreiben ist dies der einzige Weg, über den Ihr Skript verändert wird – und stets nur auf Ihre Veranlassung hin.

Die Antworten des Assistenten lassen sich anklicken und anpassen, das Ergebnis erscheint sofort in der Abbildung.

![Einstellungen, Abbildungsassistenten: ganz oben Tavotto Agent für Pro-Mitglieder, darunter OpenAI, Claude, MiniMax, Z.AI und weitere Anbieter jeweils mit einer Schaltfläche „Verknüpfen“.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/connect-ai.png)

### Codex oder Claude Code direkt am Layout arbeiten lassen

Über das Plugin oder **Einstellungen → Abbildungsassistenten → KI-Editoren** verknüpft, kann ein Agent Abbildungen anordnen, Pfeile, Beschriftungen und Formen auf Ihrem Layout stilistisch vereinheitlichen und ausrichten sowie datengestützt platzierte Pfeile, Labels und Signifikanzklammern ergänzen. Jeder Änderungsschritt wird vor dem Speichern geprüft (innerhalb der Seite, keine Verdeckung von Daten oder Text, Einhaltung von Schriftgröße und Linienbreite der Zeitschrift) und erscheint in Ihrem geöffneten Layout als ein einziger rückgängig machbarer Schritt. [Einrichtung für die einzelnen Assistenten](docs/guide/ai-hosts.md).

### Skripte in ihrer bestehenden Umgebung ausführen

Tavotto sucht automatisch nach der Conda-, venv- oder System-Python-Umgebung, für die Ihr Skript geschrieben wurde, und führt es genau dort aus. Fehlt ein Paket, wird es namentlich genannt; Ihre eigenen Umgebungen bleiben stets unverändert. Im Terminal hängt sich `tavotto run -- python figure.py` direkt an die Abbildungen an, die Ihr gewohnter Befehl erzeugt ([Beta](docs/compatibility/tavotto-run.md)).

![Nach dem Ausführen eines verknüpften Skripts: Die Medienbibliothek zeigt fig1_kinetics.py mit 1 erzeugten Abbildung, die auf einer eigenen Zeichenfläche geöffnet ist, samt aktueller und ursprünglicher Größe auf der rechten Seite.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/run-script.png)

### Layout direkt im Projekt speichern und zu früheren Ständen zurückkehren

Ihr Layout wird laufend direkt im Projektordner gespeichert – verschieben oder kopieren Sie den Ordner, reist das Layout automatisch mit. Die **Zeitleiste** legt nach einer Bearbeitungspause (höchstens alle zwei Minuten) sowie beim Exportieren, Zurückschreiben, Öffnen und Schließen eines Projekts automatisch einen Stand an; mit ⌘S (Strg+S) vergeben Sie einen Namen für den aktuellen Stand. Jeden früheren Stand können Sie mit der aktuellen Zeichenfläche vergleichen und wiederherstellen; auch der Zustand unmittelbar vor der Wiederherstellung wird gesichert.

Die Ansicht **Änderungen** der Zeitleiste listet jede Änderung an der aktuellen Abbildung mit den Werten davor und danach auf. Jede lässt sich einzeln zurücknehmen, die übrigen bleiben erhalten.

![Der Tab „Zeitleiste“ in der rechten Spalte mit den beiden benannten Ständen „Drei Teilabbildungen“ und „Untere Reihe 52 mm“ über einem automatisch gespeicherten Stand.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/timeline.png)

### Oberfläche in elf Sprachen

English, 简体中文, 繁體中文, 日本語, 한국어, Deutsch, Español, Français, Italiano, Português (Brasil), Русский. Beim ersten Start folgt die Oberfläche der Systemsprache; ändern können Sie sie unter **Einstellungen → Allgemein → Sprache**.

## Warum Tavotto?

|  | Skript ändern und neu ausführen | In einem Vektoreditor nachbearbeiten | Tavotto |
|---|---|---|---|
| Legende um 3 mm verschieben | Zahl ändern, ausführen, prüfen, wiederholen | Ziehen | Ziehen |
| Weiß, dass es eine Legende ist und keine Pfade | Im Code | Nein | Ja: Titel, Legende, Teilstriche, Datenreihen, Farbskala |
| Änderungen überdauern das nächste Daten-Update | Ja | Nein, die manuelle Nacharbeit geht verloren | Ja, werden bei der Neuausführung erneut angewendet |
| Mehrere Teilabbildungen millimetergenau auf einer Seite | Von Hand im Code | Ja | Ja |
| Prüfung gegen Zeitschriftenvorgaben vor dem Export | Nein | Nein | Ja |

Ein spezialisierter Vektoreditor bietet weiterhin das größere Repertoire an Zeichenwerkzeugen. Er weiß jedoch nicht, dass das angeklickte Objekt eine Legende ist – und trennt die Abbildung dauerhaft vom Code, der sie erzeugt hat.

## Pro

Alles, was heute kostenlos ist, bleibt dauerhaft kostenlos. Pro ergänzt neue Funktionen:

| Funktion | Beschreibung |
| --- | --- |
| **Tavotto Agent** | Integrierte KI mit Nutzungskontingent, ohne eigenen API-Schlüssel |
| **Automatisches Layout** | Ordnet die Abbildungen einer Seite oder die Teilplots einer Abbildung in einem Schritt an |
| **Stilpinsel** (neu in 1.1) | Speichert Farben, Linien und Schriften einer Abbildung und überträgt sie per Klick auf andere Abbildungen oder das ganze Layout |
| **Schemazeichnung** (neu in 1.1, Vorabzugang) | Zeichnet zu einem Thema ein ganzes, bearbeitbares Schema als Vektorgrafik; dafür wird Ihr eigenes KI-Abo genutzt |
| **Einreichungsprüfung** | Prüft jede Abbildung gegen die Autorenrichtlinien, passt ausdrücklich vorgeschriebene Werte an und speichert die Dateien samt Bericht, in CMYK, wenn die Zeitschrift nichts anderes annimmt |
| **Per Kommentar überarbeiten** | Anmerkungen auf der überarbeiteten Abbildung eines Änderungsplans führen zu einer neuen Fassung |
| **Externe Durchsicht** | 20 neue Durchsichtslinks pro Tag statt einem |

Lizenzmodelle einschließlich einer Einmalkauf-Option finden Sie auf [tavotto.com/premium](https://www.tavotto.com/premium/). Tavotto sendet keinerlei Lizenzanfragen, bevor Sie einen Lizenzschlüssel aktivieren.

## Erste Schritte

### Die Desktop-App in drei Schritten

1. **Installieren.** Öffnen Sie die `.dmg`-Datei oder führen Sie die `.exe`-Datei über die Schaltflächen oben aus. Das Installationsprogramm bringt eine eigene Python-Umgebung mit numpy, matplotlib, pandas, scipy, seaborn und Pillow mit – Sie müssen Python also nicht selbst installieren. Der Download umfasst rund 230 MB unter macOS (240 MB für Intel) und 200 MB unter Windows.
2. **Abbildungen oder Daten öffnen.** Ziehen Sie ein matplotlib-Skript (`.py`) in das Fenster, öffnen Sie den Ordner mit Ihren Abbildungsskripten oder wählen Sie über **Abbildung aus Daten** eine Datendatei aus. Eine kurze geführte Tour läuft direkt im echten Arbeitsbereich auf einer Beispielkopie und begleitet eine Abbildung von den Daten bis zum Export.
3. **Bearbeiten und exportieren.** Doppelklicken Sie auf eine Teilabbildung, um sie von innen zu bearbeiten, ordnen Sie mehrere Teilabbildungen auf der Seite an und klicken Sie anschließend auf **Exportieren**. Vor dem Schreiben der Dateien läuft automatisch die Einreichungsprüfung.

Das Windows-Installationsprogramm sowie jede darin enthaltene Programmdatei sind digital signiert. Solange die Signatur noch Reputation aufbaut, zeigt SmartScreen beim ersten Start unter Umständen eine Warnung an: Wählen Sie *Weitere Informationen → Trotzdem ausführen* oder prüfen Sie die Datei vorab gegen `SHA256SUMS.txt` auf der Release-Seite. Weitere Hinweise: [Installationsdetails](docs/guide/install-advanced.md).

### Aus einem KI-Programmierassistenten heraus nutzen

Wenn die Desktop-App installiert ist, öffnen Sie **Einstellungen → Abbildungsassistenten → KI-Editoren** und klicken Sie in der Zeile Ihres Editors auf **Verknüpfen**.

| Assistent | Mit Desktop-App | Ohne Desktop-App |
| --- | --- | --- |
| Codex | Verknüpfen | [Codex-Plugin](#tavotto-in-codex-verwenden-plugin) |
| Claude Code, WorkBuddy | Verknüpfen | [Plugin (Beta)](docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta) |
| Cursor, VS Code, Trae, ZCode, Claude Desktop | Verknüpfen | [Konfigurationsgenerator (experimentell)](docs/guide/ai-hosts.md#using-tavotto-from-other-ai-editors-and-clients-experimental) |
| DeepSeek Harness, MiniMax Code | Noch nicht unterstützt | [Bundle (Beta) oder Konfigurationsgenerator](docs/guide/ai-hosts.md#using-tavotto-with-deepseek-harness-beta) |

### pip, Linux und Server

```sh
pipx install "tavotto[worker]"
tavotto
```

Ihr Browser öffnet `http://127.0.0.1:5089`. Voraussetzung ist Python 3.10 oder neuer; bei einer älteren Python-Version lädt `uv tool install --python 3.12 "tavotto[worker]"` automatisch eine passende Version herunter. Mit `tavotto --figures <dir>` öffnen Sie direkt einen Abbildungsordner. Weitere Optionen (uv, SSH auf einen Remote-Server, eigene Python-Umgebung): [Installationsdetails](docs/guide/install-advanced.md).

Auf dem chinesischen Festland können Downloads von PyPI ins Stocken geraten; installieren Sie dort stattdessen über einen lokalen Mirror:

```sh
pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/
```

## Installation in einem KI-Programmierassistenten

Die Codex-Installation ohne die Schaltfläche **Verknüpfen** der Desktop-App. Alle übrigen Assistenten sowie weiterführende Erläuterungen finden Sie in der [vollständigen Referenz](docs/guide/ai-hosts.md).

### Tavotto in Codex verwenden (Plugin)

Sie möchten lediglich KI innerhalb von Tavotto nutzen? Dann benötigen Sie diesen Abschnitt nicht – öffnen Sie einfach **Einstellungen → Abbildungsassistenten** in der App.

> **Reguläre Nutzerinnen und Nutzer: Klonen oder bauen Sie dieses Repository nicht.** Eine Installation aus dem Quellcode ist ausschließlich für Personen gedacht, die an Tavotto selbst entwickeln.

| Was Sie tun möchten | Was Sie installieren müssen |
| --- | --- |
| Codex erstellt die Abbildung; Sie ziehen und verfeinern sie im Tavotto-Desktopfenster weiter | Tavotto-Desktop-App + Codex-Plugin (keine Python-Engine erforderlich) |
| Tavottos Zeichenfläche, Einreichungsprüfung, Bearbeitungs- und Exportwerkzeuge direkt in Codex nutzen | Codex-Plugin + Tavotto-Python-Engine |
| Tavotto selbst weiterentwickeln | Siehe „Mitwirkende: Entwicklung aus dem Quellcode“ unten |

#### Vollständige Codex-Integration

Führen Sie diese Befehle nacheinander in einem Terminal aus:

```sh
codex plugin marketplace add Tavotto/Tavotto --sparse .agents/plugins
codex plugin add tavotto@tavotto
pipx install "tavotto[worker]"
```

Sollte die `pipx`-Zeile auf dem chinesischen Festland hängen bleiben, führen Sie stattdessen `pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/` aus.

Schließen Sie anschließend **Ihre laufende Codex-Sitzung und starten Sie eine neue.** Skill und MCP-Werkzeuge des Plugins werden nicht im laufenden Betrieb in eine bereits geöffnete Sitzung nachgeladen. Wenn Sie die Engine mit `pip`/`pipx` installiert haben, übernimmt `tavotto codex install` die beiden `codex plugin`-Schritte für Sie und überspringt bereits intakte Bestandteile; `tavotto codex doctor` führt lediglich eine Diagnose durch.

<details>
<summary><b>Windows: Plugin aktiviert, aber keine Werkzeuge sichtbar – oder nur Codex Desktop installiert (kein Git, kein <code>codex</code> im PATH)</b></summary>

Wird das Plugin als aktiviert angezeigt, ohne dass Werkzeuge erscheinen, führen Sie `tavotto codex install` aus. Wenn Sie ausschließlich Codex Desktop installiert haben, überspringen Sie die beiden `codex plugin`-Befehle und überlassen Sie die Einrichtung Tavotto: Es findet die mitgelieferte CLI unter `%LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe`, lädt den Release-Branch des Plugins als ZIP-Archiv herunter, falls Codex `git` nicht ausführen kann, und prüft jede Datei gegen das Build-Manifest:

```powershell
pipx install "tavotto[worker]"
tavotto codex install
```

Ohne Python-Engine führen Sie dieselben Schritte manuell in PowerShell aus:

```powershell
$codex = (Get-ChildItem "$env:LOCALAPPDATA\OpenAI\Codex\bin\*\codex.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
$dir = "$env:LOCALAPPDATA\Tavotto\codex-marketplace"
Invoke-WebRequest https://github.com/Tavotto/Tavotto/archive/refs/heads/plugin-stable.zip -OutFile "$env:TEMP\tavotto-plugin-stable.zip"
Expand-Archive "$env:TEMP\tavotto-plugin-stable.zip" $dir -Force
& $codex plugin marketplace add "$dir\Tavotto-plugin-stable"
& $codex plugin add tavotto@tavotto
```

Ein lokaler Marketplace kennt kein `codex plugin marketplace upgrade`: Aktualisieren Sie mit `tavotto codex upgrade` oder löschen Sie `$dir\Tavotto-plugin-stable` und wiederholen Sie den Download. Hintergründe und Fehlerbilder: [vollständige Referenz](docs/guide/ai-hosts.md) und [`codex-plugin/README.md`](codex-plugin/README.md).

</details>

In der neuen Sitzung können Sie beispielsweise schreiben:

> Erstelle diese Abbildung mit Tavotto. Führe zuerst die Tavotto-Funktionsprüfung aus; zeichne erst, wenn sie erfolgreich ist, und öffne das Ergebnis am Ende in Tavotto. Installiere oder aktualisiere keine Komponente, die bereits funktioniert.

Das Plugin installiert sich in Ihre lokale `~/.codex`-Konfiguration und wird daher nur in Codex-Umgebungen geladen, die lokale Plugins einlesen: in der Codex-CLI und in der Codex-Desktop-App. Umgebungen ohne Unterstützung lokaler Plugins (Cloud-Sitzungen, IDE-Integrationen, die `~/.codex/plugins` ignorieren) zeigen die Tavotto-Werkzeuge nicht an; prüfen Sie die Einrichtung zuerst in einer `codex`-Terminalsitzung.

#### Nur Übergabe an die Desktop-App

Installieren Sie die Desktop-App zusammen mit dem Plugin (die beiden `codex plugin`-Befehle oben; die `pipx`-Zeile wird nicht benötigt). Wenn Sie Codex bitten, die Abbildung „in Tavotto zu öffnen“, übergibt der Skill des Plugins die Datei über sein eigenes Skript, das die CLI innerhalb der Desktop-App findet:

```sh
python3 <plugin-dir>/skills/tavotto-figure/scripts/handoff.py path/to/figure.py
```

Weisen Sie Codex auf diesem Weg nicht an, ein bloßes `tavotto open` auszuführen: Die Desktop-Installationsprogramme lassen Ihren `PATH` bewusst unberührt, sodass dieser Befehl erst nach einer PyPI-Installation existiert. Legen Sie Skript und Ausgabe im selben Verzeichnis ab und bevorzugen Sie Vektor-PDF.

#### Die Installation von Codex ausführen lassen

Senden Sie Codex die folgende Anweisung vollständig:

> Befolge den Abschnitt „Tavotto in Codex verwenden (Plugin)“ der README exakt als reguläre Benutzerinstallation. Klone und baue den Quellcode nicht; führe weder pnpm, npm, cargo, Tauri, Tests noch eine Editable-Installation aus. Installiere ausschließlich das Codex-Plugin und die benötigte Tavotto-Engine und führe anschließend die Funktionsprüfung aus; falls eine neue Sitzung erforderlich ist, teile mir dies ausdrücklich mit und halte an.

## Häufige Fragen

**Kann ich eine von matplotlib erzeugte PDF-Datei bearbeiten?** Ja, sofern das erzeugende Skript daneben liegt: `tavotto open figures/Fig1.pdf` ordnet die PDF dem Skript im selben Projekt zu, führt es erneut aus und lässt Sie die eigentliche Abbildung bearbeiten statt einer flachgerechneten Grafik. Eine PDF ohne Skript im Projektordner lässt sich weiterhin auf einer Seite platzieren, anordnen, beschriften und exportieren, jedoch nicht von innen bearbeiten.

**Verändert Tavotto mein Skript?** Nein. Änderungen werden als Überschreibungen im Layout gespeichert und bei jeder Neuausführung erneut angewendet. **In die Originaldatei zurückschreiben** ist eine bewusste Aktion und lässt sich pro Projekt sperren. Der optionale KI-Assistent ist der einzige weitere Weg, über den Ihr Skript verändert werden kann – und nur auf Ihre Anforderung hin: Er legt zuerst einen Änderungsplan vor und schreibt erst nach einem Klick auf **Anwenden** in das Skript.

**Werden meine Daten hochgeladen?** Nein. Rendering, Layout und Export laufen lokal auf Ihrem Rechner. Tavotto lädt weder Ihre Abbildungen noch Skripte, Projekte oder Daten hoch, sofern Sie nicht ausdrücklich eine Funktion nutzen, die dies erfordert – etwa einen Durchsichtslink oder Tavotto Agent. Wenn Sie eine KI verbinden, geht Ihre Anfrage direkt über deren Kommandozeilenwerkzeug oder deren API an diese KI und an niemanden sonst. Siehe [Datenschutz](#datenschutz).

**Funktioniert es mit Abbildungen, die Claude, Codex oder ChatGPT geschrieben haben?** Ja. Jedes matplotlib-Skript funktioniert, einschließlich seaborn- und pandas-Plots. Bei Agenten sollten Skript und Ausgabe im selben Ordner liegen und die Ausgabe als Vektor-PDF gespeichert werden; das Plugin vermittelt dem Agenten genau diese Struktur.

**Muss ich Python installieren?** Nicht für die Desktop-App – sie bringt ihr eigenes Python mit. Die Installation über PyPI erfordert Python 3.10 bis 3.14.

**Funktioniert es mit R und ggplot2?** Experimentell. Einpanelige ggplot2-Abbildungen lassen sich neben matplotlib-Abbildungen auf demselben Layout platzieren; Titel, Achsenbereiche und -skalierungen, Farben, Balken, Punkte, Linien und Fehlerbalken können bearbeitet werden. Verwendet wird Ihre eigene R-Installation, die über **Mit R ausführen** gefunden wird. Den genauen Umfang dokumentiert [`docs/support-matrix.json`](docs/support-matrix.json).

**Was ist mit Abbildungen aus plotly oder Pillow?** Dabei handelt es sich nicht um matplotlib-Objekte; sie können daher nicht von innen bearbeitet werden. Tavotto weist darauf hin und kann Ihre verbundene KI bitten, eine bearbeitbare matplotlib-Variante als neues Skript anzulegen, während die Originaldatei unverändert bleibt.

## Datenschutz

Rendering, Layout und Export erfolgen lokal; Tavotto lädt weder Ihre Abbildungen noch Skripte, Projekte oder Daten hoch, sofern Sie nicht selbst eine Funktion wählen, die dies voraussetzt – etwa einen Durchsichtslink oder Tavotto Agent.

Von sich aus führt Tavotto folgende Netzwerkanfragen durch:
- prüft beim Start auf Aktualisierungen und lädt neue Versionen im Hintergrund herunter (von GitHub Releases oder – abhängig von Ihrer Zeitzone – von `dl.tavotto.cn`);
- synchronisiert den Katalog der Zeitschriftenvorgaben höchstens einmal täglich;
- aktualisiert bei aktiviertem Pro einmal täglich Ihre Lizenz (endet 30 Tage nach Ablauf);
- aktualisiert das Codex-Plugin, sofern Codex verknüpft ist;
- prüft auf neue Kommentare, solange ein Durchsichtslink aktiv ist.

Anonyme Nutzungsstatistiken bleiben **deaktiviert, bis Sie ausdrücklich zustimmen**, und enthalten niemals Abbildungen, Skripte, Dateipfade oder Texte. Diagnosepakete werden lokal gespeichert, bereinigt und nur nach Ihrer Bestätigung gesendet. Einzelheiten: [docs/privacy.md](docs/privacy.md) sowie der [Ereignisvertrag](docs/analytics/telemetry-events.md). Wo Tavotto seine Dateien ablegt: [docs/guide/files-and-data.md](docs/guide/files-and-data.md).

Das Windows-Installationsprogramm und jede von ihm installierte Programmdatei sind digital signiert – mit dem Certum-Code-Signing-Zertifikat des Maintainers oder vom ursprünglichen Herausgeber (Python, Microsoft); siehe die [Code-Signing-Richtlinie](docs/code-signing-policy.md). Melden Sie Sicherheitslücken bitte über die [private Meldung](https://github.com/Tavotto/Tavotto/security/advisories/new) und nicht als öffentliches Issue.

## Mitwirken

Issues und Pull Requests sind herzlich willkommen. [CONTRIBUTING.md](CONTRIBUTING.md) beschreibt, wie Änderungen verifiziert werden, welche Grenzen die Codebasis einhält und wie die Beitragsvereinbarung (Contributor License Agreement, CLA) funktioniert. Wenn Sie Ihren ersten Pull Request öffnen, fordert die CI Sie auf, die Vereinbarung online mit Ihrem GitHub-Konto unter [cla.tavotto.com](https://cla.tavotto.com) zu unterzeichnen. Beim Melden eines Fehlers sammelt **Einstellungen → Hilfe und Diagnose → Diagnosedaten exportieren** die üblicherweise benötigten Angaben – mit bereinigten Schlüsseln und persönlichen Pfaden. In der Desktop-App erreichen Sie den Autor über **Help → Report an Issue** auch ohne GitHub-Konto.

**Mitwirkende: Entwicklung aus dem Quellcode.** Dieser Weg dient ausschließlich der Arbeit an Tavotto selbst und niemals als Ausweichlösung für eine fehlgeschlagene reguläre Installation (für den Bau der Oberfläche werden node und pnpm benötigt):

```sh
git clone https://github.com/Tavotto/Tavotto.git && cd Tavotto
python -m venv .venv && .venv/bin/pip install -e ".[worker,dev]"
.venv/bin/python scripts/fetch_fonts.py   # freigegebene Schriftarten (nicht in Git)
python scripts/build_frontend.py
.venv/bin/tavotto
```

## Auf Tavotto aufbauende Projekte

Diese Projekte bauen auf dem Open-Source-Code von Tavotto auf. Sie werden von ihren jeweiligen Autorinnen und Autoren gepflegt, nicht vom Tavotto-Projekt. Wenn Ihr Projekt hier aufgeführt werden soll, öffnen Sie gerne einen Pull Request.

| Projekt | Beschreibung |
| --- | --- |
| [omicverse/tavotto-omicos](https://github.com/omicverse/tavotto-omicos) | Die Figure-Studio-Laufzeitumgebung von OmicOS, eine angepasste Version von Tavotto |
| [eveque-dev/fig-weave](https://github.com/eveque-dev/fig-weave) | Bearbeitung wissenschaftlicher Abbildungen für Python und R |
| [hongzhongDaLv/r-tavotto-web](https://github.com/hongzhongDaLv/r-tavotto-web) | Ein ggplot2-Editor, der R über WebR direkt im Browser ausführt |
| [pawafa666-eng/plot-workbench](https://github.com/pawafa666-eng/plot-workbench) | Eine lokale Windows-Arbeitsumgebung für Forschungsdiagramme mit Vorlagen sowie Excel-/CSV-Import |
| [ljpyztd-cyber/BatFig-Public](https://github.com/ljpyztd-cyber/BatFig-Public) | Ein lokaler Matplotlib-Abbildungseditor für die Batterie- und Materialforschung |
| [w1-23/WORKBENCH](https://github.com/w1-23/WORKBENCH) | Eine eigenständige Abbildungs-Arbeitsumgebung, die die Bearbeitungsmodule von Tavotto wiederverwendet |

Vielen Dank außerdem an alle, die Code beigetragen haben – insbesondere an [kingside33](https://github.com/kingside33) für die berechneten SVG-Diagramme – sowie an alle, die Fehler gemeldet haben.

## Das Projekt unterstützen

Tavotto ist kostenlos, quelloffen und wird von einer einzelnen Person gepflegt. Wenn es Ihnen Zeit spart, können Sie die Weiterentwicklung unterstützen: einmalig oder monatlich über **Ko-fi** oder per Alipay / WeChat Pay auf **爱发电** (afdian). Jede Unterstützung ist freiwillig und schaltet keine zusätzlichen Funktionen frei; wofür die Mittel verwendet werden und die Liste der Unterstützerinnen und Unterstützer finden Sie auf [tavotto.com/support](https://www.tavotto.com/support/).

<p>
  <a href="https://ko-fi.com/tavotto"><img alt="Tavotto auf Ko-fi unterstützen" src="https://img.shields.io/badge/Support%20on%20Ko--fi-FF5E5B?style=for-the-badge&logo=kofi&logoColor=white"></a>
  <a href="https://afdian.com/a/Tavotto"><img alt="Tavotto auf Afdian unterstützen" src="https://img.shields.io/badge/%E5%9C%A8%E7%88%B1%E5%8F%91%E7%94%B5%E6%94%AF%E6%8C%81-946CE6?style=for-the-badge"></a>
</p>

### Sponsoren

Unterstützerinnen und Unterstützer in der Stufe **Sponsor** zu 50 $/Monat auf [Ko-fi](https://ko-fi.com/tavotto/tiers) (oder im Tarif 赞助人 auf [爱发电](https://afdian.com/a/tavotto)) erscheinen hier für die Dauer ihres Sponsorings mit ihrem Avatar. Die Grafik aktualisiert sich automatisch.

<a href="https://www.tavotto.com/support/"><img src="https://www.tavotto.com/api/supporters/sponsors" alt="Sponsoren von Tavotto" width="720"></a>

## Lizenz

[AGPL-3.0-only](LICENSE).

Die Nutzung, Anpassung und der interne Einsatz von Tavotto in Ihrer Arbeitsgruppe oder Ihrem Labor sind uneingeschränkt zulässig, und **die damit erstellten Abbildungen und PDFs gehören vollständig Ihnen** – die Lizenz erstreckt sich nicht auf Ihre eigenen Werke. Pflichten entstehen erst bei der Weitergabe: Wenn Sie eine veränderte Version von Tavotto an Dritte weitergeben oder als Netzwerkdienst für andere betreiben, muss der zugehörige Quellcode diesen Nutzerinnen und Nutzern zugänglich gemacht werden.

### Beiträge

Beiträge werden unter dem Tavotto Contributor License Agreement entgegengenommen. Damit **behalten Sie das Urheberrecht an Ihrem Beitrag**, während das Projekt berechtigt wird, ihn unter der Community-Lizenz und gegebenenfalls zu gesonderten kommerziellen Bedingungen weiterzugeben. Die Rechteinhaber von Tavotto können separat lizenzierte Ausgaben anbieten.

Beim Öffnen Ihres ersten Pull Requests fordert die CI Sie auf, das Individual CLA online mit Ihrem GitHub-Konto unter [cla.tavotto.com](https://cla.tavotto.com) zu unterzeichnen. Die Vereinbarung tritt mit der Gegenzeichnung durch den Rechteinhaber in Kraft. Einzelheiten – einschließlich Beiträgen im Namen von Unternehmen – finden Sie in [CONTRIBUTING.md](CONTRIBUTING.md) und unter [docs/legal/](docs/legal/).

### Markenrecht

**Tavotto™** ist eine nicht eingetragene Marke des Tavotto-Projekts. Eine Open-Source-Urheberrechtslizenz ist keine Markenlizenz: Forks sind willkommen und dürfen angeben, dass sie auf Tavotto basieren, sollten sich jedoch nicht als offizielle Veröffentlichung darstellen. Siehe [TRADEMARKS.md](TRADEMARKS.md).

---

Wenn Tavotto Ihnen bei Ihrer nächsten Abbildung einen ganzen Nachmittag spart, freuen wir uns über einen Stern für das Repository.
