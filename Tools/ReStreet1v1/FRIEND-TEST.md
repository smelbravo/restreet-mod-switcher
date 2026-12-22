# ReStreet 1v1 — teste privado Vanilla e Mods

## Testar por LAN, IP ou VPN

1. Extrai a pasta da mini app e abre ReStreet 1v1.exe. Mantém a pasta _internal junto ao executável.
2. Escolhe a instalação do ReStreet base 2.1.5 ou a pasta do Mod Switcher nos dois PCs. Seleciona o mesmo perfil em ambos. O perfil Vanilla está disponível para o jogo base; para os mods, instala a versão indicada através do Mod Switcher.
3. No anfitrião, escolhe **Ligação direta / LAN / VPN**. Seleciona o endereço da interface Ethernet/Wi-Fi se estiverem na mesma rede. Para Radmin, Hamachi, Tailscale ou outra VPN já configurada, seleciona o IP do adaptador correspondente. Para IP público, indica a interface local e o IP anunciado acessível ao convidado, com encaminhamento TCP manual no router, se necessário. A porta predefinida é 29817.
4. Carrega em **Criar convite** e copia o convite completo. O convite partilha o teu IP e deve ser enviado em privado.
5. O convidado cola o convite e carrega em **Entrar**. A partida é 5-a-side, em Venice Canal, com as equipas indicadas no seletor de perfil. Quando ambos chegarem a Match Setup, confirmem Kick-Off com J, Enter ou A.
6. Joguem até ao apito final e comparem os resultados. Se falhar, enviem teste.log e game.log dos dois PCs, disponíveis na secção Registos. Terminar sessão encerra a cópia do jogo e os processos de sessão.

A porta TCP escolhida tem de estar acessível naquela interface. Em LAN/VPN não é necessário encaminhamento no router, desde que a rede permita a ligação. Por IPv4 público, CGNAT pode impedir a entrada. O convite inclui o certificado temporário e o segredo da sessão. O cliente valida TLS. O código do jogo, o perfil, a versão e os ficheiros de gameplay são verificados durante a ligação. Os arquivos de idioma em data/loc, vídeos VP6 em data/movies e os recursos de estilo data/launcher/defaultfont.ttf e defaultscene_skin.xur são excluídos da assinatura, pois podem variar entre instalações com os mesmos dados de jogo. Cada ficheiro de gameplay verificado é identificado pelo seu SHA-256 em teste.log. Aguarda a leitura dos ficheiros antes de aparecer o convite. Ambos devem usar a versão v8 da mini app. O ping nativo utiliza os pedidos e respostas FP/FQ do runtime através da mesma ligação autenticada. O teste.log regista as medições de ida e volta quando o jogo recebe respostas do adversário.

## Perfis disponíveis

- Vanilla: Portugal vs Brasil.
- FIFA Street 2026 1.0.2 (Thunderstore): FC Barcelona 26 vs Real Madrid 26.
- FIFA Street Classic 0.1.0 (Thunderstore): FC Porto vs Sporting CP.

Os dois mods aparecem quando essas versões estão instaladas e registadas no settings.json do Mod Switcher. Para o teste, seleciona a pasta que contém o launcher, Binaries, Game e Mods. Se usares o RecompLauncher, podes selecionar a pasta do build, a pasta recompdata ou recompdata/base; a app encontra os dados de base e os mods registados em recompdata. A app utiliza a pasta de dados do perfil sem alterar os ficheiros originais ou a seleção no launcher. Perfis manuais, versões diferentes e outros mods não estão disponíveis nesta build de teste com equipas fixas.

## World Tour vs World Tour

1. Cria ou carrega a tua equipa World Tour no jogo normal e guarda-a. Fecha o jogo antes do teste.
2. Na mini app, escolhe o mesmo perfil que o teu adversário e marca **World Tour vs World Tour**.
3. A app procura o save atual nos dados desse perfil. Se houver vários perfis de save, usa **Escolher save** e seleciona o ficheiro Settings dentro da pasta de save ativa. Cada jogador escolhe a sua própria equipa.
4. Cria ou aceita o convite como nas outras partidas. O jogo abre com uma cópia local do teu ficheiro Settings e do respetivo cabeçalho, dentro da pasta descartável da sessão. Os saves originais não são alterados por este ensaio. A assinatura verifica os dados do jogo e o modo World Tour, mas permite saves distintos.
5. Confirma os dois plantéis no Match Setup e joga até ao apito final. A v8 foi validada numa partida completa World Tour Vanilla com saves diferentes. Os dados das equipas são trocados no Match Setup. A apresentação de alguns nomes da equipa remota durante a partida continua em investigação.

## Cloudflare opcional

Escolhe **Cloudflare** em vez da ligação direta. O anfitrião precisa de cloudflared.exe 2026.12.0 ao lado da app. A ferramenta aguarda até 180 segundos pela saúde pública depois do registo e repete até três vezes se necessário. É possível cancelar durante a espera. O convidado usa o mesmo fluxo de convite.

## Compilação e testes de transporte

A partir da raiz do repositório, com Python 3.11 ou superior:

    python -m pip install websockets==15.0.1 cryptography==46.0.3 psutil==7.1.3 pyinstaller==6.16.0
    python Tools/ReStreet1v1/test_connection.py
    python -m PyInstaller --onedir --windowed --name 'ReStreet 1v1' --icon Launcher/FifaStreetLauncher/switcher.ico --add-data 'Launcher/FifaStreetLauncher/switcher.ico;.' Tools/ReStreet1v1/friend_app.py

A consola aceita --profile-id vanilla, --profile-id inibagteam/mod_fifa_street_2026 ou --profile-id restreetmodswitcher/fifa_street_classic. Também aceita --method direct --bind IP --port 29817 --advertise IP para alojar com IP anunciado diferente; --method cloudflare --tunnel-timeout 75 --public-timeout 180 para configurar os timeouts. O convidado usa --invite com o convite completo. O cloudflared oficial é verificado pelo SHA-256 antes de ser executado: https://github.com/cloudflare/cloudflared/releases/tag/2026.12.0

A tecnologia e o estado de validação estão descritos em MULTIPLAYER.md.
