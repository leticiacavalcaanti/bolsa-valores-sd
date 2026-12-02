# Relatório de testes — Simulador de Bolsa (Parte 2)

## 1. Ambiente e versão testada

- Versão testada: tag Git `4c19da0`.
- Software: Docker version 28.3.2, build 578ccf6; Python 3.12; FastAPI; PostgreSQL (imagem do compose); Next.js.
- Topologia: 1 `market-service`, 1 `auth-service`, 1 `npc-service` (14 agentes), 1 PostgreSQL, 1 frontend, todos em contêineres.
- **Todos os serviços, o banco e o gerador de carga rodam na MESMA máquina física** (Docker Desktop, 5,8 GiB de RAM para o Docker). Os resultados de desempenho medem a máquina inteira e **não** isolam cada componente.
- Hardware: notebook, CPU Intel(R) Core(TM) i5-10210U (4 núcleos, 8 threads), 20 GB de RAM, SSD NVMe; Docker Desktop com 5,8 GiB de RAM e 4 CPUs. Todos os contêineres rodam nesta única máquina.
- Rede: tráfego em `localhost` e na rede virtual do Docker (latência de rede não medida; desprezível frente às latências observadas).

## 2. Testes funcionais

| ID | Objetivo | Esperado | Obtido | Status |
|---|---|---|---|---|
| F01 | Cadastro e login geram JWT | token não vazio | token ok | passou |
| F02 | Rota protegida sem token | 401/403 | 403 | passou |
| F03 | Token inválido | 401/403 | 401 | passou |
| F04 | Listar ativos | 5 ativos | 5 | passou |
| F05 | Carteira inicial | saldo 100000 | 100000.0 | passou |
| F06 | Venda sem ativo | 422 | 422 | passou |
| F07 | Compra acima do saldo | 422 | 422 | passou |
| F08 | Parâmetros inválidos (quantidade negativa) | 422 | 422 | passou |
| F09 | Status de ordem e autorização (dono vs outro) | 404 para outro, cancelamento só do dono | criar=201 status=200 outro_lê=404 outro_cancela=404 dono_cancela=200 | passou |
| F10 | Ordem fora do mercado fica OPEN no livro | OPEN | OPEN | passou |
| F11 | Cruzamento executa ao preço do livro | FILLED/PARTIAL | status=FILLED executada=1 | passou |
| F12 | Concorrência: 20 compras simultâneas (R$20k cada) | só as que cabem no saldo | esperado=4 aceitas=4/20 disponível=19999.94 | passou |

Resumo: 12/12 passaram. Evidência: `tests/part2/results/functional.json` (reexecutável com `python tests/part2/functional.py`).

### Concorrência entre ativos (invariantes)

Após a carga com 175 usuários criados e ~2.600 negociações adicionais, consultas diretas ao banco mostraram: **0 contas com saldo negativo, 0 posições negativas, total de ativos em carteira constante (70.000)** e variação do dinheiro total igual exatamente a 175 × R$ 100.000 (saldo inicial dos usuários novos). Ou seja, dinheiro e ativos se conservam sob concorrência.

## 3. Tolerância a falhas

Procedimento: (1) cria uma ordem aberta e guarda a carteira de referência; (2) carga contínua de leitura (10 req/s); (3) `docker compose stop` do serviço; (4) mede detecção, espera e `start`; (5) compara carteira e ordem aberta.

### Falha de `market-service`

| Evento | t (s) |
|---|---|
| Falha injetada | 5.0 |
| Falha detectada (sem resposta) | 6.05 |
| `start` do serviço | 21.26 |
| Serviço de volta | 22.92 |

- Tempo de recuperação após o restart: **1.66 s**; disponibilidade de leitura na janela inteira: **88.5%** (96 requisições).
- Estado preservado (carteira e ordem aberta idênticas): **True**.
![falha market-service](../tests/part2/results/falha_market-service.png)

### Falha de `auth-service`

| Evento | t (s) |
|---|---|
| Falha injetada | 5.0 |
| Falha detectada (sem resposta) | 5.86 |
| `start` do serviço | 21.06 |
| Serviço de volta | 22.71 |

- Tempo de recuperação após o restart: **1.65 s**; disponibilidade de leitura na janela inteira: **100.0%** (224 requisições).
- Estado preservado (carteira e ordem aberta idênticas): **True**.
![falha auth-service](../tests/part2/results/falha_auth-service.png)

Análise: a queda do `market-service` torna o mercado indisponível (as requisições falham) até o contêiner voltar, mas **nada confirmado se perde** (PostgreSQL). A queda do `auth-service` **não afeta** quem já tem sessão, pois o JWT é validado localmente no `market-service` (disponibilidade 100% no experimento); só novos logins falhariam. A detecção aqui é por falha de requisição (não há monitor de saúde dedicado) e o Docker reinicia o serviço (`restart: unless-stopped`). **Não testado:** queda do `npc-service` e do PostgreSQL; falha no meio de uma transação foi apenas argumentada (rollback automático), não injetada.

## 4. Escalabilidade e desempenho

Carga: N usuários simultâneos enviando ordens limitadas aleatórias perto do preço (e consultando `/assets`), 10 s por repetição, 3 repetições + 1 aquecimento descartado. Resultado: média ± IC 95%.

| Usuários | Ordens/s (lock por ativo) | p50 (ms) | p95 (ms) | Ordens/s (lock global, antes) | p95 global (ms) |
|---|---|---|---|---|---|
| 5 | 21.6 ± 6.4 | 135.9 ± 56.8 | 357.2 ± 65.4 | 22.4 ± 10.1 | 466.7 ± 717.6 |
| 20 | 32.9 ± 2.2 | 397.0 ± 43.9 | 1110.6 ± 339.4 | 30.3 ± 3.8 | 784.8 ± 289.7 |
| 50 | 36.6 ± 2.4 | 878.9 ± 223.5 | 1906.7 ± 708.2 | 38.0 ± 3.2 | 1272.6 ± 171.2 |
| 100 | 40.7 ± 3.0 | 1299.8 ± 239.0 | 2622.0 ± 723.7 | 34.2 ± 8.3 | 2870.5 ± 1286.9 |

![carga](../tests/part2/results/carga.png)

**Joelho da curva:** a vazão para de crescer em ~35–40 ordens/s a partir de 50 usuários, enquanto o p50 passa de ~170 ms (5 usuários) para ~1,8 s (100 usuários): a latência cresce com a fila sem ganho de vazão.

**Lock global → lock por ativo:** a mudança (um lock por ativo, travamento das contas em ordem crescente de `user_id` para evitar deadlock) **não trouxe ganho mensurável** nesta máquina: as diferenças estão dentro dos intervalos de confiança (que são largos). O gargalo passou a ser outro: o PostgreSQL chegou a ~35% de CPU, existe **um único processo Python** (GIL) e o gerador de carga e os 14 agentes compartilham a mesma máquina. O ganho teórico do lock por ativo só apareceria com mais CPU/instâncias. Houve picos de latência de 4–6 s em algumas repetições (p95 com IC largo); a causa não foi investigada.

## Réplicas do market-service (30/11)

Mudança posterior aos testes das seções anteriores, que mediram **uma única instância**. Agora há duas instâncias, cada uma dona de alguns ativos, atrás de um balanceador.

| Teste | Obtido | Status |
|---|---|---|
| R1 cada ativo é executado pela instância dona, por qualquer porta de entrada | {'CAJU3': ('market-1', 'market-1'), 'ARAC3': ('market-1', 'market-1'), 'SERT3': ('market-1', 'market-1'), 'MANG3': ('market-2', 'market-2'), 'FORR3': ('market-2', 'market-2')} | passou |
| R2 carga cruzada nas duas instâncias sem erro nem deadlock | 300 ordens, erros=[] | passou |
| R3 dinheiro e ativos se conservam; nada negativo | dinheiro 64700000.0 -> 66700000.0 (contas novas: 2000000.0), ativos 70000.0 -> 70000.0, negativos 0.0,0.0 | passou |
| R4 failover: com market-1 parada, ordens do ativo dela são executadas pela market-2 | 12/12 aceitas por market-2; latência mediana 0.03s, máxima 4.02s | passou |
| R5 a dona volta e reassume o ativo | reassumiu em 4.6s após o start | passou |

Reexecutável: `python tests/part2/replicas.py`. Os 12 testes funcionais também passaram através do balanceador, e clientes WebSocket ligados a uma instância receberam eventos de ordens executadas na outra.

### Carga: 1 instância (18/11) x 2 instâncias (30/11)

| Usuários | Ordens/s, 1 instância | p95 (ms) | Ordens/s, 2 instâncias | p95 (ms) |
|---|---|---|---|---|
| 5 | 21.6 ± 6.4 | 357 | 16.5 ± 5.5 | 563 |
| 20 | 32.9 ± 2.2 | 1111 | 19.5 ± 3.1 | 1656 |
| 50 | 36.6 ± 2.4 | 1907 | 26.5 ± 4.6 | 2634 |
| 100 | 40.7 ± 3.0 | 2622 | 28.2 ± 2.3 | 4019 |

**Correção (02/12):** a comparação acima juntava medições de **dias diferentes** (18/11 e 30/11) e não é confiável; a conclusão de que duas instâncias reduziam a vazão **não se sustenta**. A comparação válida é a da seção seguinte, feita no mesmo dia, com o mesmo script e o mesmo código.

A seção 3 (falha do `market-service`) descreve a arquitetura de uma instância; com réplicas, parar uma delas não derruba o mercado. As limitações da seção 5 sobre instância única passam a valer para o PostgreSQL e o balanceador.

## Testes de carga completos e falha com linha do tempo (02/12)

Roteiro da seção 7.7 do enunciado: 5, 20, 50 e 100 usuários simultâneos mais **200 (sobrecarga)**, 3 repetições de 10 s e 1 de aquecimento descartada,
média ± IC 95%. Cada usuário envia ordens limitadas aleatórias perto do preço. As duas configurações rodaram **no mesmo dia, com o mesmo script e o mesmo código**:
*1 instância* = só a market-1 no ar (`docker-compose.single.yml`); *2 instâncias* = configuração padrão. Reexecutável: `python tests/part2/load_full.py`.

### Vazão e latência

| Usuários | Ordens/s (1 inst.) | p95 ms (1 inst.) | Ordens/s (2 inst.) | p95 ms (2 inst.) |
|---|---|---|---|---|
| 5 | 18.5 ± 1.0 | 367 ± 59 | 15.5 ± 8.2 | 650 ± 632 |
| 20 | 18.4 ± 4.9 | 779 ± 163 | 19.5 ± 13.0 | 1021 ± 1270 |
| 50 | 18.8 ± 1.1 | 871 ± 270 | 15.2 ± 11.1 | 1387 ± 1198 |
| 100 | 21.4 ± 3.1 | 1126 ± 36 | 25.0 ± 1.5 | 1056 ± 540 |
| 200 | 22.1 ± 2.2 | 1600 ± 161 | 27.2 ± 6.8 | 1965 ± 118 |

![carga](../tests/part2/results/g_carga_comparativo.png)

Resultado: a vazão fica entre ~15 e ~27 ordens/s e cresce pouco com mais usuários, enquanto a latência p95 sobe de ~0,4 s (5 usuários) para ~1,6 a 2,0 s (200): a fila cresce sem ganho de vazão (saturação). **Entre 1 e 2 instâncias não há diferença clara**: com 100 e 200 usuários as duas instâncias aparecem um pouco acima, mas os intervalos se sobrepõem. Veja a repetição logo abaixo, que mostra vantagem das duas instâncias a partir de 20 usuários.

### Repetição completa na mesma rodada (5 repetições)

Os testes de carga foram repetidos do zero, as duas configurações em sequência (primeiro 1 instância, depois 2), com 5 repetições de 10 s por cenário. Esta é a medição mais confiável e **substitui a tabela acima na conclusão**. Arquivos: `results/load_completo_r2_*.json/.csv`, `results/recursos_carga_r2_*.csv`.

| Usuários | Ordens/s (1 inst.) | p95 ms (1 inst.) | Ordens/s (2 inst.) | p95 ms (2 inst.) |
|---|---|---|---|---|
| 5 | 18.8 ± 1.9 | 386 | 21.0 ± 2.6 | 434 |
| 20 | 19.6 ± 2.5 | 807 | 25.6 ± 1.2 | 694 |
| 50 | 13.7 ± 4.3 | 930 | 25.6 ± 2.3 | 987 |
| 100 | 18.5 ± 3.7 | 1697 | 26.7 ± 1.8 | 1143 |
| 200 | 21.2 ± 2.1 | 1346 | 26.1 ± 1.8 | 1149 |

Nenhum erro de infraestrutura nem timeout em nenhum cenário. Com 5 usuários as configurações empatam; **a partir de 20 usuários duas instâncias sustentam ~26 ordens/s** (a instância única oscila entre 14 e 21) e a latência p95 é menor ou igual. O PostgreSQL usou ~196% de CPU (1 inst.) e ~225% (2 inst.) com 100 usuários, contra 77% da única market e 56%+41% das duas: o banco continua sendo o gargalo provável.
Ressalvas: um único notebook; a instância única rodou antes das duas (o banco tinha menos ordens acumuladas); a variação da instância única com 50 usuários foi grande (±4,3). Tratar como tendência, não como ganho exato. A rodada anterior, acima, deu diferença não conclusiva; as duas juntas indicam que duas instâncias **não custam desempenho** e, nesta rodada, ajudam a partir de 20 usuários.

### Tempo de execução das negociações

Latência p95 de `POST /orders`, separando as ordens que **geraram negociação** das que **só entraram no livro** (medido no cliente).

| Usuários | 1 inst.: com negociação p95 | 1 inst.: só livro p95 | 2 inst.: com negociação p95 | 2 inst.: só livro p95 |
|---|---|---|---|---|
| 5 | 388 ± 53 | 372 ± 105 | 705 ± 527 | 695 ± 862 |
| 20 | 791 ± 127 | 829 ± 254 | 1146 ± 1752 | 976 ± 931 |
| 50 | 769 ± 108 | 903 ± 204 | 1660 ± 2106 | 1414 ± 1311 |
| 100 | 1182 ± 224 | 1127 ± 99 | 1080 ± 512 | 1090 ± 441 |
| 200 | 1688 ± 350 | 1705 ± 168 | 2016 ± 166 | 1955 ± 232 |

![negociacao](../tests/part2/results/g_negociacao.png)

Casar a ordem e atualizar saldo e carteira dos dois lados não custou tempo perceptível a mais do que inserir no livro. Ressalva: só 54 a 91 envios por cenário geraram negociação, então os intervalos são largos.

### Comportamento sob sobrecarga e erros

| Usuários | Erros de infraestrutura | Timeouts | Ordens rejeitadas por regra (1 / 2 inst.) | CPU do gerador de carga (1 / 2 inst.) |
|---|---|---|---|---|
| 5 | 0 / 0 | 0 / 0 | 38 / 22 | 7% / 7% |
| 20 | 0 / 0 | 0 / 0 | 51 / 64 | 9% / 9% |
| 50 | 0 / 0 | 0 / 0 | 44 / 42 | 9% / 7% |
| 100 | 0 / 0 | 0 / 0 | 72 / 76 | 9% / 11% |
| 200 | 0 / 0 | 0 / 0 | 66 / 92 | 9% / 13% |

Com 200 usuários o sistema **não falhou**: nenhum erro de infraestrutura nem timeout; a degradação aparece só como aumento de latência. O gerador de carga usou 7 a 13% de um núcleo, portanto não foi o limitante.

### CPU e memória por contêiner (100 usuários, `docker stats` durante a carga)

| Contêiner | CPU % 1 inst. | CPU % 2 inst. | Memória MiB 1 inst. | Memória MiB 2 inst. |
|---|---|---|---|---|
| PostgreSQL | 171.9 | 194.3 | 107.2 | 129.2 |
| market-1 | 80.3 | 58.2 | 46.7 | 50.7 |
| market-2 | - | 45.2 | - | 46.2 |
| robôs | 3.7 | 4.4 | 31.6 | 30.7 |
| auth | 0.3 | 0.2 | 43.3 | 41.5 |
| balanceador | 3.4 | 4.2 | 5.8 | 7.6 |
| frontend | 0.0 | 0.0 | 63.5 | 63.5 |

![recursos](../tests/part2/results/g_recursos.png)

O **PostgreSQL é o maior consumidor** (~1,7 a 1,9 núcleo de 4): é o gargalo provável, o que explica por que duas cópias da aplicação não aumentam a vazão. Dados brutos por cenário: `recursos_carga_*.csv`.

### Falha controlada com linha do tempo (2 instâncias)

6 clientes enviando ordens continuamente por ~78 s; aos 20 s `docker compose stop market-service` (market-1) e aos 52 s `docker compose start market-service`. Reexecutável: `python tests/part2/failover_timeline.py`.

| Fase | Ordens | p50 ms | p95 ms | máx ms |
|---|---|---|---|---|
| Antes (0 a 20 s) | 413 | 191 | 647 | 1299 |
| Market-1 parada (20 a 52 s) | 500 | 242 | 1096 | 1553 |
| Depois (52 s em diante) | 469 | 237 | 673 | 1272 |

- **Erros:** 0 em 1382 ordens. Durante a parada, a market-2 executou quase todas as ordens (inclusive dos ativos da market-1).
- A market-1 voltou a executar seus ativos **6.2 s** depois do `start`.
- Respostas ao enunciado (seção 15): componente que falhou = market-1; impacto esperado = ativos CAJU3, ARAC3 e SERT3 sem dona; detecção = falha de conexão no repasse e remoção pelo balanceador; reação = a market-2 assume; estado preservado = saldo, carteira e ordens (no banco); recuperação = a dona reassume.

![falha](../tests/part2/results/g_failover.png)

**Defeito encontrado e corrigido neste teste:** a primeira execução mostrou travadas de até **8 s** durante a falha (1.756 ordens, 0 erros, mas vazão zerada por alguns segundos). Diagnóstico (`diag_failover.py`): o repasse à dona usava `connect()` com timeout de 1 s, mas a consulta de DNS não obedece esse timeout, e com o contêiner parado o DNS do Docker levava ~8 s para desistir. Correção em `market-service/app/sharding.py`: resolução do nome com prazo de 1 s. Resultado: pior espera de **8 s para ~1,1 s** (1,5 s no teste completo). Uma ordem em andamento no instante da parada pode retornar erro e **não** é repetida automaticamente, para não duplicar.

## Queda total do mercado: as duas instâncias param (02/12)

Pior caso do mercado: `docker compose stop market-service market-service-2`. O teste cria uma **ordem de venda aberta** (que ainda não casou), derruba as duas instâncias, confere o que acontece durante a queda, religa e verifica se a ordem **retoma** (volta a participar do mercado). Reexecutável: `python tests/part2/queda_total.py`.

| Teste | Resultado | Status |
|---|---|---|
| P1 jogador A compra ações do mercado | FILLED | passou |
| P2 venda de A fica ABERTA no livro | ordem #513825 a R$ 34.64 (spread 34.47 a 34.82) | passou |
| 1 durante a queda nenhuma requisição é atendida (erro 502 ou sem resposta) | 24 requisições, códigos [502, 504] | passou |
| 2 a ordem aberta continua gravada no banco com o mercado fora | linha no banco: 513825|OPEN|0|3|34.64 | passou |
| 3 ao voltar, a ordem continua ABERTA (nada se perdeu) | status=OPEN executada=0 (mercado voltou em 1.6s) | passou |
| 3b ela aparece de novo no livro de ofertas | venda a R$ 34.64: 3 ações no livro | passou |
| 4 'retomar': a compra nova casa com a ordem que estava aberta antes da queda | 1 negociação(ões); vendedor=['qa20343668681'] | passou |
| 4b a ordem de A passa a EXECUTADA | FILLED | passou |
| 5 dinheiro e ações conferem | A: +R$ 103.92, -3 ações; B: -R$ 103.92, +3 ações (esperado R$ 103.92) | passou |
| 6a robôs enviando ordens de novo | 152 ordens em 15 s | passou |
| 6b robôs continuam de pé durante a queda e voltam a negociar sozinhos | durante a queda: bolsa-sd-npc-service-1 Up 56 seconds; linhas de erro no log: 51; depois: 192 ordens em 20 s | passou |

Conclusões: (1) durante a queda o mercado é indisponível, mas **o estado não se perde**, porque ordens, saldos e carteiras estão no PostgreSQL e as instâncias não guardam estado do mercado na memória; (2) "retomar" significa que a ordem aberta continua no livro e **casa normalmente** com uma ordem nova depois que o mercado volta; (3) os robôs continuam de pé (capturam o erro e tentam de novo) e voltam a negociar sozinhos; (4) o mercado voltou a responder 1,6 s depois do `start`. Limitação: uma ordem **em andamento** no instante exato da queda pode retornar erro e não é repetida automaticamente; o teste não injeta esse instante. A reconexão do Home Broker (espera de 1, 2, 4 até 10 s) está no código (`frontend/lib/useMarket.js`), mas não foi testada no navegador neste teste.

**Defeito do teste corrigido durante a execução:** o livro de ofertas pode ficar "cruzado" (melhor compra acima da melhor venda), pois os robôs não negociam consigo mesmos; nesse caso uma venda no meio do spread casa na hora em vez de ficar aberta. O teste agora escolhe um ativo com folga entre as pontas.

## 5. Problemas encontrados, correções e limitações

| Problema | Causa | Correção |
|---|---|---|
| F12 falhou na primeira execução do teste | Expectativa errada do teste (esperava 5 compras aceitas; só cabiam 4 pois R$ 0,06 já estavam reservados) | Teste passou a calcular o esperado a partir do saldo disponível |
| Falha do market-service sob carga com 2 instâncias travava até 8 s | A consulta de DNS do repasse não respeitava o timeout de conexão | Resolução do nome com prazo de 1 s (`sharding.py`); pior espera caiu para ~1,1 s |
| Resultados de carga não salvos | Scripts usavam caminho relativo ao diretório atual | Caminhos relativos ao arquivo do script |

**Limitações que permanecem:** instância única do `market-service` (o lock por ativo é de processo; réplicas exigiriam travas no banco ou particionamento por ativo entre instâncias); PostgreSQL único; testes em uma só máquina; falhas de `npc-service`/PostgreSQL não testadas; sem teste de caos automatizado; picos de latência não explicados; sem monitor ativo de saúde dos serviços (apenas `/health` e `/metrics`).

## 6. Análise crítica

- **Gargalos:** CPU compartilhada na máquina de teste, processo Python único (GIL) e PostgreSQL; a serialização por ativo limita o *pior caso* (todos negociando o mesmo ativo ⇒ continua serial).
- **Pontos únicos de falha:** `market-service`, PostgreSQL e o `auth-service` (para novos logins). O estado confirmado sobrevive a reinícios.
- **Para 10× / 100×:** um engine por ativo em processos/instâncias separadas (sharding) com saldo reservado antes do casamento; réplica de leitura e pool de conexões (PgBouncer); fila de eventos (Kafka/NATS) para notificações; várias instâncias atrás de balanceador com *sticky* WebSocket; PostgreSQL com réplica/HA (Patroni) ou banco distribuído (CockroachDB).
- **Observabilidade:** `GET /metrics` (JSON) no `market-service`: uptime, requisições por rota/status, latência p50/p95/p99, ordens/s, negociações e usuários online; logs JSON por ordem (`ORDER_RECEIVED → ... → CLIENTS_NOTIFIED`).

## 7. Anexos

Scripts em `tests/part2/` (`functional.py`, `load.py`, `faults.py`, `plots.py`, `report.py`); dados brutos em `tests/part2/results/` (`load.csv`, `load_summary*.json`, `fault_*.json`, `functional.json`, `docker_stats.csv`).
