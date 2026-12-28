// Opens the real panel in the browser and Node versions of older Premieres, using NW.js, which was released with the same ones:
//   node tests/old_engines.js NW_FOLDER [picture.png]
// CEP 8 (Premiere 2018): NW.js 0.21.3.  CEP 9 (2019, 2020): 0.25.4.  CEP 10 (14.4): 0.38.4.  CEP 11 (15.4 to 24): 0.51.2.  From https://dl.nwjs.io
const fs = require('fs'), http = require('http'), os = require('os'), path = require('path'), { spawn } = require('child_process')
const [, , nw, shot = ''] = process.argv, root = path.join(__dirname, '..'), PORT = +(process.env.PORT || 18800)
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'kirinuki-engine-')), clips = path.join(dir, 'made', 'here')
fs.cpSync(path.join(root, 'premiere'), path.join(dir, 'panel'), { recursive: true })
fs.writeFileSync(path.join(dir, 'panel', 'config.json'), JSON.stringify({ url: `http://localhost:${PORT}` }))

// a small Kirinuki
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAABAAAAAJCAIAAAC0SDtlAAAAFElEQVR4nGM4U2dGEmIY1TDENAAADEHsMNMPTnMAAAAASUVORK5CYII=', 'base64')
const hit = i => ({ video_id: i, name: `[Group] A film with a rather long title ${i} (BD 1080p)`, start: 61, end: 64.5, time: 62, duration: 90, lines: i % 2 ? [{ text: 'Open the window please, it is far too warm in here' }] : [] })
const answers = { '/link/start': { code: 'BCDF-GHJK', secret: 's', url: 'http://x/#/link/BCDFGHJK', minutes: 15 }, '/link/poll': { ready: true, key: 'k', name: 'x' }, '/bins': [{ id: 1, name: 'Opening', clips: 2 }],
  '/bins/1': { clips: [hit(1), hit(2)] }, '/search': [1, 2, 3, 4, 5].map(hit), '/edit-files': [{ file: 'one.mp4', path: null, url: '/files/one', in: 1, out: 4.5, name: 'one' }] }
let sent = [{ id: 1, action: 'status', args: {} }], done = [], finish
http.createServer((q, a) => {
  let body = ''; q.on('data', d => { body += d }); q.on('end', () => {
    const at = new URL(q.url, 'http://x').pathname.replace('/api', '')
    if (at === '/report') { a.end(); return finish(JSON.parse(body)) }
    if (at === '/premiere/done') { done.push(JSON.parse(body)); return a.end('null') }
    if (at === '/premiere/next') { const c = sent.shift(); if (c) { a.setHeader('content-type', 'application/json'); return a.end(JSON.stringify(c)) } return setTimeout(() => { a.statusCode = 204; a.end() }, 500) }
    if (/thumb|strips/.test(at)) { a.setHeader('content-type', 'image/png'); return a.end(png) }
    if (at === '/files/one') return a.end('film')
    a.setHeader('content-type', 'application/json'); a.end(JSON.stringify(answers[at] ?? null))
  })
}).listen(PORT, '127.0.0.1')

// the panel's surroundings, and a person using it
fs.writeFileSync(path.join(dir, 'panel', 'package.json'), JSON.stringify({ name: 'k' + PORT, main: 'index.html', inject_js_start: 'before.js', inject_js_end: 'after.js', window: { width: 380, height: 640 }, 'chromium-args': '--no-sandbox --disable-gpu' }))
fs.writeFileSync(path.join(dir, 'panel', 'before.js'), `window.errors = []; window.onerror = function (m, f, l) { errors.push(m + ' ' + l) }
window.cep = { util: { openURLInDefaultBrowser: function () {} } }
window.__adobe_cep__ = { getSystemPath: function () { return 'file://${path.join(dir, 'panel')}' }, evalScript: function (s, done) { var x = new XMLHttpRequest(); x.open('POST', 'http://127.0.0.1:${PORT + 1}'); x.onload = function () { done(x.responseText) }; x.send(s) } }`)
fs.writeFileSync(path.join(dir, 'panel', 'after.js'), `(function () {
  var $ = function (i) { return document.getElementById(i) }, out = { chrome: process.versions.chromium || navigator.userAgent.match(/Chrome.([0-9.]+)/)[1], node: process.versions.node, seen: {} }
  function until(name, f, then, n) { if (f()) { out.seen[name] = true; then() } else if (n > 60) { out.seen[name] = $('said').textContent + '|' + $('joinText').textContent; end() } else setTimeout(function () { until(name, f, then, (n || 0) + 1) }, 100) }
  function report() { out.errors = errors; var x = new XMLHttpRequest(); x.open('POST', 'http://127.0.0.1:${PORT}/api/report'); x.send(JSON.stringify(out)) }
  function end() {
    out.wide = [].filter.call(document.querySelectorAll('body *'), function (e) { return e.getBoundingClientRect().right > innerWidth + 1 }).map(function (e) { return e.tagName + ' ' + e.className })
    var c = $('hits').children; out.columns = c.length > 1 && c[0].offsetTop === c[1].offsetTop; out.picture = c.length ? c[0].firstChild.offsetHeight : 0
    out.square = [].every.call(document.querySelectorAll('body *'), function (e) { return getComputedStyle(e).borderTopLeftRadius === '0px' })
    var shot = ${JSON.stringify(shot && path.resolve(shot))}
    if (!shot) return report()
    nw.Window.get().capturePage(function (b) { require('fs').writeFileSync(shot, b); report() }, { format: 'png', datatype: 'buffer' })
  }
  $('connect').onclick()
  until('linked', function () { return $('state').textContent === 'Connected' }, function () {
    $('text').value = 'snow'; $('form').onsubmit({ preventDefault: function () {} })
    until('found with pictures', function () { return document.querySelectorAll('#hits img[src]').length === 5 }, function () {
      document.querySelector('#hits .main').onclick()
      until('placed', function () { return /^Placed at 0:10 on V1/.test($('said').textContent) }, function () {
        document.querySelector('[data-tab=bins]').onclick()
        until('bin opened', function () { return document.querySelectorAll('#hits img[src]').length === 2 }, function () {
          document.querySelector('[data-tab=find]').onclick(); $('form').onsubmit({ preventDefault: function () {} })
          until('found again', function () { return document.querySelectorAll('#hits img[src]').length === 5 }, function () { setTimeout(end, 200) })
        })
      })
    })
  })
})()`)
const env = { ...process.env, KIRINUKI_CLIPS: clips }
const host = spawn(process.execPath, [path.join(__dirname, 'fake_premiere.js'), 'x', 'x'], { env: { ...env, SERVE: PORT + 1, PREMIERE: process.env.PREMIERE || '12' }, stdio: 'inherit' })
const app = spawn(path.join(nw, 'nw'), ['--user-data-dir=' + path.join(dir, 'data'), path.join(dir, 'panel')], { env, stdio: process.env.LOUD ? 'inherit' : 'ignore' })
const stop = (code, why) => { app.kill(); host.kill(); setTimeout(() => { fs.rmSync(dir, { recursive: true, force: true, maxRetries: 5 }); process.exit(code) }, 500); if (why) console.log(why) }
const late = setTimeout(() => stop(1, 'The panel did not finish in 30 s'), 30000)
finish = r => {
  clearTimeout(late)
  r.file = fs.existsSync(path.join(clips, 'one.mp4')); r.status = done[0]?.ok && done[0].result.sequence.selected.length === 1
  const good = r.file && r.status && r.square && r.columns && !r.wide.length && !r.errors.length && Object.values(r.seen).every(x => x === true)
  console.log(good ? 'OK' : 'FAILED', JSON.stringify(r)); stop(good ? 0 : 1)
}
