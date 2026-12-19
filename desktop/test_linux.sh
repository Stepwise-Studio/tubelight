#!/usr/bin/env bash
# Exercise an extracted Linux bundle on an isolated X server and disposable profile.
set -euo pipefail
export SHELL_APP
SHELL_APP=$(realpath "${1:?pass the extracted Tubelight executable}")
test -x "$SHELL_APP"
profile=$(mktemp -d)
trap 'rm -rf -- "$profile"' EXIT
export HOME=$profile TL_LOCAL_DB=$profile/smoke.sqlite XDG_CONFIG_HOME=$profile/.config
export XDG_DATA_HOME=$profile/.local/share XDG_CACHE_HOME=$profile/.cache XDG_RUNTIME_DIR=$profile/run
mkdir -m 700 "$XDG_RUNTIME_DIR"
export GDK_BACKEND=x11 LIBGL_ALWAYS_SOFTWARE=1 WEBKIT_DISABLE_DMABUF_RENDERER=1
unset WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS XAUTHORITY TL_LOCAL_MODEL_URL TL_LOCAL_MODEL_KEY TL_LOCAL_MODEL
cd "$profile"
xvfb-run -a dbus-run-session -- bash -eu <<'INNER'
env -u PYTHONPATH -u LD_LIBRARY_PATH "$SHELL_APP" &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
window=$(timeout 20 xdotool search --sync --onlyvisible --name '^Tubelight$' | head -1)
test -n "$window"
child=$(pgrep -P "$pid" -f runtime/runtime)
test -f "$TL_LOCAL_DB"
python3 - "$window" <<'PY'
from Xlib import X, display, protocol
import sys
d = display.Display()
win = d.create_resource_object("window", int(sys.argv[1]))
win.send_event(protocol.event.ClientMessage(
    window=win, client_type=d.intern_atom("WM_PROTOCOLS"),
    data=(32, [d.intern_atom("WM_DELETE_WINDOW"), X.CurrentTime, 0, 0, 0]),
))
d.sync()
PY
for i in {1..90}; do if ! kill -0 "$pid" 2>/dev/null; then break; fi; sleep .1; done
if kill -0 "$pid" 2>/dev/null; then echo "Shell did not exit" >&2; exit 1; fi
wait "$pid"
trap - EXIT
if kill -0 "$child" 2>/dev/null; then echo "Runtime outlived shell" >&2; exit 1; fi
echo "PASS native window, local database and runtime shutdown"
INNER
