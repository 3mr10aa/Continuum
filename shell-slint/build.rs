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
    // The frame says which tree made it: the commit the binary was built from, and whether
    // that tree had uncommitted changes. Read from git at build time, never typed by hand.
    let git = |args: &[&str]| -> String {
        std::process::Command::new("git").args(args).current_dir(env!("CARGO_MANIFEST_DIR"))
            .output().ok().filter(|o| o.status.success())
            .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string()).unwrap_or_default()
    };
    let sha = git(&["rev-parse", "HEAD"]);
    let dirty = !git(&["status", "--porcelain"]).is_empty();
    let said = if sha.is_empty() { "unknown".to_string() } else if dirty { format!("{sha}+dirty") } else { sha };
    println!("cargo:rustc-env=CONTINUUM_BUILD_SHA={said}");
    // The commit the strip names has to be the commit the binary was built from. Without a
    // dependency on git's own HEAD the build script is cached and the corner keeps naming
    // whatever commit was current the last time it ran: frames built at 100b8d3f carried
    // 9f13d8ab, an older commit, and every one of them looked like a traceable frame.
    let git_dir = git(&["rev-parse", "--git-dir"]);
    if !git_dir.is_empty() {
        println!("cargo:rerun-if-changed={git_dir}/HEAD");
    }
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed=icon-c.ico");
}
