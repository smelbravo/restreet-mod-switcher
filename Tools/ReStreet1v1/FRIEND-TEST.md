# ReStreet 1v1 — teste privado Vanilla

## Preparação nos dois PCs

1. Instalem o ReStreet 2.1.5 para Windows usando o instalador oficial e a vossa cópia da ISO de FIFA Street (2012) para Xbox 360. [ReStreet 2.1.5](https://github.com/samuelit0davila/fifa-street-pc-port/releases/tag/v2.1.5-online-beta)
2. Abram o jogo normalmente, confirmem que conseguem iniciar uma partida offline e fechem o jogo. Usem o jogo base, com os mods desativados.
3. Usem o mesmo ZIP v2 nos dois PCs. Na ferramenta «Iniciar teste.cmd», escolham 3 e indiquem a pasta do ReStreet. A ferramenta guarda a pasta em `instalacao.txt`, mostra o código e volta ao menu. Podem premir Enter para reutilizar a pasta. O código de versão do jogo precisa de ser igual nos dois PCs.

## Fazer o teste

1. O anfitrião abre «Iniciar teste.cmd», escolhe 1 e indica a pasta do jogo. O cloudflared.exe oficial tem de estar junto ao executável de teste no PC do anfitrião.
2. Quando aparecer o convite, o anfitrião envia o endereço completo ao amigo por mensagem privada. Mantém a janela aberta. Se o relay falhar antes do convite, a ferramenta tenta novamente até três vezes. O convite expira após dez minutos à espera do convidado.
3. O convidado abre «Iniciar teste.cmd», escolhe 2, indica a pasta do jogo e cola o convite completo. O convidado só precisa do ZIP de teste e da sua instalação do jogo.
4. Quando ambos chegarem a Match Setup, confirmem Kick-Off com J, Enter ou A no comando. Joguem até ao apito final e comparem o resultado. O encontro de teste é Portugal–Brasil, 5-a-side, em Venice Canal.
5. Se o jogo ficar preso ou fechar, anotem os dois ecrãs e indiquem em que passo ficaram. O executável mostra onde estão `teste.log` e `game.log` de cada jogador. Os logs permitem distinguir uma falha no relay de uma queda durante o jogo. Fechar a janela do jogo ou carregar em Ctrl+C na ferramenta termina a sessão. Para repetir, criem outro convite.

Este teste experimental usa um relay temporário do Cloudflare. O ensaio foi preparado para funcionar sem os servidores oficiais, VPN ou alterações no router. A validação termina quando os dois jogadores, em redes diferentes, confirmam o mesmo resultado no fim da partida. Cada PC abre uma cópia temporária dos seus próprios binários, com perfis de teste independentes. O ZIP contém a ferramenta e as respetivas licenças.

## Preparar a ferramenta a partir do código

A partir de Tools/ReStreet1v1, num ambiente Windows x64 com Python 3.11 ou posterior:

    python -m pip install websockets==15.0.1 pyinstaller==6.16.0
    python -m PyInstaller --onefile --console --name ReStreet-1v1 friend_test.py

Para criar convites, descarrega o cloudflared-windows-amd64.exe 2026.12.0, muda o nome para cloudflared.exe e coloca-o junto a ReStreet-1v1.exe. A ferramenta confirma o SHA-256 oficial do executável antes de o iniciar. [Release do cloudflared](https://github.com/cloudflare/cloudflared/releases/tag/2026.12.0)
