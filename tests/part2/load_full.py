"""Teste de carga completo da Bolsa (documento 01, seção 7.7).

Cenários: 5, 20, 50, 100 e 200 usuários simultâneos (200 = sobrecarga), 3 repetições de DUR s + 1 de aquecimento descartada.
Mede por cenário: latência (p50/p95/p99), throughput e ordens por segundo, **tempo das ordens que geram negociação
separado das que só entram no livro**, erros, e **CPU e memória de cada contêiner durante a carga** (docker stats),
além da CPU do próprio gerador de carga.

Uso (na raiz, com o sistema no ar):  python tests/part2/load_full.py [duração_s=10]
Saída: tests/part2/results/load_completo.json, load_completo.csv, recursos_carga.csv
"""
import csv
import json
import os
import random
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from common import MARKET, RES, call, mean_ci, new_user, now, pct

SYMS = ["CAJU3", "ARAC3", "SERT3", "MANG3", "FORR3"]
DUR = float(sys.argv[1]) if len(sys.argv) > 1 else 10
REPS = int(sys.argv[2]) if len(sys.argv) > 2 else 3
CENARIOS = (5, 20, 50, 100, 200)


class Stats:
    """Amostra `docker stats` em segundo plano enquanto um cenário roda."""

    def __init__(self):
        self.rows, self._stop = [], threading.Event()

    def _parse_mem(self, text):
        used = text.split("/")[0].strip()
        v = float(used.rstrip("GiBMKi"))
        return v * 1024 if used.endswith("GiB") else v / 1024 if used.endswith("KiB") else v

    def _loop(self):
        while not self._stop.is_set():
            r = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}},{{.CPUPerc}},{{.MemUsage}}"],
                               capture_output=True, text=True)
            for line in r.stdout.splitlines():
                if line.startswith("bolsa-sd-"):
                    name, cpu, mem = line.split(",", 2)
                    self.rows.append((name.replace("bolsa-sd-", "").rstrip("-1"), float(cpu.rstrip("%")), self._parse_mem(mem)))

    def __enter__(self):
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()
        return self

    def __exit__(self, *a):
        self._stop.set()
        self.t.join(timeout=15)


def run(tokens, dur):
    ops = []  # (ms, status, trades)
    lock = threading.Lock()
    stop = time.time() + dur
    cpu0, t0 = time.process_time(), time.time()

    def worker(tok):
        while time.time() < stop:
            sym = random.choice(SYMS)
            _, assets, _ = call("GET", f"{MARKET}/assets", token=tok)
            price = next((float(a["last_price"]) for a in assets if a["symbol"] == sym), 20.0) if isinstance(assets, list) else 20.0
            body = {"symbol": sym, "side": random.choice(["BUY", "SELL"]),
                    "price": f"{price * random.uniform(0.97, 1.03):.2f}", "quantity": random.randint(1, 5)}
            s, resp, ms = call("POST", f"{MARKET}/orders", body, tok, timeout=30)
            trades = len(resp.get("trades", [])) if s == 201 and isinstance(resp, dict) else 0
            with lock:
                ops.append((ms, s, trades))

    with ThreadPoolExecutor(len(tokens)) as ex:
        list(ex.map(worker, tokens))
    el = time.time() - t0
    lat = [o[0] for o in ops]
    com = [o[0] for o in ops if o[1] == 201 and o[2] > 0]
    sem = [o[0] for o in ops if o[1] == 201 and o[2] == 0]
    return {
        "ordens": len(ops), "ordens_s": len(ops) / el, "aceitas_s": sum(o[1] == 201 for o in ops) / el,
        "p50": pct(lat, 50), "p95": pct(lat, 95), "p99": pct(lat, 99),
        "com_negociacao": len(com), "neg_p50": pct(com, 50), "neg_p95": pct(com, 95),
        "sem_negociacao": len(sem), "sem_p50": pct(sem, 50), "sem_p95": pct(sem, 95),
        "rejeitadas_regra": sum(o[1] == 422 for o in ops),
        "erros_infra": sum(o[1] not in (201, 422) for o in ops),
        "timeouts": sum(o[1] == 0 for o in ops),
        "cpu_gerador_pct": 100 * (time.process_time() - cpu0) / el,
    }


def main():
    rows, resumo, recursos = [], {}, []
    for n in CENARIOS:
        print(f"[{now()}] cenário {n} usuários: criando usuários…", flush=True)
        with ThreadPoolExecutor(min(n, 20)) as ex:
            toks = [t for t in ex.map(lambda _: new_user("lf")[1], range(n)) if t]
        run(toks[:5], 3)  # aquecimento (descartado)
        reps = []
        with Stats() as st:
            for r in range(1, REPS + 1):
                res = run(toks, DUR)
                reps.append(res)
                rows.append({"usuarios": n, "rep": r, "hora": now(), **{k: round(v, 3) for k, v in res.items()}})
                print(n, r, {k: round(v, 1) for k, v in res.items() if k in ("ordens_s", "p50", "p95", "neg_p95", "erros_infra", "timeouts")}, flush=True)
        resumo[n] = {"reps": REPS, **{k: mean_ci([x[k] for x in reps]) for k in reps[0]}}
        por_cont = {}
        for name, cpu, mem in st.rows:
            por_cont.setdefault(name, []).append((cpu, mem))
        for name, v in sorted(por_cont.items()):
            recursos.append({"usuarios": n, "container": name, "amostras": len(v), "cpu_medio_pct": round(statistics.mean(x[0] for x in v), 1),
                             "cpu_max_pct": max(x[0] for x in v), "mem_media_mib": round(statistics.mean(x[1] for x in v), 1),
                             "mem_max_mib": round(max(x[1] for x in v), 1)})
    json.dump(resumo, open(os.path.join(RES, "load_completo.json"), "w"), indent=1)
    for nome, dados in (("load_completo.csv", rows), ("recursos_carga.csv", recursos)):
        with open(os.path.join(RES, nome), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=dados[0].keys())
            w.writeheader()
            w.writerows(dados)
    print("ok")


if __name__ == "__main__":
    main()
