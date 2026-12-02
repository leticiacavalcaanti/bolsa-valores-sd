"""Falha controlada com linha do tempo: derruba a market-1 sob carga contínua e registra, por ordem, quem a executou.
Com as 2 instâncias no ar (compose padrão). Uso (na raiz):  python tests/part2/failover_timeline.py
Saída: tests/part2/results/failover_timeline.json  (eventos por ordem + marcos de tempo)"""
import json
import os
import random
import subprocess
import threading
import time
import urllib.error
import urllib.request

from common import MARKET, RES, new_user

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SYMS = ["CAJU3", "ARAC3", "SERT3", "MANG3", "FORR3"]   # CAJU3, ARAC3 e SERT3 são da market-1
TOTAL, T_STOP, T_START = 75, 20, 50
CLIENTES = 6


def ordem(token):
    body = json.dumps({"symbol": random.choice(SYMS), "side": random.choice(["BUY", "SELL"]),
                       "price": f"{random.uniform(5, 40):.2f}", "quantity": random.randint(1, 3)}).encode()
    req = urllib.request.Request(f"{MARKET}/orders", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            r.read()
            return r.status, r.headers.get("X-Engine"), (time.time() - t0) * 1000
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("X-Engine"), (time.time() - t0) * 1000
    except Exception:
        return 0, None, (time.time() - t0) * 1000


def docker(*args):
    return subprocess.run(["docker", "compose", *args], cwd=ROOT, capture_output=True, text=True)


def main():
    tokens = [new_user("fo")[1] for _ in range(CLIENTES)]
    events, lock, stop = [], threading.Lock(), threading.Event()
    t_ini = time.time()

    def worker(tok):
        while not stop.is_set():
            ts = time.time()
            status, engine, ms = ordem(tok)
            with lock:
                events.append({"t": ts - t_ini, "ms": ms, "status": status, "engine": engine})
            time.sleep(0.05)

    threads = [threading.Thread(target=worker, args=(t,)) for t in tokens]
    [t.start() for t in threads]
    marks = {}
    time.sleep(T_STOP)
    marks["stop"] = time.time() - t_ini
    print(f"t={marks['stop']:.1f}s: docker compose stop market-service", flush=True)
    docker("stop", "market-service")
    time.sleep(T_START - T_STOP)
    marks["start"] = time.time() - t_ini
    print(f"t={marks['start']:.1f}s: docker compose start market-service", flush=True)
    docker("start", "market-service")
    time.sleep(TOTAL - T_START)
    stop.set()
    [t.join() for t in threads]
    json.dump({"eventos": events, "marcos": marks, "clientes": CLIENTES}, open(os.path.join(RES, "failover_timeline.json"), "w"))
    ok = [e for e in events if e["status"] in (201, 422)]
    print(f"ordens={len(events)} respondidas={len(ok)} erros={len(events) - len(ok)}")


if __name__ == "__main__":
    main()
