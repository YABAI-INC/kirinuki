import { useEffect, useState } from 'react'
import { api, errorText } from './api'
import { Confirm, Section } from './ui'

type Hardware = { gpus: string[]; ai: string; ai_kind: string; prefer: string; engine: string; fixed: boolean; labels: Record<string, string>; decode: Record<string, string[]>; encode: Record<string, string[]>; errors: Record<string, string> }
const AI: Record<string, string> = { cuda: 'NVIDIA CUDA', rocm: 'AMD ROCm', directml: 'through DirectX', coreml: 'Apple Core ML', cpu: 'no GPU acceleration' }
const SIZE: [string, string, string][] = [['large', 'Large model', 'Highest accuracy. Requires a GPU for practical use; on the CPU, indexing one hour of video takes several hours.'], ['small', 'Small model', 'Slightly lower accuracy. Optimized for the CPU, and suitable for systems without a dedicated GPU.']]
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
  return <Section title="Hardware" about="Video decoders and encoders available on this system. Each is validated against a reference frame before use. If the selected engine does not support a format, the next available one is used.">{err && <p className="error" role="alert">{err}</p>}{!h ? !err && <p>Detecting hardware capabilities. The first run takes up to one minute.</p> : <>
    <dl><div><dt>GPU</dt><dd>{h.gpus.join('; ') || 'None detected'}</dd></div><div><dt>Indexing and transcription</dt><dd>{h.ai}, {AI[h.ai_kind]}</dd></div></dl>
    {<div className="inline"><label className="field"><span>Video engine</span><select disabled={busy} value={h.prefer} onChange={e => send({ prefer: e.target.value })}><option value="auto">Automatic</option>{Object.entries(h.labels).map(([k, v]) => <option key={k} value={k}>{v}{k === 'cpu' ? ' only' : ''}</option>)}</select></label><button disabled={busy} onClick={() => send({ check: true })}>{busy ? 'Checking' : 'Run detection again'}</button></div>}
    <details><summary>Engine by format</summary><dl>{row('Decode', h.decode)}{row('Encode', h.encode)}</dl></details>
    {Object.keys(h.errors).length > 0 && <details><summary>Unavailable engines</summary><dl>{failures(h).map(([k, engine, why, formats]) => <div key={k}><dt>{engine}</dt><dd>{why}<small>{formats.join(', ')}</small></dd></div>)}</dl></details>}</>}</Section>
}

/** Which model reads the pictures. Shown in Settings and in Admin, to administrators, because it counts for the whole installation. */
export function SearchModel() {
  const [h, setH] = useState<Hardware | null>(null), [err, setErr] = useState(''), [other, setOther] = useState('')
  useEffect(() => { api<Hardware>('GET', '/hardware').then(setH, e => setErr(errorText(e))) }, [])
  const slow = other === 'large' && h?.ai_kind === 'cpu'
  return <Section title="Search model" about="The vision-language model used to index footage and match search queries. This setting applies to all users.">{err && <p className="error" role="alert">{err}</p>}{h ? <>
    <fieldset disabled={h.fixed}><legend>Model</legend><div className="choices">{SIZE.map(([k, name, about]) => <label key={k}><input type="radio" name="engine" checked={h.engine === k} onChange={() => setOther(k)} /><span>{name}<small>{about}</small></span></label>)}</div>{h.fixed && <small>Set by the KIRINUKI_ENGINE environment variable.</small>}</fieldset>
    {other && <Confirm title={`Switch to the ${other} model?`} button="Switch and reindex" close={() => setOther('')} go={async () => setH(await api<Hardware>('POST', '/hardware', { engine: other }))}>{slow && <p>No GPU acceleration is available, so indexing with the large model will be very slow.</p>}<p>Index data is not compatible between models, so all videos must be reindexed, including when you switch back. A video is excluded from visual search until its reindexing is complete. Dialogue, people, bins and files are not affected.</p></Confirm>}</> : !err && <p>Detecting hardware capabilities.</p>}</Section>
}
