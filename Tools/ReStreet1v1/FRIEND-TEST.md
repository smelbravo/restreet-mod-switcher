# ReStreet 1v1 — teste privado Vanilla

1. Extrai a pasta da mini app e abre ReStreet 1v1.exe. Mantém a pasta _internal ao lado do executável.
2. Em **Pasta do jogo**, escolhe a pasta da instalação do ReStreet 2.1.5. Também podes colar o caminho e carregar em **Guardar**. A pasta fica guardada e o código de versão do jogo precisa de ser igual nos dois PCs.
3. No PC anfitrião, clica em **Criar convite**. Quando o convite aparecer, carrega em **Copiar convite** e envia-o em privado. O anfitrião precisa de cloudflared.exe junto à app. O convite expira após dez minutos à espera do convidado.
4. No segundo PC, cola o convite em **Entrar numa partida** e carrega em **Entrar**. A partida de teste é Portugal–Brasil, 5-a-side, em Venice Canal. Quando ambos chegarem a Match Setup, confirmem Kick-Off com J, Enter ou A no comando.
5. No fim, comparem o resultado. Para cancelar, carreguem em **Terminar sessão**. Em **Registos da sessão**, a app mostra os caminhos de teste.log e game.log. Cada botão **Abrir** fica disponível quando o ficheiro correspondente existe.

A mini app usa um relay temporário do Cloudflare, sem VPN nem dependência dos servidores oficiais. Cada PC usa a sua instalação para abrir uma cópia temporária do jogo base. Na primeira utilização, confirma que o jogo base abre em modo offline. [ReStreet 2.1.5](https://github.com/samuelit0davila/fifa-street-pc-port/releases/tag/v2.1.5-online-beta)

## Compilar no Windows

A partir da raiz do repositório, com Python 3.11 ou superior:

    python -m pip install websockets==15.0.1 pyinstaller==6.16.0
    python -m PyInstaller --onedir --windowed --name 'ReStreet 1v1' --icon Launcher/FifaStreetLauncher/switcher.ico --add-data 'Launcher/FifaStreetLauncher/switcher.ico;.' Tools/ReStreet1v1/friend_app.py

A consola continua disponível através de python Tools/ReStreet1v1/friend_test.py.

Para criar convites, descarrega cloudflared-windows-amd64.exe 2026.12.0, muda o nome para cloudflared.exe e coloca-o junto a ReStreet 1v1.exe. A ferramenta confirma o SHA-256 oficial do executável antes de o iniciar. [Release do cloudflared](https://github.com/cloudflare/cloudflared/releases/tag/2026.12.0)
