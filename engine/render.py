"""
OMNISTUDIOSMAX :: RENDER
Turns sparse diffused keyframes into finished video.

This is the second half of the Motion Engine's plan. The engine decided which
frames get diffused; this stage solves the in-betweens with ffmpeg's optical
flow estimator (minterpolate), applies the Soul HEX LUT, lays in film grain
matched to the stock, and cuts the shots together.

Interpolating between anchors is what stops the boiling/morphing you get when
every frame is diffused independently — the in-betweens are derived from real
motion vectors instead of a fresh hallucination.

Requires ffmpeg. stdlib otherwise.
  Termux:  pkg install ffmpeg
"""

import os
import shutil
import subprocess

FFMPEG = os.environ.get("OMNI_FFMPEG", "ffmpeg")


def have_ffmpeg():
    return shutil.which(FFMPEG) is not None


def _run(args, log=print):
    p = subprocess.run(args, capture_output=True, text=True)
    if p.returncode != 0:
        tail = (p.stderr or "").strip().splitlines()[-6:]
        raise RuntimeError("ffmpeg failed:\n" + "\n".join(tail))
    return p


def build_shot(keyframe_paths, out_path, fps=24, target_frames=None,
               lut_path=None, grain=0.0, log=print):
    """
    keyframe_paths: ordered PNGs for ONE shot.
    Interpolates up to target_frames, grades, grains, writes an mp4.
    """
    if not keyframe_paths:
        raise ValueError("no keyframes for shot")
    if not have_ffmpeg():
        raise RuntimeError("ffmpeg not found — Termux: pkg install ffmpeg")

    n = len(keyframe_paths)
    target = target_frames or n
    # Rate the stills enter at, so minterpolate stretches them to `target`.
    in_rate = max(0.1, fps * n / float(max(1, target)))

    listfile = out_path + ".concat.txt"
    with open(listfile, "w") as f:
        for p in keyframe_paths:
            f.write("file '%s'\nduration %.6f\n" % (os.path.abspath(p), 1.0 / in_rate))
        # hold the last key so minterpolate has a tail to solve into
        f.write("file '%s'\nduration %.6f\n" % (os.path.abspath(keyframe_paths[-1]),
                                                 2.0 / in_rate))
        f.write("file '%s'\n" % os.path.abspath(keyframe_paths[-1]))

    vf = ["scale=trunc(iw/2)*2:trunc(ih/2)*2"]
    if target > n:
        vf.append("minterpolate=fps=%d:mi_mode=mci:mc_mode=aobmc:"
                  "me_mode=bidir:vsbmc=1:search_param=32" % fps)
    else:
        vf.append("fps=%d" % fps)
    if lut_path and os.path.exists(lut_path):
        vf.append("lut3d=file=%s" % lut_path.replace(":", "\\:"))
    if grain and grain > 0:
        vf.append("noise=alls=%d:allf=t+u" % max(1, int(grain * 800)))

    # -frames:v pins the exact length; concat duration rounding otherwise
    # drifts a few frames per shot and the cut loses sync over a long picture.
    _run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0",
          "-i", listfile, "-vf", ",".join(vf),
          "-c:v", "libx264", "-preset", "medium", "-crf", "18",
          "-pix_fmt", "yuv420p", "-r", str(fps),
          "-frames:v", str(target), out_path], log)
    os.remove(listfile)
    return out_path


def cut_together(shot_paths, out_path, log=print):
    """Concatenate finished shots into the picture."""
    if not shot_paths:
        raise ValueError("no shots to cut")
    if len(shot_paths) == 1:
        shutil.copy(shot_paths[0], out_path)
        return out_path
    listfile = out_path + ".cut.txt"
    with open(listfile, "w") as f:
        for p in shot_paths:
            f.write("file '%s'\n" % os.path.abspath(p))
    _run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0",
          "-i", listfile, "-c", "copy", out_path], log)
    os.remove(listfile)
    return out_path


def contact_sheet(frame_paths, out_path, cols=4, log=print):
    """A single-image board of the keyframes. This is the Keyframes deliverable."""
    if not frame_paths:
        raise ValueError("no frames")
    rows = (len(frame_paths) + cols - 1) // cols
    listfile = out_path + ".sheet.txt"
    with open(listfile, "w") as f:
        for p in frame_paths:
            f.write("file '%s'\nduration 1\n" % os.path.abspath(p))
    _run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listfile,
          "-vf", "scale=480:-1,tile=%dx%d:padding=8:color=0x0B0E14" % (cols, rows),
          "-frames:v", "1", out_path], log)
    os.remove(listfile)
    return out_path


def render_plan(plan, frames_dir, out_dir, log=print):
    """
    Full render. Expects frames_dir already populated by diffusion.generate_batch.
    Writes shot mp4s, the cut picture, the LUT and a contact sheet.
    """
    os.makedirs(out_dir, exist_ok=True)
    lut = os.path.join(out_dir, "soulhex_%s.cube" % plan.grade.anchor.lstrip("#"))
    plan.grade.write_cube(lut)
    log("LUT   %s" % lut)

    shot_files, all_keys = [], []
    for s in plan.shots:
        keys = sorted(f for f in os.listdir(frames_dir)
                      if f.startswith("s%02d_" % s["index"]) and f.endswith(".png"))
        if not keys:
            log("shot %02d: no frames, skipped" % s["index"])
            continue
        paths = [os.path.join(frames_dir, k) for k in keys]
        all_keys.extend(paths)
        dst = os.path.join(out_dir, "shot_%02d.mp4" % s["index"])
        log("shot %02d: %d keys -> %d frames" % (s["index"], len(paths), s["motion"].frames))
        build_shot(paths, dst, fps=plan.fps, target_frames=s["motion"].frames,
                   lut_path=lut, grain=plan.grade.grain, log=log)
        shot_files.append(dst)

    if not shot_files:
        raise RuntimeError("nothing rendered — no frames found in %s" % frames_dir)

    picture = os.path.join(out_dir, "PICTURE.mp4")
    cut_together(shot_files, picture, log)
    log("cut   %s" % picture)

    sheet = os.path.join(out_dir, "keyframes.png")
    try:
        contact_sheet(all_keys[:24], sheet, log=log)
        log("board %s" % sheet)
    except Exception as e:
        log("contact sheet skipped: %s" % e)
        sheet = None

    return {"picture": picture, "shots": shot_files, "lut": lut, "board": sheet}


if __name__ == "__main__":
    print("ffmpeg:", "found" if have_ffmpeg() else "MISSING — pkg install ffmpeg")
