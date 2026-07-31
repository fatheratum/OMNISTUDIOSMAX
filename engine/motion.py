"""
OMNISTUDIOSMAX :: MOTION ENGINE
Temporal consistency layer.

This does not hallucinate motion — it computes it. For every frame of every
shot it solves the camera transform, the subject's physics, and the light
change, then decides which frames get diffused (keyframes) and which get
interpolated. Output is a frame-level directive table the render stage executes.

Keyframe cadence is the whole trick: generating all 24-60 frames per second
independently is what makes AI video morph and boil. We diffuse sparse anchors
and let optical-flow interpolation solve the in-betweens, which is both
temporally stable and roughly 8x cheaper.

No network. No dependencies.
"""

import math

G = 9.80665  # m/s^2


def ease(t, kind="inout"):
    t = max(0.0, min(1.0, t))
    if kind == "linear":
        return t
    if kind == "in":
        return t * t
    if kind == "out":
        return 1 - (1 - t) ** 2
    if kind == "expo":
        return 0.0 if t == 0 else 2 ** (10 * (t - 1))
    return 3 * t * t - 2 * t * t * t  # smoothstep


# Movement -> per-second camera delta. (dolly_z, truck_x, boom_y, pan_deg, tilt_deg, roll_deg)
MOVE_RATE = {
    "static":   (0.00, 0.00, 0.00,  0.0,  0.0, 0.0),
    "pan":      (0.00, 0.00, 0.00,  6.0,  0.0, 0.0),
    "tilt":     (0.00, 0.00, 0.00,  0.0,  4.5, 0.0),
    "push_in":  (0.28, 0.00, 0.00,  0.0,  0.0, 0.0),
    "pull_out": (-0.28, 0.00, 0.00, 0.0,  0.0, 0.0),
    "truck":    (0.00, 0.42, 0.00,  0.0,  0.0, 0.0),
    "crane":    (0.00, 0.00, 0.34,  0.0, -2.2, 0.0),
    "handheld": (0.04, 0.03, 0.02,  1.1,  0.9, 0.4),
    "orbit":    (0.00, 0.38, 0.02, -7.5,  0.0, 0.0),
}


def _shake(frame, energy, seed=0):
    """Deterministic handheld noise. Layered sines, no RNG, fully reproducible."""
    if energy <= 0:
        return (0.0, 0.0, 0.0)
    p = frame * 0.37 + seed * 1.7
    x = (math.sin(p * 2.1) * 0.6 + math.sin(p * 5.3) * 0.3 + math.sin(p * 11.7) * 0.1)
    y = (math.cos(p * 1.9) * 0.6 + math.cos(p * 4.7) * 0.3 + math.cos(p * 13.1) * 0.1)
    r = math.sin(p * 3.3) * 0.5
    k = energy * 0.9
    return (x * k, y * k, r * k * 0.4)


class Physics:
    """
    Parametric subject motion. Each body gets a curve solved per frame so the
    Motion Engine can state where a thing IS, not guess where it drifted to.
    """

    def __init__(self, mode="none", amplitude=1.0, period=2.0, y0=0.0, v0=0.0):
        self.mode, self.amplitude, self.period = mode, amplitude, period
        self.y0, self.v0 = y0, v0

    def at(self, t):
        if self.mode == "fall":
            y = self.y0 + self.v0 * t - 0.5 * G * t * t
            return {"y": max(0.0, y), "vy": self.v0 - G * t,
                    "state": "grounded" if y <= 0 else "airborne"}
        if self.mode == "walk":
            # gait cycle: vertical bob at 2x stride frequency
            f = 1.0 / max(0.2, self.period)
            return {"y": abs(math.sin(2 * math.pi * f * t)) * 0.05 * self.amplitude,
                    "phase": (t * f) % 1.0, "state": "walking"}
        if self.mode == "breathe":
            f = 1.0 / max(0.5, self.period)
            return {"y": math.sin(2 * math.pi * f * t) * 0.012 * self.amplitude,
                    "state": "idle"}
        if self.mode == "float":
            f = 1.0 / max(1.0, self.period)
            return {"y": math.sin(2 * math.pi * f * t) * 0.18 * self.amplitude,
                    "state": "suspended"}
        if self.mode == "orbitals":
            f = 1.0 / max(1.0, self.period)
            a = 2 * math.pi * f * t
            return {"x": math.cos(a) * self.amplitude, "z": math.sin(a) * self.amplitude,
                    "state": "orbiting"}
        return {"y": 0.0, "state": "static"}


class Light:
    """Lighting drift across the shot, so exposure doesn't flicker frame to frame."""

    def __init__(self, start_k=3200, end_k=3200, start_ev=0.0, end_ev=0.0, flicker=0.0):
        self.start_k, self.end_k = start_k, end_k
        self.start_ev, self.end_ev = start_ev, end_ev
        self.flicker = flicker

    def at(self, u, frame=0):
        e = ease(u)
        k = self.start_k + (self.end_k - self.start_k) * e
        ev = self.start_ev + (self.end_ev - self.start_ev) * e
        if self.flicker:
            ev += math.sin(frame * 2.9) * self.flicker * 0.25
        return {"kelvin": round(k), "ev": round(ev, 3),
                "desc": _kelvin_desc(k)}


def _kelvin_desc(k):
    if k < 2200:
        return "candle and ember light, deep orange"
    if k < 3000:
        return "warm tungsten practicals"
    if k < 4000:
        return "tungsten key, warm neutral"
    if k < 5200:
        return "mixed daylight balance"
    if k < 6800:
        return "clean daylight"
    return "cold overcast shade, blue-shifted"


class Shot:
    """One continuous take. Solves its own frame table."""

    def __init__(self, index, seconds, fps, lens, keyframe_every=None,
                 physics=None, light=None, seed=0):
        self.index = index
        self.seconds = float(seconds)
        self.fps = int(fps)
        self.lens = lens
        self.physics = physics or Physics("breathe")
        self.light = light or Light()
        self.seed = seed
        self.frames = max(1, round(self.seconds * self.fps))
        self.keyframe_every = keyframe_every or self._cadence()

    def _cadence(self):
        """
        Higher camera energy needs denser anchors or the interpolator smears.
        Locked-off shots can coast on very few keyframes.
        """
        e = getattr(self.lens, "motion_energy", 0.0)
        if e <= 0.05:
            return max(6, self.fps // 2)      # static: 2 keys/sec
        if e <= 0.35:
            return max(4, self.fps // 4)      # gentle: 4 keys/sec
        if e <= 0.6:
            return max(3, self.fps // 6)      # moving: 6 keys/sec
        return max(2, self.fps // 8)          # handheld/orbit: 8 keys/sec

    def transform(self, frame):
        t = frame / self.fps
        u = frame / max(1, self.frames - 1)
        e = ease(u)
        dz, dx, dy, pan, tilt, roll = MOVE_RATE.get(
            getattr(self.lens, "movement", "static"), MOVE_RATE["static"])
        sx, sy, sr = _shake(frame, getattr(self.lens, "motion_energy", 0.0)
                            if getattr(self.lens, "movement", "") == "handheld" else 0.0,
                            self.seed)
        return {
            "pos": [round(dx * self.seconds * e + sx * 0.01, 5),
                    round(dy * self.seconds * e + sy * 0.01, 5),
                    round(dz * self.seconds * e, 5)],
            "rot": [round(pan * self.seconds * e + sx * 0.4, 4),
                    round(tilt * self.seconds * e + sy * 0.3, 4),
                    round(roll * self.seconds * e + sr, 4)],
            "t": round(t, 4),
        }

    def frame_table(self):
        table = []
        for f in range(self.frames):
            t = f / self.fps
            u = f / max(1, self.frames - 1)
            is_key = (f % self.keyframe_every == 0) or f == self.frames - 1
            tr = self.transform(f)
            table.append({
                "frame": f,
                "t": round(t, 4),
                "keyframe": is_key,
                "transform": tr,
                "physics": self.physics.at(t),
                "light": self.light.at(u, f),
                "flow_from": None if is_key else (f // self.keyframe_every) * self.keyframe_every,
            })
        return table

    def keyframes(self):
        return [r for r in self.frame_table() if r["keyframe"]]

    def motion_prompt(self, frame_row):
        """Per-keyframe motion language appended to that frame's prompt."""
        tr = frame_row["transform"]
        ph = frame_row["physics"]
        li = frame_row["light"]
        bits = []
        mv = getattr(self.lens, "movement", "static")
        if mv != "static":
            prog = "beginning of" if frame_row["t"] < self.seconds * 0.33 else \
                   "middle of" if frame_row["t"] < self.seconds * 0.66 else "end of"
            bits.append("%s a %s" % (prog, getattr(self.lens, "movement_desc", mv)))
        if ph.get("state") not in ("static", "idle"):
            bits.append("subject %s" % ph.get("state"))
        bits.append(li["desc"])
        if abs(tr["rot"][0]) > 1.0:
            bits.append("camera rotated %.1f degrees off the opening frame" % tr["rot"][0])
        return ", ".join(bits)

    def cost(self):
        keys = len(self.keyframes())
        return {"frames": self.frames, "keyframes": keys,
                "interpolated": self.frames - keys,
                "diffusion_calls": keys,
                "savings": "%.1fx" % (self.frames / max(1, keys))}

    def to_dict(self):
        return {
            "index": self.index, "seconds": self.seconds, "fps": self.fps,
            "frames": self.frames, "keyframe_every": self.keyframe_every,
            "lens": self.lens.to_dict() if hasattr(self.lens, "to_dict") else str(self.lens),
            "cost": self.cost(),
        }


PHYSICS_PRESETS = {
    "none": Physics("none"), "breathe": Physics("breathe", 1.0, 4.0),
    "walk": Physics("walk", 1.0, 1.1), "fall": Physics("fall", v0=0.0, y0=12.0),
    "float": Physics("float", 1.0, 6.0), "orbit": Physics("orbitals", 2.0, 8.0),
}

LIGHT_PRESETS = {
    "steady": Light(3200, 3200), "sunset": Light(5400, 2100, 0.0, -1.4),
    "sunrise": Light(2400, 5600, -1.2, 0.4), "storm": Light(6500, 6500, 0.0, 0.0, 0.8),
    "firelight": Light(1900, 1900, 0.0, 0.0, 0.45),
    "interrogation": Light(4200, 4200, 0.0, -0.6),
}


def build_shot(index, seconds, fps, lens, physics="breathe", light="steady", seed=0):
    return Shot(index, seconds, fps, lens,
                physics=PHYSICS_PRESETS.get(physics, PHYSICS_PRESETS["breathe"]),
                light=LIGHT_PRESETS.get(light, LIGHT_PRESETS["steady"]),
                seed=seed)


if __name__ == "__main__":
    import json
    from lens import select
    l = select("intimate close-up on her eyes")
    s = build_shot(0, 3.0, 24, l, physics="breathe", light="sunset")
    print("lens:", l.designation())
    print("cost:", json.dumps(s.cost()))
    for r in s.keyframes()[:4]:
        print("  f%-3d t=%.2f  %s" % (r["frame"], r["t"], s.motion_prompt(r)[:78]))
