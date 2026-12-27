<h1 align="center">Tavotto: rendi pronte per la pubblicazione le figure scientifiche disegnate dall’IA</h1>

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
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.de-DE.md">Deutsch</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.es-ES.md">Español</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.fr-FR.md">Français</a> ·
  <b>Italiano</b> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.pt-BR.md">Português (Brasil)</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ru-RU.md">Русский</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/hero-window.png" width="100%"
       alt="La finestra desktop di Tavotto su macOS con il layout salvato nel progetto, il pannello (a) selezionato e la sua posizione, dimensione e scala nella colonna delle proprietà.">
</p>

**L’IA ha disegnato la tua figura scientifica. Tavotto™ la rende pronta per la pubblicazione.** Tavotto è uno strumento gratuito e open source pensato per rifinire le figure scientifiche. Apre la figura già generata da un assistente IA o dal tuo script (matplotlib e, in via sperimentale, ggplot2), oppure ne disegna una direttamente dal tuo file di dati, permettendoti di modificare titoli, legende, curve e impaginazione direttamente su una tela. Lo script rimane intatto, le modifiche vengono salvate nella cartella del progetto e, prima dell’esportazione, la figura viene controllata secondo un profilo editoriale (corpo minimo del font, larghezza di colonna, dpi).

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/demo.gif" width="100%"
       alt="Dimostrazione della modifica all’interno di una figura: fai doppio clic sulla figura (a) per entrarvi, seleziona la legenda, trascinala in una nuova posizione, quindi aumenta la dimensione del font da 8 a 10 pt mentre la figura si ridisegna.">
</p>

## Download

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS.dmg"><img alt="Scarica per macOS, Apple Silicon" src="https://img.shields.io/badge/macOS-Apple%20Silicon-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS-Intel.dmg"><img alt="Scarica per macOS, Intel" src="https://img.shields.io/badge/macOS-Intel-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-Windows-Setup.exe"><img alt="Scarica per Windows, x64" src="https://img.shields.io/badge/Windows-x64-2868b7?style=for-the-badge&logo=windows&logoColor=white&labelColor=1b1b18"></a>
  <br>
  <a href="#pip-linux-e-server"><img alt="Installa da PyPI" src="https://img.shields.io/badge/PyPI-pipx%20install-2868b7?style=for-the-badge&logo=pypi&logoColor=white&labelColor=1b1b18"></a>
  <a href="#usare-tavotto-in-codex-plugin"><img alt="Installa il plugin di Codex" src="https://img.shields.io/badge/Codex-plugin-2868b7?style=for-the-badge&logo=openai&logoColor=white&labelColor=1b1b18"></a>
  <a href="docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta"><img alt="Installa il plugin di Claude Code" src="https://img.shields.io/badge/Claude%20Code-plugin%20(Beta)-2868b7?style=for-the-badge&logo=claude&logoColor=white&labelColor=1b1b18"></a>
</p>

<p align="center"><sub>Richiede <b>macOS 14+</b> su Apple Silicon, <b>macOS 15+</b> su Intel oppure Windows x64 (Windows on ARM non è compilato né verificato). Linux viene eseguito da PyPI (beta). L’elenco ufficiale delle piattaforme supportate è definito in un unico file: <a href="docs/support-matrix.json"><code>docs/support-matrix.json</code></a>.</sub></p>

## Cosa fa

### Partire da un file di dati

Seleziona un file CSV, TSV o Excel con **Figura dai dati**: Tavotto propone alcune modalità di rappresentazione in un’ampia anteprima. Una riga sotto l’anteprima dichiara da quali dati è stata generata la figura (gruppi, valori, righe escluse e motivo), mentre un breve elenco chiede conferma solo sugli aspetti che richiedono una scelta, ad esempio se le barre di errore rappresentano SD, SEM o IC al 95%. Nessuna figura viene creata finché non premi **Crea figura modificabile**. Quando è collegata un’IA (con Pro, Tavotto Agent per impostazione predefinita), all’apertura di un file di dati si avvia **Comprendi i dati**, che invia a tale IA il nome della tabella, i nomi delle colonne e statistiche riassuntive; se l’intestazione non è chiara, può inviare alcune righe grezze contenenti valori dei dati. **Prepara i dati con l’IA** invia il contenuto del file per organizzarlo in forma tabellare e si avvia automaticamente per file di traiettorie di simulazione, strutture e log. Cosa invia ciascuna funzione e come disattivarla: [docs/privacy.md](docs/privacy.md).

La **galleria** mostra ogni tipo di grafico con dati di esempio; scegline uno e sostituisci i dati con i tuoi. Oltre a barre, linee, dispersione e box plot, offre grafici specialistici come forest plot, volcano plot, Bland-Altman, adattamento di picchi, Sankey, radar, beeswarm SHAP e ridgeline. Puoi anche aggiungere una figura tratta da un articolo e disegnare i tuoi dati con lo stesso tipo di grafico e gli stessi colori. L’immagine viene inviata solo all’IA che hai collegato; valori e segni di significatività non vengono copiati.

### Modificare all’interno della figura

Fai doppio clic su un pannello: Tavotto esegue lo script una sola volta e mantiene in memoria l’oggetto `Figure` di matplotlib. Seleziona il titolo, una tacca, una curva, la legenda o una freccia dall’albero degli elementi o direttamente sulla tela, quindi modificane dimensione, colore, tratteggio o posizione; durante il trascinamento l’elemento segue il cursore e matplotlib viene rieseguito una sola volta al rilascio. [Cosa si può modificare](docs/guide/editing-reference.md).

I confronti tra gruppi possono riportare i segni di significatività: scegli due gruppi, inserisci un valore P e vengono disegnati parentesi e asterischi. Il valore P lo fornisci tu; Tavotto non esegue test statistici.

![Modifica all’interno della figura (a): l’albero degli elementi a sinistra, la pagina visibile con il titolo selezionato e il suo contenuto, font, dimensione e colore a destra.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/canvas-edit.png)

### Impaginare più figure su un’unica pagina

Disponi i pannelli su una pagina misurata in millimetri nelle dimensioni esatte disegnate dal rispettivo script, agganciali e allineali, raccoglili in righe e griglie, aggiungi le etichette (a)(b)(c) e disegna sopra frecce, barre di scala e riquadri di ingrandimento. Per schemi e rifiniture la tela integra anche penna e matita, modifica dei punti di ancoraggio, operazioni di elaborazione tracciati (pathfinder), sfumature e maschere di ritaglio; tutto ciò che disegni viene esportato in PDF, SVG, EPS e PNG esattamente come appare sulla tela.

![La tela: le figure (a), (b) e (c) disposte su una pagina di 150 × 125 mm, con (a) selezionata e i suoi valori X, Y, larghezza e altezza in millimetri a destra.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/layout.png)

### Verificare ed esportare per la sottomissione

**Esporta** genera file PDF con vero testo vettoriale, oltre a PNG, TIFF e SVG (PNG e TIFF da 300 a 1200 dpi; anche EPS quando si esporta una singola figura dotata di script). Contestualmente la figura viene verificata secondo un profilo editoriale alle dimensioni fisiche finali: testo sotto la soglia minima di leggibilità, larghezza di colonna errata, immagini raster a bassa risoluzione. I riscontri sono suddivisi in da correggere, da verificare, non verificabili e suggerimenti. Non bloccano mai il pulsante **Esporta**; ogni punto ancora aperto viene registrato in un report di verifica pre-invio salvato insieme ai file. Un PDF dell’intera tela include un segnalibro e un livello per ciascun pannello. [Formati, livelli e profili](docs/guide/export-and-preflight.md).

**Condividi per revisione** trasforma una figura o un layout in un link che i coautori possono aprire nel browser, senza installare nulla, per commentare singoli elementi. I loro commenti rientrano nella scheda **Revisione**, dove l’assistente può tradurli in un piano di modifiche.

![La finestra di esportazione: l’intera pagina oppure ogni figura separatamente, PDF e PNG a 600 dpi, e i controlli secondo Leggibilità generale con 1 suggerimento.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/preflight.png)

### Chiedere all’IA di modificare la figura e verificare prima il piano

Indica all’assistente che cosa modificare («sposta la legenda in alto a sinistra, 7 pt»). Restituisce prima un **piano di modifiche**: la figura rivista e l’elenco esatto degli interventi, che puoi confrontare prima e dopo, deselezionare voce per voce e applicare come un singolo passaggio annullabile. Quando una richiesta richiede di intervenire sullo script, l’assistente lavora su una copia privata e il tuo script viene riscritto solo quando premi **Applica**, dopo il salvataggio di due copie di backup. Puoi collegare un abbonamento ChatGPT (**Continue with ChatGPT**) o Claude, una chiave API di DeepSeek, Kimi, Zhipu GLM, MiniMax, Alibaba Bailian, OpenAI, Anthropic e altri provider, oppure qualsiasi endpoint personalizzato compatibile; con [Pro](#pro), Tavotto Agent integrato funziona senza una chiave personale. A parte il riporto esplicito nel file originale, questo è l’unico percorso in grado di modificare il tuo script, e richiede sempre la tua iniziativa.

Le risposte dell’assistente si possono selezionare e regolare, e il risultato appare subito sulla figura.

![Impostazioni, Assistenti per le figure: Tavotto Agent per gli utenti Pro in alto, seguito da OpenAI, Claude, MiniMax, Z.AI e altri provider, ciascuno con un pulsante Collega.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/connect-ai.png)

### Lasciare che Codex o Claude Code lavorino sul layout

Collegato tramite il plugin o **Impostazioni → Assistenti per le figure → Editor IA**, un agente può disporre le figure, uniformare stile e allineamento di frecce, testi e forme sul layout e aggiungere frecce, etichette e parentesi di significatività ancorate ai dati. Ogni blocco di interventi viene verificato prima del salvataggio (dentro i margini della pagina, senza coprire dati o testi, nel rispetto di corpo del font e spessore delle linee della rivista) e compare nel layout aperto come un unico passaggio annullabile. [Configurazione per ciascun assistente](docs/guide/ai-hosts.md).

### Aprire uno script nell’ambiente in cui già funziona

Tavotto individua l’ambiente conda, venv o il Python di sistema per cui lo script è stato scritto e lo esegue lì. Se manca un pacchetto, ne segnala il nome esatto, senza mai modificare i tuoi ambienti. Da terminale, `tavotto run -- python figure.py` si aggancia alle figure prodotte dal comando che utilizzi abitualmente ([Beta](docs/compatibility/tavotto-run.md)).

![Dopo l’esecuzione di uno script collegato: la libreria delle risorse mostra fig1_kinetics.py con 1 figura generata e la figura prodotta è aperta su una propria tela, con le sue dimensioni e dimensioni originali a destra.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/run-script.png)

### Conservare il layout nel progetto e tornare a qualsiasi versione precedente

Il layout viene salvato nella cartella del progetto man mano che lavori, così spostando o copiando la cartella il layout resta sempre con essa. La **Cronologia** salva automaticamente un nodo dopo una pausa nelle modifiche (al massimo uno ogni due minuti) e a ogni esportazione, riporto nel file originale, apertura o chiusura del progetto; ⌘S (Ctrl+S) assegna un nome alla versione corrente. È possibile confrontare un nodo con la tela attuale e ripristinarlo; anche lo stato precedente al ripristino viene salvato.

La vista **Modifiche** della cronologia elenca ogni modifica della figura corrente con i valori prima e dopo. Ognuna può essere annullata singolarmente, mentre le altre restano.

![La scheda Cronologia nella colonna di destra con due versioni nominate, «Three panels» e «Bottom row 52 mm», sopra una versione salvata automaticamente.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/timeline.png)

### Interfaccia in undici lingue

English, 简体中文, 繁體中文, 日本語, 한국어, Deutsch, Español, Français, Italiano, Português (Brasil), Русский. All’inizio l’interfaccia segue la lingua del sistema; puoi cambiarla in **Impostazioni → Generali → Lingua**.

## Perché usarlo

|  | Modificare lo script e rieseguire | Rifinire in un editor vettoriale | Tavotto |
|---|---|---|---|
| Spostare una legenda di 3 mm | Cambiare un numero, eseguire, controllare, ripetere | Trascinarla | Trascinarla |
| Sa che è una legenda e non tracciati | Nel codice | No | Sì: titolo, legenda, tacche, serie, barra dei colori |
| Le modifiche sopravvivono al successivo aggiornamento dei dati | Sì | No, il layout manuale va perso | Sì, riapplicate su una nuova esecuzione |
| Più pannelli su una pagina in mm | A mano nel codice | Sì | Sì |
| Regole della rivista verificate prima dell’esportazione | No | No | Sì |

Un editor vettoriale dedicato mantiene un set più ampio di strumenti di disegno. Non sa però che l’elemento selezionato è una legenda e recide il legame tra la figura e il codice che l’ha generata.

## Pro

Tutto ciò che oggi è gratuito resterà gratuito. Pro aggiunge nuove funzioni:

| Funzione | Descrizione |
| --- | --- |
| **Tavotto Agent** | IA integrata con quota inclusa, senza bisogno di una propria chiave API |
| **Layout automatico** | Dispone le figure di una pagina, o i sottografici di una figura, in un solo passaggio |
| **Pennello di stile** (novità della 1.1) | Salva colori, linee e caratteri di una figura e li applica con un clic ad altre figure o all’intero layout |
| **Disegno di schemi** (novità della 1.1, accesso anticipato) | Disegna uno schema vettoriale completo e modificabile a partire dall’argomento che descrivi, con il tuo abbonamento IA |
| **Verifica pre-invio** | Controlla ogni figura rispetto alle linee guida per gli autori, adegua ciò che prescrivono esplicitamente e salva i file con un report, in CMYK se la rivista non accetta altro |
| **Revisione da commenti** | Lascia note sulla figura rivista di un piano di modifiche per ottenerne una nuova versione |
| **Revisione esterna** | 20 nuovi link di revisione al giorno invece di uno |

Le licenze, inclusa un’opzione a vita, sono descritte su [tavotto.com/premium](https://www.tavotto.com/premium/). Tavotto non effettua alcuna richiesta di licenza finché non attivi un codice.

## Per iniziare

### L’app desktop in tre passaggi

1. **Installa l’app.** Apri il file `.dmg` o esegui il file `.exe` scaricato dai pulsanti sopra. Il programma di installazione include il proprio ambiente Python con numpy, matplotlib, pandas, scipy, seaborn e Pillow, quindi non è necessario installare Python a parte. Il download è di circa 230 MB su macOS (240 MB per Intel) e 200 MB su Windows.
2. **Apri le tue figure o i tuoi dati.** Trascina uno script matplotlib (`.py`) nella finestra, apri la cartella che contiene gli script delle figure oppure seleziona un file di dati con **Figura dai dati**. Un breve percorso guidato, eseguito nell’area di lavoro reale su una copia di esempio, accompagna una figura dai dati fino all’esportazione.
3. **Modifica ed esporta.** Fai doppio clic su un pannello per modificarne il contenuto, disponi i pannelli sulla pagina, quindi premi **Esporta**. Prima di scrivere qualsiasi file viene eseguita la verifica pre-invio.

Il programma di installazione di Windows e ogni file eseguibile installato dispongono di firma digitale del codice. Finché la firma consolida la propria reputazione, SmartScreen può mostrare un avviso al primo avvio: scegli *Ulteriori informazioni → Esegui comunque*, oppure controlla prima il file tramite `SHA256SUMS.txt` nella pagina della release. Approfondimenti: [dettagli di installazione](docs/guide/install-advanced.md).

### Uso da un assistente di programmazione IA

Con l’app desktop installata, apri **Impostazioni → Assistenti per le figure → Editor IA** e premi **Collega** nella riga del tuo editor.

| Assistente | Con l’app desktop | Senza app desktop |
| --- | --- | --- |
| Codex | Collega | [Plugin di Codex](#usare-tavotto-in-codex-plugin) |
| Claude Code, WorkBuddy | Collega | [Plugin (Beta)](docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta) |
| Cursor, VS Code, Trae, ZCode, Claude Desktop | Collega | [Generatore di configurazione (sperimentale)](docs/guide/ai-hosts.md#using-tavotto-from-other-ai-editors-and-clients-experimental) |
| DeepSeek Harness, MiniMax Code | Non ancora | [Bundle (Beta) o generatore di configurazione](docs/guide/ai-hosts.md#using-tavotto-with-deepseek-harness-beta) |

### pip, Linux e server

```sh
pipx install "tavotto[worker]"
tavotto
```

Il browser si apre su `http://127.0.0.1:5089`. È richiesto Python 3.10 o successivo; con una versione precedente, `uv tool install --python 3.12 "tavotto[worker]"` ne scarica una compatibile. `tavotto --figures <dir>` apre direttamente una cartella di figure. Ulteriori opzioni (uv, SSH verso un server remoto, utilizzo del proprio ambiente Python): [dettagli di installazione](docs/guide/install-advanced.md).

Nella Cina continentale i download da PyPI possono bloccarsi; in tal caso installa da un mirror locale:

```sh
pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/
```

## Installazione in un assistente di programmazione IA

Installazione di Codex senza il pulsante **Collega** dell’app desktop. Tutti gli altri assistenti e gli approfondimenti oltre i comandi essenziali sono nella [guida completa](docs/guide/ai-hosts.md).

### Usare Tavotto in Codex (plugin)

Vuoi usare l’IA soltanto dentro Tavotto? Questa sezione non serve: apri **Impostazioni → Assistenti per le figure** nell’app.

> **Utenti comuni: non clonate e non compilate questo repository.** L’installazione dai sorgenti riguarda esclusivamente chi sviluppa Tavotto.

| Cosa vuoi fare | Cosa installare |
| --- | --- |
| Codex disegna la figura; tu continui a trascinarla e rifinirla nella finestra desktop di Tavotto | L’app desktop di Tavotto + il plugin di Codex (nessun motore Python richiesto) |
| Usare direttamente in Codex la tela, la verifica pre-invio, la modifica e l’esportazione di Tavotto | Il plugin di Codex + il motore Python di Tavotto |
| Modificare Tavotto stesso | Vedi «Collaboratori: sviluppo dai sorgenti» più sotto |

#### Integrazione completa con Codex

Esegui questi comandi in un terminale, uno alla volta:

```sh
codex plugin marketplace add Tavotto/Tavotto --sparse .agents/plugins
codex plugin add tavotto@tavotto
pipx install "tavotto[worker]"
```

Nella Cina continentale, se la riga `pipx` si blocca, esegui invece `pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/`.

Poi **chiudi la sessione Codex corrente e avviane una nuova.** La skill e gli strumenti MCP del plugin non si ricaricano a caldo in una sessione già aperta. Se il motore è stato installato con `pip`/`pipx`, `tavotto codex install` esegue per te i due passaggi `codex plugin` saltando ciò che funziona già; `tavotto codex doctor` esegue soltanto la diagnosi.

<details>
<summary><b>Windows: plugin attivo ma senza strumenti, oppure solo Codex Desktop (senza Git e senza <code>codex</code> nel PATH)</b></summary>

Se il plugin risulta abilitato ma privo di strumenti, esegui `tavotto codex install`. Se disponi solo di Codex Desktop, salta le due righe `codex plugin` e lascia fare a Tavotto. Individua la CLI inclusa in `%LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe` e, quando Codex non può eseguire `git`, scarica il ramo di rilascio del plugin in formato zip controllando ogni file rispetto al manifest di build:

```powershell
pipx install "tavotto[worker]"
tavotto codex install
```

Senza il motore Python, esegui la stessa procedura manualmente in PowerShell:

```powershell
$codex = (Get-ChildItem "$env:LOCALAPPDATA\OpenAI\Codex\bin\*\codex.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
$dir = "$env:LOCALAPPDATA\Tavotto\codex-marketplace"
Invoke-WebRequest https://github.com/Tavotto/Tavotto/archive/refs/heads/plugin-stable.zip -OutFile "$env:TEMP\tavotto-plugin-stable.zip"
Expand-Archive "$env:TEMP\tavotto-plugin-stable.zip" $dir -Force
& $codex plugin marketplace add "$dir\Tavotto-plugin-stable"
& $codex plugin add tavotto@tavotto
```

Un marketplace locale non dispone di `codex plugin marketplace upgrade`: aggiorna con `tavotto codex upgrade`, oppure elimina `$dir\Tavotto-plugin-stable` e ripeti il download. Contesto e sintomi: [la guida completa](docs/guide/ai-hosts.md) e [`codex-plugin/README.md`](codex-plugin/README.md).

</details>

Nella nuova sessione puoi scrivere:

> Disegna questa figura con Tavotto. Esegui prima il controllo di stato di Tavotto; disegna solo quando risulta tutto operativo e alla fine apri il risultato in Tavotto. Non installare né aggiornare alcun componente che funzioni già.

Il plugin si installa nella configurazione locale `~/.codex`, quindi viene caricato soltanto negli ambienti Codex che leggono i plugin locali: Codex CLI e l’app desktop Codex. Un ambiente che non carica i plugin locali (una sessione in cloud o un’integrazione IDE che ignora `~/.codex/plugins`) non mostrerà mai gli strumenti di Tavotto; verifica prima in una sessione `codex` da terminale.

#### Passaggio alla sola app desktop

Installa l’app desktop insieme al plugin (i due comandi `codex plugin` sopra; la riga `pipx` non serve). Quando chiedi a Codex di «aprirla in Tavotto», la skill del plugin consegna la figura tramite il proprio script, che individua la CLI all’interno dell’app desktop:

```sh
python3 <plugin-dir>/skills/tavotto-figure/scripts/handoff.py path/to/figure.py
```

Non chiedere a Codex di eseguire direttamente `tavotto open` in questa modalità: gli installer desktop lasciano deliberatamente intatto il `PATH`, per cui quel comando esiste solo dopo un’installazione da PyPI. Mantieni lo script e il suo output nella stessa cartella e prediligi il PDF vettoriale.

#### Far eseguire l’installazione a Codex

Invia a Codex questo messaggio integrale:

> Segui esattamente la sezione «Usare Tavotto in Codex (plugin)» del README come installazione per utente comune. Non clonare né compilare i sorgenti; non eseguire pnpm, npm, cargo, Tauri, test né un’installazione editable. Installa soltanto il plugin di Codex e il motore Tavotto necessario, quindi esegui il controllo di stato; se occorre una nuova sessione, segnalalo esplicitamente e fermati.

## Domande frequenti

**Posso modificare un PDF generato da matplotlib?** Sì, quando lo script che lo ha prodotto si trova accanto a esso: `tavotto open figures/Fig1.pdf` lo abbina allo script nello stesso progetto, lo riesegue e consente di modificare la figura vera e propria, non un’immagine appiattita. Un PDF privo di script nella cartella del progetto può comunque essere posizionato su una pagina, allineato, annotato ed esportato, ma non modificato all’interno.

**Tavotto modifica il mio script?** No. Le modifiche vengono memorizzate come sovrascritture nel layout e riapplicate su una nuova esecuzione. «Riporta nel file originale» è un’azione esplicita, bloccabile per singolo progetto. L’assistente IA facoltativo è l’unico altro modo in cui lo script può cambiare, e solo su tua richiesta: mostra prima un piano di modifiche e scrive nello script soltanto quando premi **Applica**.

**I miei dati vengono caricati online?** No. Rendering, impaginazione ed esportazione avvengono sul tuo computer. Tavotto non carica figure, script, progetti o dati a meno che non venga attivata una funzione che lo prevede, come un link di revisione o Tavotto Agent. Se colleghi un’IA, la richiesta viene inviata esclusivamente a quella IA, tramite il suo strumento a riga di comando o direttamente alla sua API, e in nessun altro luogo. Consulta [Privacy](#privacy).

**Funziona con figure scritte da Claude, Codex o ChatGPT?** Sì. Qualsiasi script matplotlib è supportato, inclusi i grafici seaborn e pandas. Con gli agenti conviene tenere lo script e il relativo output nella stessa cartella e salvare l’output in PDF vettoriale; il plugin insegna all’agente questa convenzione.

**Devo installare Python?** Non per l’app desktop, che ne include uno proprio. L’installazione da PyPI richiede Python da 3.10 a 3.14.

**Funziona con R e ggplot2?** In via sperimentale. Le figure ggplot2 a pannello singolo possono convivere in un layout accanto a figure matplotlib ed è possibile modificarne titoli, intervalli e scale degli assi, colori, barre, punti, linee e barre di errore. Utilizza l’installazione locale di R, rilevata da **Esegui con R**. L’ambito coperto è elencato in [`docs/support-matrix.json`](docs/support-matrix.json).

**Che dire delle figure plotly o Pillow?** Non sono oggetti matplotlib, quindi non possono essere modificate all’interno. Tavotto lo segnala chiaramente e può chiedere all’IA collegata una versione matplotlib modificabile in un nuovo script, lasciando intatto l’originale.

## Privacy

Rendering, impaginazione ed esportazione sono locali; Tavotto non carica figure, script, progetti o dati a meno che non si scelga una funzione che lo richiede, come un link di revisione o Tavotto Agent.

Di propria iniziativa, Tavotto:
- controlla gli aggiornamenti all’avvio e scarica le nuove versioni in background (da GitHub Releases, oppure da `dl.tavotto.cn` in base al fuso orario);
- sincronizza il catalogo delle norme editoriali al massimo una volta al giorno;
- aggiorna la licenza una volta al giorno mentre Pro è attivo (smettendo 30 giorni dopo la scadenza);
- aggiorna il plugin di Codex quando Codex è collegato;
- verifica eventuali nuovi commenti di revisione finché rimane attivo un link di revisione.

Le statistiche d’uso anonime restano **disattivate finché non dai il tuo consenso** e non contengono mai figure, script, percorsi o testi. I pacchetti diagnostici vengono salvati in locale, depurati dei dati sensibili e inviati solo dietro tua conferma. Dettagli: [docs/privacy.md](docs/privacy.md) e il [contratto sugli eventi](docs/analytics/telemetry-events.md). Dove Tavotto archivia i propri file: [docs/guide/files-and-data.md](docs/guide/files-and-data.md).

Il programma di installazione di Windows e ogni file eseguibile installato sono firmati digitalmente con il certificato di firma del codice Certum del manutentore o dall’editore originale (Python, Microsoft); consulta la [politica di firma del codice](docs/code-signing-policy.md). Segnala eventuali problemi di sicurezza tramite la [segnalazione privata](https://github.com/Tavotto/Tavotto/security/advisories/new), non tramite una issue pubblica.

## Contribuire

Segnalazioni e pull request sono benvenute. Il file [CONTRIBUTING.md](CONTRIBUTING.md) illustra come verificare una modifica, quali confini architetturali mantiene il codice e come funziona il Contributor License Agreement (CLA). All’apertura della prima PR, la CI inviterà a firmarlo online con il proprio account GitHub su [cla.tavotto.com](https://cla.tavotto.com). Quando segnali un bug, **Impostazioni → Aiuto e diagnostica → Esporta diagnostica** raccoglie quanto serve normalmente, con chiavi e percorsi personali oscurati. Nell’app desktop, **Help → Report an Issue** consente di contattare l’autore anche senza un account GitHub.

**Collaboratori: sviluppo dai sorgenti.** Serve esclusivamente per modificare Tavotto, mai come ripiego dopo un’installazione standard non riuscita (richiede node e pnpm per compilare l’interfaccia):

```sh
git clone https://github.com/Tavotto/Tavotto.git && cd Tavotto
python -m venv .venv && .venv/bin/pip install -e ".[worker,dev]"
.venv/bin/python scripts/fetch_fonts.py   # font approvati (non inclusi in git)
python scripts/build_frontend.py
.venv/bin/tavotto
```

## Progetti basati su Tavotto

Questi progetti si basano sul codice open source di Tavotto. Sono mantenuti dai rispettivi autori e non dal progetto Tavotto. Per aggiungere il tuo, apri una pull request.

| Progetto | Che cos’è |
| --- | --- |
| [omicverse/tavotto-omicos](https://github.com/omicverse/tavotto-omicos) | Il runtime Figure Studio di OmicOS, una versione modificata di Tavotto |
| [eveque-dev/fig-weave](https://github.com/eveque-dev/fig-weave) | Modifica di figure scientifiche per Python e R |
| [hongzhongDaLv/r-tavotto-web](https://github.com/hongzhongDaLv/r-tavotto-web) | Un editor ggplot2 che esegue R nel browser tramite WebR |
| [pawafa666-eng/plot-workbench](https://github.com/pawafa666-eng/plot-workbench) | Un ambiente locale Windows per grafici scientifici, con modelli e importazione Excel/CSV |
| [ljpyztd-cyber/BatFig-Public](https://github.com/ljpyztd-cyber/BatFig-Public) | Un editor locale di figure Matplotlib per la ricerca su batterie e materiali |
| [w1-23/WORKBENCH](https://github.com/w1-23/WORKBENCH) | Un ambiente autonomo per figure che riutilizza i moduli di modifica di Tavotto |

Grazie anche a chi ha contribuito con il codice — in particolare a [kingside33](https://github.com/kingside33) per i grafici SVG computazionali — e a chi ha segnalato problemi.

## Sostieni il progetto

Tavotto è gratuito, open source e mantenuto da una sola persona. Se ti fa risparmiare tempo, puoi sostenerne lo sviluppo con un contributo una tantum o mensile su **Ko-fi**, oppure con Alipay / WeChat Pay su **爱发电** (afdian). Il sostegno è volontario e non sblocca funzioni aggiuntive; a cosa serve e l’elenco dei sostenitori sono su [tavotto.com/support](https://www.tavotto.com/support/).

<p>
  <a href="https://ko-fi.com/tavotto"><img alt="Sostieni Tavotto su Ko-fi" src="https://img.shields.io/badge/Support%20on%20Ko--fi-FF5E5B?style=for-the-badge&logo=kofi&logoColor=white"></a>
  <a href="https://afdian.com/a/Tavotto"><img alt="Sostieni Tavotto su Afdian" src="https://img.shields.io/badge/%E5%9C%A8%E7%88%B1%E5%8F%91%E7%94%B5%E6%94%AF%E6%8C%81-946CE6?style=for-the-badge"></a>
</p>

### Sponsor

I sostenitori del livello **Sponsor** da 50 $/mese su [Ko-fi](https://ko-fi.com/tavotto/tiers) (o del piano 赞助人 su [爱发电](https://afdian.com/a/tavotto)) compaiono qui con il proprio avatar per tutta la durata della sponsorizzazione. L’immagine si aggiorna automaticamente.

<a href="https://www.tavotto.com/support/"><img src="https://www.tavotto.com/api/supporters/sponsors" alt="Sponsor di Tavotto" width="720"></a>

## Licenza

[AGPL-3.0-only](LICENSE).

Usare Tavotto, modificarlo ed eseguirlo nel proprio laboratorio è completamente libero e **le figure e i PDF prodotti ti appartengono interamente**: la licenza non si estende al tuo lavoro. Gli obblighi riguardano la distribuzione: se consegni ad altri una versione modificata di Tavotto, o la offri loro come servizio in rete, il codice sorgente corrispondente deve essere reso disponibile a tali utenti.

### Contributi

I contributi sono accettati secondo il Tavotto Contributor License Agreement, che ti permette di **mantenere il copyright sul tuo contributo** autorizzando al contempo il progetto a distribuirlo con la licenza comunitaria e, ove applicabile, a condizioni commerciali separate. I titolari del copyright di Tavotto possono offrire edizioni con licenza separata.

Quando apri la prima pull request, la CI ti inviterà a firmare online il CLA individuale con il tuo account GitHub su [cla.tavotto.com](https://cla.tavotto.com). L’accordo entra in vigore dopo la controfirma del titolare dei diritti. Consulta [CONTRIBUTING.md](CONTRIBUTING.md) e [docs/legal/](docs/legal/) per i dettagli, inclusi i contributi aziendali.

### Marchio

**Tavotto™** è un marchio non registrato del progetto Tavotto. Una licenza di copyright open source non è una licenza di marchio: i fork sono benvenuti e possono dichiarare di basarsi su Tavotto, ma non devono presentarsi come la distribuzione ufficiale. Consulta [TRADEMARKS.md](TRADEMARKS.md).

---

Se Tavotto ti fa risparmiare un pomeriggio sulla prossima figura, valuta di mettere una stella al repository.
