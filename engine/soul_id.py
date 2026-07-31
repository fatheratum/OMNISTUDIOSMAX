"""
OMNISTUDIOSMAX :: SOUL ID
Character consistency. A character is registered once; every shot afterward
injects the identical identity block and the identical locked seed, so the
diffusion backend lands on the same face across the whole picture.

Consistency here is enforced by two levers the backends actually honor:
  1. a frozen seed derived from the character name (never re-rolled), and
  2. a verbatim identity token block prepended to every prompt.

No network. No dependencies. Registry is a flat JSON file.
"""

import hashlib
import json
import os
import time

REGISTRY = os.environ.get("OMNI_SOULID_REGISTRY",
                          os.path.expanduser("~/OMNISTUDIOSMAX/state/souls.json"))

# Fixed axes. Order is frozen — reordering would change every existing token.
AXES = ["age", "build", "face", "hair", "eyes", "skin", "wardrobe", "signature"]


def _seed(name):
    """Stable 32-bit seed from a name. Same name, same face, forever."""
    d = hashlib.sha256(("OMNISOUL::" + name.strip().lower()).encode()).digest()
    return int.from_bytes(d[:4], "big") % 2_147_483_647


def _fingerprint(traits):
    payload = "|".join("%s=%s" % (k, traits.get(k, "")) for k in AXES)
    return hashlib.sha1(payload.encode()).hexdigest()[:12].upper()


class Soul:
    def __init__(self, name, traits=None, seed=None, created=None):
        self.name = name.strip()
        self.traits = {k: (traits or {}).get(k, "").strip() for k in AXES}
        self.seed = seed if seed is not None else _seed(self.name)
        self.created = created or int(time.time())

    @property
    def id(self):
        return "SOUL-" + _fingerprint(self.traits)

    def token(self):
        """The verbatim block injected into every single prompt. Never reworded."""
        parts = [v for v in (self.traits[k] for k in AXES) if v]
        if not parts:
            return self.name
        return "%s [consistent character, %s]" % (self.name, ", ".join(parts))

    def to_prompt(self):
        return self.token()

    def to_dict(self):
        return {"name": self.name, "id": self.id, "seed": self.seed,
                "traits": self.traits, "token": self.token(), "created": self.created}


def _load():
    if not os.path.exists(REGISTRY):
        return {}
    try:
        with open(REGISTRY) as f:
            return json.load(f)
    except (ValueError, OSError):
        return {}


def _save(data):
    os.makedirs(os.path.dirname(REGISTRY), exist_ok=True)
    tmp = REGISTRY + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, REGISTRY)


def register(name, **traits):
    """Create or update a character. The seed never changes once minted."""
    data = _load()
    key = name.strip().lower()
    existing = data.get(key)
    soul = Soul(name, traits,
                seed=existing["seed"] if existing else None,
                created=existing["created"] if existing else None)
    data[key] = soul.to_dict()
    _save(data)
    return soul


def get(name):
    rec = _load().get(name.strip().lower())
    if not rec:
        return None
    return Soul(rec["name"], rec["traits"], rec["seed"], rec["created"])


def all_souls():
    return [Soul(r["name"], r["traits"], r["seed"], r["created"])
            for r in _load().values()]


def forget(name):
    data = _load()
    if data.pop(name.strip().lower(), None) is None:
        return False
    _save(data)
    return True


def shot_seed(soul, shot_index):
    """
    Per-shot seed that stays inside the character's identity basin.
    Same character + same shot number = same result, always reproducible.
    """
    if soul is None:
        return shot_index * 7919 % 2_147_483_647
    return (soul.seed + shot_index * 104_729) % 2_147_483_647


if __name__ == "__main__":
    REGISTRY = "/tmp/souls_demo.json"
    globals()["REGISTRY"] = REGISTRY
    s = register("NARU-ATUM",
                 age="ageless",
                 build="tall and lean",
                 face="high cheekbones, sharp jaw, faint vertical scar over left brow",
                 hair="shaved head, gold leaf at the temples",
                 eyes="matte black sclera, no visible iris",
                 skin="deep bronze with a fine mineral sheen",
                 wardrobe="charcoal ceremonial coat, brass collar",
                 signature="always lit from below")
    print(json.dumps(s.to_dict(), indent=2))
    print("\nshot seeds:", [shot_seed(s, i) for i in range(4)])
