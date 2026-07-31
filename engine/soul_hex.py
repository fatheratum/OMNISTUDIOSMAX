"""
OMNISTUDIOSMAX :: SOUL HEX
Deterministic color control. One hex anchor in, a full grade out:
a five-stop palette, shadow/mid/highlight tinting, film-stock emulation,
prompt language, and a real .cube LUT that ffmpeg can apply.

No network. No dependencies.
"""

import colorsys

# Film stocks as (shadow_tint, highlight_tint, saturation, contrast, grain, description)
STOCKS = {
    "kodak_2383": ((0.02, -0.01, 0.05), (0.04, 0.02, -0.03), 1.06, 1.18, 0.012,
                   "Kodak Vision 2383 print stock, warm highlights, dense cyan-leaning blacks"),
    "kodak_5219": ((0.01, 0.00, 0.04), (0.05, 0.03, -0.02), 1.02, 1.10, 0.020,
                   "Kodak Vision3 500T tungsten negative, low-light latitude, fine warm grain"),
    "fuji_3510": ((-0.02, 0.01, 0.04), (0.02, 0.03, 0.01), 0.96, 1.08, 0.010,
                  "Fujifilm Eterna 3510, muted restrained palette, green-shifted midtones"),
    "portra_400": ((0.01, 0.00, 0.02), (0.06, 0.02, -0.04), 0.92, 0.96, 0.016,
                   "Kodak Portra 400, creamy skin rendition, soft rolled highlights"),
    "ektachrome": ((-0.01, -0.01, 0.05), (0.03, 0.01, -0.01), 1.22, 1.26, 0.008,
                   "Ektachrome reversal, punchy saturated slide-film color, crisp blacks"),
    "bleach_bypass": ((0.00, 0.00, 0.01), (0.01, 0.01, 0.01), 0.55, 1.42, 0.028,
                      "bleach bypass, silver retained, crushed desaturated steel palette"),
    "digital_clean": ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 1.00, 1.00, 0.000,
                      "clean digital capture, neutral scientific color, no stock emulation"),
}


# ---------- color primitives ----------

def hex_to_rgb(h):
    h = h.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        raise ValueError("bad hex: %s" % h)
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def rgb_to_hex(rgb):
    return "#%02X%02X%02X" % tuple(max(0, min(255, round(c * 255))) for c in rgb)


def _rotate(rgb, deg, sat_mul=1.0, val_mul=1.0):
    h, s, v = colorsys.rgb_to_hsv(*rgb)
    h = (h + deg / 360.0) % 1.0
    s = max(0.0, min(1.0, s * sat_mul))
    v = max(0.0, min(1.0, v * val_mul))
    return colorsys.hsv_to_rgb(h, s, v)


def _lum(rgb):
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


# ---------- palette ----------

SCHEMES = {
    "complementary":  [0, 180, 180, 30, -30],
    "analogous":      [0, 30, -30, 60, -60],
    "split":          [0, 150, 210, 15, -15],
    "triadic":        [0, 120, 240, 20, -20],
    "monochrome":     [0, 0, 0, 0, 0],
}

ROLES = ["key", "fill", "accent", "shadow", "highlight"]


def palette(anchor_hex, scheme="split"):
    """Five named color stops derived from one anchor."""
    base = hex_to_rgb(anchor_hex)
    offsets = SCHEMES.get(scheme, SCHEMES["split"])
    mods = [(1.00, 1.00), (0.75, 0.82), (1.15, 1.05), (0.60, 0.34), (0.35, 1.00)]
    out = {}
    for role, deg, (sm, vm) in zip(ROLES, offsets, mods):
        if scheme == "monochrome":
            sm = sm * (0.4 if role in ("fill", "highlight") else 1.0)
        c = _rotate(base, deg, sm, vm)
        out[role] = {"hex": rgb_to_hex(c), "rgb": [round(x, 4) for x in c],
                     "luma": round(_lum(c), 4)}
    return out


def _color_name(rgb):
    h, s, v = colorsys.rgb_to_hsv(*rgb)
    if s < 0.12:
        return "neutral " + ("charcoal" if v < 0.3 else "grey" if v < 0.7 else "bone white")
    deg = h * 360
    names = [(15, "red"), (40, "amber"), (65, "gold"), (95, "chartreuse"),
             (150, "green"), (185, "teal"), (215, "cyan"), (250, "blue"),
             (285, "violet"), (320, "magenta"), (361, "crimson")]
    hue = next(n for lim, n in names if deg < lim)
    tone = "deep " if v < 0.4 else "bright " if v > 0.8 else ""
    grade = "muted " if s < 0.4 else "saturated " if s > 0.8 else ""
    return (tone + grade + hue).strip()


# ---------- the grade ----------

class Grade:
    def __init__(self, anchor_hex, scheme="split", stock="kodak_2383",
                 lift=0.0, gamma=1.0, gain=1.0):
        self.anchor = rgb_to_hex(hex_to_rgb(anchor_hex))
        self.scheme = scheme if scheme in SCHEMES else "split"
        self.stock = stock if stock in STOCKS else "kodak_2383"
        self.palette = palette(self.anchor, self.scheme)
        self.lift, self.gamma, self.gain = lift, gamma, gain
        sh, hi, sat, con, grain, desc = STOCKS[self.stock]
        self.shadow_tint, self.highlight_tint = sh, hi
        self.saturation, self.contrast, self.grain, self.stock_desc = sat, con, grain, desc

    # tone mapping applied per channel
    def _apply(self, rgb):
        out = []
        l = _lum(rgb)
        for i, c in enumerate(rgb):
            c = c + self.lift * (1.0 - c)
            c = max(0.0, min(1.0, c)) ** (1.0 / max(0.05, self.gamma))
            c = c * self.gain
            # contrast around pivot 0.435 (scene-referred mid grey)
            c = 0.435 + (c - 0.435) * self.contrast
            # split tone: shadows and highlights pull opposite directions
            c += self.shadow_tint[i] * (1.0 - l) ** 2
            c += self.highlight_tint[i] * l ** 2
            out.append(max(0.0, min(1.0, c)))
        # saturation about resulting luma
        nl = _lum(out)
        out = [max(0.0, min(1.0, nl + (c - nl) * self.saturation)) for c in out]
        return tuple(out)

    def cube(self, size=17, title="OMNISTUDIOSMAX"):
        """Emit a real Iridas .cube 3D LUT. ffmpeg -vf lut3d=file=x.cube"""
        lines = ['TITLE "%s %s"' % (title, self.anchor),
                 "LUT_3D_SIZE %d" % size, "DOMAIN_MIN 0.0 0.0 0.0",
                 "DOMAIN_MAX 1.0 1.0 1.0", ""]
        n = size - 1
        for b in range(size):
            for g in range(size):
                for r in range(size):
                    c = self._apply((r / n, g / n, b / n))
                    lines.append("%.6f %.6f %.6f" % c)
        return "\n".join(lines) + "\n"

    def write_cube(self, path, size=17):
        with open(path, "w") as f:
            f.write(self.cube(size))
        return path

    def to_prompt(self):
        p = self.palette
        return ("color graded on a %s anchor, %s key against %s fill with %s accent, "
                "%s, shadows lifted toward %s and highlights rolling into %s, "
                "cohesive single-palette color script"
                % (_color_name(hex_to_rgb(self.anchor)),
                   _color_name(hex_to_rgb(p["key"]["hex"])),
                   _color_name(hex_to_rgb(p["fill"]["hex"])),
                   _color_name(hex_to_rgb(p["accent"]["hex"])),
                   self.stock_desc,
                   _color_name(hex_to_rgb(p["shadow"]["hex"])),
                   _color_name(hex_to_rgb(p["highlight"]["hex"]))))

    def ffmpeg_filter(self):
        """Grade without a LUT file, for quick previews."""
        return ("eq=saturation=%.3f:contrast=%.3f:gamma=%.3f:brightness=%.3f"
                % (self.saturation, self.contrast, self.gamma, self.lift * 0.5))

    def to_dict(self):
        return {
            "anchor": self.anchor, "scheme": self.scheme, "stock": self.stock,
            "stock_desc": self.stock_desc, "palette": self.palette,
            "saturation": self.saturation, "contrast": self.contrast,
            "grain": self.grain, "prompt": self.to_prompt(),
            "swatches": [self.palette[r]["hex"] for r in ROLES],
        }


def from_mood(mood):
    """Deterministic anchor + stock from a mood word. Same mood, same grade."""
    m = (mood or "").lower()
    table = [
        (("cold", "clinical", "sterile", "morgue", "lab"), "#2E4A5C", "split", "bleach_bypass"),
        (("warm", "nostalgic", "memory", "childhood", "summer"), "#C9762E", "analogous", "portra_400"),
        (("noir", "crime", "shadow", "detective", "rain"), "#1B2430", "monochrome", "bleach_bypass"),
        (("dream", "surreal", "vision", "trance"), "#7B4BC9", "triadic", "ektachrome"),
        (("cosmic", "space", "godhead", "infinite", "divine"), "#2B1B54", "split", "ektachrome"),
        (("nature", "forest", "organic", "growth"), "#3E6B3A", "analogous", "fuji_3510"),
        (("luxury", "fashion", "editorial", "gold"), "#C2A15B", "complementary", "portra_400"),
        (("apocalypse", "ruin", "ash", "war"), "#6B5540", "monochrome", "bleach_bypass"),
        (("neon", "cyber", "night", "city"), "#1BC8D4", "complementary", "ektachrome"),
        (("blood", "rage", "violence", "fire"), "#A32224", "split", "kodak_2383"),
    ]
    for keys, anchor, scheme, stock in table:
        if any(k in m for k in keys):
            return Grade(anchor, scheme, stock)
    return Grade("#3A5A78", "split", "kodak_2383")


if __name__ == "__main__":
    import json
    g = from_mood("cosmic godhead")
    print(json.dumps(g.to_dict(), indent=2)[:900])
    print("\nLUT head:")
    print("\n".join(g.cube(size=5).splitlines()[:9]))
