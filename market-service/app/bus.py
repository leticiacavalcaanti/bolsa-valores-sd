"""Barramento de eventos entre instâncias do market-service, usando LISTEN/NOTIFY do PostgreSQL.

Cada instância só conhece os WebSockets conectados nela. Para que todos os clientes vejam o que aconteceu em
qualquer instância, quem processa uma ordem publica os eventos no banco, e TODAS as instâncias (inclusive a
própria) os recebem e repassam aos seus clientes. A presença (quem está online) segue o mesmo caminho: cada
instância anuncia a sua lista periodicamente; uma instância que para de anunciar expira sozinha.
"""
import asyncio
import json
import os
import select
import socket
import threading
import time

import psycopg2

from .db import transaction
from .observability import log_event

CHANNEL = "market_events"
INSTANCE = os.environ.get("INSTANCE_ID") or socket.gethostname()
PRESENCE_EVERY = 2.0
PRESENCE_TTL = 6.0


def publish(items: list[dict]):
    """Publica uma lista de {"message": ..., "users": [ids] | None} numa única transação (preserva a ordem)."""
    with transaction() as cur:
        for item in items:
            cur.execute("SELECT pg_notify(%s, %s)", (CHANNEL, json.dumps(item, default=str)))


class EventBus:
    def __init__(self, manager):
        self.manager = manager
        self.presence: dict[str, tuple[float, list[str]]] = {}   # instância -> (hora, usuários)
        self._last_users: list[str] = []
        self._loop = None

    def online_users(self) -> list[str]:
        now = time.time()
        users = set(self.manager.online_users())
        for seen, names in list(self.presence.values()):
            if now - seen <= PRESENCE_TTL:
                users.update(names)
        return sorted(users)

    def announce(self):
        publish([{"presence": {"instance": INSTANCE, "users": self.manager.online_users()}}])

    async def start(self):
        self._loop = asyncio.get_running_loop()
        threading.Thread(target=self._listen, daemon=True).start()
        asyncio.create_task(self._presence_loop())

    async def _presence_loop(self):
        while True:
            try:
                await asyncio.to_thread(self.announce)
                await self._notify_presence_if_changed()
            except Exception as err:  # banco indisponível: tenta de novo no próximo ciclo
                log_event("BUS_ERROR", instance=INSTANCE, error=str(err)[:120])
            await asyncio.sleep(PRESENCE_EVERY)

    async def _notify_presence_if_changed(self):
        users = self.online_users()
        if users != self._last_users:
            self._last_users = users
            await self.manager.broadcast({"type": "presence", "users": users})

    async def _deliver(self, item: dict):
        if "presence" in item:
            p = item["presence"]
            self.presence[p["instance"]] = (time.time(), p["users"])
            await self._notify_presence_if_changed()
        elif item.get("users") is None:
            await self.manager.broadcast(item["message"])
        else:
            await self.manager.send_to_users(item["message"], set(item["users"]))

    def _listen(self):
        """Thread dedicada: uma conexão fora do pool fica em LISTEN; reconecta se cair."""
        while True:
            try:
                conn = psycopg2.connect(os.environ["DATABASE_URL"])
                conn.autocommit = True
                with conn.cursor() as cur:
                    cur.execute(f"LISTEN {CHANNEL}")
                log_event("BUS_LISTENING", instance=INSTANCE)
                while True:
                    if select.select([conn], [], [], 5)[0]:
                        conn.poll()
                        while conn.notifies:
                            item = json.loads(conn.notifies.pop(0).payload)
                            asyncio.run_coroutine_threadsafe(self._deliver(item), self._loop).result(timeout=10)
                    else:
                        with conn.cursor() as cur:   # detecta conexão morta
                            cur.execute("SELECT 1")
            except Exception as err:
                log_event("BUS_ERROR", instance=INSTANCE, error=str(err)[:120])
                time.sleep(1)
