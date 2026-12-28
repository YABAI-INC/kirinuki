"""A cut as a file that editing programs open as a finished timeline.

xml      Final Cut Pro 7 XML: Premiere Pro (File > Import), DaVinci Resolve (File > Import > Timeline)
fcpxml   Final Cut Pro (File > Import > XML), DaVinci Resolve
aaf, ale Avid Media Composer: the timeline, and a list of the clips
edl      CMX 3600, which nearly everything reads: one track, names of at most eight letters
otio     OpenTimelineIO: DaVinci Resolve, Premiere Pro 25.2 and later, and many tools
csv      a list for people

All take `made`: dicts of path, name, in, out (seconds in the file), fps, width, height, and if known length (of the file), audio (whether
it has sound) and note. The first clip decides the frame rate and size. A path that is only a file name is looked for by the program that
opens the file."""
import csv
import io
import json
from fractions import Fraction
from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr


def _rate(fps):
    return f"<rate><timebase>{round(fps)}</timebase><ntsc>{'TRUE' if abs(fps - round(fps)) > 0.005 else 'FALSE'}</ntsc></rate>"


def _url(path, host=""):
    p = path.replace("\\", "/")
    return ("file://" + host + "/" if "/" in p else "") + quote(p.lstrip("/"), safe="/")


def _exact(fps):
    from .clips import frame_rate
    return frame_rate(fps)


def write(name, made):
    fps, at, video, audio = made[0]["fps"], 0, [], [[], []]
    for n, m in enumerate(made, 1):
        a, b, own, room = round(m["in"] * m["fps"]), round(m["out"] * m["fps"]), _rate(m["fps"]), round((m["out"] - m["in"]) * fps)
        if b <= a or room < 1:
            continue
        p = m["path"].replace("\\", "/")
        url = _url(p, "localhost")
        length = f"<duration>{max(b, round(m.get('length', 0) * m['fps']))}</duration>"
        full = (f'<file id="f{n}"><name>{escape(p.rsplit("/", 1)[-1])}</name><pathurl>{escape(url)}</pathurl>{own}{length}'
                f"<timecode>{own}<string>00:00:00:00</string><frame>0</frame><displayformat>NDF</displayformat></timecode><media><video>"
                f"<samplecharacteristics>{own}<width>{m['width']}</width><height>{m['height']}</height></samplecharacteristics></video>"
                "<audio><samplecharacteristics><depth>16</depth><samplerate>48000</samplerate></samplecharacteristics><channelcount>2</channelcount></audio></media></file>")
        links = "".join(f"<link><linkclipref>{k}{n}</linkclipref><mediatype>{t}</mediatype><trackindex>{i}</trackindex>"
                        f"<clipindex>{n}</clipindex></link>" for k, t, i in (("v", "video", 1), ("a", "audio", 1), ("b", "audio", 2)))
        for where, k, ch in ((video, "v", 0), (audio[0], "a", 1), (audio[1], "b", 2)):
            source = f"<sourcetrack><mediatype>audio</mediatype><trackindex>{ch}</trackindex></sourcetrack>" if ch else ""
            file = full if k == "v" else f'<file id="f{n}"/>'
            where.append(f'<clipitem id="{k}{n}"><name>{escape(m["name"])}</name>{length}{own}<start>{at}</start><end>{at + room}</end>'
                         f"<in>{a}</in><out>{b}</out>{file}{source}{links}</clipitem>")
        at += room
    size = f"<width>{made[0]['width']}</width><height>{made[0]['height']}</height>"
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4"><sequence id="s1"><name>{escape(name)}</name>'
            f"<duration>{at}</duration>{_rate(fps)}<timecode>{_rate(fps)}<string>00:00:00:00</string><frame>0</frame><displayformat>NDF</displayformat></timecode>"
            f"<media><video><format><samplecharacteristics>{_rate(fps)}{size}<pixelaspectratio>square</pixelaspectratio></samplecharacteristics></format>"
            f"<track>{''.join(video)}</track></video><audio>{''.join(f'<track>{chr(10).join(t)}</track>' for t in audio)}</audio>"
            f"</media></sequence></xmeml>\n")


def fcpxml(name, made, library=""):
    """`library`: the folder a new library goes in, if the clips should not be added to one that is open."""
    first, at, resources, clips = _exact(made[0]["fps"]), Fraction(0), [], []
    formats, assets = {}, {}

    def time(t):
        t = Fraction(t)
        return f"{t.numerator}s" if t.denominator == 1 else f"{t.numerator}/{t.denominator}s"

    def format(fps, w, h):
        if (fps, w, h) not in formats:
            formats[fps, w, h] = f"r{len(resources) + 1}"
            resources.append(f'<format id="{formats[fps, w, h]}" frameDuration="{time(1 / fps)}" width="{w}" height="{h}"/>')
        return formats[fps, w, h]
    main = format(first, made[0]["width"], made[0]["height"])
    for m in made:
        fps = _exact(m["fps"])
        a, b, room = round(m["in"] * fps), round(m["out"] * fps), round(Fraction(m["out"] - m["in"]) * first)
        if b <= a or room < 1:
            continue
        if m["path"] not in assets:
            kind = format(fps, m["width"], m["height"])
            assets[m["path"]] = f"r{len(resources) + 1}"
            sound = ' hasAudio="1" audioSources="1" audioChannels="2" audioRate="48000"' if m.get("audio", True) else ""
            file = m["path"].replace("\\", "/").rsplit("/", 1)[-1]
            resources.append(f'<asset id="{assets[m["path"]]}" name={quoteattr(file.rsplit(".", 1)[0])} start="0s" duration="{time(max(b, int(m.get("length", 0) * fps)) / fps)}" '
                             f'hasVideo="1" format="{kind}"{sound}><media-rep kind="original-media" src={quoteattr(_url(m["path"]) if "/" in m["path"].replace(chr(92), "/") else "./" + quote(file))}/></asset>')
        note = f"<note>{escape(m['note'])}</note>" if m.get("note") else ""
        clips.append(f'<asset-clip ref="{assets[m["path"]]}" name={quoteattr(m["name"])} offset="{time(at)}" start="{time(a / fps)}" duration="{time(room / first)}" tcFormat="NDF">{note}</asset-clip>')
        at += room / first
    options = [("copy assets", "0"), ("suppress warnings", "1"), *([("library location", _url(library) + "/")] if library else [])]
    options = "".join(f"<option key={quoteattr(k)} value={quoteattr(v)}/>" for k, v in options)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="1.9"><import-options>{options}</import-options><resources>{chr(10).join(resources)}</resources>'
            f'<library><event name="Kirinuki"><project name={quoteattr(name)}><sequence format="{main}" duration="{time(at)}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">'
            f"<spine>{chr(10).join(clips)}</spine></sequence></project></event></library></fcpxml>\n")


def _code(frame, fps):
    n = round(fps)
    return f"{frame // (3600 * n):02d}:{frame // (60 * n) % 60:02d}:{frame // n % 60:02d}:{frame % n:02d}"


def _plain(s):
    return " ".join(str(s).split())


def edl(name, made):
    fps, at, out = made[0]["fps"], 0, [f"TITLE: {_plain(name)[:70]}", "FCM: NON-DROP FRAME", ""]
    for n, m in enumerate(made[:999], 1):
        a, room = round(m["in"] * fps), round((m["out"] - m["in"]) * fps)  # counted in the rate of the list, as this format knows only one
        if room < 1:
            continue
        begin = 3600 * round(fps) + at
        out += [f"{n:03d}  AX       {'AA/V' if m.get('audio', True) else 'V   '}  C        {_code(a, fps)} {_code(a + room, fps)} {_code(begin, fps)} {_code(begin + room, fps)}",
                f"* FROM CLIP NAME: {_plain(m['path'].replace(chr(92), '/').rsplit('/', 1)[-1])}"] + ([f"* COMMENT: {_plain(m['note'])}"] if m.get("note") else []) + [""]
        at += room
    return "\r\n".join(out)


def otio(name, made):
    fps = float(_exact(made[0]["fps"]))

    def time(seconds, rate):
        return {"OTIO_SCHEMA": "RationalTime.1", "rate": rate, "value": float(round(seconds * rate))}

    def track(kind):
        out = []
        for m in made:
            rate = float(_exact(m["fps"]))
            span = lambda a, b: {"OTIO_SCHEMA": "TimeRange.1", "start_time": time(a, rate), "duration": time(b - a, rate)}  # noqa: E731
            media = {"OTIO_SCHEMA": "ExternalReference.1", "metadata": {}, "name": "", "available_range": span(0, max(m["out"], m.get("length", 0))),
                     "target_url": _url(m["path"])}
            out.append({"OTIO_SCHEMA": "Clip.2", "metadata": {}, "name": m["name"], "source_range": span(m["in"], m["out"]), "effects": [], "markers": [], "enabled": True,
                        "media_references": {"DEFAULT_MEDIA": media}, "active_media_reference_key": "DEFAULT_MEDIA"})
        return {"OTIO_SCHEMA": "Track.1", "metadata": {}, "name": kind[0] + "1", "source_range": None, "effects": [], "markers": [], "enabled": True, "children": out, "kind": kind}
    return json.dumps({"OTIO_SCHEMA": "Timeline.1", "metadata": {}, "name": name, "global_start_time": time(0, fps), "tracks": {
        "OTIO_SCHEMA": "Stack.1", "metadata": {}, "name": "tracks", "source_range": None, "effects": [], "markers": [], "enabled": True,
        "children": [track("Video"), track("Audio")]}}, indent=1)


def ale(name, made):
    """Avid's list of clips. `Source File` is what Media Composer matches with files that were linked."""
    fps = made[0]["fps"]
    rate = f"{fps:.3f}".rstrip("0").rstrip(".") if abs(fps - round(fps)) > .005 else str(round(fps))
    columns = ("Name", "Tracks", "Start", "End", "FPS", "Source File", "Source Path", "Comments")
    lines = [(m["name"], "VA1A2" if m.get("audio", True) else "V", _code(round(m["in"] * m["fps"]), m["fps"]), _code(round(m["out"] * m["fps"]), m["fps"]),
              rate, m["path"].replace("\\", "/").rsplit("/", 1)[-1], m["path"], m.get("note", "")) for m in made]
    size = "1080" if made[0]["height"] == 1080 else "720" if made[0]["height"] == 720 else "CUSTOM"
    return "\r\n".join(["Heading", "FIELD_DELIM\tTABS", f"VIDEO_FORMAT\t{size}", "AUDIO_FORMAT\t48khz", f"FPS\t{rate}", "", "Column", "\t".join(columns), "",
                         "Data", *("\t".join(_plain(x) for x in line) for line in lines), ""])


def table(name, made):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["number", "name", "file", "in", "out", "seconds", "note"])
    # a leading = + - @ would be run as a formula by spreadsheet programs
    safe = lambda s: "'" + s if s[:1] in ("=", "+", "-", "@", "\t") else s  # noqa: E731
    w.writerows([n, safe(m["name"]), safe(m["path"]), round(m["in"], 3), round(m["out"], 3), round(m["out"] - m["in"], 3), safe(m.get("note", ""))] for n, m in enumerate(made, 1))
    return "\ufeff" + out.getvalue()


def aaf(name, made, file, local):
    """Writes `file`. The clips have to exist: `local` gives for each the path on this computer, as Media Composer wants to know what is in them."""
    import aaf2
    import subprocess
    from aaf2 import ama
    from .media import SAFE
    fps = _exact(made[0]["fps"])
    with aaf2.open(str(file), "w") as f:
        known, pictures, sounds, length = {}, [], ([], []), 0
        for m, here in zip(made, local):
            if m["path"] not in known:
                r = subprocess.run(["ffprobe", "-v", "error", *SAFE, "-show_streams", "-show_format", "-of", "json", str(here)], capture_output=True, text=True, timeout=60)
                info = json.loads(r.stdout)
                info["streams"] = [s for s in info["streams"] if s["codec_type"] in ("video", "audio") and not s.get("disposition", {}).get("attached_pic")]
                info["format"]["format_long_name"] = "QuickTime / MOV"  # the only kind the library takes, and it writes nothing that is special to it
                for s in info["streams"]:  # other containers leave these out, or count in units of their own
                    long = float(s.get("duration") or info["format"]["duration"])
                    if s["codec_type"] == "video":
                        rate = _exact(m["fps"])
                        s.update(avg_frame_rate=f"{rate.numerator}/{rate.denominator}", nb_frames=round(long * rate))
                    else:
                        s.update(duration_ts=round(long * int(s["sample_rate"])), bit_rate=s.get("bit_rate") or 0)
                master, source, _ = ama.create_media_link(f, str(here), info)
                for mob in (master, source):
                    mob.name = m["path"].replace("\\", "/").rsplit("/", 1)[-1]
                for place in source.descriptor.locator if "Locator" in source.descriptor else ():
                    place["URLString"].value = _url(m["path"])
                known[m["path"]] = master
            master = known[m["path"]]
            room, k = round(Fraction(m["out"] - m["in"]) * fps), 0
            if room < 1:
                continue
            for slot in list(master.slots):
                kind = slot.segment.media_kind
                rate = Fraction(slot.edit_rate.numerator, slot.edit_rate.denominator)
                if kind == "Picture":
                    pictures.append(master.create_source_clip(slot.slot_id, start=round(m["in"] * fps), length=room))
                elif kind == "Sound" and k < 2:
                    rate = sounds[k][0][1] if sounds[k] else rate  # everything in a track is counted in the track's own rate
                    c = master.create_source_clip(slot.slot_id, start=round(m["in"] * rate), length=round(room / fps * rate))
                    sounds[k].append((c, rate))
                    k += 1
            length += room
        comp = f.create.CompositionMob(name)
        comp.usage = "Usage_TopLevel"
        f.content.mobs.append(comp)
        rate = f"{fps.numerator}/{fps.denominator}"
        code = comp.create_timeline_slot(rate)
        code.segment = f.create.Sequence(media_kind="Timecode")
        tc = f.create.Timecode(round(fps), drop=False)
        tc.start, tc.length = 3600 * round(fps), length
        code.segment.components.append(tc)
        code.segment.length = length
        for kind, clips, each in [("picture", pictures, rate), *(("sound", [c for c, _ in s], str(s[0][1])) for s in sounds if s)]:
            slot = comp.create_timeline_slot(each)
            slot.segment = f.create.Sequence(media_kind=kind)
            for c in clips:
                slot.segment.components.append(c)
            slot.segment.length = sum(c.length for c in clips)


WRITE = dict(xml=write, fcpxml=fcpxml, edl=edl, otio=otio, ale=ale, csv=table)  # and aaf, which needs the files
