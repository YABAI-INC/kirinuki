/* The panels beside the search: each can be made wider, closed, and moved to either side by its title bar or its arrows. */
import { ReactNode, useEffect, useState } from 'react'
import { Icon } from './icons'

export type Spot = 'files' | 'main' | 'options'
export const SPOTS: Spot[] = ['files', 'main', 'options']
export const sound = (l: Spot[]) => Array.isArray(l) && l.length === 3 && SPOTS.every(s => l.includes(s)) ? l : SPOTS
const shown = () => [...document.querySelectorAll<HTMLElement>('[data-spot]')].filter(e => !e.hidden)

export function Pane({ name, title, icon, open, close, width, setWidth, usual, order, setOrder, children }: { name: Spot; title: string; icon: string; open: boolean; close: () => void; width: number; setWidth: (n: number) => void; usual: number
  order: Spot[]; setOrder: (l: Spot[]) => void; children: ReactNode }) {
  const [held, setHeld] = useState(false), at = order.indexOf(name), right = at > order.indexOf('main')  // on the right, the edge to pull is the left one
  const within = (n: number) => Math.round(Math.max(200, Math.min(innerWidth * 0.5, n))), fit = (n: number) => setWidth(within(n))
  const follow = (e: React.PointerEvent, move: (m: PointerEvent) => void, done: (kept: boolean) => void) => {
    const t = e.currentTarget as HTMLElement, off = new AbortController(), o = { signal: off.signal }; t.setPointerCapture(e.pointerId)
    const end = (kept: boolean) => { off.abort(); done(kept) }
    t.addEventListener('pointermove', move, o); t.addEventListener('pointerup', () => end(true), o); t.addEventListener('pointercancel', () => end(false), o)
    addEventListener('keydown', k => { if (k.key === 'Escape') end(false) }, o)
  }
  // While it is pulled only the style changes. Setting the width draws the whole page again, so that waits for the release.
  const pull = (e: React.PointerEvent) => {
    const x = e.clientX, pane = e.currentTarget.parentElement!, show = (n: number) => pane.style.setProperty('--wide', `${n}px`); let now = width
    follow(e, m => { now = within(width + (m.clientX - x) * (right ? -1 : 1)); show(now) }, kept => { if (kept) setWidth(now); else show(width) })
  }
  const carry = (e: React.PointerEvent) => {
    if (e.button || (e.target as Element).closest('button') || innerWidth <= 860) return
    const x = e.clientX; let next = order
    const clear = () => shown().forEach(s => delete s.dataset.drop)
    follow(e, m => {
      if (next === order && Math.abs(m.clientX - x) < 6) return
      setHeld(true); clear()
      const others = shown().filter(s => s.dataset.spot !== name).sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left)
      const before = others.find(s => { const r = s.getBoundingClientRect(); return m.clientX < r.left + r.width / 2 }), rest = order.filter(s => s !== name)
      rest.splice(before ? rest.indexOf(before.dataset.spot as Spot) : 3, 0, name); next = rest
      if (next.join() !== order.join()) before ? before.dataset.drop = 'before' : others.at(-1)!.dataset.drop = 'after'
    }, kept => { clear(); setHeld(false); if (kept && next.join() !== order.join()) setOrder(next) })
  }
  const step = (by: number) => { const l = [...order]; [l[at], l[at + by]] = [l[at + by], l[at]]; setOrder(l) }
  useEffect(() => () => shown().forEach(s => delete s.dataset.drop), [])
  return <section className={`pane pane-${name}${held ? ' held' : ''}${right ? ' right' : ''}`} data-spot={name} hidden={!open} aria-label={title} style={{ '--wide': `${width}px`, '--at': at } as React.CSSProperties}>
    <header onPointerDown={carry} title="Drag to reposition the panel"><Icon name={icon} /><h2>{title}</h2>
      <button type="button" className="quiet move" disabled={at === 0} aria-label={`Move ${title} left`} title="Move left" onClick={() => step(-1)}><Icon name="twist" className="back" /></button>
      <button type="button" className="quiet move" disabled={at === 2} aria-label={`Move ${title} right`} title="Move right" onClick={() => step(1)}><Icon name="twist" /></button>
      <button type="button" className="quiet" aria-label={`Hide ${title}`} title="Hide" onClick={close}><Icon name="close" /></button></header>
    {children}
    <div className="grip" role="separator" aria-orientation="vertical" aria-label={`Width of ${title}`} aria-valuenow={width} tabIndex={0} title="Drag to resize, double-click to reset" onPointerDown={pull} onDoubleClick={() => setWidth(usual)}
      onKeyDown={e => { const by = e.key === 'ArrowLeft' ? -20 : e.key === 'ArrowRight' ? 20 : 0; if (by) fit(width + (right ? -by : by)) }} /></section>
}
