"""Dialogue: embedded subtitles and speech-to-text."""
import os
import re
import subprocess
import zlib

import numpy as np

from . import hw, media
from .media import TEXT_SUBS, parse_srt

_whisper = {}


def _clean(s):
    s = re.sub(r"\{[^}]*\}|<[^>]+>", "", s).replace("\\N", " ").replace("\\n", " ").replace("\\h", " ")
    return re.sub(r"\s+", " ", s).strip()


def pick_tracks(info, langs):
    """Text tracks to index: wanted languages, skipping signs/songs-only tracks when a full one exists."""
    tracks = [t for t in info["subs"] if t["codec"] in TEXT_SUBS]
    want = [t for t in tracks if not langs or t["lang"] in langs] or tracks
    full = [t for t in want if not re.search(r"sign|song|karaoke|forced", t["title"], re.I)]
    best = {}
    for t in full or want:
        best.setdefault(t["lang"], t)
    return list(best.values())


def tidy(raw, info):
    """{track: [(start, end, raw text)]} -> [(start, end, text, lang)] without styling, drawings or repeats"""
    out = []
    for track, lines in raw.items():
        shown, lang = {}, next(t["lang"] for t in info["subs"] if t["index"] == track)
        for a, b, text in sorted(lines):
            text = _clean(text)
            # vector drawings ("m 0 0 l 10 ...") and letters animated one by one are not dialogue
            if len(text) < 2 or re.match(r"m -?\d", text) or b - a < 0.1:
                continue
            last = shown.get(text)
            if last and a <= last[1] + 0.1:  # the same line restyled frame by frame
                last[1] = max(last[1], b)
                continue
            shown[text] = row = [a, b, text, lang]
            out.append(row)
    return sorted(map(tuple, out))


def subtitles(path, info, langs):
    """[(start, end, text, lang)]"""
    raw = {}
    for t in pick_tracks(info, langs):
        r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *media.SAFE, "-i", str(path), "-map", f"0:s:{t['index']}",
                            "-f", "srt", "pipe:1"], capture_output=True)
        if r.returncode:
            raise RuntimeError(r.stderr.decode(errors="replace")[-300:])
        raw[t["index"]] = parse_srt(r.stdout.decode("utf-8", "replace"))
    return tidy(raw, info)


def _engine():
    """CTranslate2 is the faster engine on NVIDIA and on the processor, but it has no AMD support in its normal
    builds. PyTorch does, so AMD cards run the same Whisper models through that."""
    return os.environ.get("KIRINUKI_SPEECH") or ("torch" if hw.ai()[1] == "rocm" else "ct2")


def _load(model):
    engine = _engine()
    if (engine, model) not in _whisper:
        _whisper.clear()
        if engine == "torch":
            import torch
            from transformers import AutoProcessor, WhisperForConditionalGeneration
            name = os.environ.get("KIRINUKI_WHISPER") or f"openai/whisper-{model}"
            gpu = torch.cuda.is_available()
            net = WhisperForConditionalGeneration.from_pretrained(name, dtype=torch.float16 if gpu else torch.float32,
                                                                  attn_implementation="sdpa")
            _whisper[engine, model] = net.to("cuda" if gpu else "cpu").eval(), AutoProcessor.from_pretrained(name)
        else:
            from faster_whisper import BatchedInferencePipeline, WhisperModel
            gpu = hw.ai()[1] == "cuda"
            if gpu:
                import torch  # noqa: F401  loads the CUDA libraries CTranslate2 needs
            _whisper[engine, model] = BatchedInferencePipeline(WhisperModel(
                model, device="cuda" if gpu else "cpu",
                compute_type=("int8_float16" if model.startswith("large") else "float16") if gpu else "int8"))
    return engine, _whisper[engine, model]


def _windows(audio, longest=28.0, rate=16000):
    """Stretches containing speech, joined up to `longest` seconds: [(first sample, last sample)]"""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    out = []
    for s in get_speech_timestamps(audio, VadOptions(max_speech_duration_s=longest, min_silence_duration_ms=160)):
        if out and s["end"] - out[-1][0] <= longest * rate:
            out[-1][1] = s["end"]
        else:
            out.append([s["start"], s["end"]])
    return out


def _looping(text):
    """Whisper sometimes repeats itself over music. Such text compresses unusually well."""
    b = text.encode()
    return len(b) / len(zlib.compress(b)) > 2.4


def _torch_speech(net, proc, audio, language, tasks, progress, cancelled, batch=12):
    """Yield (start, end, text, language)."""
    import torch
    spans = _windows(audio)
    if not spans:
        return

    def features(part):
        x = proc.feature_extractor([audio[a:b] for a, b in part], sampling_rate=16000, return_tensors="pt")
        return x.input_features.to(net.device, net.dtype)

    with torch.inference_mode():
        if not language:
            longest = sorted(spans, key=lambda s: s[0] - s[1])[:5]
            found = [proc.tokenizer.decode(int(t)).strip("<|>") for t in net.detect_language(features(longest))]
            language = max(set(found), key=found.count)
        if language == "en" and len(tasks) > 1:
            tasks = ["transcribe"]
        for n, task in enumerate(tasks):
            for i in range(0, len(spans), batch):
                if cancelled():
                    raise InterruptedError
                part = spans[i:i + batch]
                ids = net.generate(features(part), language=language, task=task, return_timestamps=True, num_beams=5,
                                   max_new_tokens=220)
                for (a, b), row in zip(part, ids):
                    for seg in proc.tokenizer.decode(row, output_offsets=True, skip_special_tokens=True)["offsets"]:
                        text, (t0, t1) = seg["text"].strip(), seg["timestamp"]
                        end = b / 16000
                        t0 = a / 16000 + t0
                        t1 = min(end, a / 16000 + t1) if t1 is not None else end
                        if text and t1 > t0 and not _looping(text):
                            yield t0, t1, text, "en" if task == "translate" else language
                progress((n + min(1, (i + batch) / len(spans))) / len(tasks))


def speech(path, info, model="small", language=None, task="both", track=None, progress=lambda f: None,
           cancelled=lambda: False):
    """[(start, end, text, lang)] from the chosen audio track."""
    if not info["audio"]:
        return []
    if track is None or track >= len(info["audio"]):
        track = next((a["index"] for a in info["audio"] if a["default"]), 0)
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *media.SAFE, "-i", str(path), "-map", f"0:a:{track}", "-ac", "1",
                          "-ar", "16000", "-f", "f32le", "pipe:1"], capture_output=True, check=True).stdout
    audio = np.frombuffer(pcm, np.float32)
    todo = ["transcribe", "translate"] if task == "both" else [task]
    engine, loaded = _load(model)
    if engine == "torch":
        return list(_torch_speech(*loaded, audio, language or None, todo, progress, cancelled))
    out = []
    for i, kind in enumerate(todo):
        segs, meta = loaded.transcribe(audio, language=language or None, task=kind, batch_size=8, beam_size=5,
                                       without_timestamps=False)
        if kind == "translate" and meta.language == "en" and len(todo) > 1:
            break
        for s in segs:
            if cancelled():
                raise InterruptedError
            if s.no_speech_prob < 0.8 and s.text.strip():
                out.append((s.start, s.end, s.text.strip(), "en" if kind == "translate" else meta.language))
            progress((i + min(1, s.end / max(1, info["duration"]))) / len(todo))
    return out
