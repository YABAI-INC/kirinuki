import json
import re
import subprocess

import numpy as np
import pytest

from kirinuki import clips, faces, gops, hw, library, media, quant, search, text
from kirinuki.shots import ShotSampler


def test_pack_preserves_similarity():
    r = np.random.default_rng(1)
    x = r.standard_normal((300, 1152)) * r.gamma(1, 1, 1152)  # uneven dimensions, like real embeddings
    x /= np.linalg.norm(x, axis=1, keepdims=True)
    got = quant.unpack(quant.pack(x))
    assert quant.pack(x).shape == (300, 576)
    assert np.abs(got @ got.T - x @ x.T).max() < 0.03


def test_search_scores_are_exact():
    x = np.random.default_rng(2).standard_normal((50, 1152)).astype(np.float32)
    c = quant.pack(x / np.linalg.norm(x, axis=1, keepdims=True))
    q = quant.unpack(c[:3])
    got = np.stack([quant.scores(x, quant.expand(c, chunk=7), chunk=5) for x in q])
    assert np.allclose(got, q @ quant.unpack(c).T, atol=1e-5)


def _shots(levels, fps=24, **k):
    s, out = ShotSampler(**k), []
    for i, v in enumerate(levels):
        out += s.push(i / fps, np.full(8, v, np.float32), i)
    return out + list(s.finish())


def test_cuts_are_found_and_frames_stay_in_their_shot():
    out = _shots([10] * 48 + [90] * 48 + [30] * 48)
    assert [round(o[0], 2) for o in out] == [0, 2, 4]
    for a, b, fr in out:
        assert fr and all(a <= t < b for t, _ in fr)


def test_steady_motion_is_not_cut():
    assert len(_shots(np.arange(200) * 12.0)) == 1


def test_long_shots_split_and_cover_everything():
    out = _shots([5] * 24 * 50)
    assert all(b - a <= 17.5 for a, b, _ in out)
    assert all(x[1] == y[0] for x, y in zip(out, out[1:]))
    assert out[-1][1] == pytest.approx(50, abs=0.1)


def test_subtitles_are_cleaned_and_signs_skipped(sample):
    lines = text.subtitles(sample, media.probe(sample), ["eng"])
    assert [l[2] for l in lines] == ["The dragons are flying", "Open the window please", "Time travel is impossible"]
    subs = [dict(index=0, codec="ass", lang="eng", title="Signs/Songs"), dict(index=1, codec="ass", lang="eng", title="Full"),
            dict(index=2, codec="hdmv_pgs_subtitle", lang="eng", title="")]
    assert [t["index"] for t in text.pick_tracks(dict(subs=subs), ["eng"])] == [1]


@pytest.mark.parametrize("fast", [True, False])
def test_decode_times_and_colours(sample, fast):
    fr = [(t, f.copy()) for t, f in media.decode(sample, media.probe(sample), fast)]
    ts = [t for t, _ in fr]
    assert ts == sorted(ts) and ts[0] < 0.1 and ts[-1] > 11.7
    for when, want in ((2, 0), (6, 2)):
        f = min(fr, key=lambda x: abs(x[0] - when))[1]
        y, u, v = f.reshape(3, -1).mean(1) - (16, 128, 128)
        rgb = np.array([1.164 * y + 1.793 * v, 1.164 * y - .213 * u - .533 * v, 1.164 * y + 2.112 * u]).clip(0, 255) / 255
        assert rgb.argmax() == want and rgb.max() > 0.85 and rgb.sum() < 1.15


def test_old_reencodes_are_ignored_only_beside_their_original(tmp_path):
    for n in ("a.mkv", "a_reencoded.mp4", "b_reencoded.mp4", ".hidden.mkv", "x.txt"):
        (tmp_path / n).touch()
    assert [p.name for p in library.find_files(tmp_path)] == ["a.mkv", "b_reencoded.mp4"]


def test_options_are_clamped():
    o = library.options(dict(every=0, sensitivity=9, speech="nonsense", evil=1))
    assert o["every"] == 0.25 and o["sensitivity"] == 1 and "evil" not in o
    assert search.options(dict(limit=10**9, mode="drop"))["limit"] == 200


def test_subtitles_collected_while_decoding_match_direct_extraction(sample):
    info, raw = media.probe(sample), {0: []}
    assert sum(1 for _ in media.decode(sample, info, subs=raw)) > 50
    assert text.tidy(raw, info) == text.subtitles(sample, info, ["eng"])


def test_typesetting_noise_is_dropped():
    info = dict(subs=[dict(index=0, lang="eng")])
    raw = {0: [(1, 2, "a"), (1, 1.04, "flash"), (1, 2, r"{\pos(1,2)}Hello\Nthere"), (2.05, 3, "Hello there"), (9, 10, "Hello there"),
               (4, 5, "m 0 0 l 10 10")]}
    assert text.tidy(raw, info) == [(1, 3, "Hello there", "eng"), (9, 10, "Hello there", "eng")]


def test_every_working_path_decodes_the_same(sample, monkeypatch):
    info, seen = media.probe(sample), {}
    for name in [*hw.state()["decode"]["h264/8"], "cpu"]:
        monkeypatch.setattr(hw, "decoders", lambda *a, n=name: [n])
        raw = {0: []}
        seen[name] = [(t, f.copy()) for t, f in media.decode(sample, info, subs=raw)], text.tidy(raw, info)
    want, lines = seen["cpu"]
    assert len(want) > 50 and len(lines) == 3
    for name, (got, subs) in seen.items():
        # ffmpeg before version 7 counts from the sound encoder's lead-in, 23 ms before the first picture
        assert [t for t, _ in got] == pytest.approx([t for t, _ in want], abs=0.025), name
        assert max(np.abs(a.astype(int) - b).mean() for (_, a), (_, b) in zip(got, want)) < 4, name
        assert [x[2:] for x in subs] == [x[2:] for x in lines] and np.allclose([x[:2] for x in subs], [x[:2] for x in lines], atol=.025), name


def test_every_working_path_handles_pruned_av1(tmp_path, monkeypatch):
    f = tmp_path / "a.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=24:d=4", "-pix_fmt", "yuv420p10le",
                    "-c:v", "libsvtav1", "-preset", "10", str(f)], check=True, capture_output=True)
    info = media.probe(f)
    everything = {round(t, 2): x.copy() for t, x in media.decode(f, info, fast=False)}
    assert len(everything) == 96
    for name in [*hw.state()["decode"]["av1/10"], "cpu"]:
        monkeypatch.setattr(hw, "decoders", lambda *a, n=name: [n])
        got = list(media.decode(f, info))
        assert 10 < len(got) < 96, name
        assert max(np.abs(x.astype(int) - everything[round(t, 2)]).mean() for t, x in got) < 4, name


def test_broken_hardware_falls_back(sample, tmp_path, monkeypatch):
    monkeypatch.setattr(hw, "decoders", lambda *a: ["vaapi", "cpu"])
    monkeypatch.setattr(hw, "encoders", lambda *a, **k: ["vaapi", "cpu"])
    monkeypatch.setenv("KIRINUKI_VAAPI", "/dev/null")
    raw = {0: []}
    assert sum(1 for _ in media.decode(sample, media.probe(sample), subs=raw)) > 50 and len(raw[0]) == 3
    v = dict(path=str(sample), mtime=1, duration=12)
    assert media.probe(clips.clip(v, 1, 3, quality=31))["codec"] == "h264"


def test_changed_graphics_card_is_checked_again(monkeypatch):
    hw.state()
    calls = []
    monkeypatch.setattr(hw, "_check", lambda: calls.append(1) or dict(decode={"hevc/10": ["amf", "d3d11"]}, encode={}, errors={}))
    monkeypatch.setattr(hw, "_save", lambda: None)
    monkeypatch.setattr(hw, "_state", None)
    assert hw.state() and not calls  # same machine, saved verdict is used
    monkeypatch.setattr(hw, "_fingerprint", lambda: ["AMD Radeon RX 9070"])
    monkeypatch.setattr(hw, "_state", None)
    assert hw.decoders("hevc", "yuv420p10le") == ["amf", "d3d11", "cpu"] and calls == [1]
    hw.state()["prefer"] = "d3d11"
    assert hw.decoders("hevc", "yuv420p10le")[0] == "d3d11"
    assert hw.decoders("hevc", "yuv444p10le") == ["cpu"]
    hw.state()["prefer"] = "cpu"
    assert hw.decoders("hevc", "yuv420p10le") == ["cpu"]


def test_amd_cards_use_the_pytorch_speech_engine(monkeypatch):
    for kind, want in (("rocm", "torch"), ("cuda", "ct2"), ("cpu", "ct2")):
        monkeypatch.setattr(hw, "ai", lambda k=kind: ("card", k))
        assert text._engine() == want
    assert text._looping("la la la " * 30) and not text._looping("I'd rather not say anything about it.")


def test_clips_look_the_same_however_they_are_made(sample, monkeypatch):
    import json
    info, pictures = media.probe(sample), []
    for on_card in (True, False):
        v = dict(path=str(sample), mtime=int(on_card), duration=12, info=json.dumps(info) if on_card else None)
        for height in (180, 0):
            f = clips.clip(v, 3, 9, height=height, quality=18)
            made = media.probe(f)
            assert made["height"] == (height or 360) and made["duration"] == pytest.approx(6, abs=0.1)
            pictures.append([x.copy() for _, x in media.decode(f, made, fast=False)])
    for a, b in zip(pictures[:2], pictures[2:]):
        assert len(a) == len(b) and len(a) in (144, 145)  # the end point itself may be included
        assert max(np.abs(x.astype(int) - y).mean() for x, y in zip(a, b)) < 4


def test_compression_refuses_a_second_copy_before_encoding(tmp_path, monkeypatch):
    from kirinuki import worker
    (tmp_path / "Show - 01.MKV").write_bytes(b"x")
    src = tmp_path / "show - 01.mp4"
    src.write_bytes(b"y")
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *a, **k: pytest.fail("should not encode"))
    with pytest.raises(RuntimeError, match="second copy"):
        worker.compress(src, dict(duration=1, size=1, audio=[], subs=[]), 26, lambda f: None, lambda: False)
    assert src.read_bytes() == b"y" and not list(tmp_path.glob(".*"))


def test_windows_programs_unavailable_is_not_an_error(monkeypatch, tmp_path):
    fake = tmp_path / "ffmpeg.exe"
    fake.write_bytes(b"MZ not runnable here")
    fake.chmod(0o755)
    monkeypatch.setenv("KIRINUKI_WINDOWS_FFMPEG", str(fake))
    monkeypatch.setattr(hw, "WSL", True)
    hw.windows_ffmpeg.cache_clear()
    try:
        assert hw.windows_ffmpeg() is None
        assert "cpu" in hw.decoders("h264", "yuv420p10le") and hw._fingerprint()
    finally:
        hw.windows_ffmpeg.cache_clear()


def test_editor_files_have_an_exact_constant_rate(tmp_path, monkeypatch):
    """Premiere averages uneven frame times, so one gap turned 23.976 into 23.773."""
    monkeypatch.setenv("KIRINUKI_CLIPS", str(tmp_path / "made"))
    src = tmp_path / "s.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24000/1001:d=6", "-vf", "select='not(eq(n\\,50))'",
                    "-fps_mode", "passthrough", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)], check=True)
    info = media.probe(src)
    v = dict(path=str(src), mtime=1, name="s", duration=info["duration"], info=json.dumps(info))
    for fmt in clips.EDIT:
        f, a, b = clips.edit_file(v, 1.5, 3.2, fmt=fmt)
        assert abs(media.probe(f)["fps"] - 24000 / 1001) < 1e-6 and abs(b - a - 1.7) < 1e-6
    assert [str(clips.frame_rate(x)) for x in (23.80952380952381, 23.976024, 24, 29.97002997, 12.5)] == \
        ["24000/1001", "24000/1001", "24", "30000/1001", "25/2"]


def test_host_script_brackets_every_second_choice():
    """ExtendScript reads a ? b : c ? d : e from the left. Node does not, so only this test notices, and clips land in the wrong place."""
    from kirinuki import config
    code = re.sub(r"/\*.*?\*/|//[^\n]*|'(?:\\\\.|[^'\\\\\n])*'", "", (config.ROOT / "premiere/host.jsx").read_text(), flags=re.S)
    code = re.sub(r"/[^/\n]+/g?(?=[.,])", "", code)
    assert _nested("v = a ? b : c ? d : e;") and not _nested("v = a ? b : (c ? d : e); w = a ? b : c;")
    assert not _nested(code)


def _nested(code):
    open_, found = [0], []
    for i, c in enumerate(code):
        if c in "([{":
            open_.append(0)
        elif c in ")]}":
            open_.pop()
        elif c in ";,":
            open_[-1] = 0
        elif c == "?":
            open_[-1] += 1
            if open_[-1] > 1:
                found.append(code[max(0, i - 80):i + 20])
    return found


def test_grouping_joins_the_most_alike_first():
    r = np.random.default_rng(3)
    who = r.normal(size=(6, 128))
    x = np.repeat(who, [30, 20, 9, 5, 1, 1], 0) + r.normal(size=(66, 128)) * .7
    x /= np.linalg.norm(x, axis=1, keepdims=True)
    got = faces.group(x, np.ones(66), .4)
    assert sorted(map(len, got)) == [1, 1, 5, 9, 20, 30] and sorted(sum(got, [])) == list(range(66))
    back = faces.unpack([faces.pack(v) for v in x])
    assert (back * x).sum(1).min() > .9999


def test_pictures_for_faces_come_from_every_shot(sample):
    spans = np.array([[0, 4], [4, 8], [8, 12]], float)
    got = [(t, x) for t, x in gops.pictures(sample, spans)]
    assert {int(t // 4) for t, _ in got} == {0, 1, 2} and got == sorted(got, key=lambda g: g[0]) and all(x.shape == (360, 640, 3) for _, x in got)
    red, blue = (np.mean([x.mean((0, 1)) for t, x in got if a <= t < a + 4], 0) for a in (0, 4))
    assert red[0] > 200 > 60 > red[2] and blue[2] > 200 > 60 > blue[0]


def test_files_that_start_late_count_from_their_start(sample, tmp_path):
    """Camera and broadcast files begin at any time; players and ffmpeg call that zero."""
    late = tmp_path / "late.ts"
    media_run(["-i", str(sample), "-map", "0:v", "-map", "0:a", "-c", "copy", "-output_ts_offset", "100", str(late)])
    info = media.probe(late)
    ts = [t for t, _ in media.decode(late, info)]
    assert 0 <= ts[0] < .15 and 11.5 < ts[-1] < 12.2
    assert 0 <= min(t for t, _ in gops.pictures(late, np.array([[0, 4], [4, 8], [8, 12]], float))) < 4


def media_run(args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)
