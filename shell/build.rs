// The update section needs to say when this binary was made, so it can compare
// that with the newest commit on the repo. Nothing else uses this.
fn main() {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    println!("cargo:rustc-env=CONTINUUM_BUILD_STAMP={now}");
    println!("cargo:rerun-if-changed=build.rs");
}
