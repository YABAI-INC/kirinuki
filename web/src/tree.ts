import { Video } from './api'

export type Root = { id: number; name: string; kind: string; path: string; read_only: boolean; dirs: string[]; looking: boolean; online: boolean; watch: boolean; photos: boolean; error: string }
export type Sync = { id: number; folder_id: number; path: string; connection_id: number; service: string; kind: string; remote: string; mode: 'up' | 'down' | 'both'; deletes: number; videos_only: number; every: number
  last_at: number | null; ok: number | null; message: string; running: { done: number; total: number; files: number; state: string } | null }
export type Task = { id: number; label: string; done: number; total: number; status: string; message: string }
export type Tree = { roots: Root[]; syncs: Sync[]; tasks: Task[]; unfinished: { id: string; name: string; size: number; at: number; created: number }[] }
export type Place = { root: number; path: string }
/** Which videos to search. New videos follow `all`. */
export type Ticked = { all: boolean; except: number[] }
export type View = { sort: string; names: string; pictures: boolean; details: boolean }
export type Node = { key: string; root: Root; path: string; name: string; kind: 'root' | 'folder' | 'video'; level: number; video?: Video; children: Node[]; ids: number[]; seconds: number; size: number }

export const keyOf = (p: Place) => `${p.root}:${p.path}`
export const parentOf = (p: string) => p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : ''
export const isOn = (t: Ticked, set: Set<number>, id: number) => t.all !== set.has(id)
export const tick = (t: Ticked, ids: number[], on: boolean): Ticked => {
  const s = new Set(t.except)
  for (const i of ids) if (on === t.all) s.delete(i); else s.add(i)
  return { all: t.all, except: [...s] }
}

const order: Record<string, (a: Node, b: Node) => number> = {
  name: (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }),
  added: (a, b) => (b.video?.added ?? 0) - (a.video?.added ?? 0), length: (a, b) => b.seconds - a.seconds, size: (a, b) => b.size - a.size,
}

export function build(tree: Tree, videos: Video[], sort: string): Node[] {
  const by = new Map<number, Video[]>()
  for (const v of videos) { const r = v.folder_id ?? 0; by.set(r, [...(by.get(r) ?? []), v]) }
  return tree.roots.map(root => {
    const top: Node = { key: keyOf({ root: root.id, path: '' }), root, path: '', name: root.name, kind: 'root', level: 1, children: [], ids: [], seconds: 0, size: 0 }
    const at = new Map<string, Node>([['', top]])
    const folder = (path: string): Node => {
      const have = at.get(path)
      if (have) return have
      const up = folder(parentOf(path)), n: Node = { key: keyOf({ root: root.id, path }), root, path, name: path.slice(path.lastIndexOf('/') + 1), kind: 'folder', level: up.level + 1, children: [], ids: [], seconds: 0, size: 0 }
      up.children.push(n); at.set(path, n); return n
    }
    root.dirs.forEach(folder)
    for (const v of by.get(root.id) ?? []) {
      const up = folder(v.collection), path = v.collection ? `${v.collection}/${v.file}` : v.file
      up.children.push({ key: keyOf({ root: root.id, path }), root, path, name: v.file, kind: 'video', level: up.level + 1, video: v, children: [], ids: [v.id], seconds: v.duration, size: v.size })
    }
    const finish = (n: Node) => {
      for (const c of n.children) { if (c.kind !== 'video') finish(c); for (const i of c.ids) n.ids.push(i); n.seconds += c.seconds; n.size += c.size }
      n.children.sort((a, b) => Number(a.kind === 'video') - Number(b.kind === 'video') || (order[sort] ?? order.name)(a, b) || order.name(a, b))
    }
    finish(top); return top
  })
}

/** The rows on show, top to bottom. While filtering, everything that leads to a match is open. */
export function flatten(tops: Node[], open: Set<string>, filter: string): Node[] {
  const words = filter.toLowerCase().split(/\s+/).filter(Boolean), out: Node[] = []
  if (!words.length) {
    const go = (n: Node) => { out.push(n); if (open.has(n.key)) n.children.forEach(go) }
    tops.forEach(go); return out
  }
  const hit = (s: string) => { const l = s.toLowerCase(); return words.every(w => l.includes(w)) }
  const go = (n: Node, whole: boolean): boolean => {
    const mine = whole || hit(n.path || n.name) && hit(n.kind === 'video' ? `${n.path} ${n.video!.name}` : n.path || n.name), from = out.length
    out.push(n)
    let below = false
    for (const c of n.children) below = go(c, mine && n.kind !== 'root') || below
    if (!mine && !below) out.length = from
    return mine || below
  }
  tops.forEach(t => go(t, false)); return out
}
