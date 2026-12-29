/* The Kirinuki panel: search and place clips by hand, and carry out what an AI assistant or the web page asks, one thing at a time. */
(function () {
  'use strict'
  var VERSION = '3.0.0'
  var fs = require('fs'), os = require('os'), path = require('path'), web = { 'http:': require('http'), 'https:': require('https') }
  var root = decodeURIComponent(window.__adobe_cep__.getSystemPath('extension')).replace(/^file:\/\//, '').replace(/^\/([A-Za-z]:)/, '$1')
  var CHANGES = { place: 1, mark: 1 }, SAY = { status: 'Read the project', timeline: 'Read the timeline', frame: 'Captured the frame at the playhead', place: 'Placed clips', mark: 'Added markers' }
  var $ = function (id) { return document.getElementById(id) }
  var config = {}
  try { config = JSON.parse(fs.readFileSync(path.join(root, 'config.json'), 'utf8')) } catch (e) { /* installed by hand */ }
  var url = localStorage.getItem('url') || config.url || 'http://localhost:8765', key = localStorage.getItem('key') || config.key || ''

  function remember(id) {
    var e = $(id), box = e.type === 'checkbox', old = localStorage.getItem(id)
    if (old !== null) { if (box) e.checked = old !== 'off'; else e.value = old }
    e.addEventListener('change', function () { localStorage.setItem(id, box ? (e.checked ? 'on' : 'off') : e.value) })
  }
  ['edit', 'visual', 'spoken', 'mode', 'handles', 'format'].forEach(remember)

  function show(on, text) { $('state').className = on ? 'on' : 'off'; $('state').textContent = text }
  function note(text, bad) {
    var li = document.createElement('li'); li.textContent = new Date().toLocaleTimeString() + '  ' + text; if (bad) li.className = 'bad'
    $('done').insertBefore(li, $('done').firstChild); while ($('done').children.length > 50) $('done').removeChild($('done').lastChild)
  }
  function say(text, bad) { $('said').textContent = text; $('said').className = bad ? 'bad' : '' }

  // Node's own requests are used because they are not subject to the browser's cross-site rules, which the app enforces.
  // done(error, status, answer): the answer is parsed JSON, or a Buffer for anything else. With `file` it is written there.
  function call(method, where, body, done, file) {
    if (tls) return send(method, where, body, done, file)
    send(method, where, body, function (e, status, v) {
      if (!e || tls || !/^(UNABLE_TO_|SELF_SIGNED_|CERT_)/.test(e.code)) return done(e, status, v)
      trust(); send(method, where, body, done, file)
    }, file)
  }
  function send(method, where, body, done, file) {
    var at, data = body ? Buffer.from(JSON.stringify(body)) : null, over = false
    function end(e, status, value) { if (!over) { over = true; done(e, status, value) } }
    try { at = new URL(url + '/api' + where) } catch (e) { return end(new Error('Invalid server address')) }
    if (!web[at.protocol]) return end(new Error('The address must start with http:// or https://'))
    var head = { 'x-kirinuki': '1', host: at.host }
    if (key) head.authorization = 'Bearer ' + key
    if (data) { head['content-type'] = 'application/json'; head['content-length'] = data.length }
    var r = web[at.protocol].request({ hostname: at.hostname === 'localhost' ? '127.0.0.1' : at.hostname.replace(/^\[|\]$/g, ''),  // 'localhost' can mean an IPv6 address, where WSL does not answer
      port: at.port || undefined, path: at.pathname + at.search, method: method, headers: head, ca: tls && tls.length ? tls : undefined }, function (res) {
      res.on('error', end)
      if (file && res.statusCode === 200) {
        var out = fs.createWriteStream(file)
        out.on('error', end); out.on('finish', function () { end(null, 200) })
        return res.pipe(out)
      }
      var parts = []; res.on('data', function (d) { parts.push(d) })
      res.on('end', function () {
        var all = Buffer.concat(parts), v = all
        if (/json/.test(res.headers['content-type'] || '')) { try { v = JSON.parse(all.toString('utf8')) } catch (e) { v = null } }
        end(null, res.statusCode, v)
      })
    })
    r.on('error', end); r.setTimeout(file || /place|edit-files/.test(where) ? 600000 : 40000, function () { r.destroy(new Error('Kirinuki did not respond')) })
    if (data) r.write(data)
    r.end()
  }
  // Old versions of Node do not know the certificate authority most small servers use today, so it comes with the panel.
  var tls = null
  function trust() { try { tls = fs.readFileSync(path.join(root, 'roots.pem'), 'utf8').split(/(?=-----BEGIN)/) } catch (e) { tls = [] } }
  function why(e, status, v) { return e ? 'Cannot connect to Kirinuki (' + e.message + ')' : v && typeof v.detail === 'string' ? v.detail : 'Request failed (' + status + ')' }

  // ---- Premiere
  function ascii(s) { return s.replace(/[\u007f-\uffff]/g, function (c) { return '\\u' + ('0000' + c.charCodeAt(0).toString(16)).slice(-4) }) }
  function premiere(action, args, done) {
    window.__adobe_cep__.evalScript('kirinuki(' + ascii(JSON.stringify(action)) + ',' + ascii(JSON.stringify(args)) + ')', function (text) {
      var v; try { v = JSON.parse(text) } catch (e) { return done(false, 'Premiere could not run the command: ' + String(text).slice(0, 200)) }
      done(v.ok, v.result)
    })
  }
  function folders(f) {  // Node before 10.12 makes only one level at a time
    if (fs.existsSync(f)) return
    folders(path.dirname(f)); fs.mkdirSync(f)
  }
  // Files made on this computer are used where they are. From another computer they are downloaded, and kept, because the project uses them.
  function local(files, done) {
    var folder = path.join(process.env.KIRINUKI_CLIPS || path.join(os.homedir(), process.platform === 'darwin' ? 'Movies' : 'Videos', 'Kirinuki'))
    var i = -1
    ;(function next() {
      if (++i >= files.length) return done(null, files)
      var f = files[i], here = path.join(folder, path.basename(f.file || ''))
      if (f.path && fs.existsSync(f.path)) return next()
      if (!f.url || !/\.(mp4|mov)$/i.test(here)) return done('A clip has no file that can be fetched')
      if (fs.existsSync(here)) { f.path = here; return next() }
      try { folders(folder) } catch (e) { return done('The folder ' + folder + ' could not be created: ' + e.message) }
      say('Downloading clip ' + (i + 1) + ' of ' + files.length)
      call('GET', f.url, null, function (e, status, v) {
        if (e || status !== 200) { fs.unlink(here + '.part', function () {}); return done(why(e, status, v)) }
        fs.renameSync(here + '.part', here); f.path = here; next()
      }, here + '.part')
    })()
  }
  function place(args, done) {
    local(args.files, function (e) { if (e) return done(false, e); premiere('place', args, done) })
  }
  function frame(done) {  // Premiere writes the picture slightly after it answers, and some versions add the ending themselves
    var name = 'kirinuki-' + Date.now(), folder = os.tmpdir(), tries = 0
    premiere('frame', { path: folder, file: name + '.png' }, function (ok, result) {
      if (!ok) return done(false, result)
      ;(function look(last) {
        var f = fs.readdirSync(folder).filter(function (x) { return x.indexOf(name) === 0 })[0], size = f ? fs.statSync(path.join(folder, f)).size : 0
        if (size && size === last) {
          var png = fs.readFileSync(path.join(folder, f)).toString('base64'); fs.unlinkSync(path.join(folder, f))
          return done(true, { png: png })
        }
        if (++tries > 60) return done(false, 'Premiere did not save the frame')
        setTimeout(function () { look(size) }, 80)
      })(-1)
    })
  }
  function run(c, done) {
    if (CHANGES[c.action] && !$('edit').checked) return done(false, 'Changes are turned off in the Kirinuki panel.')
    if (c.action === 'place') return place(c.args, done)
    if (c.action === 'frame') return frame(done)
    premiere(c.action, c.args, done)
  }

  // ---- commands from AI assistants and the web page
  var wait = 0, turn = 0  // answer at once the first time, so the panel shows that it is connected
  function listen(mine) {
    if (mine !== turn) return
    call('GET', '/premiere/next?version=' + VERSION + '&wait=' + wait, null, function (e, status, c) {
      if (mine !== turn) return
      if (status === 401 && config.key && key !== config.key) { key = config.key; localStorage.removeItem('key'); return listen(mine) }  // newly installed
      if (status === 401 || status === 403) { key = ''; localStorage.removeItem('key'); return join('This installation of Premiere Pro is no longer connected. Reconnect it.') }
      if (e || status >= 400) {
        show(false, 'Kirinuki is not running'); wait = 0
        return setTimeout(function () { listen(mine) }, 3000)
      }
      show(true, 'Connected'); wait = 25
      if (status !== 200 || !c) return setTimeout(function () { listen(mine) }, 0)
      run(c, function (ok, result) {
        note(ok ? SAY[c.action] || c.action : (SAY[c.action] || c.action) + ' failed: ' + result, !ok)
        call('POST', '/premiere/done', { id: c.id, ok: ok, result: result === undefined ? null : result }, function () { listen(mine) })
      })
    })
  }

  // ---- linking
  function join(text) {
    turn++; show(false, 'Not connected'); $('main').hidden = true; $('join').hidden = false; $('code').hidden = true; $('connect').disabled = false
    $('url').value = url; $('joinText').textContent = text || 'Connect this installation of Premiere Pro to your Kirinuki account.'
  }
  function start() {
    turn++; wait = 0; $('join').hidden = true; $('main').hidden = false; $('who').textContent = 'Connected to ' + url
    listen(turn); bins()
  }
  $('connect').onclick = function () {
    url = $('url').value.trim().replace(/\/+$/, ''); if (!/^https?:/.test(url)) url = 'http://' + url
    key = ''; $('connect').disabled = true
    call('POST', '/link/start', { computer: os.hostname() }, function (e, status, v) {
      if (e || status !== 200) return join(why(e, status, v))
      var mine = turn, ends = Date.now() + v.minutes * 60000
      $('code').textContent = v.code; $('code').hidden = false
      $('joinText').textContent = 'Kirinuki opens in your browser. Verify that it shows this code, then confirm. If it does not open, go to ' + v.url
      try { window.cep.util.openURLInDefaultBrowser(v.url) } catch (x) { /* the address is on screen */ }
      ;(function ask() {
        if (mine !== turn) return
        if (Date.now() > ends) return join('The code has expired.')
        call('POST', '/link/poll', { secret: v.secret }, function (e2, s2, r) {
          if (mine !== turn) return
          if (s2 === 400) return join('The code has expired.')
          if (!e2 && s2 === 200 && r.ready) {
            key = r.key; localStorage.setItem('key', key); localStorage.setItem('url', url)
            return start()
          }
          setTimeout(ask, 1500)
        })
      })()
    })
  }
  $('leave').onclick = function () { key = ''; localStorage.removeItem('key'); config.key = ''; join('Disconnected. The key can also be revoked in Kirinuki, under Settings, Apps.') }

  // ---- searching and placing by hand
  var urls = []  // pictures on screen
  function clear() { urls.forEach(function (u) { URL.revokeObjectURL(u) }); urls = []; $('hits').textContent = '' }
  function picture(img, method, where, body) {
    call(method, where, body, function (e, status, data) {
      if (e || status !== 200 || !img.isConnected) return
      var u = URL.createObjectURL(new Blob([data])); urls.push(u); img.src = u
    })
  }
  function tidy(s) {  // release names carry tags in brackets that bury the title
    return s.replace(/\[[^\]]*\]|\((?:BD|WEB|1080p|720p)[^)]*\)/gi, ' ').replace(/\s+/g, ' ').trim() || s
  }
  function clock(t) { var m = Math.floor(t / 60), s = Math.floor(t % 60); return m + ':' + (s < 10 ? '0' : '') + s }
  function add(h, button) {
    var mode = $('mode').value
    button.disabled = true; say('Cutting')
    call('POST', '/edit-files', { picks: [{ video_id: h.video_id, start: h.start, end: h.end, label: tidy(h.name) }], handles: +$('handles').value, format: $('format').value }, function (e, status, files) {
      if (e || status !== 200) { button.disabled = false; return say(why(e, status, files), true) }
      place({ files: files, at: mode === 'bin' ? 'bin' : 'playhead', mode: mode === 'bin' ? 'empty' : mode, track: 0, gap: 0 }, function (ok, r) {
        button.disabled = false
        var text = !ok ? String(r) : r.placed.length ? 'Placed at ' + clock(r.placed[0].start) + ' on ' + r.track : 'Added to the Kirinuki bin in your project'
        say(text, !ok); note(text, !ok)
      })
    })
  }
  function card(h, at) {
    var li = document.createElement('li'), img = document.createElement('img'), text = document.createElement('div'), name = document.createElement('small'), acts = document.createElement('div')
    img.alt = ''; name.textContent = name.title = clock(h.start) + '  ' + (h.end - h.start).toFixed(1) + ' s  ' + tidy(h.name); acts.className = 'acts'
    var put = document.createElement('button'), look = document.createElement('button')
    put.textContent = 'Add'; put.className = 'main'; put.onclick = function () { add(h, put) }
    look.textContent = 'Look'; look.onclick = function () {
      li.classList.toggle('strip'); var on = li.classList.contains('strip'); look.textContent = on ? 'Less' : 'Look'
      if (on) picture(img, 'POST', '/strips', { rows: [{ video_id: h.video_id, start: h.start, end: Math.min(h.end, h.duration) }], frames: 5 })
      else picture(img, 'GET', '/videos/' + h.video_id + '/thumb?w=320&t=' + at.toFixed(2))
    }
    acts.appendChild(put); acts.appendChild(look); text.appendChild(name)
    if (h.lines && h.lines[0]) { var q = document.createElement('small'); q.textContent = q.title = h.lines[0].text; text.appendChild(q) }
    if (h.note) { var n = document.createElement('small'); n.textContent = n.title = h.note; text.appendChild(n) }
    text.appendChild(acts); li.appendChild(img); li.appendChild(text); $('hits').appendChild(li)
    picture(img, 'GET', '/videos/' + h.video_id + '/thumb?w=320&t=' + at.toFixed(2))
  }
  var latest = 0
  $('form').onsubmit = function (ev) {
    ev.preventDefault()
    var q = $('text').value.trim(), mine = ++latest, spoken = $('spoken').checked
    if (!q) return
    say('Searching')
    call('POST', '/search', { query: q, options: { limit: 24, visual: $('visual').checked, subtitles: spoken, speech: spoken } }, function (e, status, hits) {
      if (mine !== latest) return
      clear()
      if (e || status !== 200) return say(why(e, status, hits), true)
      say(hits.length ? hits.length + ' clips' : 'No results')
      hits.forEach(function (h) { card(h, h.time) })
    })
  }
  function bins() {
    call('GET', '/bins', null, function (e, status, all) {
      if (e || status !== 200) return
      var old = $('bin').value; $('bin').textContent = ''
      all.forEach(function (b) { var o = document.createElement('option'); o.value = b.id; o.textContent = b.name + ' (' + b.clips + ')'; $('bin').appendChild(o) })
      if (old) $('bin').value = old
      if (!$('bins').hidden) openBin()
    })
  }
  function openBin() {
    var mine = ++latest; clear()
    if (!$('bin').value) return say('No bins yet. Create one in the Kirinuki web interface.')
    call('GET', '/bins/' + $('bin').value, null, function (e, status, b) {
      if (mine !== latest) return
      if (e || status !== 200) return say(why(e, status, b), true)
      say(b.clips.length + ' clips'); b.clips.forEach(function (c) { card(c, c.time) })
    })
  }
  $('bin').onchange = openBin
  Array.prototype.forEach.call(document.querySelectorAll('nav button'), function (b) {
    b.onclick = function () {
      var tab = b.getAttribute('data-tab')
      Array.prototype.forEach.call(document.querySelectorAll('nav button'), function (x) { x.setAttribute('aria-pressed', String(x === b)) })
      $('find').hidden = tab !== 'find'; $('bins').hidden = tab !== 'bins'; $('log').hidden = tab !== 'log'; $('how').hidden = tab === 'log'
      if (tab !== 'log') { latest++; clear(); say('') }
      if (tab === 'bins') bins()
    }
  })

  if (key) start(); else join()
})()
