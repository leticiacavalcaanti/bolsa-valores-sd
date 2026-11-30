"""Teste das réplicas do market-service: particionamento por ativo, failover e conservação sob concorrência.
Uso (na raiz, com o sistema no ar):  python tests/part2/replicas.py  ->  tests/part2/results/replicas.json"""
import json
import os
import random
import subprocess
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from common import MARKET, RES, call, new_user, now

I1, I2 = "http://localhost:8012", "http://localhost:8013"
results = []


def check(name, ok, detail):
    results.append({"teste": name, "status": "passou" if ok else "falhou", "obtido": str(detail), "hora": now()})
    print(f"[{'OK' if ok else 'FALHOU'}] {name} -> {detail}", flush=True)


def place(base, tok, symbol, price="0.01", qty=1, side="BUY"):
    data = json.dumps({"symbol": symbol, "side": side, "price": price, "quantity": qty}).encode()
    req = urllib.request.Request(f"{base}/orders", data=data, method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.headers.get("X-Engine")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("X-Engine")
    except Exception:
        return 0, None


def totals():
    q = ("SELECT (SELECT SUM(balance) FROM market.accounts), (SELECT SUM(quantity) FROM market.positions), "
         "(SELECT COUNT(*) FROM market.accounts WHERE balance<0), (SELECT COUNT(*) FROM market.positions WHERE quantity<0), "
         "(SELECT COUNT(*) FROM market.accounts)")
    out = subprocess.run(["docker", "compose", "exec", "-T", "postgres", "psql", "-U", "bolsa", "-d", "bolsa", "-At", "-F", "|", "-c", q],
                         capture_output=True, text=True, check=True).stdout.strip().split("|")
    return [float(x) for x in out]


def main():
    _, tok = new_user("rp")
    owners = call("GET", f"{I1}/metrics")[1]["owners"]

    got = {s: (place(I1, tok, s)[1], place(I2, tok, s)[1]) for s in owners}
    check("R1 cada ativo é executado pela instância dona, por qualquer porta de entrada",
          all(a == b == owners[s] for s, (a, b) in got.items()), got)

    before = totals()
    toks = [new_user("rc")[1] for _ in range(20)]

    def worker(t):
        codes = []
        for _ in range(15):
            s = random.choice(list(owners))
            _, assets, _ = call("GET", f"{MARKET}/assets", token=t)
            price = next(float(a["last_price"]) for a in assets if a["symbol"] == s)
            codes.append(place(random.choice([I1, I2, MARKET]), t, s, f"{price * random.uniform(.97, 1.03):.2f}",
                               random.randint(1, 5), random.choice(["BUY", "SELL"]))[0])
        return codes

    with ThreadPoolExecutor(20) as ex:
        codes = [c for r in ex.map(worker, toks) for c in r]
    after = totals()
    new_cash = (after[4] - before[4]) * 100000
    bad = [c for c in codes if c not in (201, 422)]
    check("R2 carga cruzada nas duas instâncias sem erro nem deadlock", not bad, f"{len(codes)} ordens, erros={bad[:5]}")
    check("R3 dinheiro e ativos se conservam; nada negativo",
          abs(after[0] - before[0] - new_cash) < 0.01 and after[1] == before[1] and after[2] == 0 and after[3] == 0,
          f"dinheiro {before[0]} -> {after[0]} (contas novas: {new_cash}), ativos {before[1]} -> {after[1]}, negativos {after[2]},{after[3]}")

    _, tok2 = new_user("rf")
    status, body, _ = call("GET", f"{MARKET}/portfolio", token=tok2)
    victim_symbol = next(s for s, o in owners.items() if o == "market-1")
    subprocess.run(["docker", "compose", "stop", "market-service"], check=True, capture_output=True)
    t0 = time.time()
    tries, lat = [], []
    while time.time() - t0 < 10:
        s0 = time.time()
        tries.append(place(MARKET, tok2, victim_symbol))
        lat.append(time.time() - s0)
        time.sleep(0.5)
    ok = [x for x in tries if x[0] == 201]
    check("R4 failover: com market-1 parada, ordens do ativo dela são executadas pela market-2",
          len(ok) >= len(tries) - 2 and all(x[1] == "market-2" for x in ok),
          f"{len(ok)}/{len(tries)} aceitas por market-2; latência mediana {sorted(lat)[len(lat) // 2]:.2f}s, máxima {max(lat):.2f}s")
    subprocess.run(["docker", "compose", "start", "market-service"], check=True, capture_output=True)
    back = None
    t1 = time.time()
    while time.time() - t1 < 30:
        if place(MARKET, tok2, victim_symbol)[1] == "market-1":
            back = round(time.time() - t1, 1)
            break
        time.sleep(0.5)
    check("R5 a dona volta e reassume o ativo", back is not None, f"reassumiu em {back}s após o start")
    json.dump(results, open(os.path.join(RES, "replicas.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{sum(r['status'] == 'passou' for r in results)}/{len(results)} passaram")


if __name__ == "__main__":
    main()
