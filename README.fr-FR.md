<h1 align="center">Tavotto : préparez pour la publication vos figures scientifiques générées par l’IA</h1>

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
  <b>Français</b> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.it-IT.md">Italiano</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.pt-BR.md">Português (Brasil)</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ru-RU.md">Русский</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/hero-window.png" width="100%"
       alt="Fenêtre de bureau Tavotto sur macOS présentant la mise en page enregistrée dans le projet, le panneau (a) sélectionné ainsi que sa position, ses dimensions et son échelle dans la colonne des propriétés.">
</p>

**L’IA a tracé votre figure scientifique. Tavotto™ la rend prête pour la publication.** Tavotto est un outil gratuit et open source dédié à la finition de figures scientifiques. Il ouvre la figure déjà tracée par un assistant IA ou par votre propre script (matplotlib et, à titre expérimental, ggplot2), ou en génère une directement à partir de votre fichier de données, puis vous permet d’ajuster titres, légendes, courbes et mise en page sur un canevas. Votre script reste intact, vos modifications sont enregistrées dans le dossier du projet et, avant l’exportation, la figure est contrôlée selon un profil de publication (corps minimal des polices, largeur de colonne, résolution en dpi).

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/demo.gif" width="100%"
       alt="Démonstration d’édition à l’intérieur d’une figure : double-cliquez sur la figure (a) pour y entrer, sélectionnez la légende, faites-la glisser vers un nouvel emplacement, puis augmentez sa taille de police de 8 à 10 pt tandis que la figure se redessine.">
</p>

## Téléchargement

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS.dmg"><img alt="Télécharger pour macOS, Apple Silicon" src="https://img.shields.io/badge/macOS-Apple%20Silicon-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS-Intel.dmg"><img alt="Télécharger pour macOS, Intel" src="https://img.shields.io/badge/macOS-Intel-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-Windows-Setup.exe"><img alt="Télécharger pour Windows, x64" src="https://img.shields.io/badge/Windows-x64-2868b7?style=for-the-badge&logo=windows&logoColor=white&labelColor=1b1b18"></a>
  <br>
  <a href="#pip-linux-et-serveurs"><img alt="Installer depuis PyPI" src="https://img.shields.io/badge/PyPI-pipx%20install-2868b7?style=for-the-badge&logo=pypi&logoColor=white&labelColor=1b1b18"></a>
  <a href="#utiliser-tavotto-dans-codex-plugin"><img alt="Installer le plugin Codex" src="https://img.shields.io/badge/Codex-plugin-2868b7?style=for-the-badge&logo=openai&logoColor=white&labelColor=1b1b18"></a>
  <a href="docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta"><img alt="Installer le plugin Claude Code" src="https://img.shields.io/badge/Claude%20Code-plugin%20(Beta)-2868b7?style=for-the-badge&logo=claude&logoColor=white&labelColor=1b1b18"></a>
</p>

<p align="center"><sub>Nécessite <b>macOS 14+</b> sur Apple Silicon, <b>macOS 15+</b> sur Intel, ou Windows x64 (Windows on ARM n’est ni compilé ni vérifié). Linux fonctionne via PyPI (bêta). La liste officielle des environnements pris en charge est centralisée dans un seul fichier : <a href="docs/support-matrix.json"><code>docs/support-matrix.json</code></a>.</sub></p>

## Fonctionnalités

### Partir d’un fichier de données

Sélectionnez un fichier CSV, TSV ou Excel via **Figure à partir de données** et Tavotto propose plusieurs façons de le représenter dans un grand aperçu. Sous l’aperçu, une ligne précise exactement ce qui a servi à tracer la figure (groupes, valeurs, lignes écartées et raison), tandis qu’une courte liste ne pose que les questions exigeant votre confirmation, par exemple si les barres d’erreur représentent l’écart type (SD), l’erreur standard (SEM) ou un intervalle de confiance à 95 %. Aucune figure n’est créée tant que vous ne cliquez pas sur **Créer une figure modifiable**. Lorsqu’une IA est connectée (avec Pro, Tavotto Agent par défaut), **Comprendre les données** s’exécute à l’ouverture d’un fichier de données et transmet à cette IA le nom du tableau, les noms de colonnes et des statistiques résumées ; lorsque l’en-tête est ambigu, quelques lignes brutes contenant des valeurs peuvent également être transmises. **Préparer les données avec l’IA** transmet le contenu du fichier afin de le mettre en forme en tableau et se lance automatiquement pour les fichiers de trajectoires de simulation, de structures et de journaux. Pour savoir exactement ce que chaque fonction envoie et comment la désactiver : [docs/privacy.md](docs/privacy.md).

La **galerie** présente chaque type de graphique avec des données d’exemple ; choisissez-en un, puis remplacez les données par les vôtres. Outre les barres, courbes, nuages de points et boîtes à moustaches, elle propose des graphiques spécialisés : en forêt, volcan, Bland-Altman, ajustement de pics, Sankey, radar, essaim SHAP, crêtes, etc. Vous pouvez aussi ajouter une figure d’article pour tracer vos données avec le même type de graphique et les mêmes couleurs. Cette image n’est envoyée qu’à l’IA que vous avez connectée ; ses valeurs et ses marques de significativité ne sont pas recopiées.

### Éditer à l’intérieur de la figure

Double-cliquez sur un panneau : Tavotto exécute votre script une seule fois et conserve l’objet matplotlib `Figure` en mémoire. Sélectionnez le titre, une graduation, une courbe, la légende ou une flèche depuis l’arborescence ou directement sur le canevas, puis modifiez sa taille, sa couleur, son style de tirets ou sa position ; le déplacement suit le curseur en temps réel et matplotlib ne se relance qu’une seule fois lorsque vous relâchez. [Éléments modifiables](docs/guide/editing-reference.md).

Les comparaisons de groupes peuvent porter des marques de significativité : choisissez deux groupes, saisissez une valeur P, et l’accolade et les étoiles sont tracées. C’est vous qui fournissez la valeur P ; Tavotto n’effectue aucun test statistique.

![Édition à l’intérieur de la figure (a) : l’arborescence des éléments à gauche, la page affichée avec le titre sélectionné et son contenu, sa police, sa taille et sa couleur à droite.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/canvas-edit.png)

### Mettre en page plusieurs figures sur une même feuille

Disposez vos panneaux sur une page mesurée en millimètres aux dimensions exactes produites par leur script, magnétisez-les et alignez-les, groupez-les en lignes et en grilles, ajoutez les repères (a)(b)(c), puis tracez par-dessus des flèches, des barres d’échelle et des cadres de zoom. Pour les schémas et les finitions, le canevas met également à disposition une plume et un crayon, l’édition de points d’ancrage, des opérations booléennes (pathfinder), des dégradés et des masques d’écrêtage ; tout ce que vous dessinez s’exporte en PDF, SVG, EPS et PNG à l’identique du canevas.

![Le canevas : les figures (a), (b) et (c) disposées sur une page de 150 × 125 mm, avec (a) sélectionnée et ses coordonnées X, Y, largeur et hauteur en millimètres à droite.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/layout.png)

### Contrôler et exporter pour la soumission

**Exporter** produit des PDF contenant du véritable texte vectoriel, ainsi que des fichiers PNG, TIFF et SVG (PNG et TIFF de 300 à 1200 dpi ; EPS également lors de l’exportation d’une figure unique dotée d’un script). En parallèle, la figure est vérifiée selon un profil de publication à ses dimensions physiques finales : texte sous le seuil de corps minimal, largeur de colonne non conforme, images matricielles de résolution insuffisante. Les résultats sont classés en quatre catégories : à corriger, à vérifier, non vérifiables et suggestions. Ils ne bloquent jamais le bouton **Exporter** ; tout point restant non résolu est consigné dans un rapport de contrôle avant soumission enregistré avec les fichiers. Un PDF de page complète intègre un signet et un calque pour chaque panneau. [Formats, niveaux et profils](docs/guide/export-and-preflight.md).

**Partager pour relecture** transforme une figure ou une mise en page en un lien que vos coauteurs peuvent ouvrir dans leur navigateur, sans rien installer, afin de commenter des éléments précis. Leurs remarques reviennent dans l’onglet **Relecture**, où l’assistant peut les convertir en un plan de modifications.

![Fenêtre d’exportation : la page entière ou chaque figure séparément, PDF et PNG à 600 dpi, et les vérifications selon Lisibilité générale affichant 1 suggestion.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/preflight.png)

### Demander une modification à l’IA et examiner le plan d’abord

Indiquez à l’assistant ce que vous souhaitez ajuster (« déplacez la légende en haut à gauche, 7 pt »). Il renvoie d’abord un **plan de modifications** : la figure révisée et la liste exacte des changements, que vous pouvez comparer avant/après, décocher un par un et appliquer en une seule opération annulable. Lorsqu’une demande nécessite de modifier votre script, l’assistant travaille sur une copie privée, et votre script n’est modifié que lorsque vous cliquez sur **Appliquer**, après enregistrement de deux sauvegardes. Connectez un abonnement ChatGPT (**Continue with ChatGPT**) ou Claude, une clé API DeepSeek, Kimi, Zhipu GLM, MiniMax, Alibaba Bailian, OpenAI, Anthropic et d’autres fournisseurs, ou tout point de terminaison personnalisé compatible ; avec [Pro](#pro), Tavotto Agent est intégré et fonctionne sans clé personnelle. En dehors d’un report explicite dans le fichier d’origine, c’est l’unique voie susceptible de modifier votre script, et elle requiert votre initiative.

Les réponses de l’assistant se sélectionnent et s’ajustent, et le résultat s’affiche aussitôt sur la figure.

![Réglages, Assistants de figure : Tavotto Agent pour les membres Pro en haut, suivi d’OpenAI, Claude, MiniMax, Z.AI et d’autres fournisseurs, chacun doté d’un bouton Connecter.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/connect-ai.png)

### Laisser Codex ou Claude Code intervenir sur votre mise en page

Connecté via le plugin ou **Réglages → Assistants de figure → Éditeurs IA**, un agent peut agencer les figures, harmoniser le style et l’alignement des flèches, textes et formes de votre mise en page, et ajouter des flèches, des étiquettes et des crochets de significativité positionnés par rapport à vos données. Chaque lot de modifications est contrôlé avant enregistrement (à l’intérieur de la page, sans masquer les données ni le texte, dans les plages de corps de police et d’épaisseur de trait exigées par la revue) et apparaît dans votre mise en page ouverte comme une seule opération annulable. [Configuration par assistant](docs/guide/ai-hosts.md).

### Ouvrir un script dans l’environnement dans lequel il s’exécute déjà

Tavotto détecte l’environnement conda, venv ou le Python système pour lequel votre script a été écrit et l’exécute dans cet environnement. Tout paquet manquant est nommé explicitement, et vos environnements ne sont jamais modifiés. Depuis un terminal, `tavotto run -- python figure.py` se rattache aux figures générées par la commande que vous utilisez habituellement ([Bêta](docs/compatibility/tavotto-run.md)).

![Après l’exécution d’un script lié : la bibliothèque de ressources indique fig1_kinetics.py avec 1 figure générée, et la figure produite s’ouvre sur son propre canevas avec ses dimensions et ses dimensions d’origine à droite.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/run-script.png)

### Conserver la mise en page dans le projet et revenir à n’importe quelle version antérieure

Votre mise en page est enregistrée dans le dossier du projet au fil de votre travail : déplacer ou copier ce dossier emporte la mise en page avec lui. La **Chronologie** crée automatiquement un jalon lorsque vous marquez une pause (au plus un toutes les deux minutes) ainsi qu’à chaque exportation, report dans le fichier d’origine, ouverture ou fermeture du projet ; ⌘S (Ctrl+S) permet de nommer la version courante. Comparez un jalon avec le canevas actuel puis restaurez-le ; l’état antérieur à la restauration est lui aussi sauvegardé.

La vue **Modifications** de la chronologie liste chaque modification de la figure en cours, avec ses valeurs avant et après. Chacune peut être annulée séparément ; les autres sont conservées.

![L’onglet Chronologie dans la colonne de droite présentant deux versions nommées, « Three panels » et « Bottom row 52 mm », au-dessus d’une sauvegarde automatique.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/timeline.png)

### Une interface en onze langues

English, 简体中文, 繁體中文, 日本語, 한국어, Deutsch, Español, Français, Italiano, Português (Brasil), Русский. L’interface suit d’abord la langue du système ; vous pouvez la changer dans **Réglages → Général → Langue**.

## Pourquoi l’utiliser

|  | Modifier le script et relancer | Finaliser dans un éditeur vectoriel | Tavotto |
|---|---|---|---|
| Déplacer une légende de 3 mm | Changer un nombre, exécuter, vérifier, recommencer | La faire glisser | La faire glisser |
| Sait qu’il s’agit d’une légende et non de tracés | Dans le code | Non | Oui : titre, légende, graduations, séries, barre de couleurs |
| Les retouches survivent à la prochaine mise à jour des données | Oui | Non, la mise en page manuelle est perdue | Oui, réappliquées sur une nouvelle exécution |
| Plusieurs panneaux sur une page en mm | À la main dans le code | Oui | Oui |
| Contrôle des règles de revue avant exportation | Non | Non | Oui |

Un éditeur vectoriel dédié conserve un jeu d’outils de dessin plus étendu. Mais il ignore que l’objet sur lequel vous venez de cliquer est une légende, et il rompt le lien entre la figure et le code qui l’a produite.

## Pro

Tout ce qui est gratuit aujourd’hui le restera. Pro ajoute de nouvelles fonctionnalités :

| Fonctionnalité | Description |
| --- | --- |
| **Tavotto Agent** | IA intégrée avec quota inclus, sans clé API personnelle |
| **Mise en page auto** | Agence les figures d’une page, ou les sous-graphes d’une figure, en une seule étape |
| **Pinceau de style** (nouveau dans la 1.1) | Enregistre les couleurs, les lignes et les polices d’une figure et les applique en un clic à d’autres figures ou à toute la mise en page |
| **Dessin de schémas** (nouveau dans la 1.1, accès anticipé) | Dessine un schéma vectoriel complet et modifiable à partir du sujet que vous décrivez, avec votre propre abonnement IA |
| **Contrôle avant soumission** | Vérifie chaque figure selon les recommandations aux auteurs, ajuste ce qu’elles stipulent explicitement et enregistre les fichiers avec un rapport, en CMJN si la revue n’accepte rien d’autre |
| **Annoter pour réviser** | Annotez la figure révisée d’un plan de modifications pour obtenir une nouvelle version |
| **Relecture externe** | 20 nouveaux liens de relecture par jour au lieu d’un seul |

Les licences, y compris une formule à vie, sont détaillées sur [tavotto.com/premium](https://www.tavotto.com/premium/). Tavotto n’effectue aucune requête de licence tant que vous n’activez pas un code.

## Premiers pas

### L’application de bureau en trois étapes

1. **Installez l’application.** Ouvrez le fichier `.dmg` ou exécutez le fichier `.exe` téléchargé via les boutons ci-dessus. Le programme d’installation embarque son propre Python avec numpy, matplotlib, pandas, scipy, seaborn et Pillow ; vous n’avez pas besoin d’installer Python séparément. Le téléchargement pèse environ 230 Mo sur macOS (240 Mo pour Intel) et 200 Mo sur Windows.
2. **Ouvrez vos figures ou vos données.** Faites glisser un script matplotlib (`.py`) dans la fenêtre, ouvrez le dossier contenant vos scripts de figures ou choisissez un fichier de données via **Figure à partir de données**. Une courte visite guidée, exécutée dans le véritable espace de travail sur une copie d’exemple, vous accompagne des données brutes jusqu’à l’exportation.
3. **Modifiez et exportez.** Double-cliquez sur un panneau pour éditer son contenu, organisez les panneaux sur la page, puis cliquez sur **Exporter**. Le contrôle avant soumission s’exécute avant toute écriture de fichier.

Le programme d’installation Windows ainsi que chaque exécutable installé sont signés numériquement. Tant que la signature bâtit sa réputation, SmartScreen peut afficher un avertissement au premier lancement : choisissez *Informations complémentaires → Exécuter quand même*, ou vérifiez au préalable l’empreinte du fichier dans `SHA256SUMS.txt` sur la page des versions. En savoir plus : [détails d’installation](docs/guide/install-advanced.md).

### Utilisation depuis un assistant de programmation IA

Une fois l’application de bureau installée, ouvrez **Réglages → Assistants de figure → Éditeurs IA** et cliquez sur **Connecter** sur la ligne de votre éditeur.

| Assistant | Avec l’application de bureau | Sans elle |
| --- | --- | --- |
| Codex | Connecter | [Plugin Codex](#utiliser-tavotto-dans-codex-plugin) |
| Claude Code, WorkBuddy | Connecter | [Plugin (Bêta)](docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta) |
| Cursor, VS Code, Trae, ZCode, Claude Desktop | Connecter | [Générateur de configuration (expérimental)](docs/guide/ai-hosts.md#using-tavotto-from-other-ai-editors-and-clients-experimental) |
| DeepSeek Harness, MiniMax Code | Pas encore | [Paquet (Bêta) ou générateur de configuration](docs/guide/ai-hosts.md#using-tavotto-with-deepseek-harness-beta) |

### pip, Linux et serveurs

```sh
pipx install "tavotto[worker]"
tavotto
```

Votre navigateur s’ouvre sur `http://127.0.0.1:5089`. Python 3.10 ou une version ultérieure est requis ; avec une version plus ancienne, `uv tool install --python 3.12 "tavotto[worker]"` en télécharge une automatiquement. `tavotto --figures <dir>` ouvre directement un dossier de figures. Pour en savoir plus (uv, SSH vers un serveur distant, utilisation de votre propre environnement Python) : [détails d’installation](docs/guide/install-advanced.md).

En Chine continentale, les téléchargements depuis PyPI peuvent se bloquer ; passez par un miroir local :

```sh
pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/
```

## Installer dans un assistant de programmation IA

Cette section couvre l’installation de Codex sans passer par le bouton **Connecter** de l’application de bureau. Tous les autres assistants, ainsi que les détails au-delà des commandes de base, sont documentés dans [la référence complète](docs/guide/ai-hosts.md).

### Utiliser Tavotto dans Codex (plugin)

Vous souhaitez simplement utiliser l’IA dans Tavotto ? Cette section ne vous concerne pas : ouvrez **Réglages → Assistants de figure** dans l’application.

> **Utilisateurs courants : ne clonez pas et ne compilez pas ce dépôt.** L’installation depuis les sources est réservée aux personnes qui développent Tavotto.

| Ce que vous voulez faire | Ce qu’il faut installer |
| --- | --- |
| Codex trace la figure ; vous continuez à la déplacer et l’ajuster dans la fenêtre de bureau Tavotto | L’application de bureau Tavotto + le plugin Codex (aucun moteur Python requis) |
| Utiliser directement le canevas, le contrôle avant soumission, l’édition et l’exportation de Tavotto dans Codex | Le plugin Codex + le moteur Python Tavotto |
| Modifier Tavotto lui-même | Voir « Contributeurs : développer depuis les sources » ci-dessous |

#### L’intégration complète de Codex

Exécutez ces commandes dans un terminal, l’une après l’autre :

```sh
codex plugin marketplace add Tavotto/Tavotto --sparse .agents/plugins
codex plugin add tavotto@tavotto
pipx install "tavotto[worker]"
```

En Chine continentale, si la commande `pipx` se bloque, exécutez plutôt `pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/`.

Ensuite, **fermez votre session Codex actuelle et ouvrez-en une nouvelle.** La compétence (skill) et les outils MCP du plugin ne se rechargent pas à chaud dans une session déjà ouverte. Si vous avez installé le moteur avec `pip`/`pipx`, `tavotto codex install` exécute les deux étapes `codex plugin` pour vous et ignore ce qui fonctionne déjà ; `tavotto codex doctor` se contente d’établir un diagnostic.

<details>
<summary><b>Windows : plugin activé mais sans outils, ou uniquement Codex Desktop (sans Git, sans <code>codex</code> dans le PATH)</b></summary>

Si le plugin apparaît activé mais sans aucun outil, exécutez `tavotto codex install`. Si vous disposez uniquement de Codex Desktop, sautez les deux commandes `codex plugin` et laissez Tavotto s’en charger. Il localise l’interface CLI intégrée dans `%LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe` et, lorsque Codex ne peut pas lancer `git`, télécharge la branche de publication du plugin au format zip puis vérifie chaque fichier par rapport au manifeste de compilation :

```powershell
pipx install "tavotto[worker]"
tavotto codex install
```

Sans le moteur Python, effectuez la même opération manuellement dans PowerShell :

```powershell
$codex = (Get-ChildItem "$env:LOCALAPPDATA\OpenAI\Codex\bin\*\codex.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
$dir = "$env:LOCALAPPDATA\Tavotto\codex-marketplace"
Invoke-WebRequest https://github.com/Tavotto/Tavotto/archive/refs/heads/plugin-stable.zip -OutFile "$env:TEMP\tavotto-plugin-stable.zip"
Expand-Archive "$env:TEMP\tavotto-plugin-stable.zip" $dir -Force
& $codex plugin marketplace add "$dir\Tavotto-plugin-stable"
& $codex plugin add tavotto@tavotto
```

Un catalogue local ne prend pas en charge `codex plugin marketplace upgrade` : mettez à jour avec `tavotto codex upgrade`, ou supprimez `$dir\Tavotto-plugin-stable` puis relancez le téléchargement. Contexte et symptômes : [la référence complète](docs/guide/ai-hosts.md) et [`codex-plugin/README.md`](codex-plugin/README.md).

</details>

Dans la nouvelle session, vous pouvez formuler votre demande ainsi :

> Tracez cette figure avec Tavotto. Exécutez d’abord le contrôle d’état de Tavotto ; ne tracez la figure qu’une fois tout opérationnel, puis ouvrez le résultat dans Tavotto à la fin. N’installez et ne mettez à jour aucun composant qui fonctionne déjà.

Le plugin s’installe dans votre configuration locale `~/.codex` ; il ne se charge donc que dans les interfaces Codex qui lisent les plugins locaux : Codex CLI et l’application de bureau Codex. Une interface qui ne charge pas les plugins locaux (une session hébergée dans le cloud ou une intégration d’IDE ignorant `~/.codex/plugins`) n’affichera jamais les outils Tavotto ; vérifiez d’abord dans une session `codex` en terminal.

#### Transférer uniquement vers l’application de bureau

Installez l’application de bureau ainsi que le plugin (les deux commandes `codex plugin` ci-dessus ; la ligne `pipx` n’est pas nécessaire). Lorsque vous demandez à Codex de « l’ouvrir dans Tavotto », la compétence du plugin transfère la figure au moyen de son propre script, qui repère la CLI intégrée à l’application de bureau :

```sh
python3 <plugin-dir>/skills/tavotto-figure/scripts/handoff.py path/to/figure.py
```

Ne demandez pas à Codex d’exécuter directement `tavotto open` dans ce mode : les programmes d’installation de bureau laissent volontairement votre `PATH` intact, de sorte que cette commande n’existe qu’après une installation PyPI. Conservez le script et sa sortie dans le même répertoire, en privilégiant le PDF vectoriel.

#### Laisser Codex effectuer l’installation

Envoyez intégralement ce message à Codex :

> Suivez exactement la section « Utiliser Tavotto dans Codex (plugin) » du README, comme une installation pour utilisateur courant. Ne clonez pas et ne compilez pas les sources ; n’exécutez ni pnpm, ni npm, ni cargo, ni Tauri, ni les tests, ni une installation editable. Installez uniquement le plugin Codex et le moteur Tavotto dont il a besoin, puis lancez le contrôle d’état ; lorsqu’une nouvelle session est nécessaire, dites-le-moi explicitement et arrêtez-vous.

## Questions fréquentes

**Puis-je modifier un PDF généré par matplotlib ?** Oui, dès lors que le script qui l’a produit se trouve à proximité : `tavotto open figures/Fig1.pdf` l’associe au script du même projet, le réexécute et vous permet d’éditer la figure elle-même plutôt qu’une image aplatie. Un PDF sans script dans le dossier du projet peut tout de même être placé sur une page, aligné, annoté et exporté, mais pas édité en interne.

**Tavotto modifie-t-il mon script ?** Non. Les retouches sont enregistrées sous forme de surcharges dans la mise en page, puis réappliquées lors d’une nouvelle exécution. « Reporter dans le fichier d’origine » est une action explicite, qui peut être verrouillée projet par projet. L’assistant IA facultatif est la seule autre voie pouvant modifier votre script, uniquement à votre demande : il affiche d’abord un plan de modifications et n’écrit dans le script que lorsque vous cliquez sur **Appliquer**.

**Mes données sont-elles envoyées en ligne ?** Non. Le rendu, la mise en page et l’exportation s’exécutent localement sur votre machine. Tavotto ne téléverse ni vos figures, ni vos scripts, ni vos projets, ni vos données, sauf si vous activez une fonctionnalité qui le nécessite, telle qu’un lien de relecture ou Tavotto Agent. Si vous connectez une IA, votre requête est transmise à cette seule IA, via son outil en ligne de commande ou directement vers son API, et nulle part ailleurs. Voir [Confidentialité](#confidentialité).

**Est-ce compatible avec des figures écrites par Claude, Codex ou ChatGPT ?** Oui. Tout script matplotlib fonctionne, y compris les graphiques seaborn et pandas. Avec des agents, conservez le script et sa sortie dans un même dossier et enregistrez la sortie en PDF vectoriel ; le plugin enseigne cette organisation à l’agent.

**Dois-je installer Python ?** Pas pour l’application de bureau, qui embarque le sien. L’installation via PyPI nécessite Python 3.10 à 3.14.

**Tavotto fonctionne-t-il avec R et ggplot2 ?** À titre expérimental. Les figures ggplot2 à panneau unique peuvent côtoyer des figures matplotlib dans une même mise en page ; leurs titres, plages et échelles d’axes, couleurs, barres, points, courbes et barres d’erreur sont modifiables. Tavotto s’appuie sur votre propre installation de R, que **Exécuter avec R** détecte automatiquement. Le périmètre pris en charge figure dans [`docs/support-matrix.json`](docs/support-matrix.json).

**Qu’en est-il des figures plotly ou Pillow ?** Ce ne sont pas des objets matplotlib ; elles ne peuvent donc pas être modifiées en interne. Tavotto vous l’indique clairement et peut demander à l’IA connectée de générer une version matplotlib modifiable dans un nouveau script, sans toucher à l’original.

## Confidentialité

Le rendu, la composition et l’exportation s’effectuent localement ; Tavotto ne téléverse pas vos figures, scripts, projets ou données, sauf si vous utilisez une fonctionnalité qui l’implique, comme un lien de relecture ou Tavotto Agent.

De lui-même, Tavotto :
- recherche les mises à jour au démarrage et télécharge les nouvelles versions en arrière-plan (depuis GitHub Releases, ou `dl.tavotto.cn` selon votre fuseau horaire) ;
- synchronise le catalogue de normes éditoriales au plus une fois par jour ;
- actualise votre licence une fois par jour tant que Pro est activé (et cesse 30 jours après expiration) ;
- met à jour le plugin Codex lorsque Codex est connecté ;
- vérifie l’arrivée de nouveaux commentaires de relecture tant que vous avez un lien de relecture actif.

Les statistiques d’usage anonymes restent **désactivées tant que vous n’avez pas donné votre accord** et ne contiennent jamais de figures, de scripts, de chemins de fichiers ni de texte. Les archives de diagnostic sont enregistrées localement, expurgées des informations sensibles, et ne sont envoyées qu’avec votre confirmation. Détails : [docs/privacy.md](docs/privacy.md) et le [contrat d’événements](docs/analytics/telemetry-events.md). Emplacement des fichiers de Tavotto : [docs/guide/files-and-data.md](docs/guide/files-and-data.md).

Le programme d’installation Windows ainsi que chaque exécutable installé sont signés numériquement, avec le certificat de signature de code Certum du mainteneur ou par l’éditeur d’origine (Python, Microsoft) ; consultez la [politique de signature de code](docs/code-signing-policy.md). Signalez toute faille de sécurité via le [signalement privé](https://github.com/Tavotto/Tavotto/security/advisories/new) plutôt que dans une issue publique.

## Contribuer

Les signalements de bogues et les pull requests sont les bienvenus. Le fichier [CONTRIBUTING.md](CONTRIBUTING.md) détaille comment vérifier une modification, quelles frontières architecturales la base de code préserve et comment fonctionne l’accord de licence contributeur (CLA). Lors de votre première pull request, l’intégration continue vous invitera à signer en ligne avec votre compte GitHub sur [cla.tavotto.com](https://cla.tavotto.com). Pour signaler un problème, **Réglages → Aide et diagnostic → Exporter le diagnostic** rassemble les éléments habituellement nécessaires, clés et chemins personnels masqués. Dans l’application de bureau, **Help → Report an Issue** permet de contacter l’auteur sans compte GitHub.

**Contributeurs : développer depuis les sources.** Cette démarche sert uniquement à modifier Tavotto lui-même et ne constitue jamais un palliatif à un échec d’installation standard (nécessite node et pnpm pour compiler l’interface) :

```sh
git clone https://github.com/Tavotto/Tavotto.git && cd Tavotto
python -m venv .venv && .venv/bin/pip install -e ".[worker,dev]"
.venv/bin/python scripts/fetch_fonts.py   # polices approuvées (absentes de git)
python scripts/build_frontend.py
.venv/bin/tavotto
```

## Construit sur Tavotto

Ces projets s’appuient sur le code open source de Tavotto. Ils sont maintenus par leurs auteurs respectifs et non par le projet Tavotto. Pour y faire figurer le vôtre, ouvrez une pull request.

| Projet | Description |
| --- | --- |
| [omicverse/tavotto-omicos](https://github.com/omicverse/tavotto-omicos) | L’environnement d’exécution Figure Studio d’OmicOS, une version modifiée de Tavotto |
| [eveque-dev/fig-weave](https://github.com/eveque-dev/fig-weave) | Édition de figures scientifiques pour Python et R |
| [hongzhongDaLv/r-tavotto-web](https://github.com/hongzhongDaLv/r-tavotto-web) | Un éditeur ggplot2 qui exécute R dans le navigateur via WebR |
| [pawafa666-eng/plot-workbench](https://github.com/pawafa666-eng/plot-workbench) | Un poste de travail local Windows pour graphiques scientifiques, avec modèles et import Excel/CSV |
| [ljpyztd-cyber/BatFig-Public](https://github.com/ljpyztd-cyber/BatFig-Public) | Un éditeur local de figures Matplotlib dédié à la recherche sur les batteries et les matériaux |
| [w1-23/WORKBENCH](https://github.com/w1-23/WORKBENCH) | Un atelier autonome pour figures réutilisant les modules d’édition de Tavotto |

Merci également à toutes les personnes qui ont contribué au code — en particulier [kingside33](https://github.com/kingside33) pour les graphiques SVG calculés — ainsi qu’à toutes celles qui ont signalé un problème.

## Soutenir le projet

Tavotto est gratuit, open source et maintenu par une seule personne. S’il vous fait gagner du temps, vous pouvez soutenir son développement par un don ponctuel ou mensuel sur **Ko-fi**, ou via Alipay / WeChat Pay sur **爱发电** (afdian). Ce soutien est entièrement volontaire et ne débloque aucune fonctionnalité ; son utilisation et le mur des soutiens figurent sur [tavotto.com/support](https://www.tavotto.com/support/).

<p>
  <a href="https://ko-fi.com/tavotto"><img alt="Soutenir Tavotto sur Ko-fi" src="https://img.shields.io/badge/Support%20on%20Ko--fi-FF5E5B?style=for-the-badge&logo=kofi&logoColor=white"></a>
  <a href="https://afdian.com/a/Tavotto"><img alt="Soutenir Tavotto sur Afdian" src="https://img.shields.io/badge/%E5%9C%A8%E7%88%B1%E5%8F%91%E7%94%B5%E6%94%AF%E6%8C%81-946CE6?style=for-the-badge"></a>
</p>

### Sponsors

Les soutiens du palier **Sponsor** à 50 $/mois sur [Ko-fi](https://ko-fi.com/tavotto/tiers) (ou de la formule 赞助人 sur [爱发电](https://afdian.com/a/tavotto)) apparaissent ici avec leur avatar pendant toute la durée de leur parrainage. L’image se met à jour automatiquement.

<a href="https://www.tavotto.com/support/"><img src="https://www.tavotto.com/api/supporters/sponsors" alt="Sponsors de Tavotto" width="720"></a>

## Licence

[AGPL-3.0-only](LICENSE).

Utiliser Tavotto, le modifier et l’exécuter au sein de votre laboratoire ne fait l’objet d’aucune restriction, et **les figures et fichiers PDF que vous produisez avec lui vous appartiennent intégralement** — la licence ne s’étend pas à vos travaux. Les obligations portent uniquement sur la distribution : si vous remettez un Tavotto modifié à des tiers, ou si vous l’exploitez comme service réseau à leur intention, le code source correspondant doit être mis à disposition de ces utilisateurs.

### Contributions

Les contributions sont acceptées au titre du Tavotto Contributor License Agreement, qui vous permet de **conserver le droit d’auteur sur votre contribution** tout en autorisant le projet à la distribuer sous la licence communautaire et, le cas échéant, selon des conditions commerciales distinctes. Le ou les titulaires des droits d’auteur de Tavotto peuvent proposer des éditions sous licence séparée.

Lorsque vous ouvrez votre première pull request, la CI vous invite à signer en ligne le CLA individuel avec votre compte GitHub sur [cla.tavotto.com](https://cla.tavotto.com). L’accord prend effet dès contre-signature par le titulaire des droits. Consultez [CONTRIBUTING.md](CONTRIBUTING.md) et [docs/legal/](docs/legal/) pour plus de détails, notamment pour les contributions d’entreprises.

### Marque

**Tavotto™** est une marque non déposée du projet Tavotto. Une licence de droit d’auteur open source ne vaut pas licence de marque : les forks sont bienvenus et peuvent indiquer qu’ils reposent sur Tavotto, mais ne doivent pas se présenter comme la version officielle. Voir [TRADEMARKS.md](TRADEMARKS.md).

---

Si Tavotto vous fait gagner un après-midi sur votre prochaine figure, pensez à ajouter une étoile au dépôt.
