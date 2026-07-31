#!/usr/bin/env python3
"""
OMNISTUDIOSMAX :: SERVER
stdlib http.server. No Flask, no FastAPI, no pip. Runs in Termux as-is
and deploys to Railway with zero build config.

  python3 server.py            -> http://localhost:8787
  PORT=8080 python3 server.py  -> Railway picks this up

Endpoints
  GET  /                    studio UI
  GET  /api/turret          lens matrix stats
  GET  /api/lens?q=...      resolve a lens from intent
  GET  /api/lens?id=...     resolve a lens by ID
  POST /api/plan            {concept, structure, duration, fps, mood, character, hex, stock}
  POST /api/hex             {mood} or {anchor, scheme, stock}
  GET  /api/hex/lut?...     download a .cube LUT
  GET  /api/souls           registered characters
  POST /api/souls           {name, ...traits}
  GET  /api/trends          harvest + concepts
  GET  /api/health
"""

import json
import os
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "engine"))

import lens as lensmod          # noqa: E402
import soul_hex                 # noqa: E402
import soul_id                  # noqa: E402
import reasoning                # noqa: E402
import prompt_compiler as pc    # noqa: E402
import trends as trendmod       # noqa: E402

STATE = os.environ.get("OMNI_STATE", os.path.join(HERE, "state"))
soul_id.REGISTRY = os.path.join(STATE, "souls.json")
WEB = os.path.join(HERE, "web")
_trend_cache = {"at": 0, "data": None}
_lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "OMNISTUDIOSMAX/1.0"
    # Railway's edge proxy holds keep-alive connections open. Each one parks a
    # thread in readline() forever unless the socket times out.
    timeout = 65

    def log_message(self, fmt, *a):
        sys.stderr.write("  %s %s\n" % (self.command, self.path.split("?")[0]))

    # ---- plumbing ----
    def _send(self, code, body, ctype="application/json", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "content-type")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n))
        except ValueError:
            return {}

    def _q(self):
        if "?" not in self.path:
            return {}
        return {k: v[0] for k, v in
                urllib.parse.parse_qs(self.path.split("?", 1)[1]).items()}

    def do_OPTIONS(self):
        self._send(204, b"", "text/plain")

    # ---- routes ----
    def do_GET(self):
        p = self.path.split("?")[0]
        try:
            if p in ("/", "/index.html"):
                return self._file(os.path.join(WEB, "index.html"), "text/html; charset=utf-8")
            if p == "/api/health":
                return self._send(200, {"ok": True, "lenses": lensmod.TOTAL,
                                        "souls": len(soul_id.all_souls()),
                                        "structures": list(reasoning.STRUCTURES),
                                        "stocks": list(soul_hex.STOCKS)})
            if p == "/api/turret":
                return self._send(200, lensmod.stats())
            if p == "/api/lens":
                q = self._q()
                if q.get("id"):
                    l = lensmod.get(q["id"])
                    return self._send(200 if l else 404,
                                      l.to_dict() if l else {"error": "no such lens"})
                l = lensmod.select(q.get("q", ""))
                return self._send(200, l.to_dict())
            if p == "/api/souls":
                return self._send(200, [s.to_dict() for s in soul_id.all_souls()])
            if p == "/api/hex/lut":
                q = self._q()
                g = (soul_hex.from_mood(q["mood"]) if q.get("mood")
                     else soul_hex.Grade(q.get("anchor", "#3A5A78"),
                                         q.get("scheme", "split"),
                                         q.get("stock", "kodak_2383")))
                name = "soulhex_%s.cube" % g.anchor.lstrip("#")
                return self._send(200, g.cube(int(q.get("size", 17))), "text/plain",
                                  {"Content-Disposition": 'attachment; filename="%s"' % name})
            if p == "/api/trends":
                return self._send(200, self._trends(self._q()))
            return self._send(404, {"error": "no route " + p})
        except Exception as e:
            return self._send(500, {"error": str(e)})

    def do_POST(self):
        p = self.path.split("?")[0]
        try:
            b = self._body()
            if p == "/api/plan":
                concept = (b.get("concept") or "").strip()
                if not concept:
                    return self._send(400, {"error": "concept is required"})
                pl = reasoning.plan(
                    concept,
                    b.get("structure", "three_act"),
                    float(b.get("duration", 12)),
                    int(b.get("fps", 24)),
                    b.get("mood") or None,
                    b.get("character") or None,
                    b.get("hex") or None,
                    b.get("stock") or None,
                    int(b.get("seed", 0)))
                pc.compile_plan(pl)
                d = pl.to_dict()
                d["storyboard"] = reasoning.storyboard(pl)
                d["jobs"] = len(pc.compile_all_keyframes(pl))
                return self._send(200, d)
            if p == "/api/hex":
                g = (soul_hex.from_mood(b["mood"]) if b.get("mood")
                     else soul_hex.Grade(b.get("anchor", "#3A5A78"),
                                         b.get("scheme", "split"),
                                         b.get("stock", "kodak_2383")))
                return self._send(200, g.to_dict())
            if p == "/api/souls":
                name = (b.get("name") or "").strip()
                if not name:
                    return self._send(400, {"error": "name is required"})
                traits = {k: b.get(k, "") for k in soul_id.AXES}
                return self._send(200, soul_id.register(name, **traits).to_dict())
            return self._send(404, {"error": "no route " + p})
        except Exception as e:
            return self._send(500, {"error": str(e)})

    # ---- helpers ----
    def _file(self, path, ctype):
        if not os.path.exists(path):
            return self._send(404, "missing: %s" % path, "text/plain")
        with open(path, "rb") as f:
            return self._send(200, f.read(), ctype)

    def _trends(self, q):
        import time
        with _lock:
            if _trend_cache["data"] and time.time() - _trend_cache["at"] < 900:
                return _trend_cache["data"]
        srcs = tuple((q.get("sources") or "google,reddit,wikipedia").split(","))
        h = trendmod.harvest(srcs, log=None)
        out = {"sources": {k: {"ok": v["ok"], "count": len(v["items"]),
                               "error": v.get("error")} for k, v in h.items()},
               "concepts": trendmod.to_concepts(h, int(q.get("count", 8)))}
        with _lock:
            _trend_cache.update({"at": time.time(), "data": out})
        return out


def serve(port=None):
    port = int(port or os.environ.get("PORT") or 8787)
    os.makedirs(STATE, exist_ok=True)
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print("OMNISTUDIOSMAX listening on 0.0.0.0:%d" % port, flush=True)
    print("  lenses  %d" % lensmod.TOTAL, flush=True)
    print("  state   %s%s" % (STATE, "" if os.path.isdir(STATE) else " (created)"), flush=True)
    print("  souls   %d registered" % len(soul_id.all_souls()), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
        srv.server_close()


if __name__ == "__main__":
    serve()
