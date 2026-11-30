import React, { FormEvent, useEffect, useState } from 'react';
import { api } from './api';

type Ratio = { numerator: string; denominator: string };
type Result = { algorithm: string; runtime_seconds: number; orders_per_second: number; peak_memory_bytes: number; source_flow_total: Ratio | null; source_flow_selections: number | null; resolved_volume: Ratio; cycles: number; fills: number; unfilled_orders: number; correct: boolean };
type Run = { id: number; status: string; configuration: {mode: string; orders: number; [key: string]: string | number}; result: { fingerprint?: string; results?: Result[]; generated?: number; elapsed_seconds?: number; error?: string } | null; funded?: {generated: number; filled: number; partial: number; fills: number; queue_depth: number; latest_batch_duration_seconds: number | null; orders: {id: number; ordinal: number; source: string; destination: string; offered: string; remaining: string; status: string; fills: number}[]} };
const ratio = (r: Ratio | null) => r ? `${r.numerator}/${r.denominator}` : '—';

export function BenchmarkPanel({token, presets}: {token: string; presets: string[]}) {
  const [mode, setMode] = useState('synthetic');
  const [seed, setSeed] = useState(42), [currencies, setCurrencies] = useState(4), [count, setCount] = useState(30), [maxPoints, setMaxPoints] = useState(100), [rate, setRate] = useState(1);
  const [amount, setAmount] = useState('');
  const [run, setRun] = useState<Run | null>(null), [runId, setRunId] = useState<number | null>(null);
  const [recent, setRecent] = useState<Run[]>([]), [error, setError] = useState(''), [busy, setBusy] = useState(false), [connected, setConnected] = useState(true);
  useEffect(() => { if (!amount && presets.length) setAmount(presets[0]); }, [amount, presets]);
  useEffect(() => { let active = true; api<Run[]>('/demo/benchmarks', {token}).then(r => { if (active) { setRecent(r); setRunId(old => old ?? r[0]?.id ?? null); } }).catch(e => { if (active) setError(e.message); }); return () => { active = false; }; }, [token]);
  useEffect(() => {
    if (runId === null) return;
    let active = true, fetching = false;
    const poll = async () => { if (fetching) return; fetching = true; try { const r = await api<Run>(`/demo/benchmarks/${runId}`, {token}); if (active) {setRun(r); setConnected(true);} } catch { if (active) setConnected(false); } finally { fetching = false; } };
    poll(); const timer = window.setInterval(poll, 2000); return () => { active = false; window.clearInterval(timer); };
  }, [token, runId]);
  async function start(e: FormEvent) {
    e.preventDefault(); setError(''); setBusy(true);
    try {
      const body = mode === 'synthetic' ? {mode, seed, currencies, orders: count, max_points: maxPoints} : {mode, orders: count, orders_per_second: rate, amount};
      const created = await api<Run>('/demo/benchmarks', {method: 'POST', token, body});
      setRun(null); setRunId(created.id); setRecent(await api<Run[]>('/demo/benchmarks', {token}));
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  async function cancel() { if (!run) return; setBusy(true); try { await api(`/demo/benchmarks/${run.id}/cancel`, {method: 'POST', token}); setRun(await api<Run>(`/demo/benchmarks/${run.id}`, {token})); } catch (e) { setError((e as Error).message); } finally {setBusy(false);} }
  return <section><h2>Load generation and benchmarks</h2><p>All points are simulated. Synthetic workloads do not change live accounts; funded runs create demo users and place real simulated orders.</p>
    <form onSubmit={start}><label>Mode <select value={mode} onChange={e => {setMode(e.target.value); setCount(e.target.value === 'funded' ? 9 : 30);}}><option value="synthetic">Synthetic comparison</option><option value="funded">Funded load</option></select></label>{' '}
      <label>Orders <input type="number" min="1" max={mode === 'funded' ? 200 : 1000} value={count} onChange={e => setCount(Number(e.target.value))} required /></label>{' '}
      {mode === 'synthetic' ? <><label>Seed <input type="number" min="0" max="4294967295" value={seed} onChange={e => setSeed(Number(e.target.value))} required /></label>{' '}<label>Currencies <input type="number" min="2" max="20" value={currencies} onChange={e => setCurrencies(Number(e.target.value))} required /></label>{' '}<label>Maximum points <input type="number" min="1" max="10000" value={maxPoints} onChange={e => setMaxPoints(Number(e.target.value))} required /></label></> : <><label>Target orders per second <input type="number" min="0.1" max="20" step="0.1" value={rate} onChange={e => setRate(Number(e.target.value))} required /></label>{' '}<label>Points per order <select value={amount} onChange={e => setAmount(e.target.value)}>{presets.map(n => <option key={n}>{n}</option>)}</select></label></>}{' '}
      <button disabled={busy || (mode === 'funded' && !amount)}>Start run</button></form>
    {error && <p role="alert">{error}</p>}{recent.length > 0 && <label>Recent run <select value={runId ?? ''} onChange={e => {setRun(null); setRunId(Number(e.target.value));}}>{recent.map(r => <option key={r.id} value={r.id}>#{r.id} · {r.configuration.mode}</option>)}</select></label>}
    {!connected && <p role="status">Benchmark updates disconnected; reconnecting…</p>}
    {run && <div><p role="status">Run #{run.id}: {run.status}. Configuration: {JSON.stringify(run.configuration)}</p>{['PENDING','RUNNING','CANCEL_REQUESTED'].includes(run.status) && <button type="button" onClick={cancel} disabled={busy || run.status === 'CANCEL_REQUESTED'}>Cancel run</button>}{run.result?.error && <p role="alert">{run.result.error}</p>}
      {run.configuration.mode === 'synthetic' && <><p>Each algorithm receives an identical seeded workload. Direct pairs cannot resolve cycles longer than two. Values are exact fractions. Source flow is the sum across Dinic selections; resolved volume sums cycle flow across its edges.</p>{run.result?.fingerprint && <p>Workload fingerprint: {run.result.fingerprint}</p>}
        {run.result?.results && <div className="table-scroll"><table><thead><tr><th>Matcher</th><th>Runtime (s)</th><th>Orders/s</th><th>Peak bytes</th><th>Source flow total</th><th>Resolved volume</th><th>Cycles</th><th>Fills</th><th>Unfilled orders</th><th>Correctness</th></tr></thead><tbody>{run.result.results.map(r => <tr key={r.algorithm}><td>{r.algorithm}</td><td>{r.runtime_seconds.toFixed(4)}</td><td>{r.orders_per_second?.toFixed(1)}</td><td>{r.peak_memory_bytes}</td><td>{ratio(r.source_flow_total)}{r.source_flow_selections !== null && ` (${r.source_flow_selections} selections)`}</td><td>{ratio(r.resolved_volume)}</td><td>{r.cycles}</td><td>{r.fills}</td><td>{r.unfilled_orders}</td><td>{r.correct ? 'Verified' : 'Failed'}</td></tr>)}</tbody></table></div>}</>}
      {run.funded && <><p>Generated {run.funded.generated}/{run.configuration.orders} orders; {run.funded.filled} filled, {run.funded.partial} partially filled, {run.funded.fills} fills. Live queue: {run.funded.queue_depth}. Latest batch: {run.funded.latest_batch_duration_seconds === null ? 'none yet' : `${run.funded.latest_batch_duration_seconds.toFixed(3)}s`}.</p>{run.result?.elapsed_seconds !== undefined && <p>Generation elapsed: {run.result.elapsed_seconds.toFixed(2)}s.</p>}<details><summary>Generated orders and settlement results</summary><ul>{run.funded.orders.map(o => <li key={o.id}>#{o.ordinal + 1}: {o.source} → {o.destination}, offered {o.offered}, remaining {o.remaining}, {o.status}, {o.fills} fills</li>)}</ul></details></>}
    </div>}
  </section>;
}
