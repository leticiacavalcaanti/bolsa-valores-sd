# Arquitetura

## Componentes

```mermaid
flowchart LR
    subgraph Clientes
        HB[Home Broker<br/>Next.js]
    end
    subgraph Serviços
        AUTH[auth-service<br/>FastAPI]
        MKT[market-service<br/>FastAPI<br/>matching engine]
        NPC[npc-service<br/>agentes]
    end
    DB[(PostgreSQL<br/>schemas auth e market)]

    HB -- "REST: login/cadastro" --> AUTH
    HB -- "REST: ordens e consultas" --> MKT
    MKT -. "WebSocket: eventos" .-> HB
    NPC -- "sessão interna (chave)" --> AUTH
    NPC -- "REST: mesma API dos jogadores" --> MKT
    AUTH --> DB
    MKT --> DB
    MKT -. "valida JWT (segredo compartilhado)" .- AUTH
```

## Fluxo de uma ordem

```mermaid
sequenceDiagram
    participant J as Jogador (Home Broker)
    participant M as market-service
    participant D as PostgreSQL
    participant O as Demais clientes

    J->>M: POST /orders (JWT)
    M->>M: ORDER_RECEIVED, valida token e parâmetros
    M->>M: adquire o lock do engine do ativo
    M->>D: BEGIN, trava contas (investidor e contrapartes, em ordem de user_id), valida saldo/ativos
    M->>D: insere ordem (ORDER_BOOK_INSERTED)
    M->>D: busca ordens compatíveis (MATCH_FOUND)
    M->>D: atualiza saldos, carteiras, ordens, trades (TRADE_EXECUTED)
    M->>D: COMMIT (PORTFOLIO_UPDATED)
    M-->>J: 201 {order, trades}
    M-->>O: WebSocket: book_update, price_update, trade (CLIENTS_NOTIFIED)
    M-->>J: WebSocket: order_update (dono das ordens afetadas)
```

## Decisões

| Tema | Decisão | Justificativa |
|---|---|---|
| Estilo | Microsserviços leves por responsabilidade | Auth isolado, mercado como único dono do estado, NPCs podem cair sem afetar o mercado |
| Protocolos | REST para comandos, WebSocket para eventos | Comandos precisam de resposta e status HTTP; eventos precisam de push em tempo real |
| Consistência do mercado | Forte: um lock por ativo (no processo e no PostgreSQL), travas de conta no banco e uma transação por ordem | Ordem total das ordens de cada ativo (prioridade temporal), paralelismo entre ativos e atomicidade de saldo, carteira e negociação |
| Consistência da interface | Eventual | O cliente recebe eventos por WebSocket e ressincroniza por REST após reconectar |
| Persistência | PostgreSQL (ACID) | Transações garantem que ordem + negociações + saldos sejam gravados juntos ou nenhum |
| Segurança | JWT, bcrypt, validação com Pydantic, dono verificado em cada ordem | Ordens de outro usuário aparecem como inexistentes |
| Agentes | Clientes comuns da API, com prefixo `npc_` reservado | O mercado não confia no cliente: o prefixo só é obtido por chave interna |

## Réplicas do market-service

```mermaid
flowchart LR
    B[Home Broker e NPCs] -->|REST e WebSocket :8002| LB[market-lb nginx]
    LB --> M1[market-1<br/>dona de CAJU3, ARAC3, SERT3]
    LB --> M2[market-2<br/>dona de MANG3, FORR3]
    M1 <-->|repassa ordens do ativo da outra| M2
    M1 -->|transações, lock por ativo, NOTIFY| P[(PostgreSQL)]
    M2 -->|transações, lock por ativo, NOTIFY| P
    P -.->|LISTEN: eventos para os WebSockets| M1
    P -.->|LISTEN| M2
```

- **Um engine por ativo, em instâncias separadas:** cada ativo tem uma instância dona (`SHARDS`). A ordem que chega na outra é repassada à dona.
- **Failover:** se não for possível conectar à dona, a instância que recebeu a ordem a executa. Um *circuit breaker* (3 s) evita novas tentativas lentas.
  Se a conexão foi feita e a resposta não veio, devolve 503 sem repetir, para não duplicar a ordem.
- **Segurança entre instâncias:** `pg_advisory_xact_lock` por ativo no PostgreSQL impede duas execuções simultâneas do mesmo ativo, mesmo durante o failover.
- **Eventos:** cada instância publica com `NOTIFY` e todas repassam aos seus WebSockets; a presença é anunciada a cada 2 s e expira em 6 s.
- **Monitoramento:** `http://localhost:3000/metricas` mostra instâncias, serviços, dona de cada ativo, failover e gráficos em tempo real.
- O cancelamento de ordem é atendido pela instância que o recebe (protegido pelo mesmo lock no banco).

## Limitações conhecidas e evolução

- **As réplicas não aumentaram a vazão de forma clara nesta máquina** (comparação no mesmo dia, ver relatório de testes): o PostgreSQL é o maior consumidor de CPU e o gargalo provável. O ganho é de disponibilidade.
- PostgreSQL e balanceador são únicos: são os pontos únicos de falha. Evolução: réplica do banco e balanceador redundante.
- A divisão dos ativos é fixa, por configuração; não há rebalanceamento automático nem eleição.
- Eventos publicados por transações diferentes podem chegar fora de ordem; a tela se corrige no próximo evento ou ao ressincronizar.
