import React, { useEffect, useState } from 'react'
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api, usd } from './api.js'

const SENT = [
  { key: 'happy', label: 'Happy', color: '#25a244' },
  { key: 'neutral', label: 'Neutral', color: '#9ca3af' },
  { key: 'not_happy', label: 'Not happy', color: '#e5484d' },
]
const label = (s) => (s || '').replace(/_/g, ' ')
const STAGE_LABEL = {
  agent: 'agent (tool calling + answers)', embed_query: 'query embeddings', embed_chunk: 'KB chunk embeddings',
  rerank: 'job re-rank', resume_profile: 'resume profile', analyzer: 'sentiment + category',
}
const emoji = { happy: '😊', neutral: '😐', not_happy: '😞' }

function Card({ title, note, children }) {
  return (
    <section className="card">
      <h3>{title}</h3>
      {note && <p className="note">{note}</p>}
      {children}
    </section>
  )
}

function Stat({ k, v }) {
  return <div className="stat"><div className="stat-v">{v}</div><div className="stat-k">{k}</div></div>
}

export default function Dashboard() {
  const [d, setD] = useState(null)
  const [err, setErr] = useState('')
  const [sel, setSel] = useState(null)
  const [needKey, setNeedKey] = useState(false)
  const [keyInput, setKeyInput] = useState('')

  const load = () => api.analytics().then((x) => { setD(x); setErr(''); setNeedKey(false) })
    .catch((e) => (e.status === 401 ? setNeedKey(true) : setErr(e.message)))
  useEffect(() => { load() }, [])

  if (needKey) {
    return (
      <div className="dash">
        <form className="card keyform" onSubmit={(e) => { e.preventDefault(); sessionStorage.setItem('alumnx_admin_key', keyInput.trim()); load() }}>
          <h3>Dashboard access</h3>
          <p className="note">The dashboard shows every conversation, so it is protected. Enter the access key.</p>
          <input type="password" value={keyInput} onChange={(e) => setKeyInput(e.target.value)} placeholder="Access key" autoFocus />
          <button type="submit">Open dashboard</button>
        </form>
      </div>
    )
  }
  if (err) return <div className="dash"><p className="error">{err}</p></div>
  if (!d) return <div className="dash"><p>Loading…</p></div>

  const sentData = SENT.map((s) => ({
    name: s.label,
    'Human provided': d.sentiment.human_provided[s.key] || 0,
    'AI evaluated': d.sentiment.ai_evaluated[s.key] || 0,
  }))
  const humanTotal = Object.values(d.sentiment.human_provided).reduce((a, b) => a + b, 0)
  const aiTotal = Object.values(d.sentiment.ai_evaluated).reduce((a, b) => a + b, 0)
  const T = d.totals

  const openConv = async (id) => { try { setSel(await api.analyticsConversation(id)) } catch (e) { setErr(e.message) } }

  return (
    <div className="dash">
      <header className="dash-head">
        <div>
          <h1>Agent analytics</h1>
          <small>Alumnx AI Labs assistant · human feedback and AI-evaluated sentiment shown separately</small>
        </div>
        <div className="dash-actions">
          <button onClick={load}>Refresh</button>
          <a href="/">← Back to chat</a>
        </div>
      </header>

      <div className="stats">
        <Stat k="Conversations" v={T.conversations} />
        <Stat k="User messages" v={T.user_messages} />
        <Stat k="Tokens (in / out)" v={`${T.input_tokens.toLocaleString()} / ${T.output_tokens.toLocaleString()}`} />
        <Stat k="Estimated cost" v={`${usd(T.cost_usd)} · ₹${(T.cost_inr || 0).toFixed(2)}`} />
        <Stat k="Avg cost / conversation" v={usd(T.avg_cost_per_conversation_usd)} />
        <Stat k="LLM calls" v={T.llm_calls} />
      </div>

      <div className="grid">
        <Card title="What people ask" note="Topic of each user message, assigned by the AI turn analyzer.">
          {d.question_categories.length === 0 ? <p className="empty">No questions yet.</p> : (
            <ResponsiveContainer width="100%" height={Math.max(180, d.question_categories.length * 34)}>
              <BarChart data={d.question_categories.map((c) => ({ ...c, category: label(c.category) }))} layout="vertical" margin={{ left: 40 }}>
                <CartesianGrid horizontal={false} strokeDasharray="3 3" />
                <XAxis type="number" allowDecimals={false} />
                <YAxis type="category" dataKey="category" width={150} tick={{ fontSize: 12 }} />
                <Tooltip />
                <Bar dataKey="count" fill="#128c7e" radius={[0, 4, 4, 0]} />
              </BarChart>
            </ResponsiveContainer>
          )}
        </Card>

        <Card title="Sentiment: human vs AI" note={`Human provided = ratings users clicked, one per rated message (${humanTotal}). AI evaluated = the analyzer's latest judgement per conversation (${aiTotal}). Stored separately; they can disagree.`}>
          <ResponsiveContainer width="100%" height={240}>
            <BarChart data={sentData}>
              <CartesianGrid vertical={false} strokeDasharray="3 3" />
              <XAxis dataKey="name" />
              <YAxis allowDecimals={false} />
              <Tooltip />
              <Legend />
              <Bar dataKey="Human provided" fill="#128c7e" radius={[4, 4, 0, 0]} />
              <Bar dataKey="AI evaluated" fill="#7c5cff" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </Card>

        <Card title="Feedback distribution" note="Share of explicit ratings by users.">
          {humanTotal === 0 ? <p className="empty">No ratings yet.</p> : (
            <ResponsiveContainer width="100%" height={240}>
              <PieChart>
                <Pie data={SENT.map((s) => ({ name: s.label, value: d.sentiment.human_provided[s.key] || 0 })).filter((x) => x.value)}
                     dataKey="value" nameKey="name" outerRadius={85} label>
                  {SENT.filter((s) => d.sentiment.human_provided[s.key]).map((s) => <Cell key={s.key} fill={s.color} />)}
                </Pie>
                <Tooltip /><Legend />
              </PieChart>
            </ResponsiveContainer>
          )}
        </Card>

        <Card title="Tokens and cost by stage" note={`Every model call is metered (${T.model}). Cost = tokens × Google's published per-token prices, ₹${T.usd_to_inr} per $.`}>
          <table className="tbl">
            <thead><tr><th>Stage</th><th>Calls</th><th>Input</th><th>Output</th><th>Cost</th></tr></thead>
            <tbody>
              {d.cost_by_stage.map((s) => (
                <tr key={s.stage}><td>{STAGE_LABEL[s.stage] || s.stage}</td><td>{s.calls}</td><td>{s.input_tokens.toLocaleString()}</td><td>{s.output_tokens.toLocaleString()}</td><td>{usd(s.cost_usd)}</td></tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card title="Usage over time">
          {d.usage_by_day.length === 0 ? <p className="empty">No usage yet.</p> : (
            <ResponsiveContainer width="100%" height={220}>
              <LineChart data={d.usage_by_day}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="day" tick={{ fontSize: 11 }} />
                <YAxis yAxisId="l" />
                <YAxis yAxisId="r" orientation="right" tickFormatter={(v) => '$' + v} />
                <Tooltip />
                <Legend />
                <Line yAxisId="l" dataKey="tokens" stroke="#128c7e" name="Tokens" />
                <Line yAxisId="r" dataKey="cost_usd" stroke="#7c5cff" name="Cost (USD)" />
              </LineChart>
            </ResponsiveContainer>
          )}
        </Card>
      </div>

      <Card title="Conversations" note="Click a row to see the messages and the stage-wise token breakdown.">
        <div className="scroll">
          <table className="tbl clickable">
            <thead><tr><th>Conversation</th><th>Msgs</th><th>Tokens</th><th>Cost</th><th>Human feedback</th><th>AI sentiment</th></tr></thead>
            <tbody>
              {d.conversations.map((c) => (
                <tr key={c.id} onClick={() => openConv(c.id)}>
                  <td>{c.title}{c.has_resume ? ' 📎' : ''}</td>
                  <td>{c.messages}</td>
                  <td>{c.tokens.toLocaleString()}</td>
                  <td>{usd(c.cost_usd)}</td>
                  <td>{c.human_feedback ? <span className="tag human">{emoji[c.human_feedback]} {label(c.human_feedback)}</span> : <span className="dim">none</span>}</td>
                  <td>{c.ai_sentiment ? <span className="tag ai" title={c.ai_reason}>{emoji[c.ai_sentiment]} {label(c.ai_sentiment)}</span> : <span className="dim">pending</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      {sel && (
        <div className="modal" onClick={() => setSel(null)}>
          <div className="modal-body" onClick={(e) => e.stopPropagation()}>
            <button className="close" onClick={() => setSel(null)}>×</button>
            <h3>{sel.title}</h3>
            <p className="note">Total {usd(sel.usage.total.cost_usd)} · {sel.usage.total.input_tokens} in / {sel.usage.total.output_tokens} out</p>
            <table className="tbl">
              <thead><tr><th>Stage</th><th>Calls</th><th>Input</th><th>Output</th><th>Cost</th></tr></thead>
              <tbody>{sel.usage.by_stage.map((s) => (
                <tr key={s.stage}><td>{s.stage}</td><td>{s.calls}</td><td>{s.input_tokens}</td><td>{s.output_tokens}</td><td>{usd(s.cost_usd)}</td></tr>
              ))}</tbody>
            </table>
            <div className="transcript">
              {sel.messages.map((m) => (
                <div key={m.id} className={'t ' + m.role}>
                  <b>{m.role === 'user' ? 'User' : 'Agent'}</b>{m.category ? <em> · {label(m.category)}</em> : null}
                  {sel.usage.by_message[String(m.id)] && m.role === 'user' && <em> · query cost {usd(sel.usage.by_message[String(m.id)].cost_usd)}</em>}
                  <div>{m.content}</div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
