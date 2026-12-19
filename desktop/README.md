# Tubelight desktop shell prototype

This Tauri 2 shell displays the existing local web client in a native window. The unsigned Linux preview contains its own Python runtime. It requires compatible GTK 3 and WebKitGTK 4.1 system libraries. Extract the entire archive, keep the runtime directory next to the executable and open `Tubelight`. This prototype has no cloud sign-in, sync or background agent. User data remains on the device.

## Build the Linux preview

From the repository root, with Rust, uv and the Linux development packages below installed, run:

```sh
(cd desktop && cargo build --locked --features portable)
uv run desktop/package_desktop.py dist desktop/target/debug/tubelight-desktop
```

Use the actual binary path if you override `CARGO_TARGET_DIR`. Only the portable feature launches the bundled runtime. This is a development build without installer, signing or update support.

Cross-platform CI builds unsigned preview archives. Windows uses a ZIP with Tubelight.exe, while Linux and macOS use tar archives. The macOS archive is a developer preview without a signed application bundle. The workflow tests the extracted runtime twice under a temporary profile. Linux also checks that the native window opens and closes.

## Run from source

From the repository root, prepare the isolated Python environment with the dependencies listed in `agent-service/desktop.py`. An existing agent-service virtual environment works too. On Linux install the [Tauri platform prerequisites](https://v2.tauri.app/start/prerequisites/), including GTK 3 and WebKitGTK 4.1 development packages. Then run:

```sh
cd desktop
cargo run --locked
```

The shell starts its own Python process. It waits up to 20 seconds for the ephemeral loopback URL on a private pipe. The session secret travels in the URL fragment. The client removes that fragment immediately. Only the local origin's root can load in the main window. No native capabilities are granted. A lost child closes the window. Closing the window or losing the parent pipe stops the local runtime. There is no background scheduling after exit.

The database defaults to `~/.tubelight/desktop.sqlite`, shared with the browser preview. Set `TL_LOCAL_DB` to an alternate path for a clean profile. Avoid running both clients against the same file at once.

## Tests without GUI dependencies

Run from the repository root on Linux or macOS:

```sh
agent-service/.venv/bin/python desktop/test_sidecar.py
cd desktop
rustc --edition 2021 --test src/runtime.rs -o /tmp/tubelight-runtime-tests
/tmp/tubelight-runtime-tests
cargo metadata --locked --no-deps --format-version 1 >/dev/null
```

These exercise the real child process, private handshake, credential rotation, SQLite persistence and shutdown. A native build and window lifecycle test are still required on each target OS.

## Linux window smoke test

With Xvfb, xauth, xdotool, dbus-run-session and python3-xlib available, run `desktop/test_linux.sh /path/to/extracted/Tubelight/Tubelight` from the repository root. The script launches with a fresh home and database in Xvfb, sends a window close event and checks that both processes exit. It does not exercise Windows or macOS.
