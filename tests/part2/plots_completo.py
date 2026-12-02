"""Gráficos dos testes completos da Bolsa. Uso (na raiz): python tests/part2/plots_completo.py
Lê tests/part2/results/load_completo_{1,2}instancia(s).json, recursos_carga_*.csv e failover_timeline.json."""
import csv
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

R = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
BG, SURF, INK, MUTED, GRID = "#15171b", "#1e2127", "#efefea", "#a3a8b2", "#2c3038"
BLUE, ORANGE, GREEN, RED = "#3987e5", "#d95926", "#56c596", "#e5566f"   # azul e laranja validados para fundo escuro
plt.rcParams.update({"figure.facecolor": BG, "axes.facecolor": BG, "savefig.facecolor": BG, "text.color": INK, "axes.labelcolor": MUTED,
                     "xtick.color": MUTED, "ytick.color": MUTED, "axes.edgecolor": GRID, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8, "font.size": 15, "font.family": "DejaVu Sans"})


def load(name):
    p = os.path.join(R, name)
    return json.load(open(p)) if os.path.exists(p) else None


def save(fig, name):
    fig.tight_layout()
    fig.savefig(os.path.join(R, name), dpi=110)
    plt.close(fig)
    print("gerado", name)


def series(d, key):
    xs = sorted(int(k) for k in d)
    return xs, [d[str(x)][key][0] for x in xs], [d[str(x)][key][1] for x in xs]


one, two = load("load_completo_1instancia.json"), load("load_completo_2instancias.json")

if one and two:
    fig, (a, b) = plt.subplots(1, 2, figsize=(14, 5.4))
    for d, cor, nome in ((one, BLUE, "1 instância"), (two, ORANGE, "2 instâncias")):
        x, y, e = series(d, "ordens_s")
        a.errorbar(x, y, yerr=e, color=cor, marker="o", lw=2.5, capsize=4, label=nome)
        x, y, e = series(d, "p95")
        b.errorbar(x, y, yerr=e, color=cor, marker="o", lw=2.5, capsize=4, label=nome)
    a.set_xlabel("usuários simultâneos"); a.set_ylabel("ordens por segundo"); a.set_title("Vazão", color=INK)
    b.set_xlabel("usuários simultâneos"); b.set_ylabel("latência p95 (ms)"); b.set_title("Latência", color=INK)
    for ax in (a, b):
        ax.set_xscale("log"); ax.set_xticks([5, 20, 50, 100, 200]); ax.set_xticklabels([5, 20, 50, 100, 200]); ax.minorticks_off()
        ax.axvspan(100, 220, color=RED, alpha=0.07)
    b.text(104, b.get_ylim()[1] * 0.9, "sobrecarga", color=RED, fontsize=13)
    a.legend(facecolor=SURF, edgecolor=GRID, labelcolor=INK)
    save(fig, "g_carga_comparativo.png")

    fig, axes = plt.subplots(1, 2, figsize=(14, 5.4), sharey=True)
    for ax, d, nome in ((axes[0], one, "1 instância"), (axes[1], two, "2 instâncias")):
        x, y, e = series(d, "neg_p95"); ax.errorbar(x, y, yerr=e, color=GREEN, marker="o", lw=2.5, capsize=4, label="ordens que geram negociação")
        x, y, e = series(d, "sem_p95"); ax.errorbar(x, y, yerr=e, color=BLUE, marker="o", lw=2.5, capsize=4, label="ordens que só entram no livro")
        ax.set_xscale("log"); ax.set_xticks([5, 20, 50, 100, 200]); ax.set_xticklabels([5, 20, 50, 100, 200]); ax.minorticks_off()
        ax.set_title(nome, color=INK); ax.set_xlabel("usuários simultâneos")
    axes[0].set_ylabel("latência p95 (ms)")
    axes[0].legend(facecolor=SURF, edgecolor=GRID, labelcolor=INK, fontsize=12)
    save(fig, "g_negociacao.png")


def rec(name):
    p = os.path.join(R, name)
    return list(csv.DictReader(open(p))) if os.path.exists(p) else None


r1, r2 = rec("recursos_carga_1instancia.csv"), rec("recursos_carga_2instancias.csv")
if r1 and r2:
    alvo = "100"
    ordem = ["postgres", "market-service", "market-service-2", "npc-service", "auth-service", "market-lb", "frontend"]
    nomes = {"market-service": "market-1", "market-service-2": "market-2", "npc-service": "robôs", "auth-service": "auth", "market-lb": "balanceador",
             "postgres": "PostgreSQL", "frontend": "frontend"}
    fig, (a, b) = plt.subplots(1, 2, figsize=(14, 5.4))
    for ax, campo, rot in ((a, "cpu_medio_pct", "CPU média (% de um núcleo)"), (b, "mem_media_mib", "memória média (MiB)")):
        x = range(len(ordem)); w = 0.38
        for i, (rows, cor, nome) in enumerate(((r1, BLUE, "1 instância"), (r2, ORANGE, "2 instâncias"))):
            vals = []
            for c in ordem:
                m = [float(r[campo]) for r in rows if r["usuarios"] == alvo and r["container"].rstrip("-0123456789") .startswith(c) or (r["usuarios"] == alvo and r["container"] == c)]
                vals.append(m[0] if m else 0)
            ax.bar([k + (i - 0.5) * w for k in x], vals, w, color=cor, label=nome)
        ax.set_xticks(list(x)); ax.set_xticklabels([nomes[c] for c in ordem], rotation=25, ha="right", fontsize=12); ax.set_ylabel(rot)
    a.legend(facecolor=SURF, edgecolor=GRID, labelcolor=INK)
    a.set_title("CPU com 100 usuários", color=INK); b.set_title("Memória com 100 usuários", color=INK)
    save(fig, "g_recursos.png")

f = load("failover_timeline.json")
if f:
    ev, m = f["eventos"], f["marcos"]
    n = int(max(e["t"] for e in ev)) + 1
    eng = {"market-1": [0] * n, "market-2": [0] * n}
    err, lat = [0] * n, [[] for _ in range(n)]
    for e in ev:
        s = int(e["t"])
        if e["status"] in (201, 422):
            lat[s].append(e["ms"])
            if e["engine"] in eng:      # 422 (rejeição por saldo) não traz o cabeçalho da instância
                eng[e["engine"]][s] += 1
        else:
            err[s] += 1
    p95 = [sorted(l)[int(len(l) * 0.95)] if l else None for l in lat]
    fig, (a, b) = plt.subplots(2, 1, figsize=(14, 7.2), sharex=True, gridspec_kw={"height_ratios": [3, 2]})
    a.plot(range(n), eng["market-1"], color=BLUE, lw=2.8, label="executadas pela market-1")
    a.plot(range(n), eng["market-2"], color=ORANGE, lw=2.8, label="executadas pela market-2")
    if any(err):
        a.plot(range(n), err, color=RED, lw=2, ls="--", label="ordens com erro")
    a.set_ylabel("ordens aceitas por segundo"); a.legend(facecolor=SURF, edgecolor=GRID, labelcolor=INK, loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=3, fontsize=13, frameon=False)
    b.plot([i for i, v in enumerate(p95) if v is not None], [v for v in p95 if v is not None], color=GREEN, lw=2.5)
    b.set_ylabel("latência p95 (ms)"); b.set_xlabel("tempo (s)")
    for key, rot, cor in (("stop", "market-1 parada", RED), ("start", "market-1 religada", GREEN)):
        for ax in (a, b):
            ax.axvline(m[key], color=cor, ls=":", lw=2)
        a.text(m[key] + 0.5, a.get_ylim()[1] * 0.88, rot, color=cor, fontsize=13)
    save(fig, "g_failover.png")
