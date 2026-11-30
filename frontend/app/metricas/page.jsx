"use client";
import { useEffect, useRef, useState } from "react";
import "./metricas.css";

const INSTANCIAS = [
  { nome: "market-1", url: "http://localhost:8012" },
  { nome: "market-2", url: "http://localhost:8013" },
];
const INTERVALO = 2000;
const PONTOS = 150; // 150 amostras x 2 s = 5 minutos
const num = (v, casas = 1) => (v == null ? "–" : v.toLocaleString("pt-BR", { maximumFractionDigits: casas }));

// Converte duas leituras seguidas dos contadores de UMA instância em taxas "por segundo".
function taxas(atual, anterior) {
  // sem leitura anterior, ou a instância reiniciou (contadores zerados): não há taxa neste ponto
  if (!atual || !anterior || atual.uptime_s <= anterior.uptime_s) return null;
  const dt = atual.uptime_s - anterior.uptime_s;
  const taxa = (a, b) => Math.max(0, ((a || 0) - (b || 0)) / dt);
  return {
    ordens: taxa(atual.events.orders_received, anterior.events.orders_received),
    negocios: taxa(atual.events.trades_executed, anterior.events.trades_executed),
    rejeitadas: taxa(atual.requests["POST /orders 422"], anterior.requests["POST /orders 422"]),
  };
}

// Junta as instâncias: taxas somadas, uma série de ordens por instância e a pior latência entre elas.
function amostra(atuais, anteriores, quando) {
  const t = atuais.map((m, i) => taxas(m, anteriores[i]));
  const soma = (k) => (t.some(Boolean) ? t.reduce((s, x) => s + (x ? x[k] : 0), 0) : null);
  const pior = (k) => {
    const v = atuais.map((m) => m?.latency["POST /orders"]?.[k]).filter((x) => x != null);
    return v.length ? Math.max(...v) : null;
  };
  const vivos = atuais.filter(Boolean);
  const porAtivo = {};
  atuais.forEach((m, i) => {
    const a = anteriores[i];
    if (!m || !a || m.uptime_s <= a.uptime_s) return;
    for (const ativo of Object.keys(m.owners ?? {})) {
      const v = Math.max(0, ((m.events[`orders_${ativo}`] || 0) - (a.events[`orders_${ativo}`] || 0)) / (m.uptime_s - a.uptime_s));
      porAtivo[ativo] ??= [0, 0];
      porAtivo[ativo][i] = v;
    }
  });
  return {
    porAtivo,
    quando, ordens: soma("ordens"), negocios: soma("negocios"), rejeitadas: soma("rejeitadas"),
    i1: t[0]?.ordens ?? null, i2: t[1]?.ordens ?? null,
    p50: pior("p50_ms"), p95: pior("p95_ms"),
    online: vivos.length ? Math.max(...vivos.map((m) => m.online_users)) : null,
  };
}

function teto(max) {
  if (max <= 0) return 1;
  const base = 10 ** Math.floor(Math.log10(max));
  return [1, 2, 5, 10].map((m) => m * base).find((v) => v >= max);
}

function Grafico({ titulo, unidade, dados, series }) {
  const caixa = useRef(null);
  const [largura, setLargura] = useState(600);
  const [indice, setIndice] = useState(null);

  useEffect(() => {
    const obs = new ResizeObserver(([e]) => setLargura(Math.max(280, e.contentRect.width)));
    obs.observe(caixa.current);
    return () => obs.disconnect();
  }, []);

  const A = 190, esq = 48, dir = 12, topo = 10, pe = 22;
  const w = largura - esq - dir, h = A - topo - pe;
  const maximo = teto(Math.max(0, ...dados.flatMap((d) => series.map((s) => d[s.chave] ?? 0))));
  const x = (i) => esq + ((PONTOS - dados.length + i) / (PONTOS - 1)) * w;
  const y = (v) => topo + h - (v / maximo) * h;

  // um valor ausente (serviço fora do ar) interrompe a linha: a falha aparece como um buraco
  const caminho = (chave) =>
    dados.reduce((p, d, i) => {
      if (d[chave] == null) return p;
      const novo = i === 0 || dados[i - 1][chave] == null;
      return `${p}${novo ? "M" : "L"}${x(i).toFixed(1)},${y(d[chave]).toFixed(1)}`;
    }, "");

  const mover = (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    const i = Math.round(((e.clientX - r.left - esq) / w) * (PONTOS - 1)) - (PONTOS - dados.length);
    setIndice(i >= 0 && i < dados.length ? i : null);
  };
  const sel = indice == null ? null : dados[indice];

  return (
    <section className="m-cartao">
      <header>
        <h2>{titulo}</h2>
        {series.length > 1 && (
          <ul className="m-legenda">
            {series.map((s) => <li key={s.chave}><span style={{ background: s.cor }} />{s.nome}</li>)}
          </ul>
        )}
      </header>
      <div ref={caixa} className="m-area">
        <svg width={largura} height={A} role="img" aria-label={`${titulo} nos últimos 5 minutos`}
          onMouseMove={mover} onMouseLeave={() => setIndice(null)}>
          {[0, 0.5, 1].map((f) => (
            <g key={f}>
              <line x1={esq} x2={largura - dir} y1={y(maximo * f)} y2={y(maximo * f)} className="m-grade" />
              <text x={esq - 8} y={y(maximo * f) + 4} textAnchor="end">{num(maximo * f)}</text>
            </g>
          ))}
          <text x={esq} y={A - 4}>há 5 min</text>
          <text x={largura - dir} y={A - 4} textAnchor="end">agora</text>
          {series.map((s) => <path key={s.chave} d={caminho(s.chave)} stroke={s.cor} className="m-linha" />)}
          {sel && <line x1={x(indice)} x2={x(indice)} y1={topo} y2={topo + h} className="m-cursor" />}
          {sel && series.map((s) => sel[s.chave] != null && (
            <circle key={s.chave} cx={x(indice)} cy={y(sel[s.chave])} r="4" fill={s.cor} className="m-ponto" />
          ))}
        </svg>
        {sel && (
          <div className="m-dica" style={{ left: Math.min(x(indice) + 10, largura - 180) }}>
            <time>{new Date(sel.quando).toLocaleTimeString("pt-BR")}</time>
            {series.map((s) => (
              <span key={s.chave}><i style={{ background: s.cor }} />{s.nome}: <b>{sel[s.chave] == null ? "sem resposta" : `${num(sel[s.chave])} ${unidade}`}</b></span>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}

const AZUL = "#3987e5", LARANJA = "#d95926";

export default function Metricas() {
  const [dados, setDados] = useState([]);
  const [leituras, setLeituras] = useState(null);
  const [servicos, setServicos] = useState({});
  const donos = useRef({});
  const anteriores = useRef([]);

  useEffect(() => {
    let vivo = true, timer;
    const lerUma = async ({ url }) => {
      try {
        const r = await fetch(`${url}/metrics`, { cache: "no-store", signal: AbortSignal.timeout(1800) });
        return r.ok ? await r.json() : null;
      } catch {
        return null;
      }
    };
    const ler = async () => {
      const saude = async (url) => {
        try { return (await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(1800) })).ok; } catch { return false; }
      };
      const [atuais, auth, balanceador] = await Promise.all([
        Promise.all(INSTANCIAS.map(lerUma)), saude("http://localhost:8001/health"), saude("http://localhost:8002/health"),
      ]);
      if (!vivo) return;
      const comDonos = atuais.find((m) => m?.owners);
      if (comDonos) donos.current = comDonos.owners;
      setServicos({ auth, balanceador, banco: atuais.some(Boolean) ? atuais.some((m) => m?.database) : null });
      const ponto = amostra(atuais, anteriores.current, Date.now());
      anteriores.current = atuais;
      setLeituras(atuais);
      setDados((d) => [...d, ponto].slice(-PONTOS));
      timer = setTimeout(ler, INTERVALO);
    };
    ler();
    return () => { vivo = false; clearTimeout(timer); };
  }, []);

  const agora = dados.at(-1) ?? {};
  const cartoes = [
    ["Ordens por segundo", num(agora.ordens)],
    ["Negociações por segundo", num(agora.negocios)],
    ["Latência p95 de ordens", agora.p95 == null ? "–" : `${num(agora.p95, 0)} ms`],
    ["Investidores conectados", num(agora.online, 0)],
  ];

  return (
    <main className="metricas">
      <header className="m-topo">
        <div>
          <h1>Métricas do mercado</h1>
          <p className="muted">market-service, atualizado a cada 2 s · <a href="/">voltar ao Home Broker</a></p>
        </div>
        <div className="m-instancias" role="status">
          {INSTANCIAS.map((inst, i) => {
            const m = leituras?.[i];
            return (
              <p key={inst.nome} className={`m-estado ${leituras && !m ? "fora" : "ok"}`}>
                {!leituras ? `${inst.nome}: conectando…` : m ? `✓ ${inst.nome} no ar há ${num(m.uptime_s, 0)} s` : `✕ ${inst.nome} sem resposta`}
              </p>
            );
          })}
        </div>
      </header>

      <ul className="m-servicos" aria-label="Estado dos serviços">
        {[["auth-service", servicos.auth], ["balanceador (porta 8002)", servicos.balanceador], ["PostgreSQL", servicos.banco]].map(([nome, ok]) => (
          <li key={nome} className={`m-estado ${ok === false ? "fora" : "ok"}`}>
            {ok == null ? `${nome}: sem informação` : ok ? `✓ ${nome}` : `✕ ${nome} sem resposta`}
          </li>
        ))}
      </ul>

      <section className="m-cartao">
        <header><h2>Engines por ativo</h2></header>
        <div className="m-tabela">
          <table>
            <thead><tr><th>Ativo</th><th>Instância dona</th><th>Quem está executando agora</th><th className="num">Ordens/s</th></tr></thead>
            <tbody>
              {Object.entries(donos.current).map(([ativo, dona]) => {
                const i = INSTANCIAS.findIndex((x) => x.nome === dona);
                const donaViva = Boolean(leituras?.[i]);
                const substituta = INSTANCIAS.find((x, j) => j !== i && leituras?.[j]);
                const taxa = dados.at(-1)?.porAtivo?.[ativo];
                return (
                  <tr key={ativo}>
                    <td><b>{ativo}</b></td>
                    <td>{dona}</td>
                    <td className={donaViva ? "" : "down"}>
                      {donaViva ? dona : substituta ? `${substituta.nome} assumiu (failover)` : "ninguém: ativo indisponível"}
                    </td>
                    <td className="num">{num(taxa ? taxa[0] + taxa[1] : null)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <div className="m-cartoes">
        {cartoes.map(([rotulo, valor]) => <div key={rotulo} className="m-numero"><span>{rotulo}</span><b>{valor}</b></div>)}
      </div>

      <div className="m-grade-graficos">
        <Grafico titulo="Ordens por segundo em cada instância" unidade="ordens/s" dados={dados}
          series={[{ chave: "i1", nome: "market-1", cor: AZUL }, { chave: "i2", nome: "market-2", cor: LARANJA }]} />
        <Grafico titulo="Negociações por segundo" unidade="negociações/s" dados={dados} series={[{ chave: "negocios", nome: "negociações", cor: AZUL }]} />
        <Grafico titulo="Latência de POST /orders (ms, pior instância)" unidade="ms" dados={dados}
          series={[{ chave: "p50", nome: "p50", cor: AZUL }, { chave: "p95", nome: "p95", cor: LARANJA }]} />
        <Grafico titulo="Ordens rejeitadas por segundo (saldo ou ativo insuficiente)" unidade="rejeições/s" dados={dados}
          series={[{ chave: "rejeitadas", nome: "rejeitadas", cor: AZUL }]} />
      </div>

      {leituras?.some(Boolean) && (
        <section className="m-cartao">
          <header><h2>Tabela por rota e instância (desde o último início de cada uma)</h2></header>
          <div className="m-tabela">
            <table>
              <thead><tr><th>Instância</th><th>Rota</th><th className="num">Amostras</th><th className="num">p50 (ms)</th><th className="num">p95 (ms)</th><th className="num">p99 (ms)</th></tr></thead>
              <tbody>
                {leituras.flatMap((m, i) => Object.entries(m?.latency ?? {}).filter(([r]) => r.includes("/orders") || r.includes("/assets")).map(([rota, v]) => (
                  <tr key={i + rota}><td>{INSTANCIAS[i].nome}</td><td>{rota}</td><td className="num">{num(v.count, 0)}</td><td className="num">{num(v.p50_ms)}</td><td className="num">{num(v.p95_ms)}</td><td className="num">{num(v.p99_ms)}</td></tr>
                )))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </main>
  );
}
