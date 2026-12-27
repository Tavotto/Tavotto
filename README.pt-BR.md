<h1 align="center">Tavotto: deixe figuras científicas geradas por IA prontas para publicação</h1>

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
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.it-IT.md">Italiano</a> ·
  <b>Português (Brasil)</b> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ru-RU.md">Русский</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/hero-window.png" width="100%"
       alt="Janela do aplicativo desktop do Tavotto no macOS com o layout salvo no projeto, o painel (a) selecionado e sua posição, tamanho e escala na coluna de propriedades.">
</p>

**A IA gerou a sua figura científica. O Tavotto™ a deixa pronta para publicação.** O Tavotto é uma ferramenta gratuita e de código aberto para o acabamento de figuras científicas. Ele abre a figura que um assistente de IA ou o seu próprio script já gerou (matplotlib e, em caráter experimental, ggplot2) — ou cria uma diretamente a partir do seu arquivo de dados — para que você ajuste títulos, legendas, curvas e o layout da página em uma prancheta. O script permanece intacto, as alterações são salvas na pasta do projeto e, antes de exportar, a figura passa por verificação segundo um perfil editorial (tamanho mínimo de fonte, largura de coluna, dpi).

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/demo.gif" width="100%"
       alt="Demonstração de edição dentro de uma figura: clique duplo na figura (a) para abri-la, seleção da legenda, arraste para uma nova posição e aumento do tamanho da fonte de 8 para 10 pt enquanto a figura é redesenhada.">
</p>

## Baixar

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS.dmg"><img alt="Baixar para macOS, Apple Silicon" src="https://img.shields.io/badge/macOS-Apple%20Silicon-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS-Intel.dmg"><img alt="Baixar para macOS, Intel" src="https://img.shields.io/badge/macOS-Intel-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-Windows-Setup.exe"><img alt="Baixar para Windows, x64" src="https://img.shields.io/badge/Windows-x64-2868b7?style=for-the-badge&logo=windows&logoColor=white&labelColor=1b1b18"></a>
  <br>
  <a href="#pip-linux-e-servidores"><img alt="Instalar via PyPI" src="https://img.shields.io/badge/PyPI-pipx%20install-2868b7?style=for-the-badge&logo=pypi&logoColor=white&labelColor=1b1b18"></a>
  <a href="#como-usar-o-tavotto-no-codex-plugin"><img alt="Instalar o plugin do Codex" src="https://img.shields.io/badge/Codex-plugin-2868b7?style=for-the-badge&logo=openai&logoColor=white&labelColor=1b1b18"></a>
  <a href="docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta"><img alt="Instalar o plugin do Claude Code" src="https://img.shields.io/badge/Claude%20Code-plugin%20(Beta)-2868b7?style=for-the-badge&logo=claude&logoColor=white&labelColor=1b1b18"></a>
</p>

<p align="center"><sub>Requer <b>macOS 14+</b> em Apple Silicon, <b>macOS 15+</b> em Intel ou Windows x64 (Windows on ARM não é compilado nem verificado). No Linux, execute via PyPI (beta). O suporte oficial é definido em um único arquivo: <a href="docs/support-matrix.json"><code>docs/support-matrix.json</code></a>.</sub></p>

## O que o Tavotto faz

### Comece a partir de um arquivo de dados

Selecione um arquivo CSV, TSV ou Excel em **Figura a partir de dados** e o Tavotto apresenta diversas opções de gráfico em uma pré-visualização ampla. Uma linha abaixo da pré-visualização informa exatamente com base em que a figura foi construída (grupos, valores, linhas descartadas e o motivo), e uma lista enxuta pergunta apenas o que exige sua confirmação — por exemplo, se as barras de erro representam DP, EPM ou IC de 95%. Nenhuma figura é gerada até você clicar em **Criar figura editável**. Com uma IA vinculada (no Pro, o Tavotto Agent por padrão), **Entender dados** é executado ao abrir um arquivo de dados e envia o nome da tabela, os nomes das colunas e estatísticas descritivas para essa IA; quando o cabeçalho não está claro, pode enviar também algumas linhas brutas contendo valores de dados. **Preparar dados com IA** envia o conteúdo do arquivo para organizá-lo em uma tabela e inicia automaticamente para trajetórias de simulação, arquivos de estrutura e registros (logs). O que cada recurso envia e como desativá-lo: [docs/privacy.md](docs/privacy.md).

A **galeria** mostra cada tipo de gráfico com dados de exemplo; escolha um e troque os dados pelos seus. Além de barras, linhas, dispersão e caixas, há gráficos especializados como forest plot, volcano plot, Bland-Altman, ajuste de picos, Sankey, radar, beeswarm SHAP e ridgeline. Você também pode adicionar uma figura de um artigo e desenhar seus dados com o mesmo tipo de gráfico e as mesmas cores. Essa imagem é enviada somente à IA que você conectou, e seus valores e marcas de significância não são copiados.

### Edite diretamente dentro da figura

Dê um clique duplo em um painel e o Tavotto executa seu script uma vez, mantendo o objeto `Figure` do matplotlib em memória. Selecione o título, as marcas de escala, uma curva, a legenda ou uma seta na árvore de elementos ou diretamente na prancheta e ajuste tamanho, cor, tracejado ou posição; ao arrastar, o elemento acompanha o ponteiro do mouse e o matplotlib só redesenha uma vez quando você solta o botão. [O que pode ser editado](docs/guide/editing-reference.md).

Comparações entre grupos podem receber marcas de significância: escolha dois grupos, informe um valor P, e a chave e os asteriscos são desenhados. O valor P é fornecido por você; o Tavotto não faz testes estatísticos.

![Edição dentro da figura (a): árvore de elementos à esquerda, página em exibição com o título selecionado e, à direita, conteúdo, fonte, tamanho e cor.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/canvas-edit.png)

### Componha várias figuras em uma mesma página

Posicione os painéis em uma página medida em milímetros, nas dimensões exatas geradas pelo script, alinhe com encaixe magnético, organize em linhas e grades, adicione rótulos (a)(b)(c) e desenhe setas, barras de escala e caixas de ampliação por cima. Para esquemas e acabamentos, a prancheta também oferece caneta e lápis, edição de pontos de ancoragem, operações de pathfinder, gradientes e máscaras de recorte — tudo o que você desenha é exportado para PDF, SVG, EPS e PNG exatamente como aparece na prancheta.

![A prancheta: figuras (a), (b) e (c) dispostas em uma página de 150 × 125 mm, com (a) selecionada e seus valores de X, Y, L e A em milímetros à direita.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/layout.png)

### Verifique e exporte para submissão

**Exportar** gera PDFs com texto vetorial real, além de PNG, TIFF e SVG (PNG e TIFF de 300 a 1200 dpi; também EPS ao exportar individualmente uma figura baseada em script). Em paralelo, a figura é verificada no tamanho físico final de impressão contra um perfil de periódico: texto abaixo do limite mínimo de fonte, largura de coluna inadequada e imagens raster em baixa resolução. Os apontamentos são classificados em: a corrigir, a revisar, não verificável e sugestões. Eles nunca bloqueiam o botão **Exportar**; qualquer item pendente fica registrado no relatório de verificação pré-submissão gravado junto aos arquivos. O PDF da prancheta inteira inclui um marcador e uma camada para cada painel. [Formatos, níveis e perfis](docs/guide/export-and-preflight.md).

**Compartilhar para revisão** transforma uma figura ou um layout em um link que coautores podem abrir no navegador, sem instalar nada, para comentar elementos específicos. Os comentários retornam à aba **Revisão**, onde o assistente pode convertê-los em um plano de alterações.

![Diálogo de exportação: página inteira ou cada figura separadamente, PDF e PNG a 600 dpi e verificação contra Legibilidade geral exibindo 1 sugestão.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/preflight.png)

### Peça alterações à IA e revise o plano antes de aplicar

Diga ao assistente o que deseja mudar ("mova a legenda para o canto superior esquerdo, 7 pt"). Primeiro, ele devolve um **plano de alterações**: a figura revisada e a lista exata de modificações, que você pode comparar lado a lado (antes e depois), desmarcar item por item e aplicar em uma única etapa reversível. Quando uma solicitação exige alterar o script, o assistente trabalha em uma cópia isolada, e o seu script só é gravado quando você clica em **Aplicar** — após dois backups serem salvos automaticamente. Vincule uma assinatura ChatGPT (**Continue with ChatGPT**) ou Claude, uma chave de API de DeepSeek, Kimi, Zhipu GLM, MiniMax, Alibaba Bailian, OpenAI, Anthropic e outros provedores, ou qualquer endpoint personalizado compatível; com o [Pro](#pro), o Tavotto Agent integrado funciona sem chave própria. Além da gravação explícita no arquivo original, este é o único caminho capaz de alterar o seu script, e somente quando você o aciona.

As respostas do assistente podem ser selecionadas e ajustadas, com o resultado exibido na hora na figura.

![Configurações, Assistentes de figuras: Tavotto Agent para assinantes Pro no topo, seguido por OpenAI, Claude, MiniMax, Z.AI e outros provedores, cada um com o botão Vincular.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/connect-ai.png)

### Deixe o Codex ou o Claude Code trabalharem no seu layout

Conectado pelo plugin ou em **Configurações → Assistentes de figuras → Editores de IA**, o agente pode organizar figuras, padronizar e alinhar setas, textos e formas no seu layout, além de inserir setas, rótulos e colchetes de significância ancorados aos seus dados. Cada lote de alterações é verificado antes de ser salvo (dentro dos limites da página, sem cobrir dados ou texto, respeitando tamanho de fonte e espessura de linha do periódico) e aparece no layout aberto como uma única etapa reversível. [Configuração para cada assistente](docs/guide/ai-hosts.md).

### Execute o script no ambiente em que ele já funciona

O Tavotto identifica o ambiente conda, venv ou Python do sistema para o qual o script foi escrito e o executa ali. Se algum pacote estiver ausente, ele informa o nome exato, sem jamais modificar seus ambientes. No terminal, `tavotto run -- python figure.py` conecta-se às figuras geradas pelo comando que você já utiliza ([Beta](docs/compatibility/tavotto-run.md)).

![Após executar um script vinculado: a biblioteca de recursos exibe fig1_kinetics.py com 1 figura gerada, e a figura produzida abre em uma prancheta própria, com tamanho atual e tamanho original à direita.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/run-script.png)

### Mantenha o layout no projeto e volte a qualquer versão anterior

O layout é salvo continuamente na pasta do projeto enquanto você trabalha; assim, mover ou copiar a pasta leva o layout junto. A **Linha do tempo** registra automaticamente um ponto quando você faz uma pausa na edição (no máximo um a cada dois minutos), bem como ao exportar, gravar de volta, abrir ou fechar o projeto; ⌘S (Ctrl+S) atribui um nome à versão atual. Compare qualquer versão com a prancheta atual e restaure-a quando precisar; o estado anterior à restauração também é salvo.

A visualização **Alterações** da linha do tempo lista cada alteração da figura atual com os valores antes e depois. Qualquer uma pode ser desfeita separadamente, e as demais permanecem.

![Aba Linha do tempo na coluna direita listando duas versões nomeadas, "Três painéis" e "Linha inferior 52 mm", acima de uma versão automática.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/timeline.png)

### Interface em onze idiomas

English, 简体中文, 繁體中文, 日本語, 한국어, Deutsch, Español, Français, Italiano, Português (Brasil), Русский. No início, a interface segue o idioma do sistema; você pode mudá-lo em **Configurações → Geral → Idioma**.

## Por que usar

|  | Editar o script e reexecutar | Finalizar em um editor vetorial | Tavotto |
|---|---|---|---|
| Mover a legenda em 3 mm | Alterar um número, executar, conferir, repetir | Arrastar | Arrastar |
| Sabe que é uma legenda, não vetores soltos | No código | Não | Sim: título, legenda, marcas de escala, séries, barra de cores |
| As edições resistem à próxima atualização de dados | Sim | Não, o layout manual se perde | Sim, são reaplicadas em uma nova reexecução |
| Vários painéis em uma página em mm | Manualmente no código | Sim | Sim |
| Regras do periódico verificadas antes de exportar | Não | Não | Sim |

Um editor vetorial dedicado continua oferecendo um conjunto mais amplo de ferramentas de desenho. Porém, ele não sabe que o objeto clicado é uma legenda — e rompe o vínculo entre a figura e o código que a produziu.

## Pro

Tudo o que é gratuito hoje continuará gratuito. O Pro acrescenta novos recursos:

| Recurso | Descrição |
| --- | --- |
| **Tavotto Agent** | IA integrada com franquia de uso, sem necessidade de chave de API própria |
| **Layout automático** | Organiza as figuras de uma página, ou os subgráficos de uma figura, em uma única etapa |
| **Pincel de estilo** (novo na 1.1) | Salva as cores, as linhas e as fontes de uma figura e as aplica com um clique a outras figuras ou ao layout inteiro |
| **Desenho de esquemas** (novo na 1.1, acesso antecipado) | Desenha um esquema vetorial completo e editável a partir do tema que você escrever, com sua própria assinatura de IA |
| **Verificação pré-submissão** | Confere cada figura conforme as diretrizes para autores, ajusta o que elas determinam explicitamente e salva os arquivos com um relatório, em CMYK quando o periódico não aceita outro formato |
| **Revisão por comentários** | Deixe notas na figura revisada de um plano de alterações para obter uma nova versão |
| **Revisão externa** | 20 novos links de revisão por dia, em vez de um |

As modalidades de licença, incluindo a opção vitalícia, estão detalhadas em [tavotto.com/premium](https://www.tavotto.com/premium/). O Tavotto não faz nenhuma requisição de licença até que você ative um código.

## Primeiros passos

### Aplicativo desktop em três etapas

1. **Instale.** Abra o arquivo `.dmg` ou execute o `.exe` pelos botões acima. O instalador já inclui um Python próprio com numpy, matplotlib, pandas, scipy, seaborn e Pillow, dispensando a instalação manual do Python. O download tem cerca de 230 MB no macOS (240 MB para Intel) e 200 MB no Windows.
2. **Abra suas figuras ou seus dados.** Arraste um script matplotlib (`.py`) para a janela, abra a pasta que contém os scripts das suas figuras ou escolha um arquivo de dados em **Figura a partir de dados**. Um tour guiado breve, executado no espaço de trabalho real sobre uma cópia de exemplo, acompanha uma figura dos dados até a exportação.
3. **Edite e exporte.** Dê um clique duplo em um painel para editar o conteúdo interno, organize os painéis na página e clique em **Exportar**. A verificação pré-submissão é executada antes de qualquer arquivo ser gravado.

O instalador para Windows e todos os arquivos de programa instalados por ele são assinados digitalmente. Enquanto a assinatura ainda consolida reputação, o SmartScreen pode exibir um aviso na primeira execução: selecione *Mais informações → Executar assim mesmo*, ou confira o arquivo com `SHA256SUMS.txt` na página de lançamento antes de prosseguir. Mais detalhes: [detalhes de instalação](docs/guide/install-advanced.md).

### Uso a partir de um assistente de programação com IA

Com o aplicativo desktop instalado, abra **Configurações → Assistentes de figuras → Editores de IA** e clique em **Vincular** na linha do seu editor.

| Assistente | Com o aplicativo desktop | Sem o aplicativo desktop |
| --- | --- | --- |
| Codex | Vincular | [Plugin do Codex](#como-usar-o-tavotto-no-codex-plugin) |
| Claude Code, WorkBuddy | Vincular | [Plugin (Beta)](docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta) |
| Cursor, VS Code, Trae, ZCode, Claude Desktop | Vincular | [Gerador de configuração (experimental)](docs/guide/ai-hosts.md#using-tavotto-from-other-ai-editors-and-clients-experimental) |
| DeepSeek Harness, MiniMax Code | Ainda não suportado | [Pacote (Beta) ou gerador de configuração](docs/guide/ai-hosts.md#using-tavotto-with-deepseek-harness-beta) |

### pip, Linux e servidores

```sh
pipx install "tavotto[worker]"
tavotto
```

O navegador abrirá em `http://127.0.0.1:5089`. É necessário Python 3.10 ou superior; se a sua versão for mais antiga, `uv tool install --python 3.12 "tavotto[worker]"` baixa uma versão compatível automaticamente. O comando `tavotto --figures <dir>` abre diretamente uma pasta de figuras. Mais opções (uv, SSH para servidor remoto, uso do seu próprio ambiente Python): [detalhes de instalação](docs/guide/install-advanced.md).

Na China continental, downloads do PyPI podem travar; nesse caso, instale usando um espelho local:

```sh
pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/
```

## Instalar em um assistente de programação com IA

Instruções de instalação no Codex sem usar o botão **Vincular** do aplicativo desktop. Todos os demais assistentes e detalhes além dos comandos estão na [referência completa](docs/guide/ai-hosts.md).

### Como usar o Tavotto no Codex (plugin)

Quer usar IA apenas dentro do Tavotto? Você não precisa desta seção: basta abrir **Configurações → Assistentes de figuras** no aplicativo.

> **Usuários comuns: não clonem nem compilem este repositório.** A instalação a partir do código-fonte destina-se exclusivamente a quem desenvolve o próprio Tavotto.

| O que você quer fazer | O que instalar |
| --- | --- |
| O Codex cria a figura; você continua arrastando e ajustando na janela desktop do Tavotto | Aplicativo desktop do Tavotto + plugin do Codex (não precisa do motor Python) |
| Usar a prancheta, a verificação pré-submissão, a edição e a exportação do Tavotto diretamente no Codex | Plugin do Codex + motor Python do Tavotto |
| Modificar o próprio Tavotto | Veja "Contribuidores: desenvolvimento a partir do código-fonte" abaixo |

#### Integração completa com o Codex

Execute estes comandos no terminal, um de cada vez:

```sh
codex plugin marketplace add Tavotto/Tavotto --sparse .agents/plugins
codex plugin add tavotto@tavotto
pipx install "tavotto[worker]"
```

Na China continental, se a linha do `pipx` travar, execute `pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/`.

Em seguida, **feche a sessão atual do Codex e inicie uma nova.** A skill e as ferramentas MCP do plugin não são recarregadas automaticamente em uma sessão já aberta. Se você instalou o motor com `pip`/`pipx`, o comando `tavotto codex install` executa as duas etapas do `codex plugin` automaticamente e ignora o que já estiver funcionando; `tavotto codex doctor` apenas faz o diagnóstico.

<details>
<summary><b>Windows: plugin ativado mas sem ferramentas, ou apenas Codex Desktop instalado (sem Git, sem <code>codex</code> no PATH)</b></summary>

Se o plugin aparecer ativado mas sem ferramentas disponíveis, execute `tavotto codex install`. Se você tiver apenas o Codex Desktop, pule as duas linhas `codex plugin` e deixe o Tavotto cuidar disso. Ele localiza a CLI embutida em `%LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe` e, quando o Codex não consegue executar `git`, baixa a branch de lançamento do plugin em formato zip e valida cada arquivo contra o manifesto de compilação:

```powershell
pipx install "tavotto[worker]"
tavotto codex install
```

Sem o motor Python, faça o mesmo manualmente no PowerShell:

```powershell
$codex = (Get-ChildItem "$env:LOCALAPPDATA\OpenAI\Codex\bin\*\codex.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
$dir = "$env:LOCALAPPDATA\Tavotto\codex-marketplace"
Invoke-WebRequest https://github.com/Tavotto/Tavotto/archive/refs/heads/plugin-stable.zip -OutFile "$env:TEMP\tavotto-plugin-stable.zip"
Expand-Archive "$env:TEMP\tavotto-plugin-stable.zip" $dir -Force
& $codex plugin marketplace add "$dir\Tavotto-plugin-stable"
& $codex plugin add tavotto@tavotto
```

Um marketplace local não dispõe de `codex plugin marketplace upgrade`: atualize com `tavotto codex upgrade` ou exclua `$dir\Tavotto-plugin-stable` e repita o download. Contexto e sintomas: [referência completa](docs/guide/ai-hosts.md) e [`codex-plugin/README.md`](codex-plugin/README.md).

</details>

Na nova sessão, você pode pedir:

> Desenhe esta figura com o Tavotto. Execute primeiro a verificação de integridade do Tavotto; só desenhe depois que ela estiver aprovada e abra o resultado no Tavotto ao final. Não instale nem atualize nenhum componente que já esteja funcionando.

O plugin é instalado na sua configuração local `~/.codex`; portanto, só é carregado em interfaces do Codex que leem plugins locais: a CLI do Codex e o aplicativo desktop do Codex. Ambientes que não carregam plugins locais (sessões hospedadas na nuvem ou integrações de IDE que ignoram `~/.codex/plugins`) nunca exibirão as ferramentas do Tavotto; verifique primeiro em uma sessão `codex` no terminal.

#### Apenas enviar para o aplicativo desktop

Instale o aplicativo desktop mais o plugin (os dois comandos `codex plugin` acima; a linha `pipx` não é necessária). Quando você pedir ao Codex para "abrir no Tavotto", a skill do plugin encaminha a figura por meio de seu próprio script, que encontra a CLI dentro do aplicativo desktop:

```sh
python3 <plugin-dir>/skills/tavotto-figure/scripts/handoff.py path/to/figure.py
```

Não peça ao Codex para executar um `tavotto open` direto nesse fluxo: os instaladores desktop preservam deliberadamente o seu `PATH`, de modo que esse comando só existe após uma instalação via PyPI. Mantenha o script e o arquivo de saída no mesmo diretório e dê preferência ao PDF vetorial.

#### Deixe o Codex fazer a instalação

Envie esta mensagem integralmente ao Codex:

> Siga exatamente a seção "Como usar o Tavotto no Codex (plugin)" do README como uma instalação de usuário comum. Não clone nem compile o código-fonte; não execute pnpm, npm, cargo, Tauri, testes nem uma instalação editável. Instale apenas o plugin do Codex e o motor do Tavotto de que ele precisa e, em seguida, execute a verificação de integridade; se for necessária uma nova sessão, avise-me explicitamente e pare.

## Perguntas frequentes

**Posso editar um PDF gerado pelo matplotlib?** Sim, desde que o script que o gerou esteja ao lado dele: `tavotto open figures/Fig1.pdf` associa o arquivo ao script no mesmo projeto, faz a reexecução e permite editar a própria figura, não uma imagem achatada. Um PDF sem script na pasta do projeto ainda pode ser colocado na página, organizado, anotado e exportado, mas não editado internamente.

**O Tavotto altera o meu script?** Não. As edições são salvas como sobreposições no layout e reaplicadas a cada reexecução. **Gravar no arquivo original** é uma ação explícita e pode ser bloqueada por projeto. O assistente de IA opcional é o único outro meio de modificar o script — e somente quando você solicita: ele exibe primeiro um plano de alterações e só grava no script quando você clica em **Aplicar**.

**Meus dados são enviados para a nuvem?** Não. Renderização, composição e exportação ocorrem localmente no seu computador. O Tavotto não envia suas figuras, scripts, projetos ou dados, a menos que você acione um recurso que exija envio, como um link de revisão ou o Tavotto Agent. Quando você vincula uma IA, a requisição vai diretamente para essa IA, pela ferramenta de linha de comando dela ou direto à API, e para nenhum outro lugar. Consulte [Privacidade](#privacidade).

**Funciona com figuras escritas por Claude, Codex ou ChatGPT?** Sim. Qualquer script matplotlib funciona, incluindo gráficos feitos com seaborn e pandas. Ao trabalhar com agentes, mantenha o script e o arquivo de saída na mesma pasta e salve a saída em PDF vetorial; o plugin ensina essa convenção ao agente.

**Preciso instalar o Python?** Não para o aplicativo desktop, que já traz seu próprio Python. A instalação via PyPI requer Python 3.10 a 3.14.

**Funciona com R e ggplot2?** De forma experimental. Figuras ggplot2 de painel único podem coexistir com figuras matplotlib no mesmo layout, permitindo editar títulos, intervalos e escalas dos eixos, cores, barras, pontos, linhas e barras de erro. O Tavotto utiliza sua própria instalação do R, localizada por **Executar com R**. O escopo suportado consta em [`docs/support-matrix.json`](docs/support-matrix.json).

**E figuras feitas com plotly ou Pillow?** Como não são objetos matplotlib, não podem ser editadas internamente. O Tavotto avisa sobre isso e pode pedir à IA vinculada uma versão matplotlib editável em um novo script, preservando o original intacto.

## Privacidade

Renderização, composição e exportação são locais; o Tavotto não envia suas figuras, scripts, projetos ou dados, salvo quando você opta por um recurso que exige envio, como um link de revisão ou o Tavotto Agent.

Por iniciativa própria, o Tavotto:
- verifica se há atualizações ao iniciar e baixa novas versões em segundo plano (do GitHub Releases ou de `dl.tavotto.cn`, conforme o fuso horário);
- sincroniza o catálogo de normas de periódicos no máximo uma vez por dia;
- renova a verificação da sua licença uma vez por dia enquanto o Pro estiver ativado (cessando 30 dias após a expiração);
- atualiza o plugin do Codex quando o Codex está vinculado;
- consulta novos comentários de revisão enquanto você tiver um link de revisão ativo.

As estatísticas anônimas de uso permanecem **desativadas até você consentir** e nunca incluem figuras, scripts, caminhos de arquivo ou textos. Pacotes de diagnóstico são salvos localmente, passam por remoção de dados sensíveis e só são enviados mediante sua confirmação. Detalhes: [docs/privacy.md](docs/privacy.md) e o [contrato de eventos](docs/analytics/telemetry-events.md). Onde o Tavotto armazena seus arquivos: [docs/guide/files-and-data.md](docs/guide/files-and-data.md).

O instalador para Windows e todos os arquivos de programa instalados por ele são assinados digitalmente com o certificado Certum de assinatura de código do mantenedor ou pelo distribuidor original (Python, Microsoft); consulte a [política de assinatura de código](docs/code-signing-policy.md). Relate vulnerabilidades de segurança por meio do [canal privado de relato](https://github.com/Tavotto/Tavotto/security/advisories/new), não em uma issue pública.

## Contribuir

Issues e pull requests são bem-vindos. O arquivo [CONTRIBUTING.md](CONTRIBUTING.md) descreve como verificar alterações, quais limites a base de código preserva e como funciona o Acordo de Licença de Contribuidor (CLA). Ao abrir seu primeiro PR, a CI solicitará a assinatura online com sua conta GitHub em [cla.tavotto.com](https://cla.tavotto.com). Ao relatar um bug, **Configurações → Ajuda e diagnóstico → Exportar diagnóstico** reúne as informações geralmente necessárias, já com chaves e caminhos pessoais removidos. No aplicativo desktop, **Help → Report an Issue** envia a mensagem ao autor sem exigir conta no GitHub.

**Contribuidores: desenvolvimento a partir do código-fonte.** Este caminho destina-se apenas a modificar o próprio Tavotto, nunca como alternativa para uma instalação comum que falhou (requer node e pnpm para compilar a interface):

```sh
git clone https://github.com/Tavotto/Tavotto.git && cd Tavotto
python -m venv .venv && .venv/bin/pip install -e ".[worker,dev]"
.venv/bin/python scripts/fetch_fonts.py   # fontes aprovadas (fora do git)
python scripts/build_frontend.py
.venv/bin/tavotto
```

## Projetos baseados no Tavotto

Estes projetos se baseiam no código aberto do Tavotto. Eles são mantidos por seus respectivos autores, não pelo projeto Tavotto. Para listar o seu, abra um pull request.

| Projeto | Descrição |
| --- | --- |
| [omicverse/tavotto-omicos](https://github.com/omicverse/tavotto-omicos) | Runtime do Figure Studio do OmicOS, uma versão modificada do Tavotto |
| [eveque-dev/fig-weave](https://github.com/eveque-dev/fig-weave) | Edição de figuras científicas para Python e R |
| [hongzhongDaLv/r-tavotto-web](https://github.com/hongzhongDaLv/r-tavotto-web) | Editor ggplot2 que executa R no navegador por meio do WebR |
| [pawafa666-eng/plot-workbench](https://github.com/pawafa666-eng/plot-workbench) | Ambiente local para Windows voltado a gráficos de pesquisa, com modelos e importação de Excel/CSV |
| [ljpyztd-cyber/BatFig-Public](https://github.com/ljpyztd-cyber/BatFig-Public) | Editor local de figuras Matplotlib para pesquisa em baterias e materiais |
| [w1-23/WORKBENCH](https://github.com/w1-23/WORKBENCH) | Bancada independente de figuras que reutiliza os módulos de edição do Tavotto |

Agradecemos também a todas as pessoas que contribuíram com código — em especial a [kingside33](https://github.com/kingside33) pelos gráficos computacionais em SVG — e a todos que relataram problemas.

## Apoie o projeto

O Tavotto é gratuito, de código aberto e mantido por uma única pessoa. Se ele economiza o seu tempo, você pode apoiar o desenvolvimento de forma avulsa ou mensal no **Ko-fi**, ou via Alipay / WeChat Pay no **爱发电** (afdian). O apoio é voluntário e não desbloqueia recursos; o destino dos recursos e o mural de apoiadores estão em [tavotto.com/support](https://www.tavotto.com/support/).

<p>
  <a href="https://ko-fi.com/tavotto"><img alt="Apoiar o Tavotto no Ko-fi" src="https://img.shields.io/badge/Support%20on%20Ko--fi-FF5E5B?style=for-the-badge&logo=kofi&logoColor=white"></a>
  <a href="https://afdian.com/a/Tavotto"><img alt="Apoiar o Tavotto no Afdian" src="https://img.shields.io/badge/%E5%9C%A8%E7%88%B1%E5%8F%91%E7%94%B5%E6%94%AF%E6%8C%81-946CE6?style=for-the-badge"></a>
</p>

### Patrocinadores

Apoiadores no nível **Sponsor** de US$ 50/mês no [Ko-fi](https://ko-fi.com/tavotto/tiers) (ou no plano 赞助人 no [爱发电](https://afdian.com/a/tavotto)) aparecem aqui com seu avatar enquanto mantiverem o patrocínio. A imagem é atualizada automaticamente.

<a href="https://www.tavotto.com/support/"><img src="https://www.tavotto.com/api/supporters/sponsors" alt="Patrocinadores do Tavotto" width="720"></a>

## Licença

[AGPL-3.0-only](LICENSE).

Usar o Tavotto, modificá-lo e executá-lo internamente no seu laboratório são atividades irrestritas, e **as figuras e PDFs que você produz com ele pertencem integralmente a você** — a licença não se estende ao seu trabalho. As obrigações aplicam-se à distribuição: se você fornecer uma versão modificada do Tavotto a terceiros, ou operá-la como serviço em rede para outras pessoas, o código-fonte correspondente deve ser disponibilizado a esses usuários.

### Contribuições

As contribuições são aceitas sob o Tavotto Contributor License Agreement (CLA), que permite a você **manter os direitos autorais da sua contribuição**, autorizando o projeto a distribuí-la sob a licença comunitária e, quando aplicável, sob termos comerciais distintos. Os titulares dos direitos autorais do Tavotto podem oferecer edições licenciadas separadamente.

Ao abrir seu primeiro pull request, a CI solicitará que você assine o CLA Individual online com sua conta GitHub em [cla.tavotto.com](https://cla.tavotto.com). O acordo passa a vigorar após a contrassinatura do titular dos direitos. Consulte [CONTRIBUTING.md](CONTRIBUTING.md) e [docs/legal/](docs/legal/) para mais detalhes, inclusive sobre contribuições corporativas.

### Marca registrada

**Tavotto™** é uma marca não registrada do projeto Tavotto. Uma licença de direitos autorais de código aberto não constitui licença de marca: forks são bem-vindos e podem informar que são baseados no Tavotto, mas não devem se apresentar como o lançamento oficial. Consulte [TRADEMARKS.md](TRADEMARKS.md).

---

Se o Tavotto poupar uma tarde inteira na sua próxima figura, considere dar uma estrela ao repositório.
