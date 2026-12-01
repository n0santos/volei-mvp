# Tela da sessão: partida no topo, presença enxuta

## Por quê
Durante a pelada, a lista de presença mostra os cerca de 66 cadastrados, cada um num cartão, e fica acima da partida. Quem quer ver o jogo ou o sorteio precisa rolar a lista inteira.

O app é usado de três jeitos:
- Quem gera as partidas (uma ou duas pessoas) atualiza quem chegou e quem foi embora antes de cada sorteio.
- Cada um marca a própria chegada.
- O pessoal abre para ver os times.

## Objetivos
- A partida (proposta ou em andamento) aparece primeiro, sem rolar.
- O ciclo de cada jogo fica curto: marcar o vencedor, atualizar presença, gerar a próxima partida, mostrar os times.
- Marcar quem foi embora: a lista mostra só quem está presente, um por linha.
- Marcar quem chegou: pela busca, que fica no topo da seção Presença.

## Fora do escopo
- Abas ou uma tela separada só para consulta. As duas opções foram consideradas e descartadas (ver Abordagens).
- Mudanças no sorteio, nos times, nas substituições ou na troca de time. A troca e a substituição continuam no painel da partida e sobem junto com ele.
- Backend e API: nada muda.
- Botão de encerrar sessão: descartado. O Nico encerra pelo Claude quando precisar (marca a sessão como inativa no banco).

## Abordagens
- **A. Inverter a ordem e encurtar a lista (escolhida).** É a menor mudança, num lugar só. Atende os três usos sem trocar de aba.
- **B. Abas Jogo/Presença.** A tela fica mais limpa, mas quem gera as partidas troca de aba a cada ciclo.
- **C. Tela só de consulta (/agora).** Ajuda quem só olha, mas não resolve a rolagem de quem organiza, e dá mais trabalho.

## Desenho
- **Ordem da página:** painel da partida primeiro, Presença depois e, por último, Jogadores cadastrados, que continua escondido atrás de "⚙ Jogadores". Sem partida, a Presença fica no topo.
- **Presença:**
  - Cabeçalho com a contagem de presentes, "Gerar próxima partida" e "+ Pessoa fora da lista", como hoje.
  - A busca fica logo abaixo do cabeçalho.
  - Sem busca, a lista mostra só quem está presente (`arrived`).
  - Cada linha compacta tem nome, sexo, "espera N" quando houver, número de partidas e o botão "Foi embora".
  - Os demais (pré-lista, faltou, foi embora) ficam numa seção recolhida: "▸ Ausentes e quem já foi (N)".
- **Busca:** com texto digitado, procura entre todos, de qualquer status, cada um com o botão de hoje (Chegou, Chegou afinal ou Voltou). Depois de marcar a chegada, a busca é limpa para a próxima pessoa.
- **Celular primeiro:** as linhas devem caber em 360px de largura. No computador, mantém o grid atual de presença.

## Fica para quem implementar
- Detalhes visuais das linhas compactas.
- Se a seção recolhida lembra se estava aberta enquanto a página fica aberta.
- Testes: não há testes de frontend. Conferir com capturas de tela em celular e computador, com e sem partida.
