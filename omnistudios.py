#!/usr/bin/env python3
"""
OMNISTUDIOSMAX :: OPERATOR CONSOLE
Run it:  python3 omnistudios.py
Or fire a picture in one line:
  python3 omnistudios.py shoot "a drowned cathedral city" --duration 12 --fps 24
"""

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "engine"))

import lens as lensmod          # noqa: E402
import soul_hex                 # noqa: E402
import soul_id                  # noqa: E402
import reasoning                # noqa: E402
import prompt_compiler as pc    # noqa: E402
import diffusion                # noqa: E402
import render                   # noqa: E402
import trends as trendmod       # noqa: E402

STATE = os.path.join(HERE, "state")
OUT = os.path.join(HERE, "out")
soul_id.REGISTRY = os.path.join(STATE, "souls.json")
diffusion.CACHE = os.path.join(STATE, "frames")

C = {"d": "\033[2m", "b": "\033[1m", "a": "\033[33m", "g": "\033[32m",
     "r": "\033[31m", "x": "\033[0m"}
if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
    C = {k: "" for k in C}


def banner():
    print(C["a"] + r"""
  ___  __  __ _  _ ___ ___ _____ _   _ ___ ___ ___  ___ __  __  _   __  __
 / _ \|  \/  | \| |_ _/ __|_   _| | | |   \_ _/ _ \/ __|  \/  |/_\  \ \/ /
| (_) | |\/| | .` || |\__ \ | | | |_| | |) | | (_) \__ \ |\/| / _ \  >  <
 \___/|_|  |_|_|\_|___|___/ |_|  \___/|___/___\___/|___/_|  |_/_/ \_\/_/\_\
""" + C["x"] + C["d"] + "  cinematic logic layer · 1,296 lenses · built in Termux" + C["x"])


def _slug(s):
    return "".join(c if c.isalnum() else "_" for c in s.lower())[:40].strip("_")


# ---------- commands ----------

def cmd_plan(args):
    p = reasoning.plan(args.concept, args.structure, args.duration, args.fps,
                       args.mood, args.character, args.hex, args.stock, args.seed)
    pc.compile_plan(p)
    print(reasoning.storyboard(p))
    if args.json:
        path = os.path.join(OUT, _slug(args.concept), "plan.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(p.to_dict(), f, indent=2)
        print("\nplan  %s" % path)
    return p


def cmd_shoot(args):
    t0 = time.time()
    p = reasoning.plan(args.concept, args.structure, args.duration, args.fps,
                       args.mood, args.character, args.hex, args.stock, args.seed)
    pc.compile_plan(p)
    print(reasoning.storyboard(p))

    job_dir = os.path.join(OUT, _slug(args.concept))
    frames_dir = os.path.join(job_dir, "frames")
    os.makedirs(frames_dir, exist_ok=True)
    with open(os.path.join(job_dir, "plan.json"), "w") as f:
        json.dump(p.to_dict(), f, indent=2)

    jobs = pc.compile_all_keyframes(p)
    print("\n%sGENERATING%s %d keyframes -> %s\n" % (C["b"], C["x"], len(jobs), frames_dir))
    if args.dry_run:
        print("dry run — no calls made")
        for j in jobs[:3]:
            print("  s%02d f%04d seed=%d\n    %s\n" % (j["shot"], j["frame"], j["seed"],
                                                      j["prompt"][:150]))
        return

    diffusion.generate_batch(jobs, frames_dir, args.width, args.height)

    print("\n%sRENDERING%s\n" % (C["b"], C["x"]))
    if not render.have_ffmpeg():
        print(C["r"] + "ffmpeg missing. Run: pkg install ffmpeg" + C["x"])
        print("Frames are in %s — render later with: python3 omnistudios.py render %s"
              % (frames_dir, _slug(args.concept)))
        return
    res = render.render_plan(p, frames_dir, job_dir)
    print("\n%sPICTURE%s %s   (%.0fs)" % (C["g"], C["x"], res["picture"], time.time() - t0))


def cmd_render(args):
    job_dir = os.path.join(OUT, args.job)
    plan_file = os.path.join(job_dir, "plan.json")
    if not os.path.exists(plan_file):
        print("no plan.json in %s" % job_dir)
        return
    with open(plan_file) as f:
        d = json.load(f)
    p = reasoning.plan(d["concept"], d["structure"], d["duration_s"], d["fps"],
                       d["meta"]["mood"],
                       d["soul"]["name"] if d.get("soul") else None,
                       d["grade"]["anchor"], d["grade"]["stock"], d["meta"]["seed"])
    pc.compile_plan(p)
    res = render.render_plan(p, os.path.join(job_dir, "frames"), job_dir)
    print("\n%sPICTURE%s %s" % (C["g"], C["x"], res["picture"]))


def cmd_lens(args):
    if args.id:
        l = lensmod.get(args.id)
        print(json.dumps(l.to_dict(), indent=2) if l else "no such lens")
        return
    if args.find:
        hits = lensmod.select(args.find)
        print("%s  %s\n  %s" % (hits.id, hits.designation(), hits.to_prompt()))
        return
    s = lensmod.stats()
    print("%sTURRET%s %d configurations" % (C["b"], C["x"], s["total"]))
    print("  %d focals   %s" % (s["focals"], " ".join(str(f) for f in s["focal_list"])))
    print("  %d stops    T%s" % (s["stops"], "  T".join(s["stop_list"])))
    print("  %d moves    %s" % (s["movements"], "  ".join(s["movement_list"])))


def cmd_soul(args):
    if args.list:
        souls = soul_id.all_souls()
        if not souls:
            print("no characters registered")
        for s in souls:
            print("%s  %-18s seed=%d" % (s.id, s.name, s.seed))
            print("   %s" % s.token()[:110])
        return
    if args.forget:
        print("forgotten" if soul_id.forget(args.forget) else "not found")
        return
    if not args.name:
        print("give --name, or --list")
        return
    traits = {}
    print("Describe %s. Blank to skip." % args.name)
    for axis in soul_id.AXES:
        traits[axis] = input("  %-9s > " % axis).strip()
    s = soul_id.register(args.name, **traits)
    print("\n%s%s%s  seed=%d\n%s" % (C["g"], s.id, C["x"], s.seed, s.token()))


def cmd_hex(args):
    g = soul_hex.from_mood(args.mood) if args.mood else \
        soul_hex.Grade(args.anchor, args.scheme, args.stock)
    d = g.to_dict()
    print("%sSOUL HEX%s  %s  %s / %s" % (C["b"], C["x"], d["anchor"], d["scheme"], d["stock"]))
    for role in soul_hex.ROLES:
        h = d["palette"][role]["hex"]
        r, gg, b = soul_hex.hex_to_rgb(h)
        print("  \033[48;2;%d;%d;%dm    \033[0m %-10s %s"
              % (r * 255, gg * 255, b * 255, role, h))
    print("\n%s" % d["prompt"])
    if args.lut:
        os.makedirs(STATE, exist_ok=True)
        path = g.write_cube(os.path.join(STATE, "soulhex_%s.cube" % d["anchor"].lstrip("#")))
        print("\nLUT %s\n  ffmpeg -i in.mp4 -vf lut3d=file=%s out.mp4" % (path, path))


def cmd_trends(args):
    print("%sHARVEST%s" % (C["b"], C["x"]))
    h = trendmod.harvest(args.sources.split(","))
    print("\n%sCONCEPTS%s" % (C["b"], C["x"]))
    for c in trendmod.to_concepts(h, args.count):
        print("  [%s] %s" % (c["source"], c["concept"]))
        print("       mood=%s  structure=%s" % (c["mood"], c["structure"]))


def cmd_probe(args):
    print("%sBACKENDS%s" % (C["b"], C["x"]))
    diffusion.probe()
    print("\n%sFFMPEG%s   %s" % (C["b"], C["x"],
                                 "found" if render.have_ffmpeg() else
                                 C["r"] + "MISSING — pkg install ffmpeg" + C["x"]))
    print("%sLENSES%s   %d" % (C["b"], C["x"], lensmod.TOTAL))
    print("%sSOULS%s    %d registered" % (C["b"], C["x"], len(soul_id.all_souls())))


def cmd_serve(args):
    import server
    server.serve(args.port)


# ---------- menu ----------

MENU = """
  1  shoot      concept -> storyboard -> frames -> picture
  2  plan       storyboard only, no generation
  3  trends     harvest what's live, turn it into concepts
  4  soul       register a character (Soul ID)
  5  hex        build a grade + LUT (Soul HEX)
  6  turret     browse the 1,296 lenses
  7  probe      what's reachable right now
  8  serve      start the studio UI
  0  exit
"""


def menu():
    banner()
    while True:
        print(MENU)
        try:
            ch = input(C["a"] + "  omni > " + C["x"]).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        try:
            if ch in ("0", "q", "exit"):
                return
            elif ch == "1":
                concept = input("  concept  > ").strip()
                if not concept:
                    continue
                dur = input("  seconds  [12] > ").strip() or "12"
                fps = input("  fps      [24] > ").strip() or "24"
                struct = input("  structure [three_act] > ").strip() or "three_act"
                char = input("  character (blank=none) > ").strip() or None
                cmd_shoot(argparse.Namespace(
                    concept=concept, structure=struct, duration=float(dur),
                    fps=int(fps), mood=None, character=char, hex=None, stock=None,
                    seed=0, width=1024, height=576, dry_run=False))
            elif ch == "2":
                concept = input("  concept > ").strip()
                if concept:
                    cmd_plan(argparse.Namespace(
                        concept=concept, structure="three_act", duration=12.0, fps=24,
                        mood=None, character=None, hex=None, stock=None, seed=0, json=True))
            elif ch == "3":
                cmd_trends(argparse.Namespace(sources="google,reddit,wikipedia", count=5))
            elif ch == "4":
                name = input("  name > ").strip()
                if name:
                    cmd_soul(argparse.Namespace(name=name, list=False, forget=None))
            elif ch == "5":
                mood = input("  mood (or blank for hex) > ").strip()
                anchor = "" if mood else input("  hex > ").strip() or "#3A5A78"
                cmd_hex(argparse.Namespace(mood=mood or None, anchor=anchor,
                                           scheme="split", stock="kodak_2383", lut=True))
            elif ch == "6":
                cmd_lens(argparse.Namespace(id=None, find=None))
            elif ch == "7":
                cmd_probe(None)
            elif ch == "8":
                cmd_serve(argparse.Namespace(port=8787))
        except KeyboardInterrupt:
            print("\n  cancelled")
        except Exception as e:
            print(C["r"] + "  error: %s" % e + C["x"])


def main():
    ap = argparse.ArgumentParser(prog="omnistudios", description="OMNISTUDIOSMAX")
    sub = ap.add_subparsers(dest="cmd")

    def common(s):
        s.add_argument("concept")
        s.add_argument("--structure", default="three_act",
                       choices=list(reasoning.STRUCTURES))
        s.add_argument("--duration", type=float, default=12.0)
        s.add_argument("--fps", type=int, default=24)
        s.add_argument("--mood", default=None)
        s.add_argument("--character", default=None)
        s.add_argument("--hex", default=None)
        s.add_argument("--stock", default=None, choices=list(soul_hex.STOCKS) + [None])
        s.add_argument("--seed", type=int, default=0)
        return s

    s = common(sub.add_parser("shoot"))
    s.add_argument("--width", type=int, default=1024)
    s.add_argument("--height", type=int, default=576)
    s.add_argument("--dry-run", action="store_true")

    s = common(sub.add_parser("plan"))
    s.add_argument("--json", action="store_true")

    s = sub.add_parser("render"); s.add_argument("job")
    s = sub.add_parser("lens"); s.add_argument("--id"); s.add_argument("--find")
    s = sub.add_parser("soul")
    s.add_argument("--name"); s.add_argument("--list", action="store_true")
    s.add_argument("--forget")
    s = sub.add_parser("hex")
    s.add_argument("--mood"); s.add_argument("--anchor", default="#3A5A78")
    s.add_argument("--scheme", default="split", choices=list(soul_hex.SCHEMES))
    s.add_argument("--stock", default="kodak_2383", choices=list(soul_hex.STOCKS))
    s.add_argument("--lut", action="store_true")
    s = sub.add_parser("trends")
    s.add_argument("--sources", default="google,reddit,wikipedia")
    s.add_argument("--count", type=int, default=5)
    sub.add_parser("probe")
    s = sub.add_parser("serve"); s.add_argument("--port", type=int, default=8787)

    args = ap.parse_args()
    if not args.cmd:
        return menu()
    return globals()["cmd_" + args.cmd](args)


if __name__ == "__main__":
    main()
