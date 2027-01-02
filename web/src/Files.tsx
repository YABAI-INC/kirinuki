import { DragEvent, KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, bytes, clock, errorText, IndexOpts, Me, plural, Editor, thumb, tidy, uploadFile, Video } from './api'
import { Icon } from './icons'
import { AddFolder, ConnectionsDialog, SyncDialog, TrashDialog } from './Storage'
import { build, flatten, isOn, keyOf, Node, parentOf, Place, Sync, tick, Ticked, Tree, View } from './tree'
import { attempt, Confirm, Form, Modal, Text, Thumb, toast, useStored } from './ui'
import { AlteredDialog, DetailsDialog, download, dropped, Reprocess, Tags, Up, UploadDialog, uploadOptions, VIDEO } from './Videos'
import { Watch } from './Watch'

const VIEW: View = { sort: 'name', names: 'tidy', pictures: true, details: true }
const SHOW: Record<string, [string, (v: Video) => boolean]> = { all: ['Everything', () => true], waiting: ['Queued', v => Object.values(v.jobs).some(j => ['queued', 'running'].includes(j.status))],
  bare: ['Not indexed', v => !v.visual], bad: ['Failed', v => Object.values(v.jobs).some(j => j.status === 'error')], gone: ['File not found', v => !!v.missing], photos: ['Photos', v => v.codec === 'photo'] }
type Moved = { moved: { root: number; path: string; was: Place }[]; task: number | null }
type Dialog = { kind: 'folder' | 'connections' | 'trash'; connection?: number } | { kind: 'move' | 'delete'; nodes: Node[] } | { kind: 'upload'; to: Place } | { kind: 'altered'; go: () => Promise<unknown> } | { kind: 'again' | 'tags'; ids: number[] } | { kind: 'details' | 'watch'; id: number } | { kind: 'sync' | 'unlink' | 'where'; node: Node }

export function useTree(on: boolean, changed: () => void) {
  const [tree, setTree] = useState<Tree | null>(null), told = useRef(new Set<number>()), first = useRef(true), syncing = useRef(new Set<number>())
  const load = useCallback(async () => {
    const t = await api<Tree>('GET', '/tree')
    let news = false
    for (const x of t.tasks) if (x.status !== 'running' && !told.current.has(x.id)) {
      told.current.add(x.id); news = true
      if (!first.current) toast(x.status === 'done' ? x.message || 'Done' : `${x.label}: ${x.message}`, x.status === 'error')
    }
    for (const s of t.syncs) {
      if (s.running) syncing.current.add(s.id)
      else if (syncing.current.delete(s.id)) { news = true; toast(`${s.service}: ${s.message}`, s.ok === 0) }
    }
    first.current = false; setTree(t)
    if (news) changed()
    return t
  }, [changed])
  const busy = !!tree && (tree.tasks.some(t => t.status === 'running') || tree.syncs.some(s => s.running) || tree.roots.some(r => r.looking || !r.online && !r.error))
  useEffect(() => { if (on) load().catch(() => {}) }, [on, load])
  useEffect(() => { if (!on) return; const t = setInterval(() => { if (!document.hidden) load().catch(() => {}) }, busy ? 1200 : 15000); return () => clearInterval(t) }, [on, busy, load])
  return { tree, load }
}

export function Files({ videos, me, editor, tree, load, reload, ticked, setTicked, reveal, start, adding: wanted }: { videos: Video[]; me: Me; editor: Editor | null; adding: number; tree: Tree | null; load: () => Promise<unknown>; reload: () => Promise<void>
  ticked: Ticked; setTicked: (t: Ticked) => void; reveal: { id: number; n: number } | null; start: { connection: number } | null }) {
  const [view, setView] = useStored<View>('tree-view', VIEW), [openList, setOpenList] = useStored<string[] | null>('tree-folders', null)
  const [filter, setFilter] = useState(''), [marked, setMarked] = useState<Set<string>>(new Set()), [at, setAt] = useState(''), anchor = useRef('')
  const [naming, setNaming] = useState(''), [menu, setMenu] = useState<{ x: number; y: number; items: Item[] } | null>(null), [dialog, setDialog] = useState<Dialog | null>(null)
  const [over, setOver] = useState(''), [sending, setSending] = useState<{ name: string; left: number; waiting: boolean } | null>(null), bar = useRef<HTMLElement>(null)
  const box = useRef<HTMLDivElement>(null), [scroll, setScroll] = useState(0), [height, setHeight] = useState(600), hover = useRef(0), [only, setOnly] = useState('all'), line = useRef<{ up: Up; to: Place; o: IndexOpts }[]>([]), halt = useRef<AbortController | null>(null)
  const some = only !== 'all', tops = useMemo(() => !tree ? [] : some ? build({ ...tree, roots: tree.roots.map(r => ({ ...r, dirs: [] })) }, videos.filter(SHOW[only][1]), view.sort).filter(t => t.ids.length) : build(tree, videos, view.sort), [tree, videos, view.sort, only])
  const open = useMemo(() => new Set(openList ?? tops.filter(t => t.ids.length || t.children.length).map(t => t.key)), [openList, tops])
  const setOpen = (f: (s: Set<string>) => void) => { const s = new Set(open); f(s); setOpenList([...s]) }
  const all = useMemo(() => { const m = new Map<string, Node>(); const go = (n: Node) => { m.set(n.key, n); n.children.forEach(go) }; tops.forEach(go); return m }, [tops])
  const list = useMemo(() => flatten(tops, some ? new Set(all.keys()) : open, filter), [tops, all, open, filter, some])
  const except = useMemo(() => new Set(ticked.except), [ticked]), on = (id: number) => isOn(ticked, except, id)
  const count = videos.filter(v => on(v.id)).length, H = view.pictures ? 36 : 28
  const syncs = useMemo(() => new Map((tree?.syncs ?? []).map(s => [keyOf({ root: s.folder_id, path: s.path }), s])), [tree])
  const here = Math.max(0, list.findIndex(n => n.key === at)), current = list[here]
  const chosen = [...marked].map(k => all.get(k)).filter((n): n is Node => !!n)

  useEffect(() => { const b = box.current; if (!b) return; const r = new ResizeObserver(() => setHeight(b.clientHeight)); r.observe(b); return () => r.disconnect() }, [!!tree])
  useEffect(() => { if (start) setDialog({ kind: 'folder', connection: start.connection }) }, [start])
  useEffect(() => { if (wanted) setDialog({ kind: 'upload', to: { root: 0, path: '' } }) }, [wanted])
  const show = (i: number) => { const b = box.current; if (!b || i < 0) return; if (i * H < b.scrollTop) b.scrollTop = i * H; else if ((i + 1) * H > b.scrollTop + b.clientHeight) b.scrollTop = (i + 1) * H - b.clientHeight }
  const [seek, setSeek] = useState('')
  const goTo = (p: Place) => { setFilter(''); setOnly('all'); setOpen(s => { for (let x = p.path; x; x = parentOf(x)) s.add(keyOf({ root: p.root, path: parentOf(x) })) }); const k = keyOf(p); setAt(k); setMarked(new Set([k])); anchor.current = k; setSeek(k) }
  useEffect(() => { if (!seek) return; const i = list.findIndex(n => n.key === seek); if (i >= 0) { show(i); setSeek('') } }, [seek, list])
  useEffect(() => { const v = reveal && videos.find(v => v.id === reveal.id); if (v) goTo({ root: v.folder_id ?? 0, path: v.collection ? `${v.collection}/${v.file}` : v.file }) }, [reveal])

  const fresh = async () => { await Promise.all([load(), reload()]) }
  const act = (f: () => Promise<unknown>, done?: string) => attempt(async () => { try { await f() } finally { await fresh() } }, done)
  const place = (n: Node): Place => ({ root: n.root.id, path: n.path })
  const folderOf = (n: Node): Place => n.kind === 'video' ? { root: n.root.id, path: parentOf(n.path) } : place(n)
  const pickFrom = (n: Node) => marked.has(n.key) && chosen.length > 1 ? chosen : [n]

  const move = async (what: Place[], to: Place, back = false) => act(async () => {
    const r = await api<Moved>('POST', '/files/move', { items: what, ...to })
    if (r.moved.length && !r.task) toast(back ? 'Restored' : `Moved ${plural(r.moved.length, 'item')}`, false, undefined, back ? undefined : ['Undo', () => undo(r.moved)])
    if (to.path || to.root) setOpen(s => s.add(keyOf(to)))
    setMarked(new Set())
  })
  const undo = async (m: Moved['moved']) => { const by = new Map<string, [Place, Place[]]>(); for (const x of m) { const k = keyOf(x.was); by.set(k, [x.was, [...(by.get(k)?.[1] ?? []), { root: x.root, path: x.path }]]) } for (const [to, what] of by.values()) await move(what, to, true) }
  const rename = async (n: Node, name: string) => {
    setNaming(''); box.current?.focus()
    if (!name.trim() || name === n.name) return
    if (n.kind === 'root') return act(() => api('PATCH', `/folders/${n.root.id}`, { name }))
    const old = n.name, go = async (path: string, to: string) => {
      const r = await api<Place>('POST', '/files/rename', { root: n.root.id, path, name: to })
      const a = keyOf({ root: n.root.id, path }), b = keyOf(r)
      setOpenList([...open].map(k => k === a || k.startsWith(a + '/') ? b + k.slice(a.length) : k)); setAt(b); setMarked(new Set([b])); return r
    }
    act(async () => { const r = await go(n.path, name); toast('Renamed', false, undefined, ['Undo', () => act(() => go(r.path, old))]) })
  }
  const newFolder = (p: Place) => act(async () => {
    const have = new Set([...all.values()].filter(n => n.root.id === p.root && parentOf(n.path) === p.path && n.path).map(n => n.name.toLowerCase()))
    let name = 'New folder'; for (let i = 2; have.has(name.toLowerCase()); i++) name = `New folder ${i}`
    const r = await api<Place>('POST', '/files/folder', { ...p, name }); await load(); goTo(r); setNaming(keyOf(r))
  })
  const remove = async (nodes: Node[]) => {
    const r = await api<{ videos: number; trash: { root: number; batch: string }[] }>('POST', '/files/delete', { items: nodes.map(place) })
    setMarked(new Set()); await fresh()
    toast(r.trash.length ? 'Moved to trash' : 'Deleted', false, undefined, r.trash.length ? ['Undo', () => act(async () => { for (const t of r.trash) await api('POST', '/files/restore', t) }, 'Restored. The videos are queued for indexing.')] : undefined)
  }
  /** Uploads one after the other. More can be added while it runs. `o` is missing when files were dropped without opening the upload window. */
  const send = async (files: Up[], to: Place, o?: IndexOpts): Promise<unknown> => {
    const good = files.filter(f => VIDEO.test(f.file.name)), opts = o ?? uploadOptions(me)
    if (!good.length) return toast('No supported video or photo files selected', true)
    if (!o && !to.root && opts.compress && !me.told) return setDialog({ kind: 'altered', go: () => send(files, to, opts) })
    line.current.push(...good.map(up => ({ up, to: { root: to.root, path: [to.path, up.dir].filter(Boolean).join('/') }, o: opts })))
    if (halt.current) return
    halt.current = new AbortController()
    const signal = halt.current.signal, hold = (e: BeforeUnloadEvent) => e.preventDefault(); addEventListener('beforeunload', hold)
    let sent = 0, smaller = false
    const had: string[] = []
    for (let x; !signal.aborted && (x = line.current.shift());) {
      const { file } = x.up, tell = (part: number, waiting: boolean) => {  // many times a second, so the bar is moved without drawing the panel again
        const left = line.current.length + 1
        setSending(s => s && s.name === file.name && s.left === left && s.waiting === waiting ? s : { name: file.name, waiting, left })
        if (bar.current) bar.current.style.width = `${part * 100}%`
      }
      tell(0, false)
      try { const r = await uploadFile(file, x.to.path, x.o, tell, x.to.root, signal); if (r.have) had.push(r.have.name); else { sent++; smaller ||= !x.to.root && x.o.compress } } catch (e) { if (!signal.aborted) toast(`${file.name}: ${errorText(e)}`, true) }
      await fresh().catch(() => {})
    }
    removeEventListener('beforeunload', hold); line.current = []; halt.current = null; setSending(null)
    if (sent) { setOpen(s => s.add(keyOf(to))); toast(`Added ${plural(sent, 'file')}${smaller ? '. Files are indexed, then compressed where this saves space.' : ''}`) }
    if (had.length) toast(had.length === 1 ? `Already in your library: ${tidy(had[0])}` : `${had.length} duplicate files were skipped`)
  }
  const choose = (p: Place) => setDialog({ kind: 'upload', to: p })
  const videosOf = (ids: number[]) => { const s = new Set(ids); return videos.filter(v => s.has(v.id)) }
  const watch = (id: number) => setDialog({ kind: 'watch', id }), details = (id: number) => setDialog({ kind: 'details', id })
  const scan = (ids: number[]) => act(async () => {
    let added = 0, gone = 0, moved = 0, later = false
    for (const id of ids) { const r = await api<{ added?: number; removed?: number; moved?: number; task?: number }>('POST', `/folders/${id}/scan`); added += r.added ?? 0; gone += r.removed ?? 0; moved += r.moved ?? 0; later ||= !!r.task }
    if (!later || added || gone || moved) toast(added || gone || moved ? [added && `${added} new`, moved && `${moved} moved`, gone && `${gone} removed`].filter(Boolean).join(', ') : 'No changes found')
  })

  // ---- menus
  const mark = (yes: boolean) => (yes ? '✓ ' : '\u2003 ')
  const items = (n: Node): Item[] => {
    const many = pickFrom(n), ro = many.some(x => x.root.read_only), ids = [...new Set(many.flatMap(x => x.ids))], roots = many.some(x => x.kind === 'root')
    const wait = videosOf(ids).flatMap(v => Object.values(v.jobs)).filter(j => j.status === 'queued').map(j => j.id)
    const work: Item[] = [[ids.length > 1 ? `Download ${plural(ids.length, 'video')}` : 'Download', () => download(videosOf(ids)), !ids.length], ['Reindex…', () => setDialog({ kind: 'again', ids }), !ids.length], ['Tags…', () => setDialog({ kind: 'tags', ids }), !ids.length], ...(wait.length ? [['Prioritize in queue', () => act(() => api('POST', '/jobs/front', { ids: wait }), 'Moved to the front of the queue')] as Item] : []), null]
    if (many.length > 1) return [...work, ['Limit search to selection', () => setTicked({ all: false, except: ids }), !ids.length], ['Include in search', () => setTicked(tick(ticked, ids, true))], ['Exclude from search', () => setTicked(tick(ticked, ids, false))], null,
      ['Move to…', () => setDialog({ kind: 'move', nodes: many }), ro || roots], ['Delete…', () => setDialog({ kind: 'delete', nodes: many }), ro || roots]]
    const s = syncs.get(n.key), out: Item[] = [...(n.kind === 'video' ? [['Watch', () => watch(n.video!.id), false, 'Enter'], ['Properties…', () => details(n.video!.id)]] as Item[] : []), ...work, [n.kind === 'video' ? 'Limit search to this video' : 'Limit search to this folder', () => setTicked({ all: false, except: n.ids }), !n.ids.length], null]
    if (n.kind !== 'video') out.push(['New folder', () => newFolder(place(n)), ro || !n.root.online], ['Upload here…', () => choose(place(n)), ro || !n.root.online])
    if (n.kind !== 'root') out.push([n.kind === 'video' ? 'Rename file' : 'Rename', () => setNaming(n.key), ro, 'F2'], ['Move to…', () => setDialog({ kind: 'move', nodes: [n] }), ro])
    if (n.kind !== 'video' && ['uploads', 'local'].includes(n.root.kind)) out.push([s ? 'Sync settings…' : 'Set up sync…', () => setDialog({ kind: 'sync', node: n })])
    if (s) out.push(s.running ? ['Stop syncing', () => act(() => api('POST', `/syncs/${s.id}/stop`))] : ['Sync now', () => act(() => api('POST', `/syncs/${s.id}/run`))])
    if (n.kind === 'root') {
      out.push(null, ['Rescan for changes', () => scan([n.root.id]), !n.root.online])
      if (n.root.id && n.root.kind === 'local') out.push([mark(n.root.watch) + 'Add new files automatically', () => act(() => api('PATCH', `/folders/${n.root.id}`, { watch: !n.root.watch }))])
      if (n.root.id) out.push([mark(n.root.photos) + 'Include photos', async () => { if (await act(() => api('PATCH', `/folders/${n.root.id}`, { photos: !n.root.photos }))) scan([n.root.id]) }])
      if (n.root.id) {
        out.push(['Change display name', () => setNaming(n.key), false, 'F2'])
        if (n.root.kind === 'local') { if (me.admin) out.push(['Change location…', () => setDialog({ kind: 'where', node: n })]) } else out.push([n.root.read_only ? 'Allow file changes' : 'Make read-only', () => act(() => api('PATCH', `/folders/${n.root.id}`, { read_only: !n.root.read_only }))])
        out.push(['Remove from Kirinuki…', () => setDialog({ kind: 'unlink', node: n })])
      }
    } else out.push(null, ['Delete…', () => setDialog({ kind: 'delete', nodes: [n] }), ro, 'Del'])
    return out
  }
  const openMenu = (x: number, y: number, items: Item[]) => setMenu({ x, y, items })
  const below = (e: React.MouseEvent, items: Item[]) => { const r = e.currentTarget.getBoundingClientRect(); openMenu(r.left, r.bottom + 2, items) }

  // ---- choosing with mouse and keyboard
  const go = (i: number, extend = false) => { const n = list[Math.max(0, Math.min(list.length - 1, i))]; if (!n) return; setAt(n.key); show(list.indexOf(n)); if (extend) range(n); else { anchor.current = n.key; setMarked(new Set([n.key])) } }
  const range = (n: Node) => { const a = list.findIndex(x => x.key === anchor.current), b = list.indexOf(n); setMarked(new Set(list.slice(Math.min(a < 0 ? b : a, b), Math.max(a, b) + 1).map(x => x.key))) }
  const toggle = (n: Node) => setOpen(s => { s.has(n.key) ? s.delete(n.key) : s.add(n.key) })
  const click = (e: React.MouseEvent, n: Node) => {
    setAt(n.key)
    if (e.shiftKey) return range(n)
    anchor.current = n.key
    if (e.ctrlKey || e.metaKey) return setMarked(s => { const x = new Set(s); x.has(n.key) ? x.delete(n.key) : x.add(n.key); return x })
    setMarked(new Set([n.key])); if (n.kind !== 'video' && !filter) toggle(n)
  }
  const key = (e: KeyboardEvent) => {
    if (naming || !current) return
    const n = current, k = e.key, first = pickFrom(n), can = !first.some(x => x.root.read_only || x.kind === 'root')
    if (k === 'ArrowDown') go(here + 1, e.shiftKey); else if (k === 'ArrowUp') go(here - 1, e.shiftKey); else if (k === 'Home') go(0, e.shiftKey); else if (k === 'End') go(list.length - 1, e.shiftKey)
    else if (k === 'PageDown') go(here + Math.floor(height / H), e.shiftKey); else if (k === 'PageUp') go(here - Math.floor(height / H), e.shiftKey)
    else if (k === 'ArrowRight') { if (n.children.length && !open.has(n.key)) toggle(n); else if (n.children.length) go(here + 1) }
    else if (k === 'ArrowLeft') { if (n.children.length && open.has(n.key)) toggle(n); else go(list.findIndex(x => x.root.id === n.root.id && x.kind !== 'video' && x.path === parentOf(n.path))) }
    else if (k === 'Enter') { if (n.kind === 'video') watch(n.video!.id); else toggle(n) } else if (k === ' ') { const ids = first.flatMap(x => x.ids); setTicked(tick(ticked, ids, !ids.every(on))) }
    else if (k === 'F2') { if (!n.root.read_only || n.kind === 'root') n.key !== '0:' && setNaming(n.key) } else if (k === 'Delete') { if (can) setDialog({ kind: 'delete', nodes: first }) }
    else if (k === 'a' && (e.ctrlKey || e.metaKey)) setMarked(new Set(list.map(x => x.key)))
    else if (k === 'ContextMenu' || k === 'F10' && e.shiftKey) { const r = box.current!.getBoundingClientRect(); openMenu(r.left + 40, r.top + (here + 1) * H - scroll, items(n)) }
    else if (k === 'Escape') setMarked(new Set())
    else return
    e.preventDefault()
  }

  // ---- dragging
  const lift = (e: DragEvent, n: Node) => {
    const what = pickFrom(n).filter(x => x.kind !== 'root' && !x.root.read_only)
    if (!what.length) return e.preventDefault()
    if (!marked.has(n.key)) setMarked(new Set([n.key]))
    e.dataTransfer.setData('application/x-kirinuki', JSON.stringify(what.map(place))); e.dataTransfer.effectAllowed = 'move'
  }
  const hold = (e: DragEvent, n: Node) => {
    const p = folderOf(n), k = keyOf(p)
    if (n.root.read_only || !n.root.online || ![...e.dataTransfer.types].some(t => t === 'Files' || t === 'application/x-kirinuki')) return
    e.preventDefault(); e.dataTransfer.dropEffect = e.dataTransfer.types.includes('Files') ? 'copy' : 'move'
    if (over !== k) { setOver(k); clearTimeout(hover.current); if (!open.has(k)) hover.current = window.setTimeout(() => setOpen(s => s.add(k)), 700) }
    const b = box.current!, y = e.clientY - b.getBoundingClientRect().top
    if (y < 30) b.scrollTop -= 12; else if (y > b.clientHeight - 30) b.scrollTop += 12
  }
  const leave = () => { setOver(''); clearTimeout(hover.current) }
  const drop = (e: DragEvent, n: Node) => {
    e.preventDefault(); leave()
    const p = folderOf(n), mine = e.dataTransfer.getData('application/x-kirinuki')
    if (mine) { const what: Place[] = JSON.parse(mine); if (!what.every(w => w.root === p.root && parentOf(w.path) === p.path)) move(what, p) } else if (e.dataTransfer.files.length) dropped(e.dataTransfer).then(l => send(l, p), x => toast(errorText(x), true))
  }

  const adding: Item[] = [...(me.admin ? [['Server folder (administrators only)…', () => setDialog({ kind: 'folder' })] as Item] : []),
    ['Network or cloud storage…', () => setDialog({ kind: 'connections' })], null, ['New folder', () => newFolder(current && current.root.online && !current.root.read_only ? folderOf(current) : { root: 0, path: '' })], null, ['Trash…', () => setDialog({ kind: 'trash' })]]
  const looks: Item[] = [...Object.entries(SHOW).map(([k, [t]]): Item => [mark(only === k) + t, () => { setOnly(k); setMarked(new Set()) }]), null, ...([['name', 'Name'], ['added', 'Date added, newest first'], ['length', 'Duration, longest first'], ['size', 'File size, largest first']] as const).map(([k, t]): Item => [mark(view.sort === k) + t, () => setView({ ...view, sort: k })]), null,
    [mark(view.names === 'tidy') + 'Clean up file names', () => setView({ ...view, names: view.names === 'tidy' ? 'full' : 'tidy' })], [mark(view.pictures) + 'Thumbnails', () => setView({ ...view, pictures: !view.pictures })], [mark(view.details) + 'Durations and counts', () => setView({ ...view, details: !view.details })]]
  const picked = [...new Set(chosen.flatMap(n => n.ids))], solo = chosen.length === 1 ? chosen[0] : undefined, upTo: Place = solo && solo.root.online && !solo.root.read_only ? folderOf(solo) : { root: 0, path: '' }
  const nameOf = (p: Place) => [tree?.roots.find(r => r.id === p.root)?.name, ...p.path.split('/')].filter(Boolean).join(' / ')
  const upName = upTo.path ? view.names === 'tidy' ? tidy(upTo.path.split('/').at(-1)!) : upTo.path.split('/').at(-1)! : nameOf(upTo)
  const films = list.filter(n => n.kind === 'video').map(n => n.video!), shown = dialog && 'id' in dialog ? videos.find(v => v.id === dialog.id) : undefined, spot = films.findIndex(v => v.id === shown?.id)
  if (!tree) return <aside className="tree-box"><p className="empty">Loading</p></aside>
  const from = Math.max(0, Math.floor(scroll / H) - 8), rows = list.slice(from, from + Math.ceil(height / H) + 16), running = tree.tasks.filter(t => t.status === 'running'), broken = sending ? [] : tree.unfinished
  return <aside className="tree-box" aria-label="Files">
    <div className="files-bar"><input type="search" aria-label="Filter files" placeholder="Filter files" value={filter} onChange={e => { setFilter(e.target.value); if (box.current) box.current.scrollTop = 0 }} />
      <button className="tool" aria-label="Add" title="Add folders or storage, open the trash" onClick={e => below(e, adding)}><Icon name="add" /></button>
      <button className="tool" aria-label="View" title="Sorting and display options" onClick={e => below(e, looks)}><Icon name="view" /></button>
      <button className="tool" aria-label={open.size ? 'Collapse all folders' : 'Expand all folders'} title={open.size ? 'Collapse all folders' : 'Expand all folders'} onClick={() => setOpenList(open.size ? [] : [...all.values()].filter(n => n.kind !== 'video').map(n => n.key))}><Icon name="fold" /></button>
      <button className="tool" aria-label="Rescan for changes" title="Detect files that were added, moved or removed outside Kirinuki" onClick={() => scan(tree.roots.filter(r => r.online).map(r => r.id))}><Icon name="refresh" /></button></div>
    <div className="files-ticks"><span aria-live="polite">Searching {count === videos.length ? `all ${plural(count, 'video')}` : `${count} of ${plural(videos.length, 'video')}`}</span><button className="link" disabled={count === videos.length} onClick={() => setTicked({ all: true, except: [] })}>Select all</button><button className="link" disabled={!count} onClick={() => setTicked({ all: false, except: [] })}>Deselect all</button></div>
    <div ref={box} className="tree" role="tree" aria-label="Files to search" aria-multiselectable tabIndex={0} aria-activedescendant={current && `n-${current.key}`} onKeyDown={key} onScroll={e => setScroll(e.currentTarget.scrollTop)} onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget as globalThis.Node)) leave() }}>
      <div style={{ height: list.length * H, position: 'relative' }}>{rows.map((n, i) => {
        const some = n.ids.some(on), every = n.ids.length > 0 && some && n.ids.every(on), isOpen = filter || only !== 'all' ? n.kind !== 'video' : open.has(n.key), s = syncs.get(n.key), v = n.video
        const titled = v && v.name !== v.file.replace(/\.[^.]+$/, '')
        const label = titled ? v.name : n.kind !== 'root' && view.names === 'tidy' ? tidy(n.kind === 'video' ? n.name.replace(/\.[^.]+$/, '') : n.name) : n.name
        return <div key={n.key} id={`n-${n.key}`} role="treeitem" aria-level={n.level} aria-expanded={n.kind === 'video' ? undefined : isOpen} aria-selected={marked.has(n.key)} aria-checked={every ? true : some ? 'mixed' : false}
          className={['node', n.kind, marked.has(n.key) && 'marked', n.key === current?.key && 'at', over === n.key && 'over', n.kind === 'root' && !n.root.online && 'offline'].filter(Boolean).join(' ')} style={{ top: (from + i) * H, height: H, paddingLeft: 4 + (n.level - 1) * 14 + (n.kind === 'video' ? 4 : 0) }} title={naming === n.key ? undefined : tip(n, s)}
          draggable={n.kind !== 'root' && naming !== n.key} onDragStart={e => lift(e, n)} onDragOver={e => hold(e, n)} onDrop={e => drop(e, n)} onDragEnd={leave}
          onClick={e => click(e, n)} onDoubleClick={() => { if (n.video && naming !== n.key) watch(n.video.id) }} onContextMenu={e => { e.preventDefault(); setAt(n.key); if (!marked.has(n.key)) { setMarked(new Set([n.key])); anchor.current = n.key } openMenu(e.clientX, e.clientY, items(n)) }}>
          {n.kind !== 'video' && <Icon name="twist" className={'twist' + (isOpen ? ' down' : '') + (n.children.length ? '' : ' none')} />}
          <Tick on={every} some={some && !every} off={!n.ids.length} label={`Search in ${label}`} set={yes => setTicked(tick(ticked, n.ids, yes))} />
          {n.kind === 'video' && view.pictures ? <span className="still"><Icon name="video" />{v!.visual || v!.duration ? <Thumb src={thumb(v!.id, v!.duration * 0.3, 160)} /> : null}</span> : <Icon name={n.kind === 'video' ? 'video' : n.kind === 'root' ? n.root.kind : isOpen && n.children.length ? 'open' : 'folder'} />}
          {naming === n.key ? <Naming name={n.name} file={n.kind === 'video'} done={x => rename(n, x)} /> : <span className="label">{n.kind === 'video' && label.length > 16 ? <><span>{label.slice(0, -9)}</span><span>{label.slice(-9)}</span></> : <span>{label}</span>}</span>}
          {s && <span className={'syncing' + (s.running ? ' live' : s.ok === 0 ? ' bad' : '')}><Icon name="sync" />{s.running && s.running.total > 0 && `${Math.round(100 * s.running.done / s.running.total)}%`}</span>}
          {n.kind === 'root' && !n.root.online ? <small className="bad">{n.root.error ? 'Offline' : 'Connecting'}</small> : view.details && <small className={v?.missing ? 'bad' : undefined}>{v ? work(v) || (v.codec === 'photo' ? 'Photo' : clock(v.duration)) : n.root.looking && n.kind === 'root' ? 'Scanning' : n.ids.length || ''}</small>}
          <button className="dots" tabIndex={-1} aria-label={`More for ${label}`} onClick={e => { e.stopPropagation(); setAt(n.key); below(e, items(n)) }}><Icon name="more" /></button></div>
      })}</div>
      {only !== 'all' && <p className="empty">{list.length ? '' : 'No matching videos. '}Filter: {SHOW[only][0].toLowerCase()}. <button className="link" onClick={() => setOnly('all')}>Show all</button></p>}
      {only === 'all' && filter && !list.length && <p className="empty">No files match this filter.</p>}
      {!filter && !videos.length && <p className="empty">No videos yet. Drop files or folders here, or select Upload.</p>}
    </div>
    {(running.length > 0 || sending || broken.length > 0) && <div className="files-tasks">{sending && <div><span className="row"><span className="name" title={sending.name}>{sending.waiting ? 'Waiting for connection: ' : 'Uploading '}{sending.name}{sending.left > 1 && `, ${sending.left - 1} more queued`}</span><button className="link" onClick={() => halt.current?.abort()}>Stop</button></span><div className="meter"><i ref={bar} style={{ width: 0 }} /></div></div>}
      {broken.map(b => <div key={b.id}><span className="row"><span className="name" title={b.name}>{Math.floor(100 * b.at / b.size)}% of {b.name}</span><button className="link" onClick={() => act(() => api('DELETE', `/uploads/${b.id}`), 'Discarded')}>Discard</button></span><small>Upload incomplete. Select the same file again to resume.</small></div>)}
      {running.map(t => <div key={t.id}><span className="row"><span className="name" title={t.label}>{t.label}</span>{t.total > 0 && <button className="link" onClick={() => attempt(() => api('POST', `/tasks/${t.id}/stop`))}>Stop</button>}</span>{t.total > 0 && <div className="meter" title={`${bytes(t.done)} of ${bytes(t.total)}`}><i style={{ width: `${100 * t.done / t.total}%` }} /></div>}</div>)}</div>}
    {chosen.length > 0 && <div className="files-acts" role="group" aria-label="Actions for the selected files"><span className="name">{solo ? picked.length === 1 ? bytes(solo.size) : `${plural(picked.length, 'video')}, ${bytes(solo.size)}` : `${chosen.length} selected, ${bytes(videosOf(picked).reduce((s, v) => s + v.size, 0))}`}</span>
      {solo?.video && <><button onClick={() => watch(solo.video!.id)}>Watch</button><button onClick={() => details(solo.video!.id)}>Details</button></>}<button disabled={!picked.length} onClick={() => download(videosOf(picked))}>Download</button><button aria-label="More for the selected files" onClick={e => below(e, items(chosen[0]))}>More</button></div>}
    <div className="files-acts"><span>{plural(videos.length, 'video')}, {bytes(me.stats.bytes)}</span><button className="primary name" title={`Upload to ${nameOf(upTo)}`} onClick={() => choose(upTo)}>Upload to {upName}</button></div>
    {menu && <Menu {...menu} close={() => setMenu(null)} />}
    {dialog?.kind === 'folder' && <AddFolder me={me} connection={dialog.connection} close={() => setDialog(null)} done={fresh} />}
    {dialog?.kind === 'connections' && <ConnectionsDialog me={me} close={() => setDialog(null)} pick={connection => setDialog({ kind: 'folder', connection })} />}
    {dialog?.kind === 'upload' && <UploadDialog me={me} into={nameOf(dialog.to)} own={!dialog.to.root} close={() => setDialog(null)} go={(files, sub, o) => send(files, { root: dialog.to.root, path: [dialog.to.path, sub.trim()].filter(Boolean).join('/') }, o)} />}
    {dialog?.kind === 'altered' && <AlteredDialog modern={uploadOptions(me).compress_modern} close={() => setDialog(null)} go={async () => { await dialog.go() }} />}
    {dialog?.kind === 'tags' && <Modal title={`Tags for ${dialog.ids.length === 1 ? tidy(videosOf(dialog.ids)[0]?.name ?? '') : plural(dialog.ids.length, 'video')}`} close={() => setDialog(null)}><Tags videos={videosOf(dialog.ids)} done={fresh} /></Modal>}
    {dialog?.kind === 'again' && <Reprocess me={me} videos={videosOf(dialog.ids)} close={() => setDialog(null)} done={fresh} />}
    {dialog?.kind === 'details' && shown && <DetailsDialog key={shown.id} v={shown} where={nameOf({ root: shown.folder_id ?? 0, path: shown.collection })} close={() => setDialog(null)} done={fresh} watch={() => watch(shown.id)} download={() => download([shown])} again={() => setDialog({ kind: 'again', ids: [shown.id] })} />}
    {dialog?.kind === 'watch' && shown && <Watch key={shown.id} v={shown} editor={editor} close={() => setDialog(null)} prev={spot > 0 ? () => watch(films[spot - 1].id) : undefined} next={spot >= 0 && spot < films.length - 1 ? () => watch(films[spot + 1].id) : undefined} />}
    {dialog?.kind === 'trash' && <TrashDialog close={() => setDialog(null)} done={fresh} />}
    {dialog?.kind === 'sync' && <SyncDialog me={me} place={place(dialog.node)} name={dialog.node.name} root={dialog.node.root} sync={syncs.get(dialog.node.key)} close={() => setDialog(null)} done={fresh} connect={() => setDialog({ kind: 'connections' })} />}
    {dialog?.kind === 'move' && <MoveDialog nodes={dialog.nodes} tops={tops} close={() => setDialog(null)} go={async to => { setDialog(null); await move(dialog.nodes.map(place), to) }} />}
    {dialog?.kind === 'delete' && <DeleteDialog nodes={dialog.nodes} close={() => setDialog(null)} go={() => remove(dialog.nodes)} videos={videos} />}
    {dialog?.kind === 'where' && <WhereDialog node={dialog.node} close={() => setDialog(null)} done={fresh} />}
    {dialog?.kind === 'unlink' && <Confirm title={`Remove ${dialog.node.name} from Kirinuki?`} button="Remove" close={() => setDialog(null)} go={async () => { await api('DELETE', `/folders/${dialog.node.root.id}`); await fresh() }}><p>{dialog.node.root.path}</p><p>The files are not deleted. The index data for {plural(videos.filter(v => v.folder_id === dialog.node.root.id).length, 'video')} is removed, along with associated clips in your bins and any sync configured for this folder.</p></Confirm>}
  </aside>
}

const work = (v: Video) => { const js = Object.values(v.jobs), r = js.find(j => j.status === 'running'); return v.missing ? 'Not found' : r ? `${Math.round(r.progress * 100)}%` : js.some(j => j.status === 'error') ? 'Failed' : !v.visual && js.some(j => j.status === 'queued') ? 'Queued' : '' }
const MODE = { up: 'Copied to', down: 'Copied from', both: 'Synced both ways with' }
const tip = (n: Node, s?: Sync) => [n.name, n.video ? `${n.video.codec === 'photo' ? `${n.video.width} × ${n.video.height}` : `${clock(n.video.duration)}, ${n.video.height}p`}, ${bytes(n.video.size)}${n.video.missing ? '\nFile not found' : ''}` : n.kind === 'root' ? n.root.error || n.root.path : '', !n.video && n.ids.length ? `${plural(n.ids.length, 'video')}, ${bytes(n.size)}` : '',
  s ? `${MODE[s.mode]} ${s.service}: ${s.remote || '/'}. ${s.running?.state ?? s.message}` : ''].filter(Boolean).join('\n')

function Tick({ on, some, off, label, set }: { on: boolean; some: boolean; off: boolean; label: string; set: (b: boolean) => void }) {
  const box = useRef<HTMLInputElement>(null)
  useEffect(() => { box.current!.indeterminate = some }, [some])
  return <input ref={box} type="checkbox" tabIndex={-1} aria-label={label} checked={on} disabled={off} onClick={e => e.stopPropagation()} onChange={() => set(!on)} />
}

function Naming({ name, file, done }: { name: string; file: boolean; done: (s: string) => void }) {
  const box = useRef<HTMLInputElement>(null), over = useRef(false), end = (s: string) => { if (!over.current) { over.current = true; done(s) } }
  useEffect(() => { const b = box.current!, dot = file ? name.lastIndexOf('.') : -1; b.focus(); b.setSelectionRange(0, dot > 0 ? dot : name.length) }, [])
  return <input ref={box} className="naming" aria-label="New name" defaultValue={name} maxLength={240} onClick={e => e.stopPropagation()} onBlur={e => end(e.target.value)} onKeyDown={e => { e.stopPropagation(); if (e.key === 'Enter') end(e.currentTarget.value); if (e.key === 'Escape') end('') }} />
}

type Item = [label: string, go: () => void, off?: boolean, key?: string] | null
function Menu({ x, y, items, close }: { x: number; y: number; items: Item[]; close: () => void }) {
  const box = useRef<HTMLDivElement>(null), back = useRef(document.activeElement as HTMLElement | null)
  useEffect(() => {
    const b = box.current!; b.showPopover()
    const r = b.getBoundingClientRect(); b.style.left = `${Math.max(4, Math.min(x, innerWidth - r.width - 4))}px`; b.style.top = `${Math.max(4, Math.min(y, innerHeight - r.height - 4))}px`
    b.querySelector<HTMLElement>('button:not(:disabled)')?.focus()
    const away = (e: Event) => { if (!b.contains(e.target as globalThis.Node)) close() }
    addEventListener('pointerdown', away, true); addEventListener('resize', close); return () => { removeEventListener('pointerdown', away, true); removeEventListener('resize', close) }
  }, [])
  const keys = (e: KeyboardEvent) => {
    const all = [...box.current!.querySelectorAll<HTMLElement>('button:not(:disabled)')], i = all.indexOf(document.activeElement as HTMLElement)
    if (e.key === 'ArrowDown') all[(i + 1) % all.length]?.focus(); else if (e.key === 'ArrowUp') all[(i - 1 + all.length) % all.length]?.focus(); else if (e.key === 'Escape' || e.key === 'Tab') { close(); back.current?.focus() } else return
    e.preventDefault(); e.stopPropagation()
  }
  return <div ref={box} popover="manual" role="menu" className="menu" onKeyDown={keys}>{items.map((it, i) => it ? <button key={i} role="menuitem" disabled={it[2]} onClick={() => { close(); back.current?.focus(); it[1]() }}><span>{it[0]}</span>{it[3] && <kbd>{it[3]}</kbd>}</button> : <hr key={i} />)}</div>
}

function MoveDialog({ nodes, tops, close, go }: { nodes: Node[]; tops: Node[]; close: () => void; go: (to: Place) => Promise<unknown> }) {
  const [filter, setFilter] = useState(''), places: Node[] = []
  const add = (n: Node) => { if (n.kind === 'video' || nodes.some(x => x.key === n.key)) return; if ((n.root.name + '/' + n.path).toLowerCase().includes(filter.toLowerCase())) places.push(n); n.children.forEach(add) }
  tops.filter(t => t.root.online && !t.root.read_only).forEach(add)
  return <Modal title={`Move ${nodes.length === 1 ? nodes[0].name : plural(nodes.length, 'item')} to`} close={close}><input type="search" autoFocus aria-label="Filter folders" placeholder="Filter folders" value={filter} onChange={e => setFilter(e.target.value)} />
    <ul className="table pick folders">{places.map(n => <li key={n.key}><button style={{ paddingLeft: filter ? undefined : 12 + (n.level - 1) * 16 }} onClick={() => go({ root: n.root.id, path: n.path })}><span className="name">{filter && n.path ? `${n.root.name} / ${n.path.split('/').join(' / ')}` : n.name}</span></button></li>)}</ul>
    {nodes.some(n => n.root.id === 0) || tops.length > 1 ? <small>Moving to a different drive or service copies each file first and deletes the original once the copy is complete.</small> : null}</Modal>
}

function DeleteDialog({ nodes, videos, close, go }: { videos: Video[]; nodes: Node[]; close: () => void; go: () => Promise<unknown> }) {
  // Counted from everything, as the tree may be showing only some of what is in a folder
  const ids = new Set(videos.filter(v => nodes.some(n => n.video ? n.video.id === v.id : (v.folder_id ?? 0) === n.root.id && (v.collection === n.path || v.collection.startsWith(n.path + '/')))).map(v => v.id)), gone = nodes.filter(n => n.root.id === 0), kept = nodes.filter(n => n.root.id !== 0)
  return <Confirm title={`Delete ${nodes.length === 1 ? nodes[0].name : plural(nodes.length, 'item')}?`} button="Delete" close={close} go={go}>
    <p>{plural(ids.size, 'video')}{nodes.some(n => n.kind !== 'video') && ', including all other contents of these folders'}. Associated clips in your bins are also deleted.</p>
    {kept.length > 0 && <p>{gone.length ? 'Files in linked folders are moved' : 'The files are moved'} to the trash and can be restored for 30 days.</p>}{gone.length > 0 && <p><b>{kept.length ? 'Your uploads are' : 'This is'} permanently deleted.</b></p>}</Confirm>
}

function WhereDialog({ node, close, done }: { node: Node; close: () => void; done: () => Promise<unknown> }) {
  const [path, setPath] = useState(node.root.path)
  return <Modal title={`New location of ${node.name}`} close={close}><Form button="Apply location" send={async () => { const r = await api<{ found: number; videos: number }>('PATCH', `/folders/${node.root.id}`, { path }); toast(`Found ${r.found} of ${plural(r.videos, 'video')} there`); await done(); close() }}>
    <p>Use this after moving the folder manually or when its drive letter has changed. Index data and bins are preserved. No files are moved.</p><Text label="Folder" required autoFocus value={path} set={setPath} hint="In WSL, both D:\Videos and /mnt/d/Videos are accepted" /></Form></Modal>
}
