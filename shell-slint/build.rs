// The Windows exe carries the product's own mark and the version the installer, the
// window and the update feed all agree on. This file is the iced shell's build.rs,
// unchanged in what it does: the Slint crate shipped without one, and CHECK 1 in the
// release workflow refuses an exe whose FileVersion is not the build's version.
//
// winres is only present for the Windows target, and it only runs when the host is
// Windows too, so this same file builds unchanged on Linux.
#[cfg(windows)]
fn set_icon() {
    let mut res = winres::WindowsResource::new();
    res.set_icon("icon-c.ico");
    // The name the system shows beside the icon, in the taskbar and in the file's own
    // properties. Without this it is the crate's name, continuum-ui, not the product.
    res.set("ProductName", "Continuum");
    res.set("FileDescription", "Continuum");
    res.set("OriginalFilename", "continuum-ui.exe");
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
