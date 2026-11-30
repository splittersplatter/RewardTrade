import React, { FormEvent, useCallback, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Link, Route, Routes } from 'react-router-dom';
import { api } from './api';
import { MarketPanel } from './MarketPanel';
import { ActivityDetails } from './ActivityDetails';
import { BenchmarkPanel } from './BenchmarkPanel';
import './style.css';

type Account = { id: number; currency: string; available: string; reserved: string };
type Activity = { id: number; kind: string; transaction_id: number; created_at: string };
type Quote = {source_currency: string; destination_currency: string; source_amount: string; destination_amount: string; rate_numerator: string; rate_denominator: string; reference_version: number; precision: string; id?: number};
type Pending = {quote: Quote; key: string; attempted: boolean};
type Processing = {queue_depth: number; batches: {id: number; status: string; duration_seconds: number; settled_cycles: number}[]};
type Order = { id: number; source_currency: string; destination_currency: string; source_amount: string; remaining: string; status: string; expires_at: string; fills: {id: number; source_amount: string; destination_amount: string}[] };
type PendingOrder = { source_currency: string; destination_currency: string; source_amount: string; estimate: string; version: number; key: string; attempted: boolean };
type Entry = { id: number; kind: string; available_delta: string; reserved_delta: string; created_at: string };

function Home() {
  const [token, setToken] = useState(() => sessionStorage.getItem('rewardtrade_token') || '');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [registering, setRegistering] = useState(false);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [currency, setCurrency] = useState('');
  const [amount, setAmount] = useState('');
  const [presets, setPresets] = useState<string[]>([]);
  const [activity, setActivity] = useState<Activity[]>([]);
  const [orders, setOrders] = useState<Order[]>([]);
  const [processing, setProcessing] = useState<Processing | null>(null);
  const [orderSource, setOrderSource] = useState('');
  const [orderDestination, setOrderDestination] = useState('');
  const [orderAmount, setOrderAmount] = useState('');
  const [pendingOrder, setPendingOrder] = useState<PendingOrder | null>(() => { try { return JSON.parse(sessionStorage.getItem('rewardtrade_pending_order') || 'null'); } catch { return null; } });
  const [entries, setEntries] = useState<Entry[] | null>(null);
  const [ledgerId, setLedgerId] = useState<number | null>(null);
  const [connected, setConnected] = useState(true);
  const [exchangeSource, setExchangeSource] = useState('');
  const [exchangeDestination, setExchangeDestination] = useState('');
  const [exchangeAmount, setExchangeAmount] = useState('');
  const [pending, setPending] = useState<Pending | null>(() => { try { return JSON.parse(sessionStorage.getItem('rewardtrade_pending_exchange') || 'null'); } catch { return null; } });
  const [exchangeResult, setExchangeResult] = useState<Quote | null>(null);
  const [error, setError] = useState('');
  const [demoMode, setDemoMode] = useState(false);
  const [loading, setLoading] = useState(false);
  const refresh = useCallback(async () => {
    const [items, events, orderItems, processingInfo] = await Promise.all([api<Account[]>('/accounts', { token }), api<Activity[]>('/activity', { token }), api<Order[]>('/orders', { token }), api<Processing>('/batches', { token })]);
    setProcessing(processingInfo);
    setOrders(orderItems);
    setActivity(events);
    setAccounts(items);
    setOrderSource(previous => previous || items[0]?.currency || '');
    setOrderDestination(previous => previous || items[1]?.currency || '');
    setExchangeSource(previous => previous || items[0]?.currency || '');
    setExchangeDestination(previous => previous || items[1]?.currency || '');
    setCurrency(previous => previous && items.some(item => item.currency === previous) ? previous : items[0]?.currency || '');
  }, [token]);
  useEffect(() => { api<{demo_mode: boolean; faucet_presets: string[]}>('/config').then(config => { setDemoMode(config.demo_mode); setPresets(config.faucet_presets); setAmount(config.faucet_presets[0] || ''); }).catch(e => setError(e.message)); }, []);
  useEffect(() => {
    if (token) { setLoading(true); refresh().catch(e => setError(e.message)).finally(() => setLoading(false)); }
  }, [token, refresh]);
  useEffect(() => {
    if (!token) return;
    let active = true, busy = false;
    async function poll() {
      if (busy) return;
      busy = true;
      try {
        const [items, events, orderItems, processingInfo, ledger] = await Promise.all([
          api<Account[]>('/accounts', {token}), api<Activity[]>('/activity', {token}),
          api<Order[]>('/orders', {token}), api<Processing>('/batches', {token}),
          ledgerId === null ? Promise.resolve(null) : api<Entry[]>(`/accounts/${ledgerId}/ledger`, {token}),
        ]);
        if (active) { setAccounts(items); setActivity(events); setOrders(orderItems); setProcessing(processingInfo); if (ledgerId !== null) setEntries(ledger); setConnected(true); }
      } catch { if (active) setConnected(false); }
      finally { busy = false; }
    }
    const timer = window.setInterval(poll, 2000);
    return () => { active = false; window.clearInterval(timer); };
  }, [token, ledgerId]);
  async function authenticate(event: FormEvent) {
    event.preventDefault(); setError(''); setLoading(true);
    try {
      const result = await api<{ token: string }>(registering ? '/auth/register' : '/auth/login', {method: 'POST', body: {email, password}});
      sessionStorage.setItem('rewardtrade_token', result.token); setToken(result.token); setPassword('');
    } catch (e) { setError((e as Error).message); } finally { setLoading(false); }
  }
  async function faucet(event: FormEvent) {
    event.preventDefault(); setError(''); setLoading(true);
    try { await api('/demo/faucet', {method: 'POST', token, body: {currency, amount}}); await refresh(); setEntries(null); setLedgerId(null); }
    catch (e) { setError((e as Error).message); } finally { setLoading(false); }
  }
  async function requestQuote(event: FormEvent) {
    event.preventDefault(); setError(''); setLoading(true); setExchangeResult(null);
    try {
      const quote = await api<Quote>('/exchanges/quote', {method: 'POST', token, body: {source_currency: exchangeSource, destination_currency: exchangeDestination, source_amount: exchangeAmount}});
      const request = {quote, key: crypto.randomUUID(), attempted: false};
      sessionStorage.setItem('rewardtrade_pending_exchange', JSON.stringify(request)); setPending(request);
    } catch (e) { setError((e as Error).message); } finally { setLoading(false); }
  }
  async function confirmExchange() {
    if (!pending) return;
    setError(''); setLoading(true);
    const request = {...pending, attempted: true};
    sessionStorage.setItem('rewardtrade_pending_exchange', JSON.stringify(request)); setPending(request);
    try {
      const q = request.quote;
      const result = await api<Quote>('/exchanges', {method: 'POST', token, idempotencyKey: request.key, body: {source_currency: q.source_currency, destination_currency: q.destination_currency, source_amount: q.source_amount, reference_version: q.reference_version}});
      sessionStorage.removeItem('rewardtrade_pending_exchange'); setPending(null); setExchangeResult(result); await refresh(); setEntries(null); setLedgerId(null);
    } catch (e) { setError((e as Error).message); } finally { setLoading(false); }
  }
  function discardQuote() { sessionStorage.removeItem('rewardtrade_pending_exchange'); setPending(null); setError(''); }
  async function estimateOrder(event: FormEvent) {
    event.preventDefault(); setError(''); setLoading(true);
    try {
      const data = {source_currency: orderSource, destination_currency: orderDestination, source_amount: orderAmount};
      const estimate = await api<{estimated_destination_amount: string; estimate_reference_version: number}>('/orders/estimate', {method: 'POST', token, body: data});
      const request = {...data, estimate: estimate.estimated_destination_amount, version: estimate.estimate_reference_version, key: crypto.randomUUID(), attempted: false};
      sessionStorage.setItem('rewardtrade_pending_order', JSON.stringify(request)); setPendingOrder(request);
    } catch (e) { setError((e as Error).message); } finally { setLoading(false); }
  }
  async function placeOrder() {
    if (!pendingOrder) return;
    const pending = {...pendingOrder, attempted: true}; setPendingOrder(pending); sessionStorage.setItem('rewardtrade_pending_order', JSON.stringify(pending));
    setError(''); setLoading(true);
    try {
      await api('/orders', {method: 'POST', token, idempotencyKey: pending.key, body: {source_currency: pending.source_currency, destination_currency: pending.destination_currency, source_amount: pending.source_amount}});
      sessionStorage.removeItem('rewardtrade_pending_order'); setPendingOrder(null); await refresh(); setEntries(null); setLedgerId(null);
    } catch (e) { setError((e as Error).message); } finally { setLoading(false); }
  }
  async function cancelOrder(id: number) {
    setError(''); setLoading(true);
    try { await api(`/orders/${id}/cancel`, {method: 'POST', token}); await refresh(); setEntries(null); setLedgerId(null); }
    catch (e) { setError((e as Error).message); } finally { setLoading(false); }
  }
  function discardOrder() { sessionStorage.removeItem('rewardtrade_pending_order'); setPendingOrder(null); setError(''); }
  async function showLedger(id: number) {
    setError(''); setLoading(true);
    try { setEntries(await api<Entry[]>(`/accounts/${id}/ledger`, {token})); setLedgerId(id); }
    catch (e) { setError((e as Error).message); } finally { setLoading(false); }
  }
  function signOut() { sessionStorage.removeItem('rewardtrade_pending_order'); setPendingOrder(null); setOrders([]); setProcessing(null); sessionStorage.removeItem('rewardtrade_pending_exchange'); setPending(null); setExchangeResult(null); sessionStorage.removeItem('rewardtrade_token'); setToken(''); setAccounts([]); setActivity([]); setEntries(null); setLedgerId(null); setError(''); }
  return <main>
    <h1>RewardTrade</h1><p>Simulated loyalty point exchange</p>
    {error && <p role="alert">{error}</p>}
    {token && <p role="status">{connected ? 'Live updates connected.' : 'Connection lost; reconnecting and refetching state…'}</p>}
    {!token ? <><h2>{registering ? 'Create account' : 'Sign in'}</h2>
      <form onSubmit={authenticate}>
        <label>Email <input type="email" value={email} onChange={e => setEmail(e.target.value)} required /></label>{' '}
        <label>Password <input type="password" value={password} onChange={e => setPassword(e.target.value)} minLength={8} required /></label>{' '}
        <button disabled={loading}>{registering ? 'Register' : 'Sign in'}</button>
      </form><button type="button" onClick={() => { setRegistering(!registering); setError(''); }}>{registering ? 'Already have an account?' : 'Create an account'}</button></>
      : <><button type="button" onClick={signOut}>Sign out</button><h2>Balances</h2>
        {loading && <p>Loading…</p>}{!loading && accounts.length === 0 && <p>No currencies available.</p>}
        <ul>{accounts.map(a => <li key={a.id}>{a.currency}: {a.available} available, {a.reserved} reserved {' '}<button onClick={() => showLedger(a.id)}>View ledger</button></li>)}</ul>
        <MarketPanel token={token} demoMode={demoMode} />
        {demoMode && <BenchmarkPanel token={token} presets={presets} />}
        {demoMode && <section><h2>Demo faucet</h2><p>Add simulated points; these have no real-world value.</p>
        <form onSubmit={faucet}><label>Currency <select value={currency} onChange={e => setCurrency(e.target.value)}>{accounts.map(a => <option key={a.id}>{a.currency}</option>)}</select></label>{' '}
          <label>Amount <select value={amount} onChange={e => setAmount(e.target.value)}>{presets.map(n => <option key={n}>{n}</option>)}</select></label>{' '}
          <button disabled={loading || !currency || !amount}>Add simulated points</button></form></section>}
        <section><h2>Instant exchange</h2><p>Exchange simulated points at the quoted platform rate.</p>
          {!pending ? <form onSubmit={requestQuote}>
            <label>From <select value={exchangeSource} onChange={e => setExchangeSource(e.target.value)}>{accounts.map(a => <option key={a.id}>{a.currency}</option>)}</select></label>{' '}
            <label>To <select value={exchangeDestination} onChange={e => setExchangeDestination(e.target.value)}>{accounts.map(a => <option key={a.id}>{a.currency}</option>)}</select></label>{' '}
            <label>Source amount <input value={exchangeAmount} onChange={e => setExchangeAmount(e.target.value)} inputMode="decimal" required /></label>{' '}
            <button disabled={loading || !exchangeSource || !exchangeDestination}>Get quote</button>
          </form> : <div><p>Exchange {pending.quote.source_amount} {pending.quote.source_currency} for {pending.quote.destination_amount} {pending.quote.destination_currency}.</p>
            <p>Rate: {pending.quote.rate_numerator}/{pending.quote.rate_denominator}; reference version {pending.quote.reference_version}. {pending.quote.precision}</p>
            {pending.attempted && <p>If confirmation timed out, retry it before discarding this quote to avoid a second exchange.</p>}
            <button onClick={confirmExchange} disabled={loading}>Confirm exchange</button>{' '}<button onClick={discardQuote} disabled={loading}>Discard quote</button></div>}
          {exchangeResult && <p role="status">Exchange complete: {exchangeResult.destination_amount} {exchangeResult.destination_currency} received.</p>}
        </section>
        <section><h2>Cycle orders</h2>{processing && <p>Queue: {processing.queue_depth} open orders. {processing.batches[0] ? `Latest batch ${processing.batches[0].status.toLowerCase()} in ${processing.batches[0].duration_seconds.toFixed(2)}s; ${processing.batches[0].settled_cycles} cycles settled.` : 'No batches yet.'}</p>}<p>The destination amount is an estimate; the rate at batch processing applies. Offered source points remain reserved until filled, canceled, or expired.</p>
          {!pendingOrder ? <form onSubmit={estimateOrder}>
            <label>Order from <select value={orderSource} onChange={e => setOrderSource(e.target.value)}>{accounts.map(a => <option key={a.id}>{a.currency}</option>)}</select></label>{' '}
            <label>Order to <select value={orderDestination} onChange={e => setOrderDestination(e.target.value)}>{accounts.map(a => <option key={a.id}>{a.currency}</option>)}</select></label>{' '}
            <label>Maximum source amount <input inputMode="decimal" value={orderAmount} onChange={e => setOrderAmount(e.target.value)} required /></label>{' '}
            <button disabled={loading || !orderSource || !orderDestination}>Estimate order</button>
          </form> : <div><p>Reserve {pendingOrder.source_amount} {pendingOrder.source_currency}; estimated return {pendingOrder.estimate} {pendingOrder.destination_currency} at reference version {pendingOrder.version}.</p>
            <p>The actual batch rate applies, and partial fills are possible.</p>
            {pendingOrder.attempted && <p>If placement timed out, retry it before discarding to avoid a duplicate order.</p>}
            <button onClick={placeOrder} disabled={loading}>Place order</button>{' '}<button onClick={discardOrder} disabled={loading}>Discard estimate</button></div>}
          <h3>Order history</h3>{orders.length === 0 ? <p>No orders yet.</p> : <ul>{orders.map(order => <li key={order.id}>#{order.id} {order.source_currency} → {order.destination_currency}: {order.status}, {order.remaining} of {order.source_amount} unfilled; expires {order.expires_at}. {order.fills.map(fill => <span key={fill.id}>Fill: {fill.source_amount} → {fill.destination_amount}. </span>)}{['OPEN','PARTIALLY_FILLED'].includes(order.status) && <button onClick={() => cancelOrder(order.id)} disabled={loading}>Cancel order</button>}</li>)}</ul>}
        </section>
        <section><h2>Activity</h2>{activity.length === 0 ? <p>No activity yet.</p> : <ul>{activity.map(event => <li key={event.id}>{event.kind} (transaction {event.transaction_id}, {event.created_at})<ActivityDetails token={token} id={event.id}/></li>)}</ul>}</section>
        {entries !== null && <section><h2>Ledger history</h2>{entries.length === 0 ? <p>No ledger entries yet.</p> : <ul>{entries.map(e => <li key={e.id}>{e.kind}: {e.available_delta} available, {e.reserved_delta} reserved ({e.created_at})</li>)}</ul>}</section>}</>}
  </main>;
}
createRoot(document.getElementById('root')!).render(<React.StrictMode><BrowserRouter><nav><Link to="/">Home</Link></nav><Routes><Route path="/" element={<Home/>}/><Route path="*" element={<p>Page not found.</p>}/></Routes></BrowserRouter></React.StrictMode>);
