# ReStreet Mod Switcher

<p align="center">
  <a href="https://recomplauncher.com/game/restreet-mod-switcher">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://recomplauncher.com/assets/press/launcher/badge-dark.svg">
      <img src="https://recomplauncher.com/assets/press/launcher/badge-light.svg" alt="Get ReStreet Mod Switcher on RecompLauncher">
    </picture>
  </a>
</p>

[English](#english) · [Português de Portugal](#português-de-portugal) · [Español](#español)

[Mod Switcher Discord / Discord do Mod Switcher](https://discord.gg/7hHPCxbJR6) · [ReStreet on Thunderstore / ReStreet no Thunderstore](https://thunderstore.io/c/restreet/)

## English

ReStreet Mod Switcher is a launcher fork of [SamuelitoDaVila’s ReStreet](https://github.com/samuelit0davila/fifa-street-pc-port), the PC port of FIFA Street (2012). Use **Mods → Profiles** to switch between **Vanilla** and your installed mods. Each mod runs offline with its own game folder and World Tour saves.

### Play with RecompLauncher

Use the **Windows x64 portable ZIP** or the **Linux x64 AppImage or tarball** from v0.3.7. In RecompLauncher, add the extracted folder with **Developer tools → Add a build**, then choose your FIFA Street (2012) Xbox 360 ISO in Easy Setup. Enable the verified ReStreet base download and allow room for both the extracted game and a local ISO copy for future rebuilds. **Play** opens ReStreet Mod Switcher, where you can install or select mods and start the game. Display, graphics, game and Switcher language, keyboard controls and online mode can also be changed from RecompLauncher’s game settings. For a managed install, saves are in `recompdata/saves` and mods are in `recompdata/Mods`. Recomp Achievements supports 26 offline FIFA Street achievements through the existing game runtime; mod profiles are marked Casual.

### Install from GitHub Releases

1. Download **ReStreet-Mod-Switcher-Setup.exe** from the [Windows releases](https://github.com/smelbravo/restreet-mod-switcher/releases).
2. Run the v0.2.1 installer, choose an empty destination and select your own FIFA Street (2012) Xbox 360 ISO. An internet connection is required. Setup downloads [ReStreet 2.1.5](https://github.com/samuelit0davila/fifa-street-pc-port/releases/tag/v2.1.5-online-beta), checks its SHA-256, installs the base game from your ISO and adds the Mod Switcher launcher.
3. Open `FifaStreetLauncher.exe` in that folder and test **Vanilla**. Windows x64 and the WebView2 Runtime are required for the Mods interface. Back up `Documents\fifastreet` before installing mods.

To build the installer from source, run `./Installer/BuildSwitcherSetup.ps1 -Output ./dist/ReStreet-Mod-Switcher-Setup.exe` with the .NET 8 SDK on Windows.

### Update an existing installation

To update from an earlier build, including the previous v0.2.0, close the game and launcher, then select your existing Mod Switcher folder in the v0.2.1 installer. The update keeps your game and mod files, settings and World Tour save locations. With this build, the launcher can offer future Mod Switcher releases with a verified installer.

### Find mods on Thunderstore

Open **Mods → Thunderstore** to browse the ReStreet community. **View package** opens the author’s page and installation instructions. **Download ZIP** starts the download in your browser. Follow the author’s instructions to install the package.

In **v0.2.1**, click **Install mod**. The launcher copies Vanilla into the mod’s own `Game` folder and installs the package there. Its World Tour saves are kept separately. Open the team catalogue from **Mods** or **Matches** and click a crest to see the squad, positions and attributes.

Mod authors can follow the [Thunderstore packaging guide](docs/THUNDERSTORE-PACKAGING.md).

### Install the manual profiles

1. In the new installation, make two independent copies of the clean `Game` folder at `Mods\Classic\Game` and `Mods\2026\Game`. Each copy should directly contain `default.xex` and `data0.big`.
2. **Classic.** [Download the ZIP](https://sharemods.com/8i7py52glnt4/FIFAStreetClassic.zip.html), extract it and run the patch installer. Use **Browse** and explicitly select `Mods\Classic\Game` before installing. [Author’s post](https://www.patreon.com/biavva/posts/patch-fifa-beta-173393762)
3. **2026.** [Download the ZIP](https://drive.google.com/file/d/1XKbAZtVdSmj5AMh3z9BkJjzxTupsrrLO/view). Extract the folder containing the installer beside `Mods\2026\Game`, inside `Mods\2026`. The installer may move old saves. For a package whose `instalar.ps1` supports `FS_DOCS`, open PowerShell in the extracted installer folder and run:

   ```powershell
   $env:FS_DOCS = Join-Path (Get-Location).Path 'InstallerDocuments'
   try { & .\instalar.ps1 } finally { Remove-Item Env:FS_DOCS }
   ```

   Confirm that the installer identifies `Mods\2026\Game` as its target. If your package has a different installer or does not support `FS_DOCS`, check its instructions and back up your saves before proceeding. [Author’s download post](https://x.com/Jespindola15_/status/2114894270738129390)
4. The launcher detects the standard folders at startup. To register a different folder, turn on **Advanced → Show manual mod setup**, then use **Mods → Installed mods → Select mod Game folder**. Change profiles with the game closed. Vanilla uses `Documents\fifastreet` by default. Mod saves are under its `ModProfiles` subfolder.

Use **Mods → Installed mods → Uninstall** to remove a mod. The launcher sends managed game folders to the Recycle Bin and keeps World Tour saves. For external folders, it removes the profile and leaves the files in place.

The launcher includes a European Portuguese UI. When PT-PT is first selected for a game profile, the Switcher generates `locale_ptpt.big` from that profile’s installed PT-BR translation, including the project’s European Portuguese edits. The original PT-BR archive is restored after play. If importing a World Tour save into RecompLauncher, copy its profile folder and headers into `recompdata/saves`. If an existing save is already present, select the desired save in **Advanced → World Tour saves** on Windows to restore it with a backup.

### Private matches in Vanilla

In v0.2.0, select **Vanilla** and open **Online** to set your nickname and region. Turn on **Play online**. Both players should select the same region. One creates a room under **Matches**, chooses **5-a-side**, **6-a-side** or **Futsal**, and can set a password. Each player controls a team. Your friends and rankings are linked to your nickname and region. [ReStreet player guide](https://samuelit0davila.github.io/fifa-street-pc-port/assets/guides/ReStreet-Guide-EN.pdf)

## Português de Portugal

O ReStreet Mod Switcher é um fork do [ReStreet de SamuelitoDaVila](https://github.com/samuelit0davila/fifa-street-pc-port), o port de FIFA Street (2012) para PC. Usa **Mods → Perfis** para alternar entre **Vanilla** e os mods instalados. Cada mod arranca offline com a sua própria pasta de jogo e dados do Tour Mundial.

### Jogar com o RecompLauncher

Usa o **ZIP portátil para Windows x64** ou a **AppImage ou o tarball Linux x64** da v0.3.7. No RecompLauncher, adiciona a pasta extraída em **Developer tools → Add a build** e seleciona o ISO de FIFA Street (2012) para Xbox 360 no Easy Setup. Autoriza a transferência verificada da base ReStreet e reserva espaço para o jogo extraído e uma cópia local do ISO para futuras atualizações. O botão **Jogar** abre o ReStreet Mod Switcher, onde podes instalar ou selecionar mods e iniciar o jogo. Também podes alterar o ecrã, gráficos, idioma do jogo e do Switcher, comandos do teclado e modo online nas definições do RecompLauncher. Os saves ficam em `recompdata/saves` e os mods em `recompdata/Mods`. O Recomp Achievements suporta 26 conquistas offline de FIFA Street através do runtime atual; os perfis com mods são assinalados como Casual.

### Instalar a partir das Releases do GitHub

1. Descarrega **ReStreet-Mod-Switcher-Setup.exe** das [releases para Windows](https://github.com/smelbravo/restreet-mod-switcher/releases).
2. Abre o instalador v0.2.1, escolhe uma pasta de destino vazia e seleciona o teu ISO de FIFA Street (2012) para Xbox 360. É necessária ligação à Internet. O instalador descarrega o [ReStreet 2.1.5](https://github.com/samuelit0davila/fifa-street-pc-port/releases/tag/v2.1.5-online-beta), verifica o SHA-256, instala o jogo a partir do teu ISO e acrescenta o launcher do Mod Switcher.
3. Abre `FifaStreetLauncher.exe` nessa pasta e testa o **Vanilla**. A interface Mods requer Windows x64 e WebView2 Runtime. Faz uma cópia de segurança de `Documentos\fifastreet` antes de instalares os mods.

Para compilar o instalador a partir do código, executa `./Installer/BuildSwitcherSetup.ps1 -Output ./dist/ReStreet-Mod-Switcher-Setup.exe` no Windows com o SDK do .NET 8.

### Atualizar uma instalação existente

Para atualizares uma build anterior, incluindo a v0.2.0 antiga, fecha o jogo e o launcher e seleciona a pasta atual do Mod Switcher no instalador v0.2.1. A atualização mantém os ficheiros do jogo e dos mods, as definições e as pastas de gravação do Tour Mundial. Com esta build, o launcher pode avisar quando sair uma nova versão do Mod Switcher com um instalador verificável.

### Encontrar mods no Thunderstore

Abre **Mods → Thunderstore** para consultar a comunidade ReStreet. **Ver pacote** abre a página e as instruções do autor. **Descarregar ZIP** inicia a transferência no navegador. Segue as instruções do autor para instalar o pacote.

Na **v0.2.1**, clica em **Instalar mod**. O launcher copia o Vanilla para a pasta `Game` do mod e instala aí o pacote. Os saves do Tour Mundial ficam separados. Abre o catálogo em **Mods** ou **Partidas** e clica num emblema para ver o plantel, as posições e os atributos.

Os autores de mods podem seguir o [tutorial de publicação no Thunderstore](docs/THUNDERSTORE-PACKAGING.md).

### Instalar os perfis manuais

1. Na nova instalação, faz duas cópias independentes da pasta `Game` limpa em `Mods\Classic\Game` e `Mods\2026\Game`. Cada cópia deve conter diretamente `default.xex` e `data0.big`.
2. **Classic.** [Descarrega o ZIP](https://sharemods.com/8i7py52glnt4/FIFAStreetClassic.zip.html), extrai-o e abre o instalador do patch. Em **Procurar**, indica explicitamente `Mods\Classic\Game` antes de instalar. [Publicação do autor](https://www.patreon.com/biavva/posts/patch-fifa-beta-173393762)
3. **2026.** [Descarrega o ZIP](https://drive.google.com/file/d/1XKbAZtVdSmj5AMh3z9BkJjzxTupsrrLO/view). Extrai a pasta que contém o instalador para dentro de `Mods\2026`, ao lado da pasta `Game`. O instalador pode mover dados de gravação antigos. Se o `instalar.ps1` do pacote aceitar `FS_DOCS`, abre o PowerShell na pasta extraída do instalador e executa:

   ```powershell
   $env:FS_DOCS = Join-Path (Get-Location).Path 'InstallerDocuments'
   try { & .\instalar.ps1 } finally { Remove-Item Env:FS_DOCS }
   ```

   Confirma que o instalador identifica `Mods\2026\Game` como destino. Se o pacote trouxer outro instalador ou não aceitar `FS_DOCS`, verifica as instruções e faz uma cópia de segurança dos saves antes de avançar. [Publicação de download do autor](https://x.com/Jespindola15_/status/2114894270738129390)
4. O launcher deteta as pastas padrão ao arrancar. Para registares outra pasta, ativa **Avançado → Mostrar configuração de mods manuais** e usa **Mods → Mods instalados → Selecionar pasta Game do mod**. Troca de perfil com o jogo fechado. O Vanilla usa `Documentos\fifastreet` por defeito. Os saves dos mods ficam na subpasta `ModProfiles`.

Usa **Mods → Mods instalados → Desinstalar** para remover um mod. O launcher envia as pastas de jogo que gere para a Reciclagem e mantém os dados do Tour Mundial. Para pastas externas, remove o perfil e conserva os ficheiros no local.

O launcher inclui uma interface em português de Portugal. Ao selecionar PT-PT pela primeira vez num perfil, o Switcher gera `locale_ptpt.big` a partir da tradução PT-BR instalada nesse perfil, incluindo as alterações do projeto. O ficheiro PT-BR original é reposto depois de jogar. Para importar um save do World Tour para o RecompLauncher, copia a pasta do perfil e os headers para `recompdata/saves`. Se já existir um save, seleciona o pretendido em **Avançado → Saves do World Tour** no Windows para o restaurar com uma cópia de segurança.

### Partidas privadas em Vanilla

Na v0.2.0, seleciona **Vanilla** e abre **Online** para definires o teu nick e a região. Liga **Jogar online**. Os dois jogadores devem escolher a mesma região. Um cria a sala em **Partidas**, escolhe **5 contra 5**, **6 contra 6** ou **Futsal** e pode definir uma palavra-passe. Cada jogador controla uma equipa. Os amigos e as classificações estão associados ao nick e à região. [Guia do jogador do ReStreet](https://samuelit0davila.github.io/fifa-street-pc-port/assets/guides/ReStreet-Guide-PT.pdf)

## Español

ReStreet Mod Switcher es un fork del launcher de ReStreet, la adaptación de FIFA Street (2012) para PC. Usa **Mods → Perfiles** para alternar entre **Vanilla** y los mods instalados. Cada mod se ejecuta sin conexión con su propia carpeta de juego y sus propias partidas guardadas de World Tour. [ReStreet de SamuelitoDaVila](https://github.com/samuelit0davila/fifa-street-pc-port)

### Jugar con RecompLauncher

Usa el **ZIP portátil para Windows x64** o la **AppImage o el paquete tar de Linux x64** de la v0.3.7. En RecompLauncher, añade la carpeta extraída con **Developer tools → Add a build** y elige tu ISO de FIFA Street (2012) para Xbox 360 en Easy Setup. Autoriza la descarga verificada de la base de ReStreet y reserva espacio para el juego extraído y una copia local de la ISO para futuras actualizaciones. **Jugar** abre ReStreet Mod Switcher, donde puedes instalar o seleccionar mods e iniciar el juego. También puedes cambiar la pantalla, los gráficos, los idiomas del juego y del Switcher, los controles de teclado y el modo en línea en los ajustes de RecompLauncher. Las partidas se guardan en `recompdata/saves` y los mods en `recompdata/Mods`. Recomp Achievements admite 26 logros offline de FIFA Street mediante el runtime actual; los perfiles con mods se marcan como Casual.

### Instalar desde GitHub Releases

1. Descarga **ReStreet-Mod-Switcher-Setup.exe**. [Versiones para Windows](https://github.com/smelbravo/restreet-mod-switcher/releases)
2. Ejecuta el instalador v0.2.1, elige una carpeta de destino vacía y selecciona tu propia ISO de FIFA Street (2012) para Xbox 360. Se necesita conexión a Internet. El instalador descarga ReStreet 2.1.5, verifica el SHA-256, instala el juego base desde tu ISO y añade el launcher de Mod Switcher. [Versión original de ReStreet 2.1.5](https://github.com/samuelit0davila/fifa-street-pc-port/releases/tag/v2.1.5-online-beta)
3. Abre `FifaStreetLauncher.exe` en la carpeta de instalación y prueba **Vanilla**. La interfaz de Mods requiere Windows de 64 bits y WebView2. Haz una copia de seguridad de `Documentos\fifastreet` antes de instalar mods.

Para compilar el instalador desde el código fuente en Windows, ejecuta `./Installer/BuildSwitcherSetup.ps1 -Output ./dist/ReStreet-Mod-Switcher-Setup.exe` con el SDK de .NET 8.

### Actualizar una instalación existente

Para actualizar una versión anterior, incluida la v0.2.0 anterior, cierra el juego y el launcher y selecciona la carpeta actual de Mod Switcher en el instalador v0.2.1. La actualización conserva los archivos del juego y de los mods, los ajustes y las carpetas de guardado de World Tour. Con esta versión, el launcher puede avisarte cuando haya una actualización de Mod Switcher con un instalador verificable.

### Encontrar mods en Thunderstore

Abre **Mods → Thunderstore** para consultar el catálogo de la comunidad. **Ver paquete** abre la página del autor con sus instrucciones y **Descargar ZIP** inicia la descarga en el navegador. Sigue las instrucciones del autor para instalar el paquete. [Comunidad de ReStreet en Thunderstore](https://thunderstore.io/c/restreet/)

En la **v0.2.1**, pulsa **Instalar mod**. El launcher copia el juego original en la carpeta `Game` del mod e instala allí el paquete. Las partidas de World Tour se guardan por separado. Abre el catálogo desde **Mods** o **Partidas** y pulsa un escudo para ver la plantilla, las posiciones y los atributos.

Los autores de mods pueden seguir la [guía de publicación en Thunderstore](docs/THUNDERSTORE-PACKAGING.md).

### Instalar los perfiles manuales

1. Haz dos copias independientes de la carpeta `Game` limpia, una en `Mods\Classic\Game` y otra en `Mods\2026\Game`. Cada copia debe contener `default.xex` y `data0.big` directamente en su carpeta `Game`.
2. **Classic.** Descarga y extrae el ZIP. Ejecuta el instalador del parche y usa **Examinar** para seleccionar `Mods\Classic\Game` antes de instalar. [Descargar ZIP](https://sharemods.com/8i7py52glnt4/FIFAStreetClassic.zip.html) · [Publicación del autor](https://www.patreon.com/biavva/posts/patch-fifa-beta-173393762)
3. **2026.** Descarga el ZIP y extrae la carpeta que contiene el instalador en `Mods\2026`, al lado de `Game`. El instalador puede mover partidas guardadas anteriores. Si el script `instalar.ps1` admite `FS_DOCS`, abre PowerShell en la carpeta que has extraído y ejecuta lo siguiente.

   ```powershell
   $env:FS_DOCS = Join-Path (Get-Location).Path 'InstallerDocuments'
   try { & .\instalar.ps1 } finally { Remove-Item Env:FS_DOCS }
   ```

   Confirma que el instalador indica `Mods\2026\Game` como destino. Si el paquete usa otro instalador o no admite `FS_DOCS`, consulta sus instrucciones y guarda una copia de seguridad antes de instalar. [Descargar ZIP](https://drive.google.com/file/d/1XKbAZtVdSmj5AMh3z9BkJjzxTupsrrLO/view) · [Publicación del autor](https://x.com/Jespindola15_/status/2114894270738129390)
4. El launcher detecta las carpetas estándar al arrancar. Para registrar otra carpeta, activa **Avanzado → Mostrar configuración de mods manuales** y usa **Mods → Mods instalados → Seleccionar carpeta Game del mod**. Cambia de perfil con el juego cerrado. Vanilla usa `Documentos\fifastreet` por defecto. Los mods guardan sus partidas en la subcarpeta `ModProfiles`.

Usa **Mods → Mods instalados → Desinstalar** para quitar un mod. El launcher envía las carpetas de juego que gestiona a la papelera y conserva las partidas de World Tour. Para carpetas externas, quita el perfil y deja los archivos en su sitio.

El launcher también incluye una interfaz en portugués de Portugal. Al seleccionar PT-PT por primera vez en un perfil, el Switcher genera `locale_ptpt.big` a partir de la traducción PT-BR instalada en ese perfil, con los cambios del proyecto. El archivo PT-BR original se restaura al terminar de jugar. Para importar una partida World Tour a RecompLauncher, copia la carpeta del perfil y las cabeceras a `recompdata/saves`. Si ya hay una partida, selecciona la que quieras en **Avanzado → Partidas World Tour** en Windows para restaurarla con una copia de seguridad.

### Partidas privadas en Vanilla

En la v0.2.0, selecciona **Vanilla**, abre **Online**, configura tu nombre y región y activa **Jugar en línea**. Ambos jugadores deben elegir la misma región. Uno crea la sala en **Partidas**, elige **5 contra 5**, **6 contra 6** o **Futsal** y puede añadir una contraseña. Cada jugador controla un equipo. Los amigos y las clasificaciones están vinculados al nombre y a la región. [Guía de ReStreet en español](https://samuelit0davila.github.io/fifa-street-pc-port/assets/guides/ReStreet-Guide-ES.pdf)

[Discord de Mod Switcher](https://discord.gg/7hHPCxbJR6)

## Credits and licence / Créditos e licença / Créditos y licencia

- ReStreet port and original launcher / Port ReStreet e launcher original: **SamuelitoDaVila**. [Original repository / Repositório original](https://github.com/samuelit0davila/fifa-street-pc-port) · [Official website / Site oficial](https://samuelit0davila.github.io/fifa-street-pc-port/) · [Official Discord / Discord oficial](https://discord.gg/CqjYMGKyy2)
- **FIFA Street Classic** by Giovani Biava and the Classic Patch contributors. [Mod page on Patreon](https://www.patreon.com/biavva/posts/patch-fifa-beta-173393762) · [Download](https://t.co/m5EXewDc84) · [Giovani Biava on X](https://x.com/giovanibiava)
- **FIFA Street 2026** by Jespindola. [Mod download on Google Drive](https://drive.google.com/file/d/1XKbAZtVdSmj5AMh3z9BkJjzxTupsrrLO/view) · [Jespindola on X](https://x.com/Jespindola15_)
- **Thunderstore** provides the mod catalogue and API / disponibiliza o catálogo de mods e a API / proporciona el catálogo de mods y la API. [ReStreet on Thunderstore](https://thunderstore.io/c/restreet/)
- See / Consulta [CREDITS.md](CREDITS.md) · [LICENSE](LICENSE).
