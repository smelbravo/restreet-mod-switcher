# Multiplayer — fase de transportes independentes

## Arquitetura e integração

A branch de testes contém o servidor local de salas (rooms.py), a simulação dos serviços necessários ao jogo (probe.py), o transporte de sessão (friend_test.py), a seleção de interfaces e TLS (connection.py) e a interface experimental (friend_app.py).

A mesma sessão autenticada transporta os pedidos locais de sala, a ligação TCP do jogo e os datagramas UDP do jogo em ambos os modos. Em modo direto, o WebSocket seguro liga os dois computadores pelo IP escolhido. Em modo Cloudflare, o WebSocket passa pelo Quick Tunnel do anfitrião. As portas dos serviços simulados continuam em loopback. A interface de rede selecionada é a única exposta no modo direto. O convite contém o endereço, o segredo da sessão e o certificado público temporário do anfitrião, que é validado pelo cliente. A chave privada é usada para criar o contexto TLS e fica confinada aos temporários da sessão.

O launcher existente na branch codex/linux-support implementa perfis, caminhos de jogo e saves em ModProfiles.cs e ModProfileFiles.cs. Thunderstore.cs, ThunderstoreGameInstall.cs e ThunderstoreDataPatch.cs gerem instalação e conteúdo. RoomLaunch.cs e DeckLaunch.cs gerem o lançamento e respetivas opções. GlassUi.cs, BrowserUi.cs, launcher.html e lang.js são os componentes existentes da interface. Updater.cs, Installer/BuildSwitcherSetup.ps1 e o workflow de release suportam a distribuição. A branch codex/private-1v1-tests também tem P2pRooms.cs e o catálogo de salas em Matches, incluindo validação de versões de perfis e o separador Competitive.

Após a validação de uma partida real entre PCs, reutilizar estes componentes e a lógica de sessão com um auxiliar controlado pelo launcher. O auxiliar deve receber o perfil ativo, utilizar o caminho de jogo resolvido e devolver eventos de sessão. O catálogo rooms.py é útil para os anúncios de partidas, enquanto os convites diretos podem existir sem catálogo. Usar o controlo já existente de perfis e lançamento e integrar o ciclo de vida do auxiliar na saída do launcher. A branch principal de desenvolvimento tem alterações próprias de Linux e da distribuição, pelo que a integração deve ser revista contra essa versão.

## Transportes e estado

| Método | Implementação | Requisitos e alcance | Validação |
|---|---|---|---|
| LAN / IPv4 direto | TLS entre os PCs | IP do anfitrião, porta TCP selecionada; mesma rede alcançável. Sem serviço externo. | Tráfego simulado com IPv4 loopback e interface real no mesmo PC. |
| IPv4 pela Internet | Mesmo transporte direto | IP anunciado alcançável, encaminhamento manual da porta TCP para o host, se necessário. CGNAT pode impedir ligações de entrada. | Experimental, teste entre redes pendente. |
| IPv6 direto | Mesmo transporte TLS | IPv6 global/ULA alcançável, porta TCP permitida; endereços link-local não são aceites. | Tráfego simulado via IPv6 loopback. |
| Radmin VPN | Transporte IP genérico | Ambos na mesma rede virtual Radmin, selecionar IP do adaptador. | TCP e datagramas simulados no adaptador Radmin deste PC; partida real por VPN pendente. |
| Hamachi | Transporte IP genérico | Ambos na mesma rede Hamachi, selecionar IP do adaptador. | Pendente de teste real. |
| Tailscale | Transporte IP genérico | Dispositivos autorizados na mesma tailnet, selecionar endereço Tailscale. O transporte subjacente pode ser direto ou relayed pela VPN. | Pendente de teste real. |
| ZeroTier / WireGuard / outras VPN | Transporte IP genérico | VPN existente configurada pelos jogadores, interface IP alcançável. | Pendente de teste real. |
| Cloudflare Quick Tunnel | Transporte opcional | Cloudflared no host, acesso à infraestrutura Cloudflare e resolução DNS. | Tráfego simulado público validado anteriormente; tentativa atual falhou na API antes de criar o túnel. |
| P2P UDP nativo com NAT traversal | Por implementar | Requer confirmar o mapeamento e negociação de endpoints do runtime do jogo e condições NAT. | Partidas locais validadas pelo probe; caminho nativo entre redes pendente. |
| STUN / ICE / TURN / relay comunitário | Por investigar | STUN ajuda na descoberta, ICE na negociação, TURN ou servidor comunitário podem encaminhar tráfego. | Nenhum destes componentes é necessário para a ligação IP direta atual. |
| Multiplayer original | Mantido no launcher existente | Serviços originais, contas e matchmaking do ReStreet. | Integração atual preservada; não faz parte deste teste independente. |

O convidado recebe um convite com IP/porta, segredo e certificado para a ligação direta. O modo direto utiliza TCP/TLS entre os computadores, encapsulando os datagramas UDP do jogo. A ligação UDP nativa através de NAT é uma fase posterior. O runtime instalado já apresenta opções de IP local, mapeamento de porta e relay, e o probe usa o protocolo de sala e sessão verificado em testes locais. Precisamos de observar o comportamento dos dois runtimes com endereços reais para determinar se podemos negociar o UDP diretamente ou se é necessário um componente de sinalização. Não se alteram DNS, regras da firewall ou configuração das VPN.

Todas as opções experimentais desta app usam Vanilla e as equipas de teste Portugal e Brasil. Os testes anteriores no mesmo PC validaram partidas completas Vanilla e Street 2026 1.0.2; Classic também chegou ao campo com equipas diferentes. A validação entre dois PCs e a compatibilidade de mods pela rede continuam pendentes. O código de versão atual verifica os binários e o módulo base. A futura verificação de mods deverá obter o perfil ativo e os ficheiros críticos através do gestor existente.

## Cloudflare

A versão anterior extraía endereços com uma expressão que aceitava api.trycloudflare.com e fazia seis tentativas curtas de saúde. A versão atual distingue identificação do hostname Quick Tunnel, registo do conector, resolução DNS e saúde autenticada. Verifica primeiro o serviço local, não segue redirecionamentos HTTP, mantém o túnel enquanto aguarda DNS e permite configurar os tempos de espera. A espera pública padrão é 180 segundos, e a criação/registo tem um timeout separado de 75 segundos. Há até três tentativas com backoff. O processo é monitorizado durante a sessão. TLS permanece validado.

A investigação do utilizador observou NXDOMAIN e timeouts da API mesmo num teste independente. Os scripts de diagnóstico estão presentes na pasta de distribuição anterior, mas os logs originais indicados não estavam disponíveis na pasta E:\Temp\ReStreet-1v1-partida durante a revisão. A expressão do script também aceita a API como hostname. Existe um relato público reproduzido em versões e plataformas diferentes, incluindo 2026.11.2 e 2026.12.0, pelo que não se pode atribuir a causa exclusivamente à versão 2026.12.0. O ensaio independente atual voltou a reproduzir context deadline exceeded na API, após a saúde local ter passado. Nenhuma comparação com um conector antigo foi executada. [Issue Cloudflared 1835](https://github.com/cloudflare/cloudflared/issues/1835)

## Verificação

Execute test_connection.py com Python e as dependências das instruções. Os testes exercitam a criação de sessões autenticadas com sockets reais, a troca de TCP e datagramas simulados, IPv4/IPv6 loopback, uma interface IPv4 ativa e recuperação DNS no mesmo túnel. Os sete testes de transporte passaram, incluindo a rejeição de um nome TLS incorreto e um teste no endereço real do Radmin. Um oitavo teste confirma a tradução de portas quando as duas instâncias do runtime partilham o mesmo PC. No primeiro ensaio nativo através da sessão WebSocket local, ambos autenticaram-se e aceitaram o convite, mas o convidado perdeu a ligação. Os registos mostraram 26 datagramas entregues num sentido e três descartados por falta de correspondência da porta no outro. Foi adicionada uma tradução do offset de porta exclusivamente para o modo de diagnóstico local. No segundo ensaio ambos autenticaram-se e o convite foi aceite, mas só uma instância registou a porta de jogo e a troca UDP não começou antes do prazo do ensaio. A partida desta nova versão ainda não está validada. A partida real nos dois PCs ainda é necessária para validar o runtime, a estabilidade, a latência e a sincronização até ao apito final.

O próximo teste deve ser uma partida Vanilla entre dois PCs na mesma LAN ou numa VPN já configurada. Depois verificar IP entre redes, modalidades VPN disponíveis, mods com o mesmo perfil e os restantes métodos. Proceder à integração no launcher após um método ser validado numa partida real.
