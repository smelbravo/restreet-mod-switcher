# ReStreet 1v1 — teste privado Vanilla

## Testar por LAN, IP ou VPN

1. Extrai a pasta da mini app e abre ReStreet 1v1.exe. Mantém a pasta _internal junto ao executável.
2. Escolhe a instalação do ReStreet base 2.1.5 nos dois PCs e confirma que o código de versão é igual. O Mod Switcher pode ser usado para instalar o jogo base.
3. No anfitrião, escolhe **Ligação direta / LAN / VPN**. Seleciona o endereço da interface Ethernet/Wi-Fi se estiverem na mesma rede. Para Radmin, Hamachi, Tailscale ou outra VPN já configurada, seleciona o IP do adaptador correspondente. Para IP público, indica a interface local e o IP anunciado acessível ao convidado, com encaminhamento TCP manual no router, se necessário. A porta predefinida é 29817.
4. Carrega em **Criar convite** e copia o convite completo. O convite partilha o teu IP e deve ser enviado em privado.
5. O convidado cola o convite e carrega em **Entrar**. A partida é Portugal–Brasil, 5-a-side, em Venice Canal. Quando ambos chegarem a Match Setup, confirmem Kick-Off com J, Enter ou A.
6. Joguem até ao apito final e comparem os resultados. Se falhar, enviem teste.log e game.log dos dois PCs, disponíveis na secção Registos. Terminar sessão encerra a cópia do jogo e os processos de sessão.

A porta TCP escolhida tem de estar acessível naquela interface. Em LAN/VPN não é necessário encaminhamento no router, desde que a rede permita a ligação. Por IPv4 público, CGNAT pode impedir a entrada. O convite inclui o certificado temporário e o segredo da sessão. O cliente valida TLS. O código de jogo e o protocolo são verificados durante a ligação.

## Cloudflare opcional

Escolhe **Cloudflare** em vez da ligação direta. O anfitrião precisa de cloudflared.exe 2026.12.0 ao lado da app. A ferramenta aguarda até 180 segundos pela saúde pública depois do registo e repete até três vezes se necessário. É possível cancelar durante a espera. O convidado usa o mesmo fluxo de convite.

## Compilação e testes de transporte

A partir da raiz do repositório, com Python 3.11 ou superior:

    python -m pip install websockets==15.0.1 cryptography==46.0.3 psutil==7.1.3 pyinstaller==6.16.0
    python Tools/ReStreet1v1/test_connection.py
    python -m PyInstaller --onedir --windowed --name 'ReStreet 1v1' --icon Launcher/FifaStreetLauncher/switcher.ico --add-data 'Launcher/FifaStreetLauncher/switcher.ico;.' Tools/ReStreet1v1/friend_app.py

A consola aceita --method direct --bind IP --port 29817 --advertise IP para alojar com IP anunciado diferente; --method cloudflare --tunnel-timeout 75 --public-timeout 180 para configurar os timeouts. O convidado usa --invite com o convite completo. O cloudflared oficial é verificado pelo SHA-256 antes de ser executado: https://github.com/cloudflare/cloudflared/releases/tag/2026.12.0

A tecnologia e o estado de validação estão descritos em MULTIPLAYER.md.
