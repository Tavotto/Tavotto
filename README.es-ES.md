<h1 align="center">Tavotto: deje listas para publicación sus figuras científicas generadas con IA</h1>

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
  <b>Español</b> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.fr-FR.md">Français</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.it-IT.md">Italiano</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.pt-BR.md">Português (Brasil)</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ru-RU.md">Русский</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/hero-window.png" width="100%"
       alt="Ventana de escritorio de Tavotto en macOS con la composición guardada en el proyecto, el panel (a) seleccionado y su posición, tamaño y escala en la columna de propiedades.">
</p>

**La IA dibujó su figura científica. Tavotto™ la deja lista para publicación.** Tavotto es una herramienta gratuita y de código abierto para dar el acabado final a figuras científicas. Abre la figura que un asistente de IA o su propio script ya generó (matplotlib y, de forma experimental, ggplot2), o bien dibuja una directamente a partir de su archivo de datos, y le permite ajustar títulos, leyendas, curvas y la composición de página sobre un lienzo. Su script permanece intacto, sus modificaciones se guardan en la carpeta del proyecto y, antes de exportar, la figura se verifica conforme a un perfil editorial (tamaño mínimo de fuente, ancho de columna y dpi).

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/demo.gif" width="100%"
       alt="Demostración de edición dentro de una figura: haga doble clic en la figura (a) para entrar en ella, seleccione la leyenda, arrástrela a una nueva ubicación y aumente su tamaño de fuente de 8 a 10 pt mientras la figura se vuelve a dibujar.">
</p>

## Descarga

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS.dmg"><img alt="Descargar para macOS, Apple Silicon" src="https://img.shields.io/badge/macOS-Apple%20Silicon-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS-Intel.dmg"><img alt="Descargar para macOS, Intel" src="https://img.shields.io/badge/macOS-Intel-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-Windows-Setup.exe"><img alt="Descargar para Windows, x64" src="https://img.shields.io/badge/Windows-x64-2868b7?style=for-the-badge&logo=windows&logoColor=white&labelColor=1b1b18"></a>
  <br>
  <a href="#pip-linux-y-servidores"><img alt="Instalar desde PyPI" src="https://img.shields.io/badge/PyPI-pipx%20install-2868b7?style=for-the-badge&logo=pypi&logoColor=white&labelColor=1b1b18"></a>
  <a href="#uso-de-tavotto-en-codex-complemento"><img alt="Instalar el complemento de Codex" src="https://img.shields.io/badge/Codex-plugin-2868b7?style=for-the-badge&logo=openai&logoColor=white&labelColor=1b1b18"></a>
  <a href="docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta"><img alt="Instalar el complemento de Claude Code" src="https://img.shields.io/badge/Claude%20Code-plugin%20(Beta)-2868b7?style=for-the-badge&logo=claude&logoColor=white&labelColor=1b1b18"></a>
</p>

<p align="center"><sub>Requiere <b>macOS 14+</b> en Apple Silicon, <b>macOS 15+</b> en Intel o Windows x64 (Windows on ARM no se compila ni se verifica). Linux se ejecuta desde PyPI (beta). La definición oficial de plataformas compatibles se mantiene en un único lugar: <a href="docs/support-matrix.json"><code>docs/support-matrix.json</code></a>.</sub></p>

## Qué puede hacer

### Comenzar desde un archivo de datos

Seleccione un archivo CSV, TSV o Excel mediante **Figura a partir de datos** y Tavotto mostrará varias propuestas de gráfico en una vista previa amplia. Bajo la vista previa se indica exactamente con qué se construyó la figura (grupos, valores, filas excluidas y el motivo), junto con una lista breve que solo pregunta lo que requiere su confirmación, como si las barras de error representan DE, EEM o IC del 95 %. No se crea ninguna figura hasta que usted pulsa **Crear figura editable**. Con una IA conectada (con Pro, Tavotto Agent de forma predeterminada), al abrir un archivo de datos se ejecuta **Comprender datos**, que envía el nombre de la tabla, los nombres de las columnas y estadísticas resumidas a esa IA; si el encabezado no es claro, puede enviar unas pocas líneas sin procesar que contengan valores de los datos. **Preparar los datos con IA** envía el contenido del archivo para ordenarlo en una tabla y se inicia automáticamente para archivos de trayectorias de simulación, estructuras y registros. Qué envía cada función y cómo desactivarlo: [docs/privacy.md](docs/privacy.md).

La **galería** muestra cada tipo de gráfico con datos de ejemplo; elija uno y sustituya los datos por los suyos. Además de barras, líneas, dispersión y cajas, incluye gráficos especializados como los de bosque, de volcán, de Bland-Altman, de ajuste de picos, de Sankey, de radar, de enjambre SHAP y de crestas. También puede añadir una figura de un artículo y representar sus datos con el mismo tipo de gráfico y los mismos colores. Esa imagen solo se envía a la IA que haya conectado, y no se copian sus valores ni sus marcas de significación.

### Editar dentro de la figura

Haga doble clic en un panel y Tavotto ejecutará su script una sola vez manteniendo el objeto `Figure` de matplotlib en memoria. Seleccione el título, una marca, una curva, la leyenda o una flecha desde el árbol de elementos o directamente sobre el lienzo, y modifique su tamaño, color, patrón de trazo o posición; al arrastrar, el elemento sigue al cursor del mouse y matplotlib vuelve a renderizar una sola vez al soltarlo. [Qué se puede editar](docs/guide/editing-reference.md).

Las comparaciones entre grupos pueden llevar marcas de significación: elija dos grupos, introduzca un valor P y se dibujarán la llave y los asteriscos. El valor P lo aporta usted; Tavotto no realiza ninguna prueba estadística.

![Edición dentro de la figura (a): el árbol de elementos a la izquierda, la página visible con el título seleccionado y su contenido, fuente, tamaño y color a la derecha.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/canvas-edit.png)

### Componer varias figuras en una sola página

Coloque paneles sobre una página medida en milímetros con el tamaño exacto en que los dibujó su script, ajústelos y alinéelos, agrúpelos en filas y cuadrículas, añada etiquetas (a)(b)(c) y trace encima flechas, barras de escala y recuadros de aumento. Para diagramas y retoques finales, el lienzo también ofrece herramientas de pluma y lápiz, edición de nodos, operaciones de buscatrazos, degradados y máscaras de recorte; todo lo que dibuje se exporta a PDF, SVG, EPS y PNG tal como aparece en el lienzo.

![El lienzo: figuras (a), (b) y (c) dispuestas en una página de 150 × 125 mm, con (a) seleccionada y sus valores X, Y, ancho y alto en milímetros a la derecha.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/layout.png)

### Verificar y exportar para envío editorial

**Exportar** genera archivos PDF con texto vectorial real, además de PNG, TIFF y SVG (PNG y TIFF entre 300 y 1200 dpi; también EPS cuando se exporta una sola figura respaldada por un script). En paralelo, la figura se comprueba frente a un perfil editorial a su tamaño físico final: textos por debajo del tamaño mínimo de fuente, ancho de columna incorrecto o imágenes ráster de baja resolución. Los hallazgos se clasifican en por corregir, por revisar, no verificables y sugerencias. Nunca bloquean el botón **Exportar**; cualquier punto pendiente queda registrado en un informe de revisión previa al envío junto con los archivos exportados. Un PDF de lienzo completo incluye un marcador y una capa por cada panel. [Formatos, niveles y perfiles](docs/guide/export-and-preflight.md).

**Compartir para revisión** convierte una figura o una composición en un enlace que los coautores pueden abrir en su navegador, sin instalar nada, para comentar elementos concretos. Sus observaciones regresan a la pestaña **Revisión**, donde el asistente puede transformarlas en un plan de cambios.

![El cuadro de diálogo de exportación: página completa o cada figura por separado, PDF y PNG a 600 dpi, y las comprobaciones de Legibilidad general mostrando 1 sugerencia.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/preflight.png)

### Pedir cambios a su IA y revisar el plan antes de aplicarlo

Indique al asistente qué desea modificar («mueva la leyenda a la esquina superior izquierda, 7 pt»). Primero le devolverá un **plan de cambios**: la figura revisada y las modificaciones exactas, que podrá comparar antes y después, desmarcar elemento por elemento y aplicar como un único paso reversible. Cuando una solicitud requiere tocar su script, el asistente trabaja sobre una copia privada y su script solo se escribe al pulsar **Aplicar**, después de guardar dos copias de respaldo. Puede conectar una suscripción de ChatGPT (**Continue with ChatGPT**) o de Claude, una clave API de DeepSeek, Kimi, Zhipu GLM, MiniMax, Alibaba Bailian, OpenAI, Anthropic y otros proveedores, o cualquier punto de conexión compatible personalizado; con [Pro](#pro), el Tavotto Agent integrado funciona sin necesidad de una clave propia. Salvo el volcado explícito, esta es la única vía que modifica su script y siempre debe iniciarla usted.

Las respuestas del asistente se pueden seleccionar y ajustar, y el resultado aparece al momento en la figura.

![Configuración, Asistentes de figuras: Tavotto Agent para miembros Pro en la parte superior, seguido de OpenAI, Claude, MiniMax, Z.AI y otros proveedores, cada uno con un botón Conectar.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/connect-ai.png)

### Permitir que Codex o Claude Code trabajen en su composición

Conectado mediante el complemento o desde **Configuración → Asistentes de figuras → Editores de IA**, un agente puede ordenar figuras, reestilizar y alinear las flechas, textos y formas de su composición, así como añadir flechas, etiquetas y corchetes de significación estadística ubicados con referencia a sus datos. Cada lote se verifica antes de guardarse (dentro de los márgenes de la página, sin cubrir datos ni texto, dentro del tamaño de fuente y grosor de línea exigidos por la revista) y aparece en su composición abierta como un único paso reversible. [Configuración por asistente](docs/guide/ai-hosts.md).

### Abrir un script en el entorno en que ya funciona

Tavotto busca el entorno conda, venv o el Python del sistema para el que fue escrito su script y lo ejecuta allí. Si falta algún paquete, indica exactamente cuál es, sin modificar jamás sus entornos. Desde una terminal, `tavotto run -- python figure.py` se acopla a las figuras producidas por el comando que usted ya utiliza ([Beta](docs/compatibility/tavotto-run.md)).

![Tras ejecutar un script vinculado: la biblioteca de recursos muestra fig1_kinetics.py con 1 figura generada, y la figura resultante se abre en su propio lienzo con su tamaño actual y tamaño original a la derecha.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/run-script.png)

### Guardar la composición junto al proyecto y volver a cualquier versión anterior

Su composición se guarda en la carpeta del proyecto a medida que trabaja, de modo que al mover o copiar la carpeta, la composición viaja con ella. La **Línea de tiempo** guarda un punto automáticamente cuando hace una pausa al editar (como máximo uno cada dos minutos), así como al exportar, volcar cambios, abrir o cerrar el proyecto; con ⌘S (Ctrl+S) puede asignar un nombre a la versión actual. Compare cualquier punto con el lienzo actual y restáurelo; el estado previo a la restauración también se conserva.

La vista **Cambios** de la línea de tiempo muestra cada cambio de la figura actual con sus valores anterior y posterior. Puede deshacer cualquiera por separado y conservar los demás.

![La pestaña Línea de tiempo en la columna derecha mostrando dos versiones con nombre, «Three panels» y «Bottom row 52 mm», por encima de una versión automática.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/timeline.png)

### Interfaz en once idiomas

English, 简体中文, 繁體中文, 日本語, 한국어, Deutsch, Español, Français, Italiano, Português (Brasil), Русский. Al principio la interfaz sigue el idioma del sistema; puede cambiarlo en **Configuración → General → Idioma**.

## Por qué usarlo

|  | Editar el script y volver a ejecutar | Retocar en un editor vectorial | Tavotto |
|---|---|---|---|
| Mover una leyenda 3 mm | Cambiar un número, ejecutar, revisar y repetir | Arrastrarla | Arrastrarla |
| Sabe que es una leyenda y no trazados | En el código | No | Sí: título, leyenda, marcas, series, barra de colores |
| Las ediciones sobreviven al actualizar los datos | Sí | No, la maquetación manual se pierde | Sí, vuelven a aplicarse en una nueva ejecución |
| Varios paneles en una página en mm | A mano en el código | Sí | Sí |
| Comprobación de normas editoriales antes de exportar | No | No | Sí |

Un editor vectorial dedicado sigue ofreciendo un conjunto más amplio de herramientas de dibujo. Sin embargo, no sabe que el elemento en el que hizo clic es una leyenda y desvincula la figura del código que la generó.

## Pro

Todo lo que hoy es gratuito seguirá siendo gratuito. Pro añade nuevas funciones:

| Función | Descripción |
| --- | --- |
| **Tavotto Agent** | IA integrada con cuota incluida, sin necesidad de clave API propia |
| **Disposición automática** | Organiza las figuras de una página, o los subgráficos de una figura, en un solo paso |
| **Pincel de estilo** (nuevo en 1.1) | Guarda los colores, las líneas y las fuentes de una figura y los aplica con un clic a otras figuras o a toda la composición |
| **Dibujo de esquemas** (nuevo en 1.1, acceso anticipado) | Dibuja un esquema vectorial completo y editable a partir del tema que escriba, con su propia suscripción de IA |
| **Revisión previa al envío** | Comprueba cada figura según las instrucciones para autores, ajusta lo que establecen explícitamente y guarda los archivos con un informe, en CMYK si la revista no acepta otra cosa |
| **Revisar con notas** | Deje notas en la figura revisada de un plan de cambios para obtener una nueva versión |
| **Revisión externa** | 20 enlaces de revisión nuevos al día en lugar de uno |

Las licencias, incluida una opción vitalicia, se detallan en [tavotto.com/premium](https://www.tavotto.com/premium/). Tavotto no realiza ninguna solicitud de licencia hasta que usted activa un código.

## Primeros pasos

### Aplicación de escritorio en tres pasos

1. **Instale la aplicación.** Abra el archivo `.dmg` o ejecute el `.exe` descargado con los botones de arriba. El instalador incluye su propio entorno de Python con numpy, matplotlib, pandas, scipy, seaborn y Pillow, por lo que no necesita instalar Python aparte. La descarga pesa alrededor de 230 MB en macOS (240 MB en Intel) y 200 MB en Windows.
2. **Abra sus figuras o sus datos.** Arrastre un script de matplotlib (`.py`) a la ventana, abra la carpeta que contiene sus scripts de figuras o seleccione un archivo de datos mediante **Figura a partir de datos**. Un breve recorrido guiado, ejecutado en el espacio de trabajo real sobre una copia de ejemplo, lo acompaña paso a paso desde los datos hasta la exportación.
3. **Edite y exporte.** Haga doble clic en un panel para editar en su interior, acomode los paneles en la página y pulse **Exportar**. Antes de escribir cualquier archivo se ejecuta la revisión previa al envío.

El instalador de Windows y cada archivo ejecutable que instala cuentan con firma de código. Mientras la firma consolida su reputación, SmartScreen puede mostrar un aviso en la primera ejecución: elija *Más información → Ejecutar de todas formas*, o verifique primero el archivo con `SHA256SUMS.txt` en la página de lanzamientos. Más información: [detalles de instalación](docs/guide/install-advanced.md).

### Uso desde un asistente de programación con IA

Con la aplicación de escritorio instalada, abra **Configuración → Asistentes de figuras → Editores de IA** y pulse **Conectar** en la fila correspondiente a su editor.

| Asistente | Con la aplicación de escritorio | Sin ella |
| --- | --- | --- |
| Codex | Conectar | [Complemento de Codex](#uso-de-tavotto-en-codex-complemento) |
| Claude Code, WorkBuddy | Conectar | [Complemento (Beta)](docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta) |
| Cursor, VS Code, Trae, ZCode, Claude Desktop | Conectar | [Generador de configuración (experimental)](docs/guide/ai-hosts.md#using-tavotto-from-other-ai-editors-and-clients-experimental) |
| DeepSeek Harness, MiniMax Code | Todavía no | [Paquete (Beta) o generador de configuración](docs/guide/ai-hosts.md#using-tavotto-with-deepseek-harness-beta) |

### pip, Linux y servidores

```sh
pipx install "tavotto[worker]"
tavotto
```

Su navegador se abrirá en `http://127.0.0.1:5089`. Se requiere Python 3.10 o posterior; si cuenta con una versión anterior, `uv tool install --python 3.12 "tavotto[worker]"` descarga una compatible automáticamente. Con `tavotto --figures <dir>` se abre directamente una carpeta de figuras. Más opciones (uv, SSH a un servidor remoto, uso de su propio entorno de Python): [detalles de instalación](docs/guide/install-advanced.md).

En China continental, las descargas desde PyPI pueden quedarse detenidas; en ese caso, instale desde un servidor espejo local:

```sh
pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/
```

## Instalación en un asistente de programación con IA

Esta es la instalación de Codex sin utilizar el botón **Conectar** de la aplicación de escritorio. Los demás asistentes, así como todo lo que va más allá de los comandos básicos, se describen en [la referencia completa](docs/guide/ai-hosts.md).

### Uso de Tavotto en Codex (complemento)

¿Solo desea usar IA dentro de Tavotto? Entonces no necesita esta sección: abra **Configuración → Asistentes de figuras** en la aplicación.

> **Usuarios habituales: no clonen ni compilen este repositorio.** La instalación desde el código fuente es únicamente para quienes desarrollan Tavotto.

| Qué desea hacer | Qué debe instalar |
| --- | --- |
| Codex dibuja la figura y usted sigue arrastrándola y ajustándola en la ventana de escritorio de Tavotto | Aplicación de escritorio de Tavotto + complemento de Codex (no se necesita el motor de Python) |
| Usar las herramientas de lienzo, revisión previa al envío, edición y exportación de Tavotto directamente dentro de Codex | Complemento de Codex + motor de Python de Tavotto |
| Modificar el propio Tavotto | Consulte «Colaboradores: desarrollo desde el código fuente» más abajo |

#### Integración completa con Codex

Ejecute estos comandos en una terminal, uno por uno:

```sh
codex plugin marketplace add Tavotto/Tavotto --sparse .agents/plugins
codex plugin add tavotto@tavotto
pipx install "tavotto[worker]"
```

En China continental, si la línea de `pipx` se detiene, ejecute en su lugar `pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/`.

Después, **cierre su sesión actual de Codex e inicie una nueva.** La habilidad y las herramientas MCP del complemento no se recargan en caliente en una sesión ya abierta. Si instaló el motor con `pip`/`pipx`, `tavotto codex install` ejecuta por usted los dos pasos de `codex plugin` y omite lo que ya funciona correctamente; `tavotto codex doctor` solo diagnostica.

<details>
<summary><b>Windows: complemento habilitado pero sin herramientas, o solo Codex Desktop (sin Git y sin <code>codex</code> en el PATH)</b></summary>

Si el complemento aparece habilitado pero sin herramientas, ejecute `tavotto codex install`. Si solo tiene instalado Codex Desktop, omita las dos líneas de `codex plugin` y deje que Tavotto se encargue. Localiza automáticamente el CLI incluido en `%LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe` y, cuando Codex no puede ejecutar `git`, descarga la rama de publicación del complemento en formato zip y comprueba cada archivo frente al manifiesto de compilación:

```powershell
pipx install "tavotto[worker]"
tavotto codex install
```

Sin el motor de Python, realice el mismo procedimiento manualmente en PowerShell:

```powershell
$codex = (Get-ChildItem "$env:LOCALAPPDATA\OpenAI\Codex\bin\*\codex.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
$dir = "$env:LOCALAPPDATA\Tavotto\codex-marketplace"
Invoke-WebRequest https://github.com/Tavotto/Tavotto/archive/refs/heads/plugin-stable.zip -OutFile "$env:TEMP\tavotto-plugin-stable.zip"
Expand-Archive "$env:TEMP\tavotto-plugin-stable.zip" $dir -Force
& $codex plugin marketplace add "$dir\Tavotto-plugin-stable"
& $codex plugin add tavotto@tavotto
```

Un catálogo local no dispone de `codex plugin marketplace upgrade`: actualice con `tavotto codex upgrade`, o elimine `$dir\Tavotto-plugin-stable` y repita la descarga. Contexto y síntomas: [la referencia completa](docs/guide/ai-hosts.md) y [`codex-plugin/README.md`](codex-plugin/README.md).

</details>

En la nueva sesión puede indicar lo siguiente:

> Dibuje esta figura con Tavotto. Ejecute primero la comprobación de estado de Tavotto; dibuje únicamente cuando todo esté en orden y abra el resultado en Tavotto al finalizar. No instale ni actualice ningún componente que ya esté funcionando.

El complemento se instala en su configuración local `~/.codex`, de modo que solo se carga en entornos de Codex que leen complementos locales: Codex CLI y la aplicación de escritorio Codex. Un entorno que no carga complementos locales (una sesión alojada en la nube o una integración de IDE que ignora `~/.codex/plugins`) nunca mostrará las herramientas de Tavotto; compruebe primero en una sesión de `codex` en terminal.

#### Entrega únicamente a la aplicación de escritorio

Instale la aplicación de escritorio más el complemento (los dos comandos `codex plugin` anteriores; la línea de `pipx` no es necesaria). Cuando pida a Codex que «lo abra en Tavotto», la habilidad del complemento entrega la figura mediante su propio script, que encuentra el CLI integrado en la aplicación de escritorio:

```sh
python3 <plugin-dir>/skills/tavotto-figure/scripts/handoff.py path/to/figure.py
```

No indique a Codex que ejecute directamente `tavotto open` en esta modalidad: los instaladores de escritorio dejan su `PATH` deliberadamente intacto, por lo que ese comando solo existe tras una instalación desde PyPI. Mantenga el script y su salida en el mismo directorio y dé preferencia a PDF vectorial.

#### Dejar que Codex haga la instalación

Envíe este mensaje completo a Codex:

> Siga exactamente la sección «Uso de Tavotto en Codex (complemento)» del README como una instalación para usuario habitual. No clone ni compile el código fuente; no ejecute pnpm, npm, cargo, Tauri, pruebas ni una instalación editable. Instale únicamente el complemento de Codex y el motor de Tavotto que necesita, y luego ejecute la comprobación de estado; si se requiere una nueva sesión, indíquemelo explícitamente y deténgase.

## Preguntas frecuentes

**¿Puedo editar un PDF generado por matplotlib?** Sí, siempre que el script que lo produjo esté junto a él: `tavotto open figures/Fig1.pdf` lo vincula con el script dentro del mismo proyecto, vuelve a ejecutarlo y le permite editar la figura real, no una imagen aplanada. Un PDF sin script en la carpeta del proyecto puede igualmente colocarse en una página, alinearse, anotarse y exportarse, pero no editarse en su interior.

**¿Tavotto modifica mi script?** No. Las ediciones se guardan como ajustes en la composición y vuelven a aplicarse en una nueva ejecución. «Volcar en el archivo original» es una acción explícita y puede bloquearse por proyecto. El asistente de IA opcional es la otra vía que puede modificar su script, y solo cuando usted lo solicita: primero presenta un plan de cambios y únicamente escribe en el script cuando pulsa **Aplicar**.

**¿Se suben mis datos a internet?** No. El renderizado, la composición y la exportación se ejecutan en su equipo. Tavotto no sube sus figuras, scripts, proyectos ni datos a menos que usted elija una función que lo requiera, como un enlace de revisión o Tavotto Agent. Si conecta una IA, su solicitud se envía únicamente a esa IA, mediante su herramienta de línea de comandos o directamente a su API, y a ningún otro lugar. Consulte [Privacidad](#privacidad).

**¿Funciona con figuras escritas por Claude, Codex o ChatGPT?** Sí. Cualquier script de matplotlib es compatible, incluidos los gráficos de seaborn y pandas. Cuando trabaje con agentes, mantenga el script y su salida en una misma carpeta y guarde la salida en PDF vectorial; el complemento enseña al agente esta convención.

**¿Necesito instalar Python?** No para la aplicación de escritorio, que ya incluye su propio Python. La instalación desde PyPI requiere Python 3.10 a 3.14.

**¿Funciona con R y ggplot2?** De forma experimental. Las figuras de ggplot2 de un solo panel pueden convivir en una composición junto a figuras de matplotlib, y es posible editar sus títulos, rangos y escalas de ejes, colores, barras, puntos, líneas y barras de error. Utiliza su propia instalación de R, que **Ejecutar con R** detecta automáticamente. El alcance cubierto figura en [`docs/support-matrix.json`](docs/support-matrix.json).

**¿Qué ocurre con las figuras de plotly o Pillow?** No son objetos de matplotlib, por lo que no pueden editarse en su interior. Tavotto lo indica expresamente y puede pedir a su IA conectada una versión editable en matplotlib como un script nuevo, dejando intacto el original.

## Privacidad

El renderizado, la composición y la exportación se realizan de forma local; Tavotto no sube sus figuras, scripts, proyectos ni datos a menos que usted elija una función que lo haga, como un enlace de revisión o Tavotto Agent.

Por iniciativa propia, Tavotto:
- comprueba si hay actualizaciones al iniciar y descarga las nuevas versiones en segundo plano (desde GitHub Releases o desde `dl.tavotto.cn`, según su zona horaria);
- sincroniza el catálogo de normas editoriales como máximo una vez al día;
- actualiza su licencia una vez al día mientras Pro esté activado (dejando de hacerlo 30 días después de su vencimiento);
- actualiza el complemento de Codex cuando Codex está conectado;
- consulta si hay nuevos comentarios de revisión mientras usted mantiene activo un enlace de revisión.

Las estadísticas de uso anónimas permanecen **desactivadas hasta que usted dé su consentimiento** y nunca contienen figuras, scripts, rutas ni texto. Los paquetes de diagnóstico se guardan localmente, se anonimizan y solo se envían si usted lo confirma. Más detalles: [docs/privacy.md](docs/privacy.md) y el [contrato de eventos](docs/analytics/telemetry-events.md). Dónde guarda Tavotto sus archivos: [docs/guide/files-and-data.md](docs/guide/files-and-data.md).

El instalador de Windows y cada archivo ejecutable que instala cuentan con firma de código, emitida con el certificado de firma de código Certum del mantenedor o por el editor original (Python, Microsoft); consulte la [política de firma de código](docs/code-signing-policy.md). Informe problemas de seguridad mediante el [reporte privado](https://github.com/Tavotto/Tavotto/security/advisories/new), no mediante una incidencia pública.

## Cómo contribuir

Los informes de errores y las solicitudes de extracción (PR) son bienvenidos. [CONTRIBUTING.md](CONTRIBUTING.md) explica cómo verificar un cambio, qué límites arquitectónicos preserva el código base y cómo funciona el Acuerdo de Licencia de Colaborador (CLA). Cuando abra su primera PR, CI le solicitará firmarlo en línea con su cuenta de GitHub en [cla.tavotto.com](https://cla.tavotto.com). Al informar un fallo, **Configuración → Ayuda y diagnóstico → Exportar diagnóstico** recopila lo que suele necesitarse, con claves y rutas personales ya redactadas. En la aplicación de escritorio, **Help → Report an Issue** permite contactar con el autor sin necesidad de cuenta de GitHub.

**Colaboradores: desarrollo desde el código fuente.** Esta vía es exclusivamente para modificar Tavotto, nunca una alternativa ante una instalación habitual fallida (requiere node y pnpm para compilar la interfaz):

```sh
git clone https://github.com/Tavotto/Tavotto.git && cd Tavotto
python -m venv .venv && .venv/bin/pip install -e ".[worker,dev]"
.venv/bin/python scripts/fetch_fonts.py   # fuentes aprobadas (no incluidas en git)
python scripts/build_frontend.py
.venv/bin/tavotto
```

## Proyectos basados en Tavotto

Estos proyectos se construyen sobre el código abierto de Tavotto. Son mantenidos por sus respectivos autores, no por el proyecto Tavotto. Para añadir el suyo a la lista, abra una solicitud de extracción.

| Proyecto | Descripción |
| --- | --- |
| [omicverse/tavotto-omicos](https://github.com/omicverse/tavotto-omicos) | El entorno de ejecución Figure Studio de OmicOS, una versión modificada de Tavotto |
| [eveque-dev/fig-weave](https://github.com/eveque-dev/fig-weave) | Edición de figuras científicas para Python y R |
| [hongzhongDaLv/r-tavotto-web](https://github.com/hongzhongDaLv/r-tavotto-web) | Un editor de ggplot2 que ejecuta R en el navegador mediante WebR |
| [pawafa666-eng/plot-workbench](https://github.com/pawafa666-eng/plot-workbench) | Un entorno de trabajo local en Windows para gráficos científicos, con plantillas e importación desde Excel/CSV |
| [ljpyztd-cyber/BatFig-Public](https://github.com/ljpyztd-cyber/BatFig-Public) | Un editor local de figuras de Matplotlib orientado a la investigación en baterías y materiales |
| [w1-23/WORKBENCH](https://github.com/w1-23/WORKBENCH) | Un entorno independiente para figuras que reutiliza los módulos de edición de Tavotto |

Gracias también a todas las personas que han contribuido con código, especialmente a [kingside33](https://github.com/kingside33) por los gráficos SVG computacionales, y a quienes han informado de problemas.

## Apoye el proyecto

Tavotto es gratuito, de código abierto y lo mantiene una sola persona. Si le ahorra tiempo, puede apoyar su desarrollo: con una aportación puntual o mensual en **Ko-fi**, o mediante Alipay / WeChat Pay en **爱发电** (afdian). El apoyo es voluntario y no desbloquea funciones; en qué se invierte y el muro de patrocinadores pueden consultarse en [tavotto.com/support](https://www.tavotto.com/support/).

<p>
  <a href="https://ko-fi.com/tavotto"><img alt="Apoyar a Tavotto en Ko-fi" src="https://img.shields.io/badge/Support%20on%20Ko--fi-FF5E5B?style=for-the-badge&logo=kofi&logoColor=white"></a>
  <a href="https://afdian.com/a/Tavotto"><img alt="Apoyar a Tavotto en Afdian" src="https://img.shields.io/badge/%E5%9C%A8%E7%88%B1%E5%8F%91%E7%94%B5%E6%94%AF%E6%8C%81-946CE6?style=for-the-badge"></a>
</p>

### Patrocinadores

Quienes apoyan en el nivel **Sponsor** de 50 $/mes en [Ko-fi](https://ko-fi.com/tavotto/tiers) (o en el plan 赞助人 de [爱发电](https://afdian.com/a/tavotto)) aparecen aquí con su avatar mientras dure su patrocinio. La imagen se actualiza automáticamente.

<a href="https://www.tavotto.com/support/"><img src="https://www.tavotto.com/api/supporters/sponsors" alt="Patrocinadores de Tavotto" width="720"></a>

## Licencia

[AGPL-3.0-only](LICENSE).

Usar Tavotto, modificarlo y ejecutarlo dentro de su laboratorio no tiene restricciones, y **las figuras y archivos PDF que produzca con él son completamente suyos**: la licencia no alcanza a su obra. Las obligaciones se aplican a la distribución: si entrega una versión modificada de Tavotto a terceros, o la ofrece como servicio en red para ellos, debe poner a su disposición el código fuente correspondiente.

### Contribuciones

Las contribuciones se aceptan bajo el Acuerdo de Licencia de Colaborador de Tavotto, que le permite **conservar los derechos de autor de su contribución** mientras autoriza al proyecto a distribuirla bajo la licencia comunitaria y, cuando corresponda, bajo condiciones comerciales separadas. Los titulares de los derechos de autor de Tavotto pueden ofrecer ediciones con licencias independientes.

Al abrir su primera solicitud de extracción, CI le invitará a firmar en línea el CLA individual con su cuenta de GitHub en [cla.tavotto.com](https://cla.tavotto.com). El acuerdo entra en vigor una vez refrendado por el titular de los derechos. Consulte [CONTRIBUTING.md](CONTRIBUTING.md) y [docs/legal/](docs/legal/) para conocer más detalles, incluidas las contribuciones corporativas.

### Marca comercial

**Tavotto™** es una marca comercial no registrada del proyecto Tavotto. Una licencia de derechos de autor de código abierto no es una licencia de marca: las bifurcaciones son bienvenidas y pueden indicar que se basan en Tavotto, pero no deben presentarse como la distribución oficial. Consulte [TRADEMARKS.md](TRADEMARKS.md).

---

Si Tavotto le ahorra una tarde en su próxima figura, considere darle una estrella al repositorio.
