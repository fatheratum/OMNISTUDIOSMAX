#!/data/data/com.termux/files/usr/bin/bash
# OMNISTUDIOSMAX :: TERMUX BOOTSTRAP
# Installs only what's genuinely required. The engine itself is stdlib-only.
set -e

echo "OMNISTUDIOSMAX bootstrap"
echo "------------------------"

need() { command -v "$1" >/dev/null 2>&1; }

PKGS=""
need python  || PKGS="$PKGS python"
need ffmpeg  || PKGS="$PKGS ffmpeg"
need git     || PKGS="$PKGS git"

if [ -n "$PKGS" ]; then
  echo "installing:$PKGS"
  pkg install -y $PKGS
else
  echo "python, ffmpeg, git already present"
fi

ROOT="$HOME/OMNISTUDIOSMAX"
mkdir -p "$ROOT/state/frames" "$ROOT/out"
cd "$ROOT"

python - <<'PY'
import shutil, sys, os
print()
print("python  ", sys.version.split()[0])
print("ffmpeg  ", "found" if shutil.which("ffmpeg") else "MISSING")
sys.path.insert(0, os.path.join(os.getcwd(), "engine"))
try:
    import lens
    print("turret  ", lens.TOTAL, "lens configurations")
except Exception as e:
    print("turret   engine/ not populated yet:", e)
PY

cat <<'EOF'

ready.

  python3 omnistudios.py                 operator console
  python3 omnistudios.py probe           what's reachable
  python3 omnistudios.py serve           studio UI on :8787
  python3 omnistudios.py shoot "concept" --duration 12 --fps 24

first run, no network calls:
  python3 omnistudios.py plan "a drowned cathedral city" --json

EOF
