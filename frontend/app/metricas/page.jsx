"use client";
import { useEffect, useRef, useState } from "react";
import { MARKET_URL } from "../../lib/api";
import "./metricas.css";

const INTERVALO = 2000;
const PONTOS = 150; // 150 amostras x 2 s = 5 minutos
const num = (v, casas = 1) => (v == null ? "–" : v.toLocaleString("pt-BR", { maximumFractionDigits: casas }));

// Converte duas leituras seguidas dos contadores do /metrics em taxas "por segundo".
function amostra(atual, anterior, quando) {
  const lat = atual.latency["POST /orders"];
  const base = {
    quando, online: atual.online_users, p50: lat?.p50_ms ?? null, p95: lat?.p95_ms ?? null,
    ordens: null, negocios: null, rejeitadas: null,
  };
  // sem leitura anterior, ou o serviço reiniciou (contadores zerados): não há taxa neste ponto
  if (!anterior || atual.uptime_s < anterior.uptime_s) return base;
  const dt = atual.uptime_s - anterior.uptime_s;
  if (dt <= 0) return base;
  const taxa = (a, b) => Math.max(0, ((a || 0) - (b || 0)) / dt);
  return {
    ...base,
    ordens: taxa(atual.events.orders_received, anterior.events.orders_received),
    negocios: taxa(atual.events.trades_executed, anterior.events.trades_executed),
    rejeitadas: taxa(atual.requests["POST /orders 422"], anterior.requests["POST /orders 422"]),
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
  const [ultima, setUltima] = useState(null);
  const [fora, setFora] = useState(false);
  const anterior = useRef(null);

  useEffect(() => {
    let vivo = true, timer;
    const ler = async () => {
      let ponto;
      try {
        const r = await fetch(`${MARKET_URL}/metrics`, { cache: "no-store", signal: AbortSignal.timeout(1800) });
        if (!r.ok) throw new Error();
        const m = await r.json();
        ponto = amostra(m, anterior.current, Date.now());
        anterior.current = m;
        if (vivo) { setUltima(m); setFora(false); }
      } catch {
        ponto = { quando: Date.now(), ordens: null, negocios: null, rejeitadas: null, p50: null, p95: null, online: null };
        if (vivo) setFora(true);
      }
      if (!vivo) return;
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
        <p className={`m-estado ${fora ? "fora" : "ok"}`} role="status">
          {fora ? "✕ market-service sem resposta" : ultima ? `✓ no ar há ${num(ultima.uptime_s, 0)} s` : "conectando…"}
        </p>
      </header>

      <div className="m-cartoes">
        {cartoes.map(([rotulo, valor]) => <div key={rotulo} className="m-numero"><span>{rotulo}</span><b>{valor}</b></div>)}
      </div>

      <div className="m-grade-graficos">
        <Grafico titulo="Ordens recebidas por segundo" unidade="ordens/s" dados={dados} series={[{ chave: "ordens", nome: "ordens", cor: AZUL }]} />
        <Grafico titulo="Negociações por segundo" unidade="negociações/s" dados={dados} series={[{ chave: "negocios", nome: "negociações", cor: AZUL }]} />
        <Grafico titulo="Latência de POST /orders (ms, últimas 2.000 ordens)" unidade="ms" dados={dados}
          series={[{ chave: "p50", nome: "p50", cor: AZUL }, { chave: "p95", nome: "p95", cor: LARANJA }]} />
        <Grafico titulo="Ordens rejeitadas por segundo (saldo ou ativo insuficiente)" unidade="rejeições/s" dados={dados}
          series={[{ chave: "rejeitadas", nome: "rejeitadas", cor: AZUL }]} />
      </div>

      {ultima && (
        <section className="m-cartao">
          <header><h2>Tabela por rota (desde o último início do serviço)</h2></header>
          <div className="m-tabela">
            <table>
              <thead><tr><th>Rota</th><th className="num">Amostras</th><th className="num">p50 (ms)</th><th className="num">p95 (ms)</th><th className="num">p99 (ms)</th></tr></thead>
              <tbody>
                {Object.entries(ultima.latency).filter(([r]) => !r.includes("favicon")).map(([rota, v]) => (
                  <tr key={rota}><td>{rota}</td><td className="num">{num(v.count, 0)}</td><td className="num">{num(v.p50_ms)}</td><td className="num">{num(v.p95_ms)}</td><td className="num">{num(v.p99_ms)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </main>
  );
}
