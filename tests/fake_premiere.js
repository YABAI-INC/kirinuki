// A stand-in for Premiere: runs the real panel.js and host.jsx against an imitation of Premiere's objects.
// PREMIERE=12 leaves out what Premiere 2018 lacks. SERVE=port runs host.jsx only, for a panel in another program (tests/old_engines.js).
const fs = require('fs'), path = require('path'), vm = require('vm')
const [, , ext, source] = process.argv, TICKS = 254016000000
const T = s => ({ seconds: s, ticks: String(Math.round(s * TICKS)) })
const list = (a, n) => new Proxy(a, { get: (t, k) => k === n ? t.length : t[k] })

class Track {
  constructor() { this.all = []; this.clips = list(this.all, 'numItems') }
  isLocked() { return false }
  add(name, a, b) {
    const c = { name, start: T(a), end: T(b), disabled: false, remove: () => this.all.splice(this.all.indexOf(c), 1) }
    this.all.push(c); this.all.sort((x, y) => x.start.seconds - y.start.seconds)
  }
  clear(a, b) {
    for (const c of [...this.all]) if (c.end.seconds > a + 1e-6 && c.start.seconds < b - 1e-6) {
      if (c.start.seconds >= a - 1e-6) c.remove(); else c.end = T(a)
    }
  }
}
class Sequence {
  constructor(name) {
    this.name = name; this.timebase = String(TICKS * 1001 / 24000); this.frameSizeHorizontal = 1920; this.frameSizeVertical = 1080; this.at = 0; this.marks = []
    this.v = [new Track(), new Track()]; this.a = [new Track(), new Track()]
    this.videoTracks = list(this.v, 'numTracks'); this.audioTracks = list(this.a, 'numTracks')
    this.markers = { createMarker: t => { if (typeof t !== 'number') throw Error('marker time'); const m = { t }; this.marks.push(m); return m } }
  }
  get end() { return String(Math.max(0, ...[...this.v, ...this.a].flatMap(t => t.all.map(c => c.end.seconds))) * TICKS) }
  getPlayerPosition() { return T(this.at) }
  setPlayerPosition(t) { if (typeof t !== 'string') throw Error('ticks must be text'); this.at = Number(t) / TICKS }
  getSelection() { return this.v[0].all.slice(0, 1) }
  put(item, time, v, a, insert) {
    if (!(time instanceof Time)) throw Error('time must be a Time')
    const s = time.seconds, e = s + item.b - item.a
    for (const t of [this.v[v], this.a[a]]) {
      if (insert) for (const c of t.all) if (c.start.seconds >= s - 1e-6) { c.start = T(c.start.seconds + e - s); c.end = T(c.end.seconds + e - s) }
      if (!insert) t.clear(s, e)
      t.add(item.name, s, e)
    }
    return true
  }
  overwriteClip(i, t, v, a) { return this.put(i, t, v, a, false) }
  insertClip(i, t, v, a) { return this.put(i, t, v, a, true) }
}
class Time { constructor() { this.seconds = 0 } }
const ProjectItemType = { CLIP: 1, BIN: 2 }
class Bin { constructor(name) { this.name = name; this.type = 2; this.all = []; this.children = list(this.all, 'numItems') } createBin(n) { const b = new Bin(n); this.all.push(b); return b } }
class Clip { constructor(p) { this.p = p; this.name = p.split(/[\\/]/).pop(); this.type = 1; this.a = 0; this.b = 1e3 } getMediaPath() { return this.p } setInPoint(s, t) { if (t !== 4) throw Error(); this.a = s } setOutPoint(s, t) { if (t !== 4) throw Error(); this.b = s } }

const cut = new Sequence('Cut 1'); cut.v[0].add('intro.mp4', 0, 10); cut.a[0].add('intro.mp4', 0, 10); cut.v[0].add('outro.mp4', 14, 20); cut.a[0].add('outro.mp4', 14, 20); cut.at = 10
if (process.env.PREMIERE === '12') {
  for (const k of ['getSelection', 'insertClip', 'overwriteClip']) delete Sequence.prototype[k]
  const put = insert => function (item, at) {  // by video track only; the sound follows to the same number
    if (typeof at !== 'number') throw Error('time must be seconds')
    const v = cut.v.indexOf(this); if (v < 0) throw Error('not a video track')
    return cut.put(item, Object.assign(new Time(), { seconds: at }), v, v, insert)
  }
  Track.prototype.insertClip = put(true); Track.prototype.overwriteClip = put(false)
  for (const c of [...cut.v[0].all, ...cut.a[0].all]) { delete c.disabled; c.isSelected = () => c === cut.v[0].all[0] }
}
const project = { name: 'Vidéo.prproj', rootItem: new Bin('root'), activeSequence: cut,
  importFiles: (files, quiet, bin) => { files.forEach(f => bin.all.push(new Clip(f))); return true },
  createNewSequenceFromClips(name, items) { const s = new Sequence(name); s.v[0].add(items[0].name, 0, 5); s.a[0].add(items[0].name, 0, 5); return this.activeSequence = s } }
if (process.env.PREMIERE === '12') delete project.createNewSequenceFromClips
const box = vm.createContext({ app: { project, enableQE() {} }, Time, ProjectItemType,
  qe: { project: { getActiveSequence: () => ({ CTI: { timecode: '00:00:10:00' }, exportFramePNG: (t, f) => fs.copyFileSync(source, f + '.png') }) } } })
delete box.JSON  // ExtendScript has none
vm.runInContext('delete this.JSON;' + fs.readFileSync(path.join(__dirname, '../premiere/host.jsx'), 'utf8'), box)

if (process.env.SERVE) {
  return require('http').createServer((q, a) => {
    let s = ''; q.on('data', d => { s += d }); q.on('end', () => { let r; try { r = vm.runInContext(s, box) } catch (e) { r = 'EvalScript error. ' + e } a.end(String(r)) })
  }).listen(+process.env.SERVE, '127.0.0.1')
}
const el = () => ({ children: [], style: {}, value: '', textContent: '', checked: true, hidden: false, classList: { toggle() {}, contains: () => false }, options: [],
  insertBefore(x) { this.children.unshift(x); console.log(x.textContent) }, appendChild(x) { this.children.push(x) }, removeChild() {}, addEventListener() {}, setAttribute() {},
  getAttribute: () => '', get firstChild() { return this.children[0] } })
const els = {}, keep = {}
global.document = { getElementById: i => els[i] ??= Object.assign(el(), { type: ['edit', 'visual', 'spoken'].includes(i) ? 'checkbox' : '' }), createElement: el, querySelectorAll: () => [] }
global.localStorage = { getItem: k => keep[k] ?? null, setItem: (k, v) => { keep[k] = v }, removeItem: k => { delete keep[k] } }
global.window = { cep: { util: { openURLInDefaultBrowser: u => console.log('OPEN ' + u) } },  __adobe_cep__: { getSystemPath: () => 'file://' + ext, evalScript: (s, done) => { let r; try { r = vm.runInContext(s, box) } catch (e) { r = 'EvalScript error. ' + e } setTimeout(() => done(r), 5) } } }
process.stdin.on('data', d => { const s = d.toString(); if (s.includes('lock')) els.edit.checked = false; if (s.includes('close')) project.activeSequence = null; if (s.includes('connect')) els.connect.onclick(); console.log('ok') })
require('../premiere/panel.js')
