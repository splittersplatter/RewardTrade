import React, { useState } from 'react';
import { api } from './api';

type Detail = {order_id: number | null; transaction_id: number; cycle_id: number | null; fill: {source_amount: string; destination_amount: string} | null; ledger: {currency: string; available_delta: string; reserved_delta: string}[]};
export function ActivityDetails({token, id}: {token: string; id: number}) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState('');
  async function load() { try { setDetail(await api<Detail>(`/activity/${id}`, {token})); setError(''); } catch (e) {setError((e as Error).message);} }
  return <details onToggle={event => {if (event.currentTarget.open && !detail) void load();}}><summary>Technical details</summary>{error && <p role="alert">{error}</p>}{!detail ? <p>Loading…</p> : <><p>Transaction {detail.transaction_id}{detail.order_id ? `; order ${detail.order_id}` : ''}{detail.cycle_id ? `; cycle ${detail.cycle_id}` : ''}.</p>{detail.fill && <p>Fill: {detail.fill.source_amount} source → {detail.fill.destination_amount} destination.</p>}<ul>{detail.ledger.map((entry, index) => <li key={index}>{entry.currency}: available {entry.available_delta}, reserved {entry.reserved_delta}</li>)}</ul></>}</details>;
}
