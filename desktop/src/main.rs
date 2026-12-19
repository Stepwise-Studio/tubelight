mod runtime;

use runtime::Runtime;
use std::{path::Path, sync::{Arc, Mutex}, thread, time::Duration};
use tauri::{WebviewUrl, WebviewWindowBuilder};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let (runtime, link) = Runtime::start(Path::new(env!("CARGO_MANIFEST_DIR")))?;
    let runtime = Arc::new(Mutex::new(Some(runtime)));
    let app = tauri::Builder::default()
        .setup(move |app| {
            let url: tauri::Url = link.parse()?;
            let origin = url.origin();
            WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
                .title("Tubelight")
                .inner_size(1160., 780.)
                .min_inner_size(720., 500.)
                .on_new_window(|_, _| tauri::webview::NewWindowResponse::Deny)
                .on_navigation(move |to| to.origin() == origin && to.path() == "/")
                .build()?;
            Ok(())
        })
        .build(tauri::generate_context!())?;
    let handle = app.handle().clone();
    let monitor = Arc::downgrade(&runtime);
    thread::spawn(move || loop {
        thread::sleep(Duration::from_millis(500));
        let Some(state) = monitor.upgrade() else { break };
        let ended = match state.lock().unwrap().as_mut() {
            Some(child) => child.ended(),
            None => break,
        };
        if ended {
            eprintln!("Tubelight's local service stopped. Reopen the app to resume.");
            handle.exit(1);
            break;
        }
    });
    app.run(move |handle, event| match event {
        tauri::RunEvent::WindowEvent { event: tauri::WindowEvent::Destroyed, .. } => handle.exit(0),
        tauri::RunEvent::Exit => drop(runtime.lock().unwrap().take()),
        _ => (),
    });
    Ok(())
}
