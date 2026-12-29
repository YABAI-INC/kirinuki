/* Runs inside Premiere, 2018 (12.0) and later. ExtendScript is a 1999 JavaScript: no JSON, no let, no array helpers.
   It also reads a ? b : c ? d : e from the left, so a second choice always needs its own brackets.
   Commands that older versions lack are looked for before they are used. */
var kirinuki = (function () {
    var TICKS = 254016000000;

    function quote(s) {
        return '"' + String(s).replace(/[\\"\u0000-\u001f\u007f-\uffff]/g, function (c) {
            var h = c.charCodeAt(0).toString(16);
            while (h.length < 4) { h = '0' + h; }
            return '\\u' + h;
        }) + '"';
    }
    function json(v) {
        var i, out = [];
        if (v === null || v === undefined) { return 'null'; }
        if (typeof v === 'number') { return isFinite(v) ? String(v) : 'null'; }
        if (typeof v === 'boolean') { return String(v); }
        if (v instanceof Array) {
            for (i = 0; i < v.length; i++) { out.push(json(v[i])); }
            return '[' + out.join(',') + ']';
        }
        if (typeof v === 'object') {
            for (i in v) { if (v.hasOwnProperty(i)) { out.push(quote(i) + ':' + json(v[i])); } }
            return '{' + out.join(',') + '}';
        }
        return quote(v);
    }
    function sequence() {
        var s = app.project ? app.project.activeSequence : null;
        if (!s) { throw new Error('No sequence is open'); }
        return s;
    }
    function time(seconds) { var t = new Time(); t.seconds = seconds; return t; }
    function same(a, b) { return String(a).replace(/\\/g, '/').toLowerCase() === String(b).replace(/\\/g, '/').toLowerCase(); }
    function item(c, track) {
        return { track: track, name: c.name, start: c.start.seconds, end: c.end.seconds, on: !c.disabled };
    }

    function selected(s) {
        var out = [], all = [s.videoTracks, s.audioTracks], n, i, k, c;
        if (s.getSelection) { return s.getSelection() || []; }
        for (n = 0; n < 2; n++) {  // before 13.0
            for (i = 0; i < all[n].numTracks; i++) {
                for (k = 0; k < all[n][i].clips.numItems; k++) { c = all[n][i].clips[k]; if (c.isSelected && c.isSelected()) { out.push(c); } }
            }
        }
        return out;
    }

    var act = {};

    act.status = function () {
        var s = app.project.activeSequence, out = { project: app.project.name, sequence: null }, i, sel, chosen = [];
        if (!s) { return out; }
        sel = selected(s);
        for (i = 0; i < sel.length; i++) { chosen.push({ name: sel[i].name, start: sel[i].start.seconds, end: sel[i].end.seconds }); }
        out.sequence = { name: s.name, end: Number(s.end) / TICKS, fps: TICKS / Number(s.timebase), playhead: s.getPlayerPosition().seconds,
            width: s.frameSizeHorizontal, height: s.frameSizeVertical, video_tracks: s.videoTracks.numTracks, audio_tracks: s.audioTracks.numTracks,
            selected: chosen };
        return out;
    };

    act.timeline = function (a) {
        var s = sequence(), out = [];
        function read(tracks, letter) {
            var i, k, c;
            for (i = 0; i < tracks.numTracks; i++) {
                for (k = 0; k < tracks[i].clips.numItems; k++) {
                    c = tracks[i].clips[k];
                    if (c.end.seconds > a.start && c.start.seconds < a.end) { out.push(item(c, letter + (i + 1))); }
                }
            }
        }
        read(s.videoTracks, 'V');
        if (a.audio) { read(s.audioTracks, 'A'); }
        return { clips: out };
    };

    act.frame = function (a) {
        var s, gap = /\\/.test(a.path) ? '\\' : '/';
        sequence();
        app.enableQE();
        s = qe.project.getActiveSequence();
        s.exportFramePNG(s.CTI.timecode, a.path + gap + a.file.replace(/\.png$/, ''));
        return true;
    };

    function bin() {
        var r = app.project.rootItem, i;
        for (i = 0; i < r.children.numItems; i++) {
            if (r.children[i].type === ProjectItemType.BIN && r.children[i].name === 'Kirinuki') { return r.children[i]; }
        }
        return r.createBin('Kirinuki');
    }
    function inBin(b, path) {
        var i;
        for (i = 0; i < b.children.numItems; i++) {
            if (b.children[i].type === ProjectItemType.CLIP && same(b.children[i].getMediaPath(), path)) { return b.children[i]; }
        }
        return null;
    }
    function free(track, a, b) {
        var k, c;
        if (track.isLocked && track.isLocked()) { return false; }
        for (k = 0; k < track.clips.numItems; k++) {
            c = track.clips[k];
            if (c.end.seconds > a + 0.001 && c.start.seconds < b - 0.001) { return false; }
        }
        return true;
    }
    function pair(s, a, b) {  // the lowest number whose video and audio track are both free
        for (var i = 0; i < Math.min(s.videoTracks.numTracks, s.audioTracks.numTracks); i++) {
            if (free(s.videoTracks[i], a, b) && free(s.audioTracks[i], a, b)) { return i; }
        }
        return -1;
    }
    function sounds(s, skip) {  // where everything is on the audio tracks, except on one of them
        var out = [], i, k, c;
        for (i = 0; i < s.audioTracks.numTracks; i++) {
            for (k = 0; i !== skip && k < s.audioTracks[i].clips.numItems; k++) {
                c = s.audioTracks[i].clips[k];
                out.push(i + ' ' + c.start.seconds.toFixed(3) + ' ' + c.end.seconds.toFixed(3));
            }
        }
        return out.join();
    }
    function lowest(tracks, a, b) {
        for (var i = 0; i < tracks.numTracks; i++) { if (free(tracks[i], a, b)) { return i; } }
        return -1;
    }

    act.place = function (a) {
        var b = bin(), need = [], items = [], i, s, at, v, d, total = 0, placed = [], created = null, c, k, whole, before;
        for (i = 0; i < a.files.length; i++) { if (!inBin(b, a.files[i].path)) { need.push(a.files[i].path); } }
        if (need.length) { app.project.importFiles(need, true, b, false); }
        for (i = 0; i < a.files.length; i++) {
            c = inBin(b, a.files[i].path) || inBin(app.project.rootItem, a.files[i].path);
            if (!c) { throw new Error('Premiere could not import ' + a.files[i].path); }
            items.push(c);
            total += a.files[i].out - a.files[i]['in'] + (i ? a.gap : 0);
        }
        if (a.at === 'bin') {
            for (i = 0; i < items.length; i++) { items[i].setInPoint(a.files[i]['in'], 4); items[i].setOutPoint(a.files[i].out, 4); }
            return { placed: [] };
        }
        s = app.project.activeSequence;
        if (!s && !app.project.createNewSequenceFromClips) {  // before 14.0.2
            throw new Error('This version of Premiere cannot create a sequence automatically. The clips are in the Kirinuki bin. Open or make a sequence, then try again.');
        }
        if (!s) {
            // Premiere copies the new sequence's settings from the clip it is made from, then the clip is taken out again.
            s = app.project.createNewSequenceFromClips('Kirinuki selects', [items[0]], b);
            s = app.project.activeSequence || s;
            if (!s) { throw new Error('Premiere could not create a sequence. Open one and try again.'); }
            for (i = s.videoTracks.numTracks - 1; i >= 0; i--) { while (s.videoTracks[i].clips.numItems) { s.videoTracks[i].clips[0].remove(false, false); } }
            for (i = s.audioTracks.numTracks - 1; i >= 0; i--) { while (s.audioTracks[i].clips.numItems) { s.audioTracks[i].clips[0].remove(false, false); } }
            created = s.name;
            at = 0;
        } else {
            at = a.at === 'playhead' ? s.getPlayerPosition().seconds : (a.at === 'end' ? Number(s.end) / TICKS : Number(a.at));
        }
        if (a.track > s.videoTracks.numTracks) { throw new Error('The sequence has only ' + s.videoTracks.numTracks + ' video tracks'); }
        // Older versions place a clip by its video track only, and the sound goes to the audio track with the same number.
        whole = !!(s.insertClip && s.overwriteClip);
        if (a.mode === 'empty' && !whole) {
            v = a.track - 1;
            if (!a.track) {
                v = pair(s, at, at + total);
            } else if (a.track > s.audioTracks.numTracks || !free(s.videoTracks[v], at, at + total) || !free(s.audioTracks[v], at, at + total)) {
                v = -1;
            }
            d = v;
            if (v < 0) { throw new Error('No free pair of tracks, such as V2 and A2, from ' + at.toFixed(2) + ' to ' + (at + total).toFixed(2) + ' seconds. Add a track to both, or choose another time.'); }
        } else if (a.mode === 'empty') {
            v = a.track ? (free(s.videoTracks[a.track - 1], at, at + total) ? a.track - 1 : -1) : lowest(s.videoTracks, at, at + total);
            d = lowest(s.audioTracks, at, at + total);
            if (v < 0) { throw new Error('No free video track from ' + at.toFixed(2) + ' to ' + (at + total).toFixed(2) + ' seconds. Add a track, or choose another time.'); }
            if (d < 0) { throw new Error('No free audio track from ' + at.toFixed(2) + ' to ' + (at + total).toFixed(2) + ' seconds. Add a track, or choose another time.'); }
        } else {
            v = a.track ? a.track - 1 : 0;
            d = Math.min(v, s.audioTracks.numTracks - 1);
        }
        for (i = 0; i < items.length; i++) {
            items[i].setInPoint(a.files[i]['in'], 4);
            items[i].setOutPoint(a.files[i].out, 4);
            if (whole) {
                if (a.mode === 'insert') { s.insertClip(items[i], time(at), v, d); } else { s.overwriteClip(items[i], time(at), v, d); }
            } else {
                before = a.mode === 'empty' ? sounds(s, d) : '';
                if (a.mode === 'insert') { s.videoTracks[v].insertClip(items[i], at); } else { s.videoTracks[v].overwriteClip(items[i], at); }
                if (a.mode === 'empty' && sounds(s, d) !== before) {
                    throw new Error('Premiere placed the audio on a track other than A' + (d + 1) + '. Press Ctrl+Z (Cmd+Z) if it replaced something.');
                }
            }
            c = null;
            for (k = 0; k < s.videoTracks[v].clips.numItems; k++) {
                if (Math.abs(s.videoTracks[v].clips[k].start.seconds - at) < 0.1) { c = s.videoTracks[v].clips[k]; }
            }
            if (!c) { throw new Error('Premiere did not place ' + a.files[i].name + (placed.length ? ', after placing ' + placed.length + ' others' : '')); }
            placed.push({ start: c.start.seconds, end: c.end.seconds });
            at = c.end.seconds + a.gap;
        }
        return { placed: placed, track: 'V' + (v + 1) + ' and A' + (d + 1), created: created };
    };

    act.mark = function (a) {
        var s = sequence(), i, m;
        for (i = 0; i < a.markers.length; i++) {
            m = s.markers.createMarker(Number(a.markers[i].time));
            m.name = String(a.markers[i].name || '');
            m.comments = String(a.markers[i].note || '');
        }
        if (a.playhead >= 0) { s.setPlayerPosition(String(Math.round(a.playhead * TICKS))); }
        return { added: a.markers.length };
    };

    return function (name, args) {
        try {
            if (!app.project) { throw new Error('No project is open'); }
            return json({ ok: true, result: act[name](args) });
        } catch (e) {
            return json({ ok: false, result: String(e.message || e) });
        }
    };
})();
