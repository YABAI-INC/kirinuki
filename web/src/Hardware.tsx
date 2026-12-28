import { useEffect, useState } from 'react'
import { api, errorText } from './api'
import { Confirm, Section } from './ui'

type Hardware = { gpus: string[]; ai: string; ai_kind: string; prefer: string; engine: string; fixed: boolean; labels: Record<string, string>; decode: Record<string, string[]>; encode: Record<string, string[]>; errors: Record<string, string> }
const AI: Record<string, string> = { cuda: 'NVIDIA CUDA', rocm: 'AMD ROCm', directml: 'through DirectX', coreml: 'Apple Core ML', cpu: 'no graphics card in use' }
const SIZE: [string, string, string][] = [['large', 'Large model', 'Finds the most. Made for a graphics card; without one, reading an hour of video takes hours.'], ['small', 'Small model', 'Runs well on any computer from the last ten years, graphics card or not, and finds a little less.']]
const FORMAT: Record<string, string> = { 'hevc/10': 'HEVC 10-bit', 'hevc/8': 'HEVC 8-bit', 'h264/8': 'H.264', 'av1/10': 'AV1 10-bit', 'av1/8': 'AV1 8-bit' }

function failures(h: Hardware) {
  const by = new Map<string, [string, string, string, string[]]>()
  for (const [k, why] of Object.entries(h.errors)) {
    const [kind, format, engine] = k.split(' '), key = engine + why
    if (!by.has(key)) by.set(key, [key, h.labels[engine] ?? engine, why, []])
    by.get(key)![3].push(`${kind === 'decode' ? 'read' : 'write'} ${FORMAT[format] ?? format}`)
  }
  return [...by.values()]
}

export function HardwareSection() {
  const [h, setH] = useState<Hardware | null>(null), [busy, setBusy] = useState(false), [err, setErr] = useState('')
  useEffect(() => { api<Hardware>('GET', '/hardware').then(setH, e => setErr(errorText(e))) }, [])
  const send = async (body: object) => { setBusy(true); setErr(''); try { setH(await api<Hardware>('POST', '/hardware', body)) } catch (e) { setErr(errorText(e)) } finally { setBusy(false) } }
  const row = (kind: string, m: Record<string, string[]>) => Object.entries(m).map(([k, v]) => <div key={kind + k}><dt>{kind} {FORMAT[k] ?? k}</dt><dd>{h!.labels[v[0]]}</dd></div>)
  return <Section title="Hardware" about="Which engines read and write video on this computer. Each has to match a reference picture before it is used. If your choice cannot handle a format, the next best one takes over.">{err && <p className="error" role="alert">{err}</p>}{!h ? !err && <p>Checking what this computer can do. The first check takes up to a minute.</p> : <>
    <dl><div><dt>Graphics card</dt><dd>{h.gpus.join('; ') || 'None found'}</dd></div><div><dt>Indexing and speech</dt><dd>{h.ai}, {AI[h.ai_kind]}</dd></div></dl>
    {<div className="inline"><label className="field"><span>Video engine</span><select disabled={busy} value={h.prefer} onChange={e => send({ prefer: e.target.value })}><option value="auto">Automatic</option>{Object.entries(h.labels).map(([k, v]) => <option key={k} value={k}>{v}{k === 'cpu' ? ' only' : ''}</option>)}</select></label><button disabled={busy} onClick={() => send({ check: true })}>{busy ? 'Checking' : 'Check again'}</button></div>}
    <details><summary>Engine used for each format</summary><dl>{row('Read', h.decode)}{row('Write', h.encode)}</dl></details>
    {Object.keys(h.errors).length > 0 && <details><summary>Engines that do not work here</summary><dl>{failures(h).map(([k, engine, why, formats]) => <div key={k}><dt>{engine}</dt><dd>{why}<small>{formats.join(', ')}</small></dd></div>)}</dl></details>}</>}</Section>
}

/** Which model reads the pictures. Shown in Settings and in Admin, to administrators, because it counts for the whole installation. */
export function SearchModel() {
  const [h, setH] = useState<Hardware | null>(null), [err, setErr] = useState(''), [other, setOther] = useState('')
  useEffect(() => { api<Hardware>('GET', '/hardware').then(setH, e => setErr(errorText(e))) }, [])
  const slow = other === 'large' && h?.ai_kind === 'cpu'
  return <Section title="Search model" about="The model that looks at your videos and matches them to what you type. It counts for everybody who uses this Kirinuki.">{err && <p className="error" role="alert">{err}</p>}{h ? <>
    <fieldset disabled={h.fixed}><legend>Model</legend><div className="choices">{SIZE.map(([k, name, about]) => <label key={k}><input type="radio" name="engine" checked={h.engine === k} onChange={() => setOther(k)} /><span>{name}<small>{about}</small></span></label>)}</div>{h.fixed && <small>Set by KIRINUKI_ENGINE on this server.</small>}</fieldset>
    {other && <Confirm title={`Use the ${other} model?`} button="Change and read again" close={() => setOther('')} go={async () => setH(await api<Hardware>('POST', '/hardware', { engine: other }))}>{slow && <p>No graphics card is in use on this computer, so the large model will be very slow here.</p>}<p>What one model has learned about your videos means nothing to the other, so every video in Kirinuki is read again, also when you change back. Until a video's turn has come it cannot be found by what is on screen. Dialogue, people, bins and files stay as they are.</p></Confirm>}</> : !err && <p>Checking what this computer can do.</p>}</Section>
}
