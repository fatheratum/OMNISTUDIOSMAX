"""
OMNISTUDIOSMAX :: REASONING ENGINE
The cinematic logic layer. Nothing generates until this has decided everything.

Given a concept it produces: narrative beats -> a shot list -> a lens, a grade,
a physics model, a lighting curve and a motion plan per shot -> continuity
checks across cuts. The diffusion backend is downstream and dumb; all the
filmmaking happens here.

Runs fully offline and deterministic by default (rule-based film grammar).
If OMNI_LLM_KEY is set it will ask an LLM for the beat breakdown instead and
fall back silently on any failure.

No dependencies.
"""

import json
import os
import re

import lens as lensmod
import soul_hex
import soul_id
import motion as motionmod

# Beat templates. Each is a real dramatic structure, not decoration.
STRUCTURES = {
    "three_act": [
        ("establish",  "Establish the world and its rule", 0.14, "wide",   "crane",    5.6),
        ("introduce",  "Introduce the subject inside that world", 0.14, "medium", "truck", 2.8),
        ("disturb",    "Something breaks the rule", 0.14, "close",  "push_in",  2.0),
        ("escalate",   "Consequence compounds", 0.16, "medium", "handheld", 2.8),
        ("crisis",     "The subject is cornered", 0.14, "close",  "handheld", 1.4),
        ("turn",       "The subject chooses", 0.14, "close",  "static",   1.4),
        ("resolve",    "The world after the choice", 0.14, "wide",   "pull_out", 8.0),
    ],
    "kishotenketsu": [
        ("ki",    "Introduce, no conflict", 0.25, "wide",   "static",  5.6),
        ("sho",   "Develop the same subject", 0.25, "medium", "pan",     2.8),
        ("ten",   "An unrelated element arrives and recontextualizes", 0.25, "wide", "tilt", 4.0),
        ("ketsu", "The two halves reconcile", 0.25, "close",  "push_in", 2.0),
    ],
    "spot": [
        ("hook",    "Stop the scroll in the first beat", 0.30, "close",  "handheld", 1.4),
        ("promise", "Show what it does", 0.40, "medium", "orbit",    2.8),
        ("payoff",  "Land the brand", 0.30, "wide",   "static",   8.0),
    ],
    "lookbook": [
        ("silhouette", "Full-length silhouette against clean ground", 0.25, "wide", "static", 5.6),
        ("texture",    "Fabric and construction detail", 0.25, "close",  "push_in", 2.8),
        ("motion",     "The garment in movement", 0.25, "medium", "truck",   2.0),
        ("portrait",   "Face and attitude", 0.25, "close",  "static",  1.4),
    ],
    "single": [("frame", "One decisive frame", 1.0, "medium", "static", 2.8)],
}

# Shot size -> focal bias and framing language.
SIZES = {
    "wide":   (18, "wide establishing frame, subject small in a large field"),
    "medium": (40, "medium shot, subject from the waist, environment still legible"),
    "close":  (100, "close shot, face filling the frame, background abstracted"),
}

CUT_RULES = {
    # (from_size, to_size) -> continuity note
    ("wide", "close"): "hard scale jump — hold an extra beat before the cut so it reads as intent",
    ("close", "wide"): "release cut — the widening should answer a question the close shot asked",
    ("wide", "wide"): "risk of a jump cut — change angle by at least 30 degrees",
    ("close", "close"): "shot/reverse rhythm — keep the eyeline consistent across the cut",
}


def _keywords(text):
    return [w for w in re.findall(r"[a-z']+", (text or "").lower()) if len(w) > 3]


def _mood_of(concept):
    """Pull the dominant mood word out of a concept line."""
    m = concept.lower()
    for word in ("cosmic", "noir", "neon", "apocalypse", "luxury", "fashion",
                 "dream", "nature", "blood", "cold", "warm"):
        if word in m:
            return word
    return m


# A shot size is a focal range, not a single number. The concept may move the
# focal inside its band but can never push a close-up onto a 40mm.
BANDS = {"wide": (8, 24), "medium": (28, 50), "close": (65, 200)}


def _band_clamp(size, focal):
    lo, hi = BANDS[size]
    return max(lo, min(hi, focal))


def _physics_for(beat_text, concept, size):
    """Beat description decides. Concept only breaks a tie."""
    for text, weight in ((beat_text.lower(), 2), (concept.lower(), 1)):
        if any(k in text for k in ("fall", "drop", "collapse", "plummet", "cornered")):
            return "fall" if weight == 2 else "breathe"
        if any(k in text for k in ("walk", "approach", "run", "cross", "enter", "escape")):
            return "walk"
        if any(k in text for k in ("float", "suspend", "weightless", "drift", "orbit", "flood")):
            return "float"
        if any(k in text for k in ("movement", "moves", "motion")):
            return "walk"
    return "breathe" if size == "close" else "none"


def _light_for(beat_index, total, mood, beat_name):
    """Light drifts across the picture so the arc is visible in exposure alone."""
    m = mood.lower()
    if "noir" in m or "blood" in m:
        return "interrogation" if beat_name in ("crisis", "turn", "disturb") else "storm"
    if "apocalypse" in m:
        return "storm"
    if "firelight" in m or "warm" in m:
        return "firelight"
    u = beat_index / max(1, total - 1)
    if u < 0.2:
        return "sunrise"
    if u > 0.75:
        return "sunset"
    return "storm" if beat_name in ("escalate", "crisis") else "steady"


class Plan:
    def __init__(self, concept, structure, duration, fps, grade, soul, shots, meta):
        self.concept, self.structure = concept, structure
        self.duration, self.fps = duration, fps
        self.grade, self.soul, self.shots = grade, soul, shots
        self.meta = meta

    def total_cost(self):
        keys = sum(s["motion"].cost()["keyframes"] for s in self.shots)
        frames = sum(s["motion"].frames for s in self.shots)
        return {"shots": len(self.shots), "frames": frames, "keyframes": keys,
                "interpolated": frames - keys,
                "savings": "%.1fx" % (frames / max(1, keys))}

    def to_dict(self):
        return {
            "concept": self.concept,
            "structure": self.structure,
            "duration_s": self.duration,
            "fps": self.fps,
            "grade": self.grade.to_dict(),
            "soul": self.soul.to_dict() if self.soul else None,
            "cost": self.total_cost(),
            "meta": self.meta,
            "shots": [{
                "index": s["index"], "beat": s["beat"], "intent": s["intent"],
                "size": s["size"], "seconds": s["seconds"],
                "lens": s["lens"].to_dict(),
                "physics": s["physics"], "light": s["light"],
                "continuity": s["continuity"],
                "cost": s["motion"].cost(),
                "prompt": s["prompt"],
            } for s in self.shots]
        }


def plan(concept, structure="three_act", duration=12.0, fps=24,
         mood=None, character=None, anchor_hex=None, stock=None, seed=0):
    """
    The full pre-visualization pass. Returns a Plan with every decision fixed.
    Nothing here touches the network.
    """
    beats = STRUCTURES.get(structure, STRUCTURES["three_act"])
    mood = mood or _mood_of(concept)

    grade = soul_hex.from_mood(mood)
    if anchor_hex:
        grade = soul_hex.Grade(anchor_hex, grade.scheme, stock or grade.stock)
    elif stock:
        grade = soul_hex.Grade(grade.anchor, grade.scheme, stock)

    soul = soul_id.get(character) if character else None

    shots, prev_size = [], None
    for i, (name, description, weight, size, movement, stop) in enumerate(beats):
        seconds = round(duration * weight, 3)

        # Camera behavior follows dramatic function. Subject matter only nudges
        # the focal length inside the size band the beat already demands.
        bias_focal, framing = SIZES[size]
        nudge = lensmod.select(description + " " + concept, seed=seed + i)
        focal = _band_clamp(size, nudge.focal)

        hits = lensmod.find(focal=lensmod._snap_focal(focal), stop=stop, movement=movement)
        L = hits[0] if hits else nudge

        phys = _physics_for(description, concept, size)
        light = _light_for(i, len(beats), mood, name)
        m = motionmod.build_shot(i, seconds, fps, L, phys, light, seed=seed + i)

        continuity = CUT_RULES.get((prev_size, size), "clean cut, no continuity conflict") \
            if prev_size else "opening frame, no incoming cut"
        prev_size = size

        shots.append({
            "index": i, "beat": name, "intent": description, "size": size,
            "framing": framing, "seconds": seconds, "lens": L,
            "physics": phys, "light": light, "motion": m,
            "continuity": continuity,
            "prompt": None,  # filled by prompt_compiler
        })

    meta = {"mood": mood, "beats": len(beats), "seed": seed,
            "planner": "deterministic-film-grammar"}

    llm = _llm_beats(concept, structure)
    if llm:
        for i, s in enumerate(shots):
            if i < len(llm):
                s["intent"] = llm[i]
        meta["planner"] = "llm-assisted"

    return Plan(concept, structure, duration, fps, grade, soul, shots, meta)


def _llm_beats(concept, structure):
    """Optional. Silent no-op without a key or on any failure."""
    key = os.environ.get("OMNI_LLM_KEY")
    if not key:
        return None
    try:
        import urllib.request
        beats = STRUCTURES.get(structure, STRUCTURES["three_act"])
        prompt = (
            "You are a director breaking a concept into shots. Concept: %s\n"
            "Return ONLY a JSON array of %d strings, one concrete visual "
            "description per beat, no preamble, no markdown. Beats: %s"
            % (concept, len(beats), ", ".join(b[0] for b in beats)))
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=json.dumps({"model": "claude-sonnet-4-6", "max_tokens": 1000,
                             "messages": [{"role": "user", "content": prompt}]}).encode(),
            headers={"content-type": "application/json", "x-api-key": key,
                     "anthropic-version": "2023-06-01"})
        with urllib.request.urlopen(req, timeout=25) as r:
            data = json.loads(r.read())
        text = "".join(b.get("text", "") for b in data.get("content", []))
        text = text.replace("```json", "").replace("```", "").strip()
        out = json.loads(text)
        return out if isinstance(out, list) else None
    except Exception:
        return None


def storyboard(p):
    """Keyframes-only text board. This is the Keyframes product surface."""
    lines = ["OMNISTUDIOSMAX :: STORYBOARD",
             "CONCEPT  %s" % p.concept,
             "STRUCT   %s / %ss / %dfps / %s" % (p.structure, p.duration, p.fps,
                                                 p.grade.stock),
             "GRADE    %s  %s" % (p.grade.anchor,
                                  " ".join(p.grade.to_dict()["swatches"])),
             ""]
    for s in p.shots:
        c = s["motion"].cost()
        lines.append("[%02d] %-10s %-6s %5.2fs  %s" %
                     (s["index"] + 1, s["beat"].upper(), s["size"],
                      s["seconds"], s["lens"].designation()))
        lines.append("     %s" % s["intent"])
        lines.append("     light:%s  physics:%s  %d frames / %d keys"
                     % (s["light"], s["physics"], c["frames"], c["keyframes"]))
        lines.append("     cut: %s" % s["continuity"])
        lines.append("")
    t = p.total_cost()
    lines.append("TOTAL %d shots  %d frames  %d diffusion calls  %s cheaper than per-frame"
                 % (t["shots"], t["frames"], t["keyframes"], t["savings"]))
    return "\n".join(lines)


if __name__ == "__main__":
    p = plan("a drowned cathedral city where the last archivist walks the flooded nave",
             structure="three_act", duration=12, fps=24, mood="cosmic")
    print(storyboard(p))
