// The update section needs to say when this binary was made, so it can compare
// that with the newest commit on the repo. Nothing else uses this.
// The exe carries the designer's own mark (icon-c.ico: six drawn sizes). winres is only present for the Windows
// target, and it only runs when the host is Windows too, so this same file
// builds unchanged on Linux.
#[cfg(windows)]
fn set_icon() {
    let mut res = winres::WindowsResource::new();
    res.set_icon("icon-c.ico");
    // The version the installer, version.txt and the update feed all carry, written into
    // the exe's own properties so Properties > Details agrees with them.
    res.set("FileVersion", env!("CARGO_PKG_VERSION"));
    res.set("ProductVersion", env!("CARGO_PKG_VERSION"));
    res.set("ProductName", "Continuum");
    res.set("FileDescription", "Continuum");
    if let Err(e) = res.compile() {
        println!("cargo:warning=icon resource not compiled: {e}");
    }
}

#[cfg(not(windows))]
fn set_icon() {}

fn main() {
    set_icon();
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    println!("cargo:rustc-env=CONTINUUM_BUILD_STAMP={now}");
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed=icon-c.ico");
}
