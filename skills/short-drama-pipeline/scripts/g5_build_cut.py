"""G5 assembly: timeline -> per-shot clips -> concat -> subtitled video master (silent).

Promoted from the episode-local `order37/09_logs/build_cut.py` (retro R00 §4-17). The episode copy
read its timeline at import time and hard-coded one project, so no other episode could run it and
no test could import it. Here every path is an argument, the filter-graph builders are pure, and
`--dry-run` prints the ffmpeg commands instead of executing them.

Exit codes: 2 = bad input or a missing tool (nothing was written), 1 = ffmpeg itself failed.
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path


def die(msg):
    print(msg, file=sys.stderr)
    raise SystemExit(2)

MOTION = {
    "固定": ("in", 0.03),
    "缓慢推近": ("in", 0.07),
    "缓慢横移": ("pan", 0.06),
    "俯拍": ("in", 0.045),
    "手持跟拍": ("in", 0.04),
}
FADE = 0.12
DIM_RAMP = 0.9
CRF = "17"
PRESET = "slow"


def require_tools(path=None):
    missing = [t for t in ("ffmpeg", "ffprobe") if not shutil.which(t, path=path)]
    if missing:
        die(f"missing tool on PATH: {', '.join(missing)}")


def motion_for(camera):
    if camera in MOTION:
        return MOTION[camera]
    c = camera.lower()
    if "push-in" in c or "push in" in c or "zoom" in c:
        return ("in", 0.07)
    if "pan" in c or "drift" in c:
        return ("pan", 0.03)
    if "locked" in c or "top-down" in c or "square-on" in c or "over-the-shoulder" in c:
        return ("in", 0.0)
    die(f"unknown camera move {camera!r}; add it to MOTION")


def overlay_windows(tl):
    """Timeline overlays are absolute seconds; per-shot clips restart at 0, so convert and clamp."""
    dur, start, acc = {}, {}, 0.0
    for s in tl["shots"]:
        dur[s["id"]], start[s["id"]] = s["duration"], acc
        acc += s["duration"]
    win = {}
    for o in tl.get("overlays", []):
        sid = o["shot"]
        a = max(0.0, o["start"] - start[sid])
        b = min(dur[sid] - 0.04, o["end"] - start[sid])
        if b > a:
            win[sid] = (round(a, 3), round(b, 3))
    return win


def overlay_filter(win, tail=",format=yuv420p", fade=FADE):
    a, b = win
    return (f"[1:v]format=rgba,fade=t=in:st={a}:d={fade}:alpha=1,"
            f"fade=t=out:st={b - fade:.3f}:d={fade}:alpha=1[ly];"
            f"[base][ly]overlay=0:0:enable='between(t,{a},{b})'{tail}")


def dim_filter(dim_at):
    return (f";[2:v]format=rgba,fade=t=in:st={dim_at}:d={DIM_RAMP}:alpha=1[dy];"
            f"[mid][dy]overlay=0:0:enable='gte(t,{dim_at})',format=yuv420p")


def still_vf(shot, w, h, fps, static_ids=frozenset()):
    frames = round(shot["duration"] * fps)
    kind, amt = motion_for(shot["camera"])
    if shot["id"] in static_ids or amt == 0:
        return f"scale={w}:{h}:flags=lanczos,format=yuv420p"
    if kind == "in":
        z = f"'min(1+{amt}*on/{frames},1+{amt})'"
    else:
        z = f"'{1 + amt}'"
    x = (f"'iw/2-(iw/zoom/2)'" if kind == "in" else f"'(iw-iw/zoom)*on/{frames}'")
    return (f"scale={w * 2}:{h * 2}:flags=lanczos,zoompan=z={z}"
            f":x={x}:y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps={fps},format=yuv420p")


def video_vf(w, h, fps):
    return f"fps={fps},scale={w}:{h}:flags=lanczos,tpad=stop_mode=clone:stop_duration=0.5,format=yuv420p"


def encode_tail(fps, frames, dst):
    return ["-r", str(fps), "-frames:v", str(frames), "-c:v", "libx264", "-crf", CRF,
            "-preset", PRESET, "-pix_fmt", "yuv420p", "-an", str(dst)]


def still_command(shot, src, dst, w, h, fps, layer=None, win=None):
    frames = round(shot["duration"] * fps)
    vf = still_vf(shot, w, h, fps)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-framerate", str(fps),
           "-t", f"{shot['duration']}", "-i", str(src)]
    if layer:
        cmd += ["-loop", "1", "-framerate", str(fps), "-i", str(layer),
                "-filter_complex", f"[0:v]{vf}[base];" + overlay_filter(win)]
    else:
        cmd += ["-vf", vf]
    return cmd + encode_tail(fps, frames, dst)


def video_command(shot, src, dst, w, h, fps, layer=None, win=None, dim=None):
    frames = round(shot["duration"] * fps)
    vf = video_vf(w, h, fps)
    if layer:
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
               "-loop", "1", "-framerate", str(fps), "-i", str(layer)]
        if dim:
            fc = overlay_filter(win, "[mid]") + dim_filter(round(shot["duration"] - DIM_RAMP, 3))
            cmd += ["-loop", "1", "-framerate", str(fps), "-i", str(dim)]
        else:
            fc = overlay_filter(win)
        return cmd + ["-filter_complex", f"[0:v]{vf}[base];" + fc] + encode_tail(fps, frames, dst)
    return (["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vf", vf]
            + encode_tail(fps, frames, dst))


def final_command(concat, out, *, total, fps, ass, fade_in=0.5, fade_len=0.8):
    # Colour tags go through -x264-params only: emitting -colorspace/-color_primaries/-color_trc on
    # the output makes swscale silently matrix bt601->bt709 (ep03 v5/v6: 167 frames, 99.4% pixels
    # changed, max delta 26/255).
    fade_out = total - fade_len
    vf = f"ass={ass},fade=t=in:st=0:d={fade_in},fade=t=out:st={fade_out:.1f}:d={fade_len}"
    return ["ffmpeg", "-y", "-loglevel", "error", "-i", str(concat), "-vf", vf, "-r", str(fps),
            "-c:v", "libx264", "-crf", CRF, "-preset", PRESET, "-pix_fmt", "yuv420p",
            "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709",
            "-movflags", "+faststart", "-an", str(out)]


def run(args, cwd=None, dry_run=False):
    if dry_run:
        print(" ".join(str(a) for a in args))
        return
    subprocess.run(args, check=True, cwd=cwd)


def build(tl, args, w, h, fps, work, concat, dry_run):
    video_ids = {s["id"] for s in tl["shots"] if s["video"]}
    static_ids = {s.strip() for s in args.static.split(",") if s.strip()}
    win = overlay_windows(tl)
    clips = []
    for shot in tl["shots"]:
        sid = shot["id"]
        dst = work / f"clip_{sid}.mp4"
        layer = args.ui_dir / f"{sid}_uionly.png"
        layer = layer if layer.exists() else None
        dim = args.ui_dir / f"{sid}_dimonly.png"
        dim = dim if dim.exists() else None
        window = win.get(sid, (0.0, round(shot["duration"] - 0.04, 3)))
        if sid in video_ids:
            src = args.video_dir / f"{sid}{args.suffix}.mp4"
            if not src.exists() and not dry_run:
                die(f"missing trimmed video: {src}")
            cmd = video_command(shot, src, dst, w, h, fps, layer, window, dim)
        else:
            src = args.keyframe_dir / f"{sid}.png"
            if layer is None and (args.ui_dir / f"{sid}_ui.png").exists():
                src = args.ui_dir / f"{sid}_ui.png"
            if not src.exists() and not dry_run:
                die(f"missing keyframe: {src}")
            cmd = still_command(shot, src, dst, w, h, fps, layer, window)
        if layer:
            extra = f" + dim {round(shot['duration'] - DIM_RAMP, 3)} <- {dim.name}" if dim else ""
            print(f"overlay {sid} local {window} <- {layer.name}{extra}")
        run(cmd, dry_run=dry_run)
        clips.append(dst)
    listing = work / "concat.txt"
    if not dry_run:
        listing.write_text("".join(f"file '{c.as_posix()}'\n" for c in clips), encoding="utf-8")
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
         "-c", "copy", str(concat)], dry_run=dry_run)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", required=True, help="episode root (holds 03_keyframes, 04_video, ...)")
    ap.add_argument("--timeline", required=True, help="timeline json with shots/subtitles/width/height/fps/total")
    ap.add_argument("--video-dir", default=None)
    ap.add_argument("--keyframe-dir", default=None)
    ap.add_argument("--ui-dir", default=None)
    ap.add_argument("--work", default=None, help="per-shot clip dir (06_edit/<ep>_cut)")
    ap.add_argument("--export-dir", default=None)
    ap.add_argument("--output", required=True, help="master filename, e.g. ep05_video_v1.mp4")
    ap.add_argument("--subs-dir", default=None, help="cwd for the ass pass; libass resolves bare names")
    ap.add_argument("--ass", default=None, help="subtitle filename, e.g. ep05.ass")
    ap.add_argument("--suffix", default="_final", help="video take suffix before .mp4")
    ap.add_argument("--static", default="", help="comma-separated shot ids forced to a plain scale")
    ap.add_argument("--subs-only", action="store_true", help="skip clips, redo the subtitle/fade pass")
    ap.add_argument("--force", action="store_true", help="overwrite an existing master")
    ap.add_argument("--dry-run", action="store_true", help="print ffmpeg commands, write nothing")
    args = ap.parse_args()

    root = Path(args.project).resolve()
    if not root.exists():
        die(f"no such project: {root}")
    tl_path = Path(args.timeline).resolve()
    if not tl_path.exists():
        die(f"no such timeline: {tl_path}")
    if not args.dry_run:
        require_tools()

    name = args.output.rsplit("_video", 1)[0]
    args.video_dir = Path(args.video_dir) if args.video_dir else root / "04_video" / name
    args.keyframe_dir = Path(args.keyframe_dir) if args.keyframe_dir else root / "03_keyframes" / name
    args.ui_dir = Path(args.ui_dir) if args.ui_dir else root / "06_edit" / f"{name}_ui"
    work = Path(args.work) if args.work else root / "06_edit" / f"{name}_cut"
    export = Path(args.export_dir) if args.export_dir else root / "07_exports"
    subs_dir = Path(args.subs_dir) if args.subs_dir else root / "09_logs"
    ass = args.ass or f"{name}.ass"
    out = export / args.output
    if out.exists() and not args.force:
        die(f"master exists, refuse to overwrite: {out} (use --force)")

    tl = json.loads(tl_path.read_text(encoding="utf-8"))
    w, h, fps = tl["width"], tl["height"], tl["fps"]
    concat = work / f"{name}_concat.mp4"

    if not args.dry_run:
        work.mkdir(parents=True, exist_ok=True)
        export.mkdir(parents=True, exist_ok=True)
    if not args.subs_only:
        build(tl, args, w, h, fps, work, concat, args.dry_run)
    elif not concat.exists() and not args.dry_run:
        die(f"missing {concat}; run without --subs-only first")
    run(final_command(concat, out, total=tl["total"], fps=fps, ass=ass),
        cwd=str(subs_dir) if subs_dir.exists() else None, dry_run=args.dry_run)
    print(("would write " if args.dry_run else "wrote ") + str(out))


if __name__ == "__main__":
    main()
