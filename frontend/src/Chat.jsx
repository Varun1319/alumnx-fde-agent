import React, { useEffect, useRef, useState } from 'react'
import { api, usd } from './api.js'

const RATINGS = [
  { key: 'happy', icon: '😊', label: 'Happy' },
  { key: 'neutral', icon: '😐', label: 'Neutral' },
  { key: 'not_happy', icon: '😞', label: 'Not happy' },
]
const STARTERS = [
  'What programs does Alumnx offer?',
  'How much does the AI FDE Accelerator cost?',
  'Tell me about the FDE Talent Hunt',
  'Find AI Engineer jobs',
]

const STAGE_LABEL = {
  agent: 'agent (Gemini)', embed_query: 'query embedding', rerank: 'job re-rank',
  resume_profile: 'resume profile', analyzer: 'sentiment + category',
}
const inr = (n) => '₹' + (n || 0).toFixed(n < 1 ? 3 : 2)

function Jobs({ jobs, filtered }) {
  return (
    <div className="jobs">
      {jobs.map((j, i) => (
        <div className="job" key={j.id + i}>
          <div className="job-top">
            <div>
              <div className="job-title">{j.title}</div>
              <div className="job-sub">{[j.company, j.location].filter(Boolean).join(' · ')}</div>
            </div>
            {j.score != null && <div className="score" title="Fit score from our re-ranker (0-100)">{j.score}</div>}
          </div>
          <div className="chips">
            {j.experience && <span className="chip meta-chip">{j.experience}</span>}
            {j.mode && <span className="chip meta-chip">{j.mode}</span>}
            {j.portal_match != null && <span className="chip meta-chip" title="The portal's own match score">portal {j.portal_match}%</span>}
          </div>
          {j.reason && <div className="job-reason">{j.reason}</div>}
          {j.matched_skills?.length > 0 && (
            <div className="chips">{j.matched_skills.map((s) => <span key={s} className="chip">✓ {s}</span>)}</div>
          )}
          {j.gaps?.length > 0 && <div className="job-gaps">To build: {j.gaps.join(', ')}</div>}
          {j.url && <a href={j.url} target="_blank" rel="noreferrer noopener">View & apply ↗</a>}
        </div>
      ))}
      {filtered > 0 && <div className="job-note">{filtered} role{filtered > 1 ? 's' : ''} needing much more experience were filtered out.</div>}
    </div>
  )
}

function Trace({ trace }) {
  if (!trace?.length) return null
  return (
    <div className="trace">
      {trace.map((t, i) => (
        <div key={i}>
          {t.tool === 'search_knowledge_base' && <>🔎 Searched the knowledge base{t.sections?.length ? `: ${t.sections.map((s) => s.split(' > ').pop()).slice(0, 3).join(' · ')}` : ' (nothing relevant)'}</>}
          {t.tool === 'search_jobs' && <>💼 Searched jobs for “{(t.keywords || []).join(', ')}”{t.location ? ` in ${t.location}` : ''}</>}
          {t.tool === 'match_jobs_to_resume' && <>📄 Matched jobs to your resume</>}
          {t.error && <> (unavailable)</>}
        </div>
      ))}
    </div>
  )
}

function Bubble({ m, onRate }) {
  const [open, setOpen] = useState(false)
  const mine = m.role === 'user'
  const p = m.payload || {}
  return (
    <div className={'row ' + (mine ? 'mine' : 'theirs')}>
      <div className={'bubble ' + (mine ? 'out' : 'in')}>
        {!mine && <Trace trace={p.trace} />}
        {!mine && p.profile?.skills?.length > 0 && (
          <div className="profile">
            <b>Your profile:</b> {p.profile.headline || ''} · {p.profile.seniority} · {p.profile.years_experience} yrs
            <div className="chips">{p.profile.skills.slice(0, 8).map((s) => <span key={s} className="chip">{s}</span>)}</div>
          </div>
        )}
        <div className="text">{m.content}</div>
        {m.kind === 'jobs' && p.jobs?.length > 0 && <Jobs jobs={p.jobs} filtered={p.filtered_for_seniority} />}
        {!mine && (
          <div className="meta">
            <div className="rate" role="group" aria-label="Rate this answer">
              {RATINGS.map((r) => (
                <button key={r.key} className={m.feedback === r.key ? 'on' : ''} title={r.label}
                        onClick={() => onRate(m.id, r.key)}>{r.icon}</button>
              ))}
            </div>
            {m.cost && (
              <button className="cost" onClick={() => setOpen(!open)} title="Tokens and cost for this query">
                {(m.cost.input_tokens + m.cost.output_tokens).toLocaleString()} tok · {inr(m.cost.cost_inr)}
              </button>
            )}
          </div>
        )}
        {open && m.cost && (
          <div className="pop">
            <table>
              <thead><tr><th>Stage</th><th>Calls</th><th>In</th><th>Out</th><th>USD</th></tr></thead>
              <tbody>
                {Object.entries(m.cost.stages || {}).map(([k, v]) => (
                  <tr key={k}><td>{STAGE_LABEL[k] || k}</td><td>{v.calls}</td><td>{v.input_tokens}</td><td>{v.output_tokens}</td><td>{usd(v.cost_usd)}</td></tr>
                ))}
                <tr className="sum"><td>This query</td><td /><td>{m.cost.input_tokens}</td><td>{m.cost.output_tokens}</td><td>{usd(m.cost.cost_usd)}</td></tr>
              </tbody>
            </table>
            <div className="pop-note">Sentiment analysis runs after the reply and appears in the conversation total.</div>
          </div>
        )}
      </div>
    </div>
  )
}

export default function Chat() {
  const [convs, setConvs] = useState([])
  const [cid, setCid] = useState(null)
  const [messages, setMessages] = useState([])
  const [usage, setUsage] = useState(null)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [showCost, setShowCost] = useState(false)
  const [mode, setMode] = useState(null)
  const [sideOpen, setSideOpen] = useState(false)
  const endRef = useRef(null)
  const cidRef = useRef(null)  // the chat on screen; replies for any other chat are ignored
  useEffect(() => { cidRef.current = cid }, [cid])
  const fileRef = useRef(null)

  const refreshList = () => api.list().then(setConvs).catch(() => {})

  const open = async (id) => {
    if (busy) return  // finish the current reply first
    setCid(id); cidRef.current = id; setError(''); setSideOpen(false)
    try {
      const c = await api.get(id)
      if (cidRef.current !== id) return
      setMessages(c.messages); setUsage(c.usage)
    } catch (e) { setError(e.message) }
  }

  useEffect(() => {
    api.health().then((h) => setMode(h)).catch(() => {})
    api.list().then(async (l) => {
      setConvs(l)
      if (l.length) await open(l[0].id)
    }).catch((e) => setError(e.message))
  }, [])

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages, busy])

  const ensureConv = async () => {
    if (cid) return cid
    const c = await api.create()
    setCid(c.id); cidRef.current = c.id
    return c.id
  }

  const newChat = async () => {
    if (busy) return
    if (cid && messages.length === 0) return  // already on an empty chat: don't create another
    try {
      const c = await api.create()
      setCid(c.id); cidRef.current = c.id; setMessages([]); setUsage(null); setError(''); setSideOpen(false)
      refreshList()
    } catch (e) { setError(e.message) }
  }

  const sendText = async (t) => {
    const body = (t ?? text).trim()
    if (!body || busy) return
    setText(''); setError(''); setBusy(true)
    try {
      const id = await ensureConv()
      setMessages((ms) => [...ms, { id: 'tmp' + Date.now(), role: 'user', kind: 'text', content: body }])
      const r = await api.send(id, body)
      refreshList()
      if (cidRef.current !== id) return
      setMessages((ms) => [...ms.filter((m) => !String(m.id).startsWith('tmp')), r.user, r.assistant])
      setUsage(r.usage)
    } catch (e) {
      setError(e.message)
      setText(body)  // give the user their message back
      setMessages((ms) => ms.filter((m) => !String(m.id).startsWith('tmp')))
    } finally { setBusy(false) }
  }

  const sendFile = async (file) => {
    if (!file || busy) return
    setError(''); setBusy('resume')
    try {
      const id = await ensureConv()
      setMessages((ms) => [...ms, { id: 'tmp' + Date.now(), role: 'user', kind: 'resume', content: '📎 ' + file.name }])
      const r = await api.upload(id, file)
      refreshList()
      if (cidRef.current !== id) return
      setMessages((ms) => [...ms.filter((m) => !String(m.id).startsWith('tmp')), r.user, r.assistant])
      setUsage(r.usage)
    } catch (e) {
      setError(e.message)
      setMessages((ms) => ms.filter((m) => !String(m.id).startsWith('tmp')))
    } finally { setBusy(false); if (fileRef.current) fileRef.current.value = '' }
  }

  const rate = async (mid, rating) => {
    setMessages((ms) => ms.map((m) => (m.id === mid ? { ...m, feedback: rating } : m)))
    try { await api.feedback(cid, mid, rating) } catch (e) { setError(e.message) }
  }

  const remove = async (id) => {
    await api.remove(id)
    if (id === cid) { setCid(null); setMessages([]); setUsage(null) }
    refreshList()
  }

  // attach per-query cost to each assistant message: the cost of the user message just before it
  const withCost = messages.map((m, i) => {
    if (m.role !== 'assistant' || !usage) return m
    const prev = messages[i - 1]
    const c = prev && usage.by_message?.[String(prev.id)]
    return c ? { ...m, cost: c } : m
  })

  return (
    <div className="app">
      <aside className={'side ' + (sideOpen ? 'open' : '')}>
        <div className="side-head">
          <b>Chats</b>
          <button className="primary" onClick={newChat}>+ New chat</button>
        </div>
        <div className="list">
          {convs.length === 0 && <div className="empty-list">Your conversations are saved here.</div>}
          {convs.map((c) => (
            <div key={c.id} className={'item ' + (c.id === cid ? 'active' : '') + (busy ? ' disabled' : '')} onClick={() => open(c.id)}>
              <div className="item-title">{c.title}</div>
              <div className="item-prev">{c.preview}</div>
              <button className="del" title="Delete chat" onClick={(e) => { e.stopPropagation(); remove(c.id) }}>×</button>
            </div>
          ))}
        </div>
        <a className="dash-link" href="/dashboard">Analytics dashboard →</a>
      </aside>

      <main className="main">
        <header className="top">
          <button className="burger" onClick={() => setSideOpen(!sideOpen)} aria-label="Chats">☰</button>
          <div className="avatar">A</div>
          <div className="top-title">
            <div>Alumnx AI Labs</div>
            <small>{busy ? (busy === 'resume' ? 'reading your resume and searching jobs…' : 'typing…') : 'Ask about programs, or attach your resume for job matches'}</small>
          </div>
          {usage && (
            <button className="total" onClick={() => setShowCost(!showCost)}>
              {(usage.total.input_tokens + usage.total.output_tokens).toLocaleString()} tok · {inr(usage.total.cost_inr)}
            </button>
          )}
        </header>
        {showCost && usage && (
          <div className="costpanel">
            <b>This conversation</b> · {mode?.model || 'Gemini'} · ₹{usage.usd_to_inr} per $
            <table>
              <thead><tr><th>Stage</th><th>Calls</th><th>Input</th><th>Output</th><th>Cost</th></tr></thead>
              <tbody>
                {usage.by_stage.map((s) => (
                  <tr key={s.stage}><td>{STAGE_LABEL[s.stage] || s.stage}</td><td>{s.calls}</td><td>{s.input_tokens}</td><td>{s.output_tokens}</td><td>{usd(s.cost_usd)}</td></tr>
                ))}
                <tr className="sum"><td>Total</td><td /><td>{usage.total.input_tokens}</td><td>{usage.total.output_tokens}</td><td>{usd(usage.total.cost_usd)} · {inr(usage.total.cost_inr)}</td></tr>
              </tbody>
            </table>
          </div>
        )}

        <div className="chat">
          {mode && (mode.llm === 'mock' || mode.jobs === 'mock') && (
            <div className="notice">Demo mode: {mode.llm === 'mock' ? 'offline mock model' : ''}{mode.llm === 'mock' && mode.jobs === 'mock' ? ' and ' : ''}{mode.jobs === 'mock' ? 'sample jobs' : ''}. Set GEMINI_FDE_TALENT_HUNT_KEY and ALUMNX_MCP_URL for the real thing.</div>
          )}
          {messages.length === 0 && (
            <div className="welcome">
              <h2>Hi, I'm the Alumnx AI Labs assistant 👋</h2>
              <p>I answer only from Alumnx's own knowledge base, and I can match your resume to live jobs on the Alumnx Jobs portal. Please use your own resume, or a made-up one.</p>
              <div className="starters">
                {STARTERS.map((s) => <button key={s} onClick={() => sendText(s)}>{s}</button>)}
              </div>
            </div>
          )}
          {withCost.map((m) => <Bubble key={m.id} m={m} onRate={rate} />)}
          {busy && <div className="row theirs"><div className="bubble in typing"><span /><span /><span /></div></div>}
          {error && <div className="error" role="alert">{error}</div>}
          <div ref={endRef} />
        </div>

        <form className="composer" onSubmit={(e) => { e.preventDefault(); sendText() }}>
          <input ref={fileRef} type="file" hidden accept=".pdf,.docx,application/pdf"
                 onChange={(e) => sendFile(e.target.files?.[0])} />
          <button type="button" className="icon" title="Attach resume (PDF or Word)" onClick={() => fileRef.current?.click()}>📎</button>
          <input className="input" value={text} onChange={(e) => setText(e.target.value)} maxLength={2000}
                 placeholder="Type a message" disabled={busy} />
          <button className="send" type="submit" disabled={busy || !text.trim()} aria-label="Send">➤</button>
        </form>
      </main>
    </div>
  )
}
