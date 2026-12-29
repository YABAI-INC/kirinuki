import { FormEvent, ReactNode, useEffect, useRef, useState } from 'react'
import { errorText } from './api'

export function useStored<T>(key: string, initial: T) {
  const [v, set] = useState<T>(() => { try { const s = localStorage.getItem(key); return s ? (initial && typeof initial === 'object' && !Array.isArray(initial) ? { ...initial, ...JSON.parse(s) } : JSON.parse(s)) : initial } catch { return initial } })
  useEffect(() => { localStorage.setItem(key, JSON.stringify(v)) }, [key, v])
  return [v, set] as const
}

// ---- controls
export const Toggle = ({ on, set, children, hint, disabled }: { on: boolean; set: (b: boolean) => void; children: ReactNode; hint?: string; disabled?: boolean }) =>
  <label className="toggle"><input type="checkbox" role="switch" checked={on} disabled={disabled} onChange={e => set(e.target.checked)} /><span className="track" aria-hidden /><span>{children}{hint && <small>{hint}</small>}</span></label>
export const Range = ({ label, value, set, min, max, step, show, hint }: { label: string; value: number; set: (n: number) => void; min: number; max: number; step: number; show?: (n: number) => string; hint?: string }) =>
  <label className="field"><span className="row"><span>{label}</span><output>{show ? show(value) : value}</output></span>
    <input type="range" min={min} max={max} step={step} value={value} onChange={e => set(+e.target.value)} />{hint && <small>{hint}</small>}</label>
export const Select = ({ label, value, set, options, hint, disabled }: { label: string; value: string; set: (s: string) => void; options: [string, string][]; hint?: string; disabled?: boolean }) =>
  <label className="field"><span>{label}</span><select value={value} disabled={disabled} onChange={e => set(e.target.value)}>{options.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select>{hint && <small>{hint}</small>}</label>
export const Text = ({ label, value, set, hint, ...rest }: { label: string; value: string; set: (s: string) => void; hint?: ReactNode } & Omit<React.InputHTMLAttributes<HTMLInputElement>, 'value'>) =>
  <label className="field"><span>{label}</span><input value={value} onChange={e => set(e.target.value)} {...rest} />{hint && <small>{hint}</small>}</label>

/** A form that shows its own error and cannot be sent twice. */
export function Form({ send, button, children, className = 'stack', danger }: { send: () => Promise<unknown>; button: string; children: ReactNode; className?: string; danger?: boolean }) {
  const [busy, setBusy] = useState(false), [err, setErr] = useState(''), live = useRef(true)
  useEffect(() => { live.current = true; return () => { live.current = false } }, [])
  const go = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErr('')
    try { await send() } catch (x) { if (live.current) setErr(errorText(x)) } finally { if (live.current) setBusy(false) }
  }
  return <form className={className} onSubmit={go}>{children}{err && <p className="error" role="alert">{err}</p>}
    <button className={danger ? 'danger' : 'primary'} disabled={busy}>{button}</button></form>
}

export function Copy({ text, label = 'Copy' }: { text: string; label?: string }) {
  const [done, setDone] = useState(false), field = useRef<HTMLInputElement>(null)
  const go = async () => {
    try { await navigator.clipboard.writeText(text) } catch { field.current!.select(); document.execCommand('copy') }  // the clipboard is only offered on secure pages
    setDone(true); setTimeout(() => setDone(false), 2000)
  }
  return <div className="copy"><input ref={field} readOnly value={text} aria-label="Text to copy" onFocus={e => e.target.select()} /><button type="button" onClick={go}>{done ? 'Copied' : label}</button></div>
}

export const Section = ({ title, children, about }: { title: string; children: ReactNode; about?: ReactNode }) =>
  <section className="block"><header><h2>{title}</h2>{about && <p>{about}</p>}</header><div>{children}</div></section>

export const Tabs = <T extends string>({ at, tabs, base }: { at: T; tabs: Record<T, string>; base: string }) =>
  <nav className="tabs">{(Object.keys(tabs) as T[]).map(t => <a key={t} href={`#/${base}/${t}`} aria-current={t === at ? 'page' : undefined}>{tabs[t]}</a>)}</nav>

// ---- windows
/** Closes an open menu on a click elsewhere or Esc, which gives the focus back to its button. */
export function useMenu(box: React.RefObject<HTMLElement | null>, open: boolean, set: (b: boolean) => void) {
  useEffect(() => {
    if (!open) return
    const out = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) set(false) }, key = (e: KeyboardEvent) => { if (e.key === 'Escape') { set(false); box.current?.querySelector('button')?.focus() } }
    addEventListener('pointerdown', out); addEventListener('keydown', key)
    return () => { removeEventListener('pointerdown', out); removeEventListener('keydown', key) }
  }, [open])
}
/** Closes only with a button in it or Esc: a click beside it would throw away what was typed. */
export function Modal({ title, close, children, wide }: { title: string; close: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { const d = ref.current!; d.showModal(); return () => d.close() }, [])
  return <dialog ref={ref} className={wide ? 'wide' : ''} aria-label={title} onCancel={e => { e.preventDefault(); close() }}>
    <div className="sheet"><header><h2>{title}</h2><button onClick={close}>Close</button></header>{children}</div></dialog>
}
export function Confirm({ title, children, button, go, close }: { title: string; children: ReactNode; button: string; go: () => Promise<unknown>; close: () => void }) {
  return <Modal title={title} close={close}><Form danger button={button} send={async () => { await go(); close() }}>{children}</Form></Modal>
}

// ---- short messages in the corner
type Note = { id: number; text: string; bad: boolean; link?: [string, string]; act?: [string, () => void] }
let notes: Note[] = [], tell = (_: Note[]) => {}, count = 0
export function toast(text: string, bad = false, link?: [string, string], act?: [string, () => void]) {
  const id = ++count
  notes = [...notes.slice(-3), { id, text, bad, link, act }]; tell(notes)
  setTimeout(() => { notes = notes.filter(n => n.id !== id); tell(notes) }, bad || act ? 9000 : 5000)
}
export const attempt = async (f: () => Promise<unknown>, done?: string) => {
  try { await f(); if (done) toast(done); return true } catch (e) { toast(errorText(e), true); return false }
}
export function Toasts() {
  const [all, set] = useState<Note[]>([])
  useEffect(() => { tell = set; return () => { tell = () => {} } }, [])
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => { const b = box.current; if (b?.matches(':popover-open')) b.hidePopover(); if (all.length) b?.showPopover() }, [all])  // shown afresh, so it is above any open window
  return <div ref={box} popover="manual" className="toasts" role="status">{all.map(n => <p key={n.id} className={n.bad ? 'bad' : ''}>{n.text}{n.link && <a href={n.link[1]}>{n.link[0]}</a>}{n.act && <button onClick={() => { notes = notes.filter(x => x.id !== n.id); tell(notes); n.act![1]() }}>{n.act[0]}</button>}</p>)}</div>
}

// Browsers allow six connections per site. Pictures get three, so a clip never has to wait behind them.
const waiting: (() => void)[] = []
let loading = 0
const pump = () => { while (loading < 3 && waiting.length) { loading++; waiting.shift()!() } }
export function Thumb({ src }: { src: string }) {
  const img = useRef<HTMLImageElement>(null), [go, setGo] = useState(false), done = useRef(() => {})
  useEffect(() => {
    let mine = false
    const start = () => { mine = true; setGo(true) }
    done.current = () => { if (mine) { mine = false; loading--; pump() } }
    const seen = new IntersectionObserver(e => { if (e.some(x => x.isIntersecting)) { seen.disconnect(); waiting.push(start); pump() } }, { rootMargin: '300px' })
    seen.observe(img.current!)
    return () => { seen.disconnect(); const i = waiting.indexOf(start); if (i >= 0) waiting.splice(i, 1); done.current(); setGo(false) }
  }, [src])
  return <img ref={img} src={go ? src : undefined} alt="" onLoad={() => done.current()} onError={() => done.current()} />
}
