"""Particionamento por ativo: cada instância é DONA do engine de alguns ativos.

- A ordem que chega pelo balanceador em qualquer instância é repassada à dona do ativo, que a executa.
- Failover: se não for possível nem CONECTAR à dona (parada ou fora da rede), a própria instância assume e executa.
  Isso é seguro porque o lock por ativo no PostgreSQL impede duas execuções simultâneas do mesmo ativo.
- Se a conexão foi feita e a resposta não veio, não se sabe se a ordem foi gravada: devolve 503 e NÃO repete
  (repetir poderia duplicar a ordem).

Configuração (SHARDS), igual em todas as instâncias:  "market-1@market-service:CAJU3,ARAC3;market-2@market-service-2:MANG3"
"""
import http.client
import os
import time


def _parse(spec: str):
    owners, hosts = {}, {}
    for part in filter(None, spec.split(";")):
        who, symbols = part.split(":", 1)
        instance, host = who.split("@")
        hosts[instance] = host
        for symbol in symbols.split(","):
            owners[symbol.strip()] = instance
    return owners, hosts


OWNERS, HOSTS = _parse(os.environ.get("SHARDS", ""))


def owned_by(instance: str) -> list[str]:
    return sorted(s for s, i in OWNERS.items() if i == instance)


class OwnerUnreachable(Exception):
    """Não houve conexão com a dona: é seguro executar localmente."""


BREAKER_S = float(os.environ.get("BREAKER_SECONDS", "3"))
_down_until: dict = {}   # circuit breaker: dona que recusou conexao fica "aberta" por alguns segundos


def forward(owner: str, body: bytes, authorization: str, sender: str) -> tuple[int, bytes]:
    """Repassa POST /orders à instância dona. Retorna (status, corpo)."""
    if time.monotonic() < _down_until.get(owner, 0):
        raise OwnerUnreachable("circuito aberto")   # nao gasta tempo tentando conectar de novo
    conn = http.client.HTTPConnection(HOSTS[owner], 8000, timeout=1.0)
    try:
        try:
            conn.connect()
        except OSError as err:
            _down_until[owner] = time.monotonic() + BREAKER_S
            raise OwnerUnreachable(str(err)) from err
        conn.sock.settimeout(15.0)
        try:
            conn.request("POST", "/orders", body=body, headers={
                "Content-Type": "application/json", "Authorization": authorization, "X-Forwarded-By": sender})
            res = conn.getresponse()
            return res.status, res.read()
        except (OSError, http.client.HTTPException):
            return 503, (b'{"detail":"A instancia dona do ativo nao respondeu. Consulte suas ordens antes de reenviar."}')
    finally:
        conn.close()
