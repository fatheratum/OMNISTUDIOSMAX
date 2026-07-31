"""
OMNISTUDIOSMAX :: DIFFUSION BACKENDS

Straight answer on where pixels come from: nothing on a phone runs a U-Net.
Latent diffusion needs GPU VRAM the device does not have. So this module
sends the compiled prompts to free, no-auth inference endpoints and writes
the returned frames to disk. Everything upstream — the reasoning, the lens
matrix, Soul ID, Soul HEX, the Motion Engine — runs locally on the device
and is what actually determines the result.

Backends, in fallback order:
  pollinations  no key, no account, unlimited-ish       DEFAULT
  cloudflare    free tier, needs CF_ACCOUNT + CF_TOKEN
  huggingface   free tier, needs HF_TOKEN
  local_a1111   http://127.0.0.1:7860 if you ever run one

Frames are cached by prompt+seed hash, so a re-render of an unchanged shot
costs zero calls.

stdlib only.
"""

import hashlib
import json
import os
import time
import urllib.parse
import urllib.request

CACHE = os.environ.get("OMNI_FRAME_CACHE",
                       os.path.expanduser("~/OMNISTUDIOSMAX/state/frames"))
UA = "Mozilla/5.0 (Linux; Android 14) OMNISTUDIOSMAX/1.0"
TIMEOUT = 120


def _key(prompt, seed, w, h):
    return hashlib.sha1(("%s|%d|%d|%d" % (prompt, seed, w, h)).encode()).hexdigest()[:20]


def _fetch(url, headers=None, data=None, timeout=TIMEOUT):
    req = urllib.request.Request(url, data=data,
                                 headers=dict({"User-Agent": UA}, **(headers or {})))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), r.headers.get("content-type", "")


# ---------- backends ----------

def _pollinations(prompt, seed, w, h, negative=None):
    q = urllib.parse.quote(prompt[:1800], safe="")
    params = urllib.parse.urlencode({
        "width": w, "height": h, "seed": seed,
        "model": "flux", "nologo": "true", "enhance": "false",
        "referrer": "omnistudiosmax",
    })
    url = "https://image.pollinations.ai/prompt/%s?%s" % (q, params)
    body, ctype = _fetch(url)
    if not body or len(body) < 1024:
        raise RuntimeError("pollinations returned %d bytes" % len(body))
    return body


def _cloudflare(prompt, seed, w, h, negative=None):
    acct = os.environ.get("CF_ACCOUNT")
    tok = os.environ.get("CF_TOKEN")
    if not (acct and tok):
        raise RuntimeError("CF_ACCOUNT / CF_TOKEN not set")
    url = ("https://api.cloudflare.com/client/v4/accounts/%s/ai/run/"
           "@cf/black-forest-labs/flux-1-schnell" % acct)
    payload = json.dumps({"prompt": prompt[:2000], "seed": seed}).encode()
    body, ctype = _fetch(url, {"Authorization": "Bearer " + tok,
                               "Content-Type": "application/json"}, payload)
    if "json" in ctype:
        d = json.loads(body)
        import base64
        img = d.get("result", {}).get("image")
        if not img:
            raise RuntimeError("cloudflare: no image in response")
        return base64.b64decode(img)
    return body


def _huggingface(prompt, seed, w, h, negative=None):
    tok = os.environ.get("HF_TOKEN")
    if not tok:
        raise RuntimeError("HF_TOKEN not set")
    model = os.environ.get("HF_MODEL", "black-forest-labs/FLUX.1-schnell")
    url = "https://api-inference.huggingface.co/models/" + model
    payload = json.dumps({"inputs": prompt[:2000],
                          "parameters": {"seed": seed, "width": w, "height": h,
                                         "negative_prompt": negative or ""}}).encode()
    body, _ = _fetch(url, {"Authorization": "Bearer " + tok,
                           "Content-Type": "application/json"}, payload)
    if body[:1] == b"{":
        raise RuntimeError("huggingface: " + body[:200].decode("utf8", "replace"))
    return body


def _local_a1111(prompt, seed, w, h, negative=None):
    import base64
    url = os.environ.get("A1111_URL", "http://127.0.0.1:7860") + "/sdapi/v1/txt2img"
    payload = json.dumps({"prompt": prompt, "negative_prompt": negative or "",
                          "seed": seed, "width": w, "height": h,
                          "steps": 24, "cfg_scale": 6.5,
                          "sampler_name": "DPM++ 2M Karras"}).encode()
    body, _ = _fetch(url, {"Content-Type": "application/json"}, payload, timeout=300)
    return base64.b64decode(json.loads(body)["images"][0])


BACKENDS = {
    "pollinations": _pollinations,
    "cloudflare": _cloudflare,
    "huggingface": _huggingface,
    "local_a1111": _local_a1111,
}

ORDER = os.environ.get("OMNI_BACKENDS", "pollinations,cloudflare,huggingface").split(",")


def generate(prompt, seed=0, width=1024, height=576, negative=None,
             out_path=None, retries=3, use_cache=True, log=print):
    """
    Produce one frame. Tries each backend in order, retries with backoff.
    Returns the path written.
    """
    os.makedirs(CACHE, exist_ok=True)
    k = _key(prompt, seed, width, height)
    cached = os.path.join(CACHE, k + ".png")

    if use_cache and os.path.exists(cached) and os.path.getsize(cached) > 1024:
        if out_path and out_path != cached:
            _copy(cached, out_path)
            return out_path
        return cached

    last = None
    for name in [b.strip() for b in ORDER if b.strip() in BACKENDS]:
        fn = BACKENDS[name]
        for attempt in range(retries):
            try:
                body = fn(prompt, seed, width, height, negative)
                with open(cached, "wb") as f:
                    f.write(body)
                if out_path and out_path != cached:
                    _copy(cached, out_path)
                    return out_path
                return cached
            except Exception as e:
                last = "%s: %s" % (name, e)
                wait = 2 ** attempt
                if log:
                    log("  retry %d/%d %s (%ds)" % (attempt + 1, retries, last[:70], wait))
                time.sleep(wait)
    raise RuntimeError("all backends failed — last: %s" % last)


def _copy(src, dst):
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    with open(src, "rb") as a, open(dst, "wb") as b:
        b.write(a.read())


def generate_batch(jobs, outdir, width=1024, height=576, log=print):
    """
    jobs: list from prompt_compiler.compile_all_keyframes()
    Writes s{shot:02d}_f{frame:04d}.png. Returns list of paths.
    Failures are recorded, not fatal — a picture with holes still cuts.
    """
    os.makedirs(outdir, exist_ok=True)
    paths, failed = [], []
    for i, j in enumerate(jobs, 1):
        name = "s%02d_f%04d.png" % (j.get("shot", 0), j["frame"])
        dst = os.path.join(outdir, name)
        if os.path.exists(dst) and os.path.getsize(dst) > 1024:
            paths.append(dst)
            continue
        try:
            log("[%3d/%3d] %s  seed=%d" % (i, len(jobs), name, j["seed"]))
            generate(j["prompt"], j["seed"], width, height,
                     j.get("negative"), out_path=dst, log=log)
            paths.append(dst)
        except Exception as e:
            log("  FAILED %s: %s" % (name, e))
            failed.append(name)
    if failed:
        log("\n%d frame(s) failed: %s" % (len(failed), ", ".join(failed[:8])))
    return paths


def probe(log=print):
    """Which backends are actually reachable right now."""
    results = {}
    for name in BACKENDS:
        if name == "cloudflare" and not (os.environ.get("CF_ACCOUNT") and os.environ.get("CF_TOKEN")):
            results[name] = "no credentials"
            continue
        if name == "huggingface" and not os.environ.get("HF_TOKEN"):
            results[name] = "no credentials"
            continue
        if name == "local_a1111":
            results[name] = "not probed (local)"
            continue
        try:
            t = time.time()
            BACKENDS[name]("a grey card, neutral test frame", 1, 256, 256, None)
            results[name] = "OK %.1fs" % (time.time() - t)
        except Exception as e:
            results[name] = "FAIL %s" % str(e)[:60]
    for k, v in results.items():
        log("  %-14s %s" % (k, v))
    return results


if __name__ == "__main__":
    probe()
