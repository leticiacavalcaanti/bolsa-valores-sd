"""Diagnóstico: qual camada trava durante o failover? Para a market-1 e mede ordens de CAJU3 (ativo dela) enviadas
diretamente à market-2 (8013) e pelo balanceador (8002), em paralelo e em sequência.  python tests/part2/diag_failover.py"""
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request

from common import new_user

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_, tok = new_user("dg")
out = {"direto_market2": [], "balanceador": []}
t0 = time.time()
stop = threading.Event()


def probe(nome, base):
    while not stop.is_set():
        body = json.dumps({"symbol": "CAJU3", "side": "BUY", "price": "0.01", "quantity": 1}).encode()
        req = urllib.request.Request(f"{base}/orders", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok}"})
        s = time.time()
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                r.read(); code = r.status
        except urllib.error.HTTPError as e:
            code = e.code
        except Exception:
            code = 0
        out[nome].append((round(s - t0, 1), round((time.time() - s) * 1000), code))
        time.sleep(0.3)


ths = [threading.Thread(target=probe, args=(n, b)) for n, b in (("direto_market2", "http://localhost:8013"), ("balanceador", "http://localhost:8002"))]
[t.start() for t in ths]
time.sleep(5)
ts = round(time.time() - t0, 1)
subprocess.run(["docker", "compose", "stop", "market-service"], cwd=ROOT, capture_output=True)
td = round(time.time() - t0, 1)
time.sleep(30)
subprocess.run(["docker", "compose", "start", "market-service"], cwd=ROOT, capture_output=True)
time.sleep(8)
stop.set()
[t.join() for t in ths]
print("stop iniciado em", ts, "s; docker stop terminou em", td, "s")
for nome, v in out.items():
    lentas = [x for x in v if x[1] > 1000]
    print(nome, "ordens", len(v), "lentas(>1s)", lentas[:12], "max", max(x[1] for x in v), "codigos", sorted({x[2] for x in v}))
