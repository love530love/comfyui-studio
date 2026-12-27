"""G5 audio: native H3 bed + TTS voice bus + ambience, side-chain ducked, muxed onto the master.

Promoted from the episode-local `order37/09_logs/mix_v2.py` (retro R00 §4-17). The defaults below
are measured house values, not arbitrary numbers:
- MASTER_LIMIT 0.89: an alimiter caps samples, not true peaks, and AAC re-overshoots them. b43 on
  ep01 v3 measured TP -0.61 dBFS against a house limit of -1.0, so the ceiling carries margin.
- SC_* ducking: b45/b46 measured the delivered ep01 windows at -3..-5 dB voice-minus-ambience, i.e.
  the bed was louder than the line and whisper could not recover the text even from a clean stem.
- VOICE_TILT: b54 measured the s009a window at stem level, voice 15 dB under the pre-duck ambience
  in the 2-8 kHz consonant band, so a broadband duck alone cannot recover words. Empty = off, which
  is how ep01 shipped.
- NATIVE_HP: H3 masters are tonal low-end beds (b42: HF >=16 dB down on 9 of 13 ep03 video shots,
  deepest -42.9 dB), so the native bus can be high-passed before it meets the voice bus. 0 = off.

Exit codes: 2 = bad input or missing tool, 1 = ffmpeg failed.
"""

import argparse
import array
import json
import math
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path

NATIVE_PEAK = -8.0
VOICE_PEAK_DEFAULT = -5.0
BUS_LIMIT = 0.95
BUS_CEILING_DBFS = 20 * math.log10(BUS_LIMIT)
SR = 48000


def die(msg):
    print(msg, file=sys.stderr)
    raise SystemExit(2)


def require_tools(path=None):
    missing = [t for t in ("ffmpeg", "ffprobe") if not shutil.which(t, path=path)]
    if missing:
        die(f"missing tool on PATH: {', '.join(missing)}")


def max_volume(path):
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True).stderr
    m = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?) dB", out)
    if not m:
        die(f"no max_volume measured for {path}")
    return float(m.group(1))


def window_peaks(path, windows):
    """Sample peak (dBFS) of each {label: (start, end)} window of one rendered file."""
    peaks = {}
    for label, (start, end) in windows.items():
        out = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af",
             f"atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS,volumedetect",
             "-f", "null", "-"], capture_output=True, text=True).stderr
        m = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?) dB", out)
        if m:
            peaks[label] = float(m.group(1))
    return peaks


def headroom_census(peaks, ceiling=BUS_CEILING_DBFS, tol=0.2):
    """(labels whose window sits on the bus limiter ceiling, smallest margin in dB).

    An alimiter clamps samples, so any lift ahead of it makes every window report the same ceiling:
    that is zero peak headroom and audible squashing, not a mix that merely came out hot.
    """
    if not peaks:
        return [], None
    return (sorted(k for k, v in peaks.items() if v >= ceiling - tol),
            ceiling - max(peaks.values()))


def wav_duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def native_gain(peak, measured, duck=0.0):
    return max(-6.0, min(15.0, peak - measured)) + duck


def voice_gain(peak, measured):
    return max(-9.0, min(12.0, peak - measured))


def parse_duck(text):
    table = {}
    for pair in filter(None, (p.strip() for p in text.split(","))):
        if ":" not in pair:
            die(f"bad shot:dB entry {pair!r}; expected e.g. s005:-3.5")
        sid, db = pair.split(":", 1)
        table[sid.strip()] = float(db)
    return table


def parse_fx(text):
    """Per-shot filter chains. Pairs are ';'-separated because each value is a ','-separated chain."""
    table = {}
    for pair in filter(None, (p.strip() for p in text.split(";"))):
        if ":" not in pair:
            die(f"bad shot:filter entry {pair!r}; expected e.g. s009:highpass=f=120,treble=g=4")
        sid, fx = pair.split(":", 1)
        table[sid.strip()] = fx.strip()
    return table


def line_windows(tl):
    """A TTS line is keyed by its own id when the shot is split (s009a/s009b), else by shot."""
    starts, ends = {}, {}
    for s in tl["subtitles"]:
        sid = s.get("id") or s["shot"]
        starts[sid] = s["start"]
        ends[sid] = s["end"]
    return starts, ends


def fit_plan(seconds, target, cap=1.30):
    return None if seconds <= target else min(cap, seconds / target)


def native_chain(index, duration, start, gain, hp_hz=0.0):
    fade_out = max(0.0, duration - 0.06)
    delay = round(start * 1000)
    hp = f"highpass=f={hp_hz:.0f}," if hp_hz else ""
    return (f"[{index}:a]atrim=0:{duration:.3f},asetpts=PTS-STARTPTS,aresample={SR},"
            f"aformat=channel_layouts=stereo,{hp}volume={gain:.1f}dB,"
            f"afade=t=in:d=0.04,afade=t=out:st={fade_out:.2f}:d=0.06,"
            f"adelay={delay}|{delay}[n{index}]")


def voice_chain(index, start, gain, fx=""):
    delay = round(start * 1000)
    chain = f"aresample={SR},aformat=channel_layouts=stereo"
    if fx:
        chain += f",{fx}"
    return f"[{index}:a]{chain},volume={gain:.1f}dB,adelay={delay}|{delay}[v{index}]"


def bus_graph(chains, tags, total, tilt=""):
    t = f",{tilt}" if tilt else ""
    return (";".join(chains) + ";" + "".join(tags)
            + f"amix=inputs={len(tags)}:normalize=0{t},alimiter=limit={BUS_LIMIT}:level=disabled,"
            + f"apad=whole_dur={total}[mix]")


def master_graph(amb_gain, master_gain, threshold, ratio, release, limit):
    return (f"[1:a]volume={amb_gain},aresample={SR},aformat=channel_layouts=stereo[amb];"
            f"[3:a]asplit=2[vo][sc];"
            f"[amb][sc]sidechaincompress=threshold={threshold}:ratio={ratio}:"
            f"attack=20:release={release:.0f}[ad];"
            f"[ad][2:a][vo]amix=inputs=3:normalize=0,volume={master_gain}dB,"
            f"alimiter=limit={limit}:level=disabled,aresample={SR}[mix]")


def guard_output(path, force=False):
    if Path(path).exists() and not force:
        die(f"output exists, refuse to overwrite: {path} (use --force)")


def run(args, dry_run=False):
    if dry_run:
        print(" ".join(str(a) for a in args))
        return
    subprocess.run(args, check=True)


def measure(path, dry_run):
    if dry_run:
        return 0.0
    return max_volume(path)


def build_native(tl, args, dry_run):
    inputs, chains, tags, n = [], [], [], 0
    for shot in tl["shots"]:
        if not shot["video"]:
            continue
        src = args.native_dir / f"{shot['id']}{args.native_suffix}.mp4"
        if not src.exists() and not dry_run:
            die(f"missing native take: {src}")
        gain = native_gain(args.native_peak, measure(src, dry_run), args.native_duck.get(shot["id"], 0.0))
        inputs += ["-i", str(src)]
        chains.append(native_chain(n, shot["duration"], shot["start"], gain, args.native_hp))
        tags.append(f"[n{n}]")
        n += 1
    out = args.native_out
    guard_output(out, args.force)
    run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex",
         bus_graph(chains, tags, args.total), "-map", "[mix]", "-c:a", "pcm_s16le", "-ar", str(SR), str(out)],
        dry_run=dry_run)
    print(f"native {out} {n} clips")
    return out


def build_voice(tl, tts, args, dry_run):
    starts = {s["id"]: s["start"] for s in tl["shots"]}
    sub_starts, sub_ends = line_windows(tl)
    inputs, chains, tags, n, placed = [], [], [], 0, {}
    for sid, line in tts.items():
        if sid not in sub_starts and sid not in starts:
            continue
        src = Path(line["wav"])
        if not src.exists() and not dry_run:
            die(f"missing tts wav: {src}")
        if sid in sub_starts:
            src = fit_voice(sid, src, sub_ends[sid] - sub_starts[sid] + 0.20, args.fit_dir, dry_run)
        peak = float(line.get("voice_peak", args.voice_peak.get(sid, VOICE_PEAK_DEFAULT)))
        gain = voice_gain(peak, measure(src, dry_run))
        start = line.get("place", (sub_starts[sid] if sid in sub_starts else starts[sid]) + 0.10)
        fx = line.get("voice_fx", args.voice_fx.get(sid, ""))
        if not dry_run:
            placed[sid] = (start, start + wav_duration(src))
        inputs += ["-i", str(src)]
        chains.append(voice_chain(n, start, gain, fx))
        tags.append(f"[v{n}]")
        n += 1
    out = args.voice_out
    guard_output(out, args.force)
    run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex",
         bus_graph(chains, tags, args.total, args.voice_tilt), "-map", "[mix]",
         "-c:a", "pcm_s16le", "-ar", str(SR), str(out)], dry_run=dry_run)
    print(f"voice {out} {n} lines")
    if not dry_run:
        pinned, margin = headroom_census(window_peaks(out, placed))
        if pinned:
            print(f"voice headroom: {len(pinned)}/{n} lines sit on the bus limiter ceiling "
                  f"({BUS_CEILING_DBFS:.1f} dBFS): {', '.join(pinned[:8])}"
                  + (" ..." if len(pinned) > 8 else ""))
        elif margin is not None:
            print(f"voice headroom: smallest window margin {margin:.1f} dB over {n} lines")
    return out


def edge_trim(src, dst):
    """Cut leading/trailing near-silence at sample level, keeping a margin for soft onsets."""
    with wave.open(str(src), "rb") as w:
        sr = w.getframerate()
        n = w.getnframes()
        data = array.array("h", w.readframes(n))
    if sys.byteorder == "big":
        data.byteswap()
    thresh = 32768 * 10 ** (-48 / 20)
    frame = max(1, sr // 100)
    first = next((i for i in range(0, n, frame) if max(abs(x) for x in data[i:i + frame]) > thresh), 0)
    last = next((i for i in range(n - frame, -1, -frame) if max(abs(x) for x in data[i:i + frame]) > thresh), n)
    start = max(0.0, first / sr - 0.12)
    end = min(n / sr, (last + frame) / sr + 0.18)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-af",
                    f"atrim=start={start:.3f}:end={end:.3f}", "-c:a", "pcm_s16le", str(dst)], check=True)


def fit_voice(sid, src, target, fit_dir, dry_run):
    out = fit_dir / f"{sid}.wav"
    if dry_run:
        print(f"would trim+fit {sid} -> {out} (target {target:.2f}s)")
        return out
    fit_dir.mkdir(parents=True, exist_ok=True)
    trimmed = fit_dir / f"{sid}_trim.wav"
    edge_trim(src, trimmed)
    seconds = wav_duration(trimmed)
    tempo = fit_plan(seconds, target)
    if tempo is None:
        shutil.copy2(trimmed, out)
    else:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(trimmed), "-af",
                        f"atempo={tempo:.3f}", "-c:a", "pcm_s16le", str(out)], check=True)
    print(f"fit {sid} {wav_duration(src):.2f}s -> {wav_duration(out):.2f}s target={target:.2f}s")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--timeline", required=True)
    ap.add_argument("--tts-manifest", required=True, help="json: shot -> {wav, place?, voice_peak?, voice_fx?}")
    ap.add_argument("--video", required=True, help="silent master from g5_build_cut")
    ap.add_argument("--amb", required=True, help="ambience wav")
    ap.add_argument("--native-dir", required=True, help="dir of <shot><suffix>.mp4 takes")
    ap.add_argument("--native-suffix", default="_final")
    ap.add_argument("--native-out", required=True)
    ap.add_argument("--voice-out", required=True)
    ap.add_argument("--out", required=True, help="muxed master")
    ap.add_argument("--fit-dir", default=None,
                    help="trim/tempo-fit working dir (default: <voice-out dir>/fit)")
    ap.add_argument("--amb-gain", type=float, default=0.55)
    ap.add_argument("--master-gain", type=float, default=0.0)
    ap.add_argument("--native-peak", type=float, default=NATIVE_PEAK)
    ap.add_argument("--native-duck", default="", help="shot:dB[,shot:dB] offsets on the native bus")
    ap.add_argument("--native-hp", type=float, default=0.0, help="high-pass the native bus (0 = off)")
    ap.add_argument("--voice-peak", default="", help="shot:dB[,shot:dB] per-line peaks")
    ap.add_argument("--voice-fx", default="", help="shot:filter;shot:filter per-line EQ (';' between shots)")
    ap.add_argument("--voice-tilt", default="", help="EQ chain on the summed voice bus")
    ap.add_argument("--sc-threshold", type=float, default=0.03, help="sidechain detector level (linear)")
    ap.add_argument("--sc-ratio", type=float, default=5.0)
    ap.add_argument("--sc-release", type=float, default=300.0, help="duck recovery in ms")
    ap.add_argument("--master-limit", type=float, default=0.89, help="alimiter limit (linear), not true peak")
    ap.add_argument("--force", action="store_true", help="overwrite existing outputs")
    ap.add_argument("--dry-run", action="store_true", help="print ffmpeg commands, write nothing")
    args = ap.parse_args()

    if not args.dry_run:
        require_tools()
    for label, p in (("timeline", args.timeline), ("tts-manifest", args.tts_manifest),
                     ("video", args.video), ("amb", args.amb), ("native-dir", args.native_dir)):
        if not Path(p).exists():
            die(f"no such {label}: {p}")
    tl = json.loads(Path(args.timeline).read_text(encoding="utf-8"))
    args.total = tl["total"]
    args.native_dir = Path(args.native_dir)
    args.native_duck = parse_duck(args.native_duck)
    args.voice_peak = {k: float(v) for k, v in parse_duck(args.voice_peak).items()}
    args.voice_fx = parse_fx(args.voice_fx)
    args.native_out = Path(args.native_out)
    args.voice_out = Path(args.voice_out)
    args.fit_dir = Path(args.fit_dir) if args.fit_dir else args.voice_out.parent / "fit"
    args.video = Path(args.video)
    args.amb = Path(args.amb)
    tts = json.loads(Path(args.tts_manifest).read_text(encoding="utf-8"))
    guard_output(args.out, args.force)

    native = build_native(tl, args, args.dry_run)
    voice = build_voice(tl, tts, args, args.dry_run)
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(args.video), "-i", str(args.amb),
         "-i", str(native), "-i", str(voice), "-filter_complex",
         master_graph(args.amb_gain, args.master_gain, args.sc_threshold, args.sc_ratio,
                      args.sc_release, args.master_limit),
         "-map", "0:v", "-map", "[mix]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
         "-ar", str(SR), "-t", str(args.total), "-movflags", "+faststart", str(args.out)],
        dry_run=args.dry_run)
    print(("would write " if args.dry_run else "wrote ") + str(args.out))


if __name__ == "__main__":
    main()
