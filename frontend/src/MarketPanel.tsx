import React, { FormEvent, useCallback, useEffect, useState } from 'react';
import { api } from './api';

type Ratio = { numerator: string; denominator: string };
type Pair = { source: string; destination: string; raw_capacity: Ratio; representable_capacity: Ratio; rate: Ratio };
type PathFlow = { path: string[][]; allocated_flow?: Ratio; cycle_flow?: Ratio; order_count?: number };
type Selection = { id: number; batch_id: number; source: string; source_flow: Ratio; status: string; graph: { pairs: Pair[]; fallback: boolean }; decomposition: PathFlow[]; planned_cycles: PathFlow[] };
type Cycle = { id: number; batch_id: number; path: string[][] | null; cycle_flow: Ratio; edge_count: number; status: string };
type Node = { code: string; name: string; reference_value: Ratio; inflow: Ratio; outflow: Ratio };
type Graph = { reference_version: number; nodes: Node[]; edges: Pair[]; queue_depth: number; active_batch: number | null; displayed_batch: number | null; displayed_batch_reference_version: number | null; displayed_batch_reference_values: Record<string, Ratio>; selection: Selection | null; cycles: Cycle[] };
type BatchDetails = {id: number; selections: Selection[]};

function ratio(value: Ratio) { return value.denominator === '1' ? value.numerator : `${value.numerator}/${value.denominator}`; }
function decimal(value: Ratio) {
  const ticks = BigInt(value.numerator) * 100000000n / BigInt(value.denominator);
  return `${ticks / 100000000n}.${(ticks % 100000000n).toString().padStart(8, '0')}`;
}
function volume(cycles: Cycle[]) {
  let n = 0n, d = 1n;
  for (const cycle of cycles) {
    const cn = BigInt(cycle.cycle_flow.numerator) * BigInt(cycle.edge_count), cd = BigInt(cycle.cycle_flow.denominator);
    n = n * cd + cn * d; d *= cd;
    let a = n, b = d;
    while (b !== 0n) [a, b] = [b, a % b];
    if (a !== 0n) { n /= a; d /= a; }
  }
  return ratio({numerator: n.toString(), denominator: d.toString()});
}
function pathLabel(path: string[][] | null) { return path?.length ? [path[0][0], ...path.map(pair => pair[1])].join(' → ') : 'Path unavailable for an earlier cycle'; }

export function MarketPanel({token, demoMode}: {token: string; demoMode: boolean}) {
  const [graph, setGraph] = useState<Graph | null>(null);
  const [batchDetails, setBatchDetails] = useState<BatchDetails | null>(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(false);
  const [values, setValues] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const load = useCallback(async () => {
    const state = await api<Graph>('/market/graph', {token});
    setGraph(state); setError('');
    return state;
  }, [token]);
  useEffect(() => {
    let active = true, busy = false;
    const poll = async () => {
      if (busy) return;
      busy = true;
      try { const state = await api<Graph>('/market/graph', {token}); const details = state.displayed_batch ? await api<BatchDetails>(`/batches/${state.displayed_batch}`, {token}) : null; if (active) {setGraph(state); setBatchDetails(details); setError('');} }
      catch { if (active) setError('Reconnecting to the market…'); }
      finally { busy = false; }
    };
    void poll(); const timer = window.setInterval(poll, 2000);
    return () => { active = false; window.clearInterval(timer); };
  }, [token]);
  function editRates() { if (!graph) return; setValues(Object.fromEntries(graph.nodes.map(node => [node.code, decimal(node.reference_value)]))); setEditing(true); }
  async function saveRates(event: FormEvent) {
    event.preventDefault(); setSaving(true); setError('');
    try { await api('/demo/reference-values', {method:'POST', token, body:{values}}); setEditing(false); await load(); }
    catch (e) { setError((e as Error).message); } finally { setSaving(false); }
  }
  const points = (graph?.nodes || []).map((node, index, all) => {
    const angle = 2 * Math.PI * index / Math.max(all.length, 1) - Math.PI / 2;
    return {code: node.code, x: 250 + 120 * Math.cos(angle), y: 155 + 110 * Math.sin(angle)};
  });
  return <section className="market-panel" aria-labelledby="market-title" tabIndex={0}><div className="graph-visual"><h2 id="market-title">Live currency graph</h2>
    {error && <p role="status">{error}</p>}{!graph ? <p>Loading market…</p> : <>
      <p>Reference version {graph.reference_version}; {graph.queue_depth} open orders. {graph.active_batch ? `Active batch ${graph.active_batch}.` : 'No batch currently active.'}</p>
      <svg viewBox="0 0 500 310" role="img" aria-label="Directed currency graph; exact capacities follow in the list">
        <defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M 0 0 L 8 4 L 0 8 z" fill="#336a8b" /></marker></defs>
        {graph.edges.map(edge => { const a = points.find(p => p.code === edge.source), b = points.find(p => p.code === edge.destination); if (!a || !b) return null;
          const dx=b.x-a.x, dy=b.y-a.y, length=Math.hypot(dx,dy) || 1, ox=-dy/length*18, oy=dx/length*18;
          return <path key={`${edge.source}-${edge.destination}`} d={`M ${a.x} ${a.y} Q ${(a.x+b.x)/2+ox} ${(a.y+b.y)/2+oy} ${b.x-dx/length*28} ${b.y-dy/length*28}`} fill="none" stroke="#336a8b" strokeWidth="2" markerEnd="url(#arrow)"/>; })}
        {points.map(point => <g key={point.code}><circle cx={point.x} cy={point.y} r="26" fill={graph.selection?.source === point.code ? '#fac86c' : '#d7ecf3'} stroke="#17475f" strokeWidth="2"/><text x={point.x} y={point.y+5} textAnchor="middle" fontSize="22" fontWeight="bold">{point.code}</text></g>)}
      </svg></>}</div>
    {graph && <details className="market-details"><summary>Market data and matching details</summary>
      <p>Directed capacities are normalized reference units; source flow, cycle flow, and resolved volume are separate measures. Self-matching is allowed, so volume does not imply independent users.</p>
      <h3>Currencies and normalized totals</h3><ul>{graph.nodes.map(node => <li key={node.code}>{node.code} ({node.name}): reference value {ratio(node.reference_value)}, inflow {ratio(node.inflow)}, outflow {ratio(node.outflow)}</li>)}</ul>
      <h3>Directed capacities and current rates</h3>{graph.edges.length === 0 ? <p>No open directed capacity.</p> : <ul>{graph.edges.map(edge => <li key={`${edge.source}-${edge.destination}`}>{edge.source} → {edge.destination}: raw {ratio(edge.raw_capacity)}, representable {ratio(edge.representable_capacity)}; rate {ratio(edge.rate)}</li>)}</ul>}
      {graph.selection ? <details open><summary>Batch {graph.displayed_batch} selection: {graph.selection.source}, source flow {ratio(graph.selection.source_flow)} ({graph.selection.status})</summary>
        <p>Batch reference version {graph.displayed_batch_reference_version}: {Object.entries(graph.displayed_batch_reference_values).map(([code, value]) => `${code} = ${ratio(value)}`).join(', ')}.</p>
        <p>Matching allocates the oldest individually representable orders first. The selected graph below is the snapshot used for this selection; the graph above shows current remaining capacity.</p>
        <details><summary>Selection capacity snapshot</summary>{graph.selection.graph.pairs.length ? <ul>{graph.selection.graph.pairs.map(pair => <li key={`${pair.source}-${pair.destination}`}>{pair.source} → {pair.destination}: raw {ratio(pair.raw_capacity)}, representable {ratio(pair.representable_capacity)}</li>)}</ul> : <p>No capacity.</p>}</details>
        <p>{graph.selection.graph.fallback ? 'A representable-cycle fallback was used.' : 'Dinic flow decomposition:'}</p>
        {graph.selection.decomposition.length ? <ul>{graph.selection.decomposition.map((item,index) => <li key={index}>{pathLabel(item.path)}: allocated flow {item.allocated_flow && ratio(item.allocated_flow)}</li>)}</ul> : <p>No source-to-sink flow.</p>}
        <p>Planned representable cycles:</p><ul>{graph.selection.planned_cycles.map((item,index) => <li key={index}>{pathLabel(item.path)}: cycle flow {item.cycle_flow && ratio(item.cycle_flow)}, {item.order_count} order allocations</li>)}</ul>
      </details> : <p>No matching selection recorded yet.</p>}
      {batchDetails && batchDetails.selections.length > 1 && <details><summary>Earlier selections and retries in this batch</summary><ul>{batchDetails.selections.slice(0, -1).map(selection => <li key={selection.id}>Source {selection.source}, source flow {ratio(selection.source_flow)}, {selection.status}; {selection.planned_cycles.length} planned cycles.{selection.decomposition.map((part, index) => <span key={index}> {pathLabel(part.path)}: {part.allocated_flow && ratio(part.allocated_flow)}.</span>)}</li>)}</ul></details>}
      <h3>Settled cycles in displayed batch</h3>{graph.cycles.length ? <><ul>{graph.cycles.map(cycle => <li key={cycle.id}>Cycle {cycle.id}: {pathLabel(cycle.path)}, cycle flow {ratio(cycle.cycle_flow)}, {cycle.edge_count} edges</li>)}</ul><p>Resolved trade volume: {volume(graph.cycles)} reference units (cycle flow × edge count).</p></> : <p>No cycles settled in the displayed batch.</p>}
      {demoMode && <div><h3>Demo reference values</h3>{!editing ? <button type="button" onClick={editRates}>Edit reference values</button> : <form onSubmit={saveRates}>{graph.nodes.map(node => <label key={node.code}>{node.code} <input value={values[node.code] || ''} onChange={e => setValues({...values, [node.code]:e.target.value})} inputMode="decimal" required /> </label>)}<p>Changes take effect in a subsequent batch; all values are simulated.</p><button disabled={saving}>Save reference values</button>{' '}<button type="button" onClick={() => setEditing(false)} disabled={saving}>Cancel</button></form>}</div>}
    </details>}
  </section>;
}
