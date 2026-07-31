"""
OMNISTUDIOSMAX :: LENS MATRIX
16 focal lengths x 9 T-stops x 9 movements = 1,296 lens configurations.

Every configuration resolves to a stable ID (OMNI-L0000 .. OMNI-L1295) and
carries real optical metadata that compiles down into prompt language.
No network. No dependencies.
"""

import math

# ARRI Master Prime / Cooke S4 style cinema prime set.
FOCALS = [8, 12, 14, 18, 21, 24, 28, 32, 35, 40, 50, 65, 75, 100, 135, 200]

# T-stops (transmission stops, what a DP actually pulls).
STOPS = [1.3, 1.4, 2.0, 2.8, 4.0, 5.6, 8.0, 11.0, 16.0]

# Camera movements. Each carries a temporal signature the Motion Engine reads.
MOVEMENTS = [
    ("static",    "locked-off tripod, zero camera movement",              0.00),
    ("pan",       "smooth horizontal pan on fluid head",                  0.35),
    ("tilt",      "vertical tilt revealing scale",                        0.30),
    ("push_in",   "slow dolly push-in on rails",                          0.22),
    ("pull_out",  "slow dolly pull-out revealing context",                0.22),
    ("truck",     "lateral tracking move parallel to subject",            0.45),
    ("crane",     "crane rising above the subject",                       0.55),
    ("handheld",  "handheld operator, organic micro-shake",               0.70),
    ("orbit",     "steadicam orbit circling the subject",                 0.65),
]

SENSOR_WIDTH_MM = 24.89  # Super 35 / ALEXA open gate horizontal


def _focal_character(f):
    """Optical personality of a focal length, in DP language."""
    if f <= 14:
        return ("ultra-wide", "extreme perspective distortion, curved field edges, "
                              "enormous depth, subject looms over compressed background")
    if f <= 24:
        return ("wide", "wide environmental framing, mild barrel character, "
                        "strong foreground-to-background separation")
    if f <= 35:
        return ("normal-wide", "natural reportage framing, gentle perspective, "
                               "context held with the subject")
    if f <= 50:
        return ("normal", "human-eye perspective, neutral rendering, no distortion")
    if f <= 85:
        return ("short telephoto", "flattering facial rendering, background begins to "
                                   "compress and fall away")
    if f <= 135:
        return ("telephoto", "compressed planes, background stacked tight behind subject, "
                             "creamy separation")
    return ("long telephoto", "extreme compression, background reduced to abstract "
                              "luminous field, isolated subject")


def _dof_character(stop, focal):
    """Depth of field description derived from actual optics."""
    # Hyperfocal-ish proxy: shallower with longer focal + wider stop.
    shallowness = (focal / 50.0) / stop
    if shallowness > 1.6:
        return ("razor", "razor-thin plane of focus, eyelashes sharp and ears already soft, "
                         "background dissolved into pure bokeh")
    if shallowness > 0.7:
        return ("shallow", "shallow depth of field, subject cleanly lifted off a "
                           "soft rendered background")
    if shallowness > 0.25:
        return ("moderate", "moderate depth of field, subject sharp with background "
                            "legible but soft")
    if shallowness > 0.08:
        return ("deep", "deep focus, foreground and background both holding detail")
    return ("infinite", "near-infinite depth of field, every plane critically sharp, "
                        "documentary clarity")


def _bokeh(stop, focal):
    if stop <= 1.4:
        return "large circular bokeh with cat's-eye vignetting toward frame edges"
    if stop <= 2.8:
        return "smooth round bokeh, gentle onion-ring structure"
    if stop <= 5.6:
        return "small defined bokeh, specular highlights holding shape"
    return "point-source highlights, nine-blade star flare on bright speculars"


def fov_degrees(focal):
    """Horizontal field of view on Super 35."""
    return math.degrees(2 * math.atan(SENSOR_WIDTH_MM / (2 * focal)))


class Lens:
    __slots__ = ("index", "id", "focal", "stop", "movement", "movement_desc",
                 "motion_energy", "focal_class", "focal_desc", "dof_class",
                 "dof_desc", "bokeh", "fov")

    def __init__(self, index, focal, stop, movement_tuple):
        name, desc, energy = movement_tuple
        self.index = index
        self.id = "OMNI-L%04d" % index
        self.focal = focal
        self.stop = stop
        self.movement = name
        self.movement_desc = desc
        self.motion_energy = energy
        self.focal_class, self.focal_desc = _focal_character(focal)
        self.dof_class, self.dof_desc = _dof_character(stop, focal)
        self.bokeh = _bokeh(stop, focal)
        self.fov = fov_degrees(focal)

    def designation(self):
        return "%dmm T%s / %s" % (self.focal, _fmt_stop(self.stop), self.movement)

    def to_prompt(self):
        """The optical layer of the final prompt."""
        return ("shot on %dmm %s cinema prime at T%s, %s, %s, %s, %s"
                % (self.focal, self.focal_class, _fmt_stop(self.stop),
                   self.focal_desc, self.dof_desc, self.bokeh, self.movement_desc))

    def to_dict(self):
        return {
            "id": self.id,
            "index": self.index,
            "focal_mm": self.focal,
            "t_stop": _fmt_stop(self.stop),
            "fov_deg": round(self.fov, 1),
            "movement": self.movement,
            "motion_energy": self.motion_energy,
            "focal_class": self.focal_class,
            "dof_class": self.dof_class,
            "designation": self.designation(),
            "prompt": self.to_prompt(),
        }


def _fmt_stop(s):
    return str(int(s)) if float(s).is_integer() else str(s)


def _build():
    matrix = []
    i = 0
    for f in FOCALS:
        for s in STOPS:
            for m in MOVEMENTS:
                matrix.append(Lens(i, f, s, m))
                i += 1
    return matrix


MATRIX = _build()
TOTAL = len(MATRIX)
assert TOTAL == 1296, "lens matrix must be exactly 1296, got %d" % TOTAL

_BY_ID = {l.id: l for l in MATRIX}


def get(lens_id):
    return _BY_ID.get(lens_id.upper())


def by_index(i):
    return MATRIX[i % TOTAL]


def find(focal=None, stop=None, movement=None):
    """Filter the turret."""
    out = MATRIX
    if focal is not None:
        out = [l for l in out if l.focal == focal]
    if stop is not None:
        out = [l for l in out if abs(l.stop - stop) < 1e-6]
    if movement is not None:
        out = [l for l in out if l.movement == movement]
    return out


def select(intent, seed=0):
    """
    Pick a lens from narrative intent. This is deterministic, not random —
    the same intent always mounts the same glass.
    """
    intent = (intent or "").lower()
    table = [
        (("establish", "landscape", "vista", "wide", "world", "city"), 18, 5.6, "crane"),
        (("intimate", "closeup", "close-up", "face", "portrait", "eyes"), 100, 1.4, "push_in"),
        (("tension", "confront", "standoff", "threat"), 75, 2.0, "push_in"),
        (("chaos", "fight", "run", "chase", "panic"), 24, 2.8, "handheld"),
        (("reveal", "discover", "unveil", "appears"), 32, 2.8, "pull_out"),
        (("product", "detail", "macro", "texture", "fabric"), 100, 2.8, "static"),
        (("fashion", "editorial", "model", "runway", "pose"), 85, 1.4, "static"),
        (("hero", "power", "monument", "godhead", "throne"), 35, 4.0, "orbit"),
        (("travel", "journey", "walk", "move", "follow"), 40, 2.8, "truck"),
        (("scale", "tower", "vast", "cosmic", "infinite"), 14, 8.0, "tilt"),
    ]
    for keys, f, s, m in table:
        if any(k in intent for k in keys):
            hits = find(focal=_snap_focal(f), stop=s, movement=m)
            if hits:
                return hits[0]
    return by_index((abs(hash(intent)) + seed * 37) % TOTAL)


def _snap_focal(f):
    return min(FOCALS, key=lambda x: abs(x - f))


def stats():
    return {
        "total": TOTAL,
        "focals": len(FOCALS),
        "stops": len(STOPS),
        "movements": len(MOVEMENTS),
        "focal_list": FOCALS,
        "stop_list": [_fmt_stop(s) for s in STOPS],
        "movement_list": [m[0] for m in MOVEMENTS],
    }


if __name__ == "__main__":
    import json
    print(json.dumps(stats(), indent=2))
    print()
    for probe in ["establishing shot of a drowned city",
                  "intimate close-up on her eyes",
                  "chaotic chase through the market"]:
        l = select(probe)
        print("%-40s -> %s  %s" % (probe[:38], l.id, l.designation()))
