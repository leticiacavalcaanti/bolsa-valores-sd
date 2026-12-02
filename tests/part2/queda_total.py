"""Queda total do mercado: as DUAS instâncias do market-service param ao mesmo tempo.

O que o teste prova (cada item vira uma linha "passou/falhou" em results/queda_total.json):
 1. durante a queda o mercado responde com erro (502/sem resposta) e ninguém consegue negociar;
 2. uma ordem ABERTA (que ainda não casou) continua gravada no banco durante a queda;
 3. ao religar, a ordem continua ABERTA e visível no livro de ofertas (nada se perdeu);
 4. "retomar" = ela volta a participar do mercado: uma compra nova no mesmo preço casa com ela;
 5. dinheiro e ações dos dois lados batem depois da negociação;
 6. os robôs (npc-service) sobrevivem à queda e voltam a enviar ordens sozinhos.
Uso (na raiz, com o sistema no ar):  python tests/part2/queda_total.py"""
import json
import os
import subprocess
import time

from common import AUTH, MARKET, RES, call, new_user, now

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
I1, I2 = "http://localhost:8012", "http://localhost:8013"
results, tl = [], []


def dc(*a):
    return subprocess.run(["docker", "compose", *a], cwd=ROOT, capture_output=True, text=True)


def sql(q):
    r = dc("exec", "-T", "postgres", "psql", "-U", "bolsa", "-d", "bolsa", "-At", "-F", "|", "-c", q)
    return r.stdout.strip()


def check(nome, ok, detalhe):
    results.append({"teste": nome, "status": "passou" if ok else "falhou", "obtido": str(detalhe), "hora": now()})
    print(f"[{'OK' if ok else 'FALHOU'}] {nome} -> {detalhe}", flush=True)


def portfolio(tok):
    s, d, _ = call("GET", f"{MARKET}/portfolio", token=tok)
    pos = {p["symbol"]: p["quantity"] for p in d.get("positions", [])}
    return float(d["balance"]), pos


def wait_up(timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if call("GET", f"{MARKET}/health", timeout=2)[0] == 200:
            return round(time.time() - t0, 1)
        time.sleep(0.5)
    return None


def run():
    # --- preparação: robôs parados para o livro ficar estático
    dc("stop", "npc-service")
    time.sleep(2)
    _, a = new_user("qa")
    _, b = new_user("qb")
    # escolhe um ativo cujo livro tenha folga entre a melhor compra e a melhor venda (livros "cruzados" por ordens do
    # mesmo robô fariam a venda casar na hora, em vez de ficar aberta)
    SYM = None
    for cand in ("CAJU3", "ARAC3", "SERT3", "MANG3", "FORR3"):
        _, book, _ = call("GET", f"{MARKET}/book/{cand}", token=a)
        if book["bids"] and book["asks"] and float(book["asks"][0]["price"]) - float(book["bids"][0]["price"]) >= 0.03:
            SYM, bid, ask = cand, float(book["bids"][0]["price"]), float(book["asks"][0]["price"])
            break
    if SYM is None:
        raise SystemExit("nenhum ativo com spread livre agora; rode de novo")
    print(f"ativo do teste: {SYM} (compra {bid:.2f}, venda {ask:.2f})", flush=True)
    # A compra 4 ações do mercado (preço = melhor venda) para ter o que vender
    s, o, _ = call("POST", f"{MARKET}/orders", {"symbol": SYM, "side": "BUY", "price": f"{ask * 1.05:.2f}", "quantity": 4}, a)
    check("P1 jogador A compra ações do mercado", s == 201 and o["order"]["status"] == "FILLED", o.get("order", {}).get("status"))
    # A oferece 3 ações DENTRO do spread: vira a melhor venda e fica ABERTA
    preco = round(bid + (ask - bid) / 2, 2)
    s, o, _ = call("POST", f"{MARKET}/orders", {"symbol": SYM, "side": "SELL", "price": f"{preco:.2f}", "quantity": 3}, a)
    oid = o["order"]["id"]
    check("P2 venda de A fica ABERTA no livro", s == 201 and o["order"]["status"] == "OPEN", f"ordem #{oid} a R$ {preco:.2f} (spread {bid:.2f} a {ask:.2f})")
    cash_a0, pos_a0 = portfolio(a)
    cash_b0, pos_b0 = portfolio(b)

    # --- queda total
    t_stop = time.time()
    dc("stop", "market-service", "market-service-2")
    tl.append({"evento": "market-service e market-service-2 parados", "hora": now()})
    codes = []
    t0 = time.time()
    while time.time() - t0 < 12:
        s, _, _ = call("GET", f"{MARKET}/assets", token=a, timeout=3)
        s2, _, _ = call("POST", f"{MARKET}/orders", {"symbol": SYM, "side": "BUY", "price": "1.00", "quantity": 1}, b, timeout=3)
        codes += [s, s2]
        time.sleep(0.5)
    check("1 durante a queda nenhuma requisição é atendida (erro 502 ou sem resposta)", all(c in (0, 502, 503, 504) for c in codes),
          f"{len(codes)} requisições, códigos {sorted(set(codes))}")
    row = sql(f"select id, status, filled, quantity, price from market.orders where id = {oid}")
    check("2 a ordem aberta continua gravada no banco com o mercado fora", row.split("|")[1] == "OPEN" if row else False, f"linha no banco: {row}")
    npc = dc("ps", "--format", "{{.Name}} {{.Status}}", "npc-service").stdout.strip()

    # --- volta
    dc("start", "market-service", "market-service-2")
    t_up = wait_up()
    tl.append({"evento": "mercado de volta (health 200 pelo balanceador)", "segundos_apos_start": t_up, "hora": now()})
    time.sleep(3)
    s, ordem, _ = call("GET", f"{MARKET}/orders/{oid}", token=a)
    check("3 ao voltar, a ordem continua ABERTA (nada se perdeu)", s == 200 and ordem.get("status") == "OPEN" and ordem.get("filled") == 0,
          f"status={ordem.get('status')} executada={ordem.get('filled')} (mercado voltou em {t_up}s)")
    _, book, _ = call("GET", f"{MARKET}/book/{SYM}", token=b)
    niveis = {round(float(x['price']), 2): float(x['quantity']) for x in book["asks"]}
    check("3b ela aparece de novo no livro de ofertas", niveis.get(preco, 0) >= 3, f"venda a R$ {preco:.2f}: {niveis.get(preco, 0):.0f} ações no livro")

    # --- retomar: B compra ao preço de A e as duas ordens casam
    s, o, _ = call("POST", f"{MARKET}/orders", {"symbol": SYM, "side": "BUY", "price": f"{preco:.2f}", "quantity": 3}, b)
    trades = o.get("trades", [])
    casou = s == 201 and any(t["seller_id"] != t["buyer_id"] and t.get("seller_name", "").startswith("qa") for t in trades)
    check("4 'retomar': a compra nova casa com a ordem que estava aberta antes da queda", casou,
          f"{len(trades)} negociação(ões); vendedor={[t.get('seller_name') for t in trades]}")
    time.sleep(1)
    _, ordem, _ = call("GET", f"{MARKET}/orders/{oid}", token=a)
    check("4b a ordem de A passa a EXECUTADA", ordem.get("status") == "FILLED", ordem.get("status"))
    cash_a1, pos_a1 = portfolio(a)
    cash_b1, pos_b1 = portfolio(b)
    total = round(3 * preco, 2)
    check("5 dinheiro e ações conferem",
          abs((cash_a1 - cash_a0) - total) < 0.01 and abs((cash_b0 - cash_b1) - total) < 0.01 and pos_a0.get(SYM, 0) - pos_a1.get(SYM, 0) == 3 and pos_b1.get(SYM, 0) - pos_b0.get(SYM, 0) == 3,
          f"A: +R$ {cash_a1 - cash_a0:.2f}, -3 ações; B: -R$ {cash_b0 - cash_b1:.2f}, +3 ações (esperado R$ {total:.2f})")

    # --- robôs: sobrevivem à queda e retomam
    dc("start", "npc-service")
    time.sleep(25)
    n1 = call("GET", f"{I1}/metrics")[1].get("events", {}).get("orders_received", 0) + call("GET", f"{I2}/metrics")[1].get("events", {}).get("orders_received", 0)
    time.sleep(15)
    n2 = call("GET", f"{I1}/metrics")[1].get("events", {}).get("orders_received", 0) + call("GET", f"{I2}/metrics")[1].get("events", {}).get("orders_received", 0)
    check("6a robôs enviando ordens de novo", n2 - n1 > 0, f"{n2 - n1} ordens em 15 s")
    # queda com os robôs ligados: eles continuam vivos?
    dc("stop", "market-service", "market-service-2")
    time.sleep(15)
    estado = dc("ps", "--format", "{{.Name}} {{.Status}}", "npc-service").stdout.strip()
    logs = dc("logs", "--since", "20s", "--no-log-prefix", "npc-service").stdout
    erros = sum(1 for l in logs.splitlines() if "erro" in l.lower() or "error" in l.lower() or "falh" in l.lower())
    dc("start", "market-service", "market-service-2")
    wait_up()
    time.sleep(2)
    m1 = sum(call("GET", f"{u}/metrics")[1].get("events", {}).get("orders_received", 0) for u in (I1, I2))
    time.sleep(20)
    m2 = sum(call("GET", f"{u}/metrics")[1].get("events", {}).get("orders_received", 0) for u in (I1, I2))
    check("6b robôs continuam de pé durante a queda e voltam a negociar sozinhos", "Up" in estado and m2 - m1 > 0,
          f"durante a queda: {estado}; linhas de erro no log: {erros}; depois: {m2 - m1} ordens em 20 s")
    json.dump({"testes": results, "linha_do_tempo": tl}, open(os.path.join(RES, "queda_total.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{sum(r['status'] == 'passou' for r in results)}/{len(results)} passaram")


def main():
    try:
        run()
    finally:  # nunca deixa o sistema desligado se o teste falhar no meio
        dc("start", "market-service", "market-service-2", "npc-service")


if __name__ == "__main__":
    main()
