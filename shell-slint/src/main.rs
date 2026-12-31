#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
// The window is the library's; this file is the entry point and nothing else. One crate
// compiled once, and the binary that runs it is a thin shell around it: a change of a
// hundred lines no longer costs the whole interface a second compile, and the tests are
// the library's own.
fn main() -> Result<(), slint::PlatformError> {
    let out = continuum_ui::run();
    // Said once, at the end, so a run whose gates failed cannot come back as a green run: the
    // count is printed for the shot script, and CONTINUUM_GATE_STRICT makes it the exit code.
    continuum_ui::gate_verdict();
    out
}
