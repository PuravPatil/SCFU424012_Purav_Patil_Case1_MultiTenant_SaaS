import { useCallback, useEffect, useState } from 'react'
import { TENANTS, other } from './tenants.js'

async function api(path, { key, method = 'GET', body } = {}) {
  const headers = { 'Content-Type': 'application/json' }
  if (key) headers['X-Api-Key'] = key
  const res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined })
  return { http: res.status, body: await res.json().catch(() => ({})) }
}

const money = (n) => '₹ ' + Number(n).toLocaleString('en-IN', { maximumFractionDigits: 2 })
const statusCls = (h) => (h < 300 ? 'ok' : h === 404 ? 'warn' : 'bad')

export default function App() {
  const [tid, setTid] = useState('tenant-acme')
  const t = TENANTS[tid]
  const victim = other(tid)
  const [health, setHealth] = useState(null)
  const [topology, setTopology] = useState(null)
  const [records, setRecords] = useState([])
  const [auditLog, setAuditLog] = useState([])
  const [calls, setCalls] = useState([])
  const [form, setForm] = useState({ customer: '', amount: '', status: 'OPEN' })
  const [leakedId, setLeakedId] = useState('')
  const [lab, setLab] = useState(null)
  const [toast, setToast] = useState('')

  const flash = (m) => { setToast(m); setTimeout(() => setToast(''), 2500) }

  const refresh = useCallback(async () => {
    const [r, a, c] = await Promise.all([
      api('/api/records', { key: t.key }), api('/api/audit', { key: t.key }), api('/api/aws-calls'),
    ])
    setRecords(Array.isArray(r.body) ? r.body : []); setAuditLog(Array.isArray(a.body) ? a.body : []); setCalls(c.body)
  }, [t.key])

  useEffect(() => {
    api('/api/health').then((h) => setHealth(h.body))
    api('/api/topology').then((h) => setTopology(h.body))
  }, [])
  useEffect(() => {
    setLab(null); refresh()
    // pretend an ID from the other tenant leaked (e.g. seen in an email) - used for the IDOR test
    api('/api/records', { key: TENANTS[victim].key }).then((r) => setLeakedId(r.body?.[0]?.record_id ?? ''))
    const iv = setInterval(refresh, 4000); return () => clearInterval(iv)
  }, [tid, refresh, victim])

  const create = async () => {
    const r = await api('/api/records', { key: t.key, method: 'POST', body: { ...form, amount: Number(form.amount) } })
    flash(r.http === 201 ? `✅ Created ${r.body.record_id} in ${tid}` : `❌ HTTP ${r.http}: ${JSON.stringify(r.body.detail ?? r.body)}`)
    if (r.http === 201) setForm({ customer: '', amount: '', status: 'OPEN' })
    refresh()
  }
  const generate = async () => { await api('/api/records/generate?count=3', { key: t.key, method: 'POST' }); flash('🧪 3 synthetic records added'); refresh() }
  const remove = async (id) => { await api(`/api/records/${id}`, { key: t.key, method: 'DELETE' }); refresh() }

  const ATTACKS = [
    { id: 'list', label: `List ${TENANTS[victim].label}'s records`, expect: '403', run: () => api(`/api/tenants/${victim}/records`, { key: t.key }),
      req: `GET /api/tenants/${victim}/records` },
    { id: 'idor', label: `Fetch ${TENANTS[victim].label}'s record by ID`, expect: '404', run: () => api(`/api/records/${leakedId}`, { key: t.key }),
      req: `GET /api/records/${leakedId}` },
    { id: 'spoof', label: `Write into ${TENANTS[victim].label} (spoofed tenant_id)`, expect: '403',
      run: () => api('/api/records', { key: t.key, method: 'POST', body: { customer: 'Spoofed Pvt Ltd', amount: 999, tenant_id: victim } }),
      req: `POST /api/records {tenant_id: "${victim}"}` },
    { id: 'nokey', label: 'Call API with no API key', expect: '401', run: () => api('/api/records'), req: 'GET /api/records (no X-Api-Key)' },
    { id: 'badkey', label: 'Call API with a revoked key', expect: '401', run: () => api('/api/records', { key: 'demo-key-stolen-0000' }), req: 'GET /api/records (X-Api-Key: demo-key-stolen-0000)' },
    { id: 'own', label: 'Control: list my own records', expect: '200', run: () => api(`/api/tenants/${tid}/records`, { key: t.key }),
      req: `GET /api/tenants/${tid}/records` },
  ]
  const attack = async (a) => { const res = await a.run(); setLab({ ...a, ...res }); refresh() }

  return (
    <div className="page" style={{ '--accent': t.color }}>
      <header className="hero">
        <div>
          <h1>🛡️ TenantShield</h1>
          <p className="sub">Multi-tenant SaaS records · one DynamoDB table · tenant-scoped API · Kubernetes namespace isolation (represented)</p>
          <div className="tenant-switch">
            {Object.entries(TENANTS).map(([id, x]) => (
              <button key={id} className={'tenant-btn ' + (id === tid ? 'on' : '')} style={{ '--c': x.color }} onClick={() => setTid(id)}>
                {x.icon} {x.name} <span className="small">· {x.label}</span>
              </button>
            ))}
          </div>
        </div>
        <div className="badges">
          <span className={'badge ' + (health?.tables_ok ? 'ok' : 'bad')}>{health?.tables_ok ? '● DynamoDB connected' : '● DynamoDB offline'}</span>
          <span className="badge">🛰️ {health?.emulator ?? '…'}</span>
          <span className="badge mono">{health?.endpoint ?? ''}</span>
        </div>
      </header>

      {toast && <div className="toast">{toast}</div>}

      <div className="grid">
        <aside className="col">
          <section className="card signed" style={{ borderColor: t.color }}>
            <h2>{t.icon} Signed in as</h2>
            <div className="big" style={{ color: t.color }}>{t.name}</div>
            <dl>
              <dt>tenant_id</dt><dd className="mono">{tid}</dd>
              <dt>namespace</dt><dd className="mono">{tid}</dd>
              <dt>partition</dt><dd className="mono">tenant_id = {tid}</dd>
              <dt>API key</dt><dd className="mono">{t.key.slice(0, 13)}••••</dd>
            </dl>
          </section>

          <section className="card">
            <h2>➕ New record</h2>
            <label>Customer<input value={form.customer} placeholder="e.g. Deccan Traders" onChange={(e) => setForm({ ...form, customer: e.target.value })} /></label>
            <label>Amount (₹)<input type="number" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} /></label>
            <label>Status
              <select value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value })}>
                <option>OPEN</option><option>PAID</option><option>OVERDUE</option>
              </select>
            </label>
            <div className="row"><button className="primary" onClick={create}>Save to my tenant</button><button className="ghost" onClick={generate}>+3 synthetic</button></div>
          </section>

          <section className="card">
            <h2>☸️ Isolation model <span className="pill warn">SIMULATED</span></h2>
            <p className="muted small">Represented, not deployed. One namespace per tenant, deny-cross-namespace NetworkPolicy, one DynamoDB partition per tenant.</p>
            {topology?.tenants.map((n) => (
              <div key={n.tenant_id} className={'ns ' + (n.tenant_id === tid ? 'me' : '')} style={{ '--c': TENANTS[n.tenant_id].color }}>
                <b className="mono">ns/{n.namespace}</b>
                <div className="small muted">sa/{n.service_account} · {n.network_policy}</div>
                <div className="small muted">quota {n.resource_quota}</div>
                <div className="small mono">{n.dynamodb_partition}</div>
              </div>
            ))}
          </section>
        </aside>

        <main className="col wide">
          <section className="card">
            <h2>📒 {t.name} – records <span className="muted small">{records.length} items · only partition {tid}</span></h2>
            <div className="table-wrap">
              <table>
                <thead><tr><th>record_id</th><th>tenant_id</th><th>customer</th><th>amount</th><th>status</th><th>created</th><th></th></tr></thead>
                <tbody>{records.map((r) => (
                  <tr key={r.record_id}><td className="mono">{r.record_id}</td><td className="mono" style={{ color: t.color }}>{r.tenant_id}</td>
                    <td>{r.customer}</td><td>{money(r.amount)}</td><td><span className={'pill ' + (r.status === 'PAID' ? 'ok' : r.status === 'OPEN' ? 'warn' : 'bad')}>{r.status}</span></td>
                    <td>{r.created_at.replace('T', ' ')}</td><td><button className="ghost danger" onClick={() => remove(r.record_id)}>Delete</button></td></tr>
                ))}</tbody>
              </table>
            </div>
          </section>

          <section className="card lab">
            <h2>🧨 Cross-tenant access lab <span className="muted small">acting as {t.label}, target {TENANTS[victim].label} ({victim})</span></h2>
            <div className="attacks">
              {ATTACKS.map((a) => (
                <button key={a.id} className={'attack ' + (a.id === 'own' ? 'control' : '')} onClick={() => attack(a)}>
                  {a.label}<span className="small muted">expect {a.expect}</span>
                </button>
              ))}
            </div>
            <label className="inline-wide">Leaked {TENANTS[victim].label} record ID (used by the fetch-by-ID attack)
              <input className="mono" value={leakedId} onChange={(e) => setLeakedId(e.target.value)} /></label>
            {lab && (
              <div className={'lab-result ' + statusCls(lab.http)}>
                <div className="result-head">
                  <b className="mono">{lab.req}</b>
                  <span className={'pill ' + statusCls(lab.http)}>HTTP {lab.http} {String(lab.http) === lab.expect ? '· as expected ✅' : '· UNEXPECTED ❌'}</span>
                </div>
                <pre>{JSON.stringify(lab.body, null, 2).slice(0, 900)}</pre>
              </div>
            )}
          </section>

          <section className="card">
            <h2>🧾 Security audit log <span className="muted small">stored in DynamoDB {'saas_audit'}, partition {tid}</span></h2>
            <div className="table-wrap short">
              <table>
                <thead><tr><th>Time</th><th>Actor</th><th>Target</th><th>Action</th><th>Outcome</th><th>Detail</th></tr></thead>
                <tbody>{auditLog.map((e) => (
                  <tr key={e.event_id}><td>{e.ts.slice(11)}</td><td className="mono">{e.actor_tenant}</td><td className="mono">{e.target_tenant}</td>
                    <td>{e.action}</td><td><span className={'pill ' + (e.outcome === 'ALLOWED' ? 'ok' : e.outcome === 'DENIED' ? 'bad' : 'warn')}>{e.outcome}</span></td>
                    <td className="small muted">{e.detail}</td></tr>
                ))}</tbody>
              </table>
            </div>
          </section>

          <section className="card">
            <h2>📡 Live AWS API calls <span className="muted small">(boto3 → local DynamoDB endpoint)</span></h2>
            <div className="table-wrap short">
              <table>
                <thead><tr><th>Time</th><th>Service</th><th>Operation</th><th>Endpoint</th><th>HTTP</th><th>Latency</th></tr></thead>
                <tbody>{calls.map((c, i) => (
                  <tr key={i}><td>{c.ts.slice(11)}</td><td>{c.service}</td><td className="mono">{c.operation}</td>
                    <td className="mono">{c.endpoint}</td><td>{c.http_status}</td><td>{c.latency_ms} ms</td></tr>
                ))}</tbody>
              </table>
            </div>
          </section>
        </main>
      </div>
      <footer className="muted small">Synthetic tenants and records only · demo API keys stand in for a real login · Kubernetes isolation is represented, not deployed</footer>
    </div>
  )
}
