//! Two questions, two answers, no window and no frame drawn.
//!
//! wgpu decides which composite alpha modes a surface can offer from what the
//! surface was created on. On Windows the DX12 backend offers `Opaque` alone for a
//! surface made from an HWND, and the full list for a surface made from a
//! DirectComposition visual. A window can only be transparent if its surface can
//! carry alpha, so this prints both lists on the machine it runs on.
//!
//! It prints; it does not judge. A list with `PreMultiplied` in it means the
//! DirectComposition route is open on this machine. `Opaque` alone means it is not,
//! and no amount of window styling will change that.

use std::ffi::c_void;
use std::num::NonZeroIsize;

use wgpu::rwh::{
    HasDisplayHandle, HasWindowHandle, RawDisplayHandle, RawWindowHandle, WindowsDisplayHandle,
    Win32WindowHandle, WindowHandle,
};

/// A real top-level window, created and never shown. The step runs without a
/// console, so `GetConsoleWindow` answers null; a window has to exist for a
/// swapchain to have somewhere to go.
#[cfg(windows)]
fn hidden_window() -> Option<*mut c_void> {
    use windows::core::w;
    use windows::Win32::Foundation::HWND;
    use windows::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows::Win32::UI::WindowsAndMessaging::{
        CreateWindowExW, DefWindowProcW, RegisterClassW, CW_USEDEFAULT, WNDCLASSW,
        WS_EX_OVERLAPPEDWINDOW, WS_OVERLAPPEDWINDOW,
    };

    unsafe {
        let instance = GetModuleHandleW(None).ok()?;
        let class = w!("continuum_alpha_probe");
        let wc = WNDCLASSW {
            lpfnWndProc: Some(DefWindowProcW),
            hInstance: instance.into(),
            lpszClassName: class,
            ..Default::default()
        };
        RegisterClassW(&wc);
        let hwnd = CreateWindowExW(
            WS_EX_OVERLAPPEDWINDOW,
            class,
            w!("alpha probe"),
            WS_OVERLAPPEDWINDOW,
            CW_USEDEFAULT,
            CW_USEDEFAULT,
            640,
            480,
            None,
            None,
            Some(instance.into()),
            None,
        )
        .ok()?;
        Some(hwnd.0)
    }
}

struct ConsoleWindow(isize);

impl HasDisplayHandle for ConsoleWindow {
    fn display_handle(&self) -> Result<wgpu::rwh::DisplayHandle<'_>, wgpu::rwh::HandleError> {
        // SAFETY: the Windows display handle carries no pointer.
        Ok(unsafe {
            wgpu::rwh::DisplayHandle::borrow_raw(RawDisplayHandle::Windows(
                WindowsDisplayHandle::new(),
            ))
        })
    }
}

impl HasWindowHandle for ConsoleWindow {
    fn window_handle(&self) -> Result<WindowHandle<'_>, wgpu::rwh::HandleError> {
        let raw = Win32WindowHandle::new(
            NonZeroIsize::new(self.0).expect("a console window handle is never null"),
        );
        // SAFETY: the handle is the console's own and outlives this value.
        Ok(unsafe { WindowHandle::borrow_raw(RawWindowHandle::Win32(raw)) })
    }
}

fn describe(modes: &[wgpu::CompositeAlphaMode]) -> String {
    let names: Vec<String> = modes.iter().map(|m| format!("{m:?}")).collect();
    format!("[{}]", names.join(", "))
}

fn main() {
    let instance = wgpu::Instance::new(&wgpu::InstanceDescriptor {
        backends: wgpu::Backends::DX12,
        ..Default::default()
    });

    let hwnd = hidden_window().unwrap_or(std::ptr::null_mut());
    println!("hidden window HWND: {hwnd:p}");
    if hwnd.is_null() {
        println!("no window could be created, so no surface can be asked about");
        return;
    }

    // ---- 1. the surface the shell has today: an HWND ----
    let hwnd_surface = instance.create_surface(wgpu::SurfaceTarget::Window(Box::new(
        ConsoleWindow(hwnd as isize),
    )));
    match hwnd_surface {
        Ok(surface) => {
            let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions {
                power_preference: wgpu::PowerPreference::default(),
                compatible_surface: Some(&surface),
                force_fallback_adapter: false,
            }));
            match adapter {
                Ok(adapter) => {
                    let info = adapter.get_info();
                    let caps = surface.get_capabilities(&adapter);
                    println!("adapter: {} ({:?})", info.name, info.backend);
                    println!("HWND surface composite alpha modes: {}", describe(&caps.alpha_modes));
                    println!("HWND surface formats: {:?}", caps.formats.iter().take(3).collect::<Vec<_>>());
                }
                Err(e) => println!("HWND surface: no adapter for it: {e}"),
            }
        }
        Err(e) => println!("HWND surface could not be created: {e}"),
    }

    // ---- 2. the surface the glass would need: a DirectComposition visual ----
    #[cfg(windows)]
    {
        use windows::core::Interface;
        use windows::Win32::Foundation::HWND;
        use windows::Win32::Graphics::DirectComposition::{DCompositionCreateDevice2, IDCompositionDevice};

        let device: windows::core::Result<IDCompositionDevice> =
            unsafe { DCompositionCreateDevice2(None) };
        match device {
            Ok(device) => {
                let built = unsafe {
                    device
                        .CreateTargetForHwnd(HWND(hwnd), true)
                        .and_then(|target| device.CreateVisual().map(|visual| (target, visual)))
                        .and_then(|(target, visual)| {
                            target.SetRoot(&visual)?;
                            device.Commit()?;
                            Ok(visual)
                        })
                };
                match built {
                    Ok(visual) => {
                        let raw = visual.as_raw();
                        let surface = unsafe {
                            instance.create_surface_unsafe(
                                wgpu::SurfaceTargetUnsafe::CompositionVisual(raw),
                            )
                        };
                        match surface {
                            Ok(surface) => {
                                let adapter = pollster::block_on(instance.request_adapter(
                                    &wgpu::RequestAdapterOptions {
                                        power_preference: wgpu::PowerPreference::default(),
                                        compatible_surface: Some(&surface),
                                        force_fallback_adapter: false,
                                    },
                                ));
                                match adapter {
                                    Ok(adapter) => {
                                        let caps = surface.get_capabilities(&adapter);
                                        println!(
                                            "DComp visual surface composite alpha modes: {}",
                                            describe(&caps.alpha_modes)
                                        );
                                    }
                                    Err(e) => println!("DComp visual surface: no adapter: {e}"),
                                }
                            }
                            Err(e) => println!("DComp visual surface could not be created: {e}"),
                        }
                    }
                    Err(e) => println!("the DirectComposition visual could not be built: {e}"),
                }
            }
            Err(e) => println!("DCompositionCreateDevice failed: {e}"),
        }
    }
}
