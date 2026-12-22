// The chat screen, wired: the engine answers, the list scrolls, the model line
// comes from the engine's own `done` frame and from nowhere else.
mod core;
mod files;
mod md;

// Windows gives a window a real acrylic backdrop through one call in user32 that has no
// header. It is resolved at run time, so nothing links against it and no crate is added.
// When it is refused - an older Windows, a compositor that will not take it - the call
// reports failure and the window keeps exactly the look it has today: transparent, with
// the app's own panels over the desktop.
#[cfg(windows)]
mod acrylic {
    use std::ffi::c_void;

    type Hwnd = *mut c_void;

    #[repr(C)]
    struct AccentPolicy {
        state: u32,
        flags: u32,
        gradient_color: u32,
        animation_id: u32,
    }

    #[repr(C)]
    struct CompositionAttribData {
        attrib: u32,
        data: *mut c_void,
        size: usize,
    }

    #[link(name = "user32")]
    extern "system" {
        fn EnumWindows(cb: extern "system" fn(Hwnd, isize) -> i32, lparam: isize) -> i32;
        fn GetWindowThreadProcessId(hwnd: Hwnd, pid: *mut u32) -> u32;
        fn IsWindowVisible(hwnd: Hwnd) -> i32;
        fn GetWindowTextLengthW(hwnd: Hwnd) -> i32;
        fn GetWindowTextW(hwnd: Hwnd, buf: *mut u16, max: i32) -> i32;
        fn GetModuleHandleW(name: *const u16) -> *mut c_void;
        fn GetProcAddress(module: *mut c_void, name: *const u8) -> *mut c_void;
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn GetCurrentProcessId() -> u32;
    }

    fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

    /// The window this process owns and shows, by its title. The handle is never guessed:
    /// it is the visible top-level window of this process whose caption is Continuum.
    extern "system" fn find_cb(hwnd: Hwnd, lparam: isize) -> i32 {
        let ctx = unsafe { &mut *(lparam as *mut (u32, Hwnd)) };
        let mut pid = 0u32;
        unsafe { GetWindowThreadProcessId(hwnd, &mut pid) };
        if pid != ctx.0 || unsafe { IsWindowVisible(hwnd) } == 0 {
            return 1;
        }
        let n = unsafe { GetWindowTextLengthW(hwnd) };
        if n <= 0 {
            return 1;
        }
        let mut buf = vec![0u16; (n + 1) as usize];
        let got = unsafe { GetWindowTextW(hwnd, buf.as_mut_ptr(), n + 1) };
        if got <= 0 {
            return 1;
        }
        if String::from_utf16_lossy(&buf[..got as usize]).contains("Continuum") {
            ctx.1 = hwnd;
            return 0;
        }
        1
    }

    /// Ask the compositor for an acrylic backdrop: blurred desktop behind the window,
    /// tinted by the app's own dark colour. Returns whether the call took it.
    pub fn apply() -> bool {
        let mut ctx: (u32, Hwnd) = (unsafe { GetCurrentProcessId() }, std::ptr::null_mut());
        unsafe { EnumWindows(find_cb, &mut ctx as *mut _ as isize) };
        let hwnd = ctx.1;
        if hwnd.is_null() {
            return false;
        }
        unsafe {
            let user32 = GetModuleHandleW(wide("user32.dll").as_ptr());
            if user32.is_null() {
                return false;
            }
            let f = GetProcAddress(user32, b"SetWindowCompositionAttribute\0".as_ptr());
            if f.is_null() {
                return false;
            }
            let f: extern "system" fn(Hwnd, *mut CompositionAttribData) -> i32 = std::mem::transmute(f);
            // ACCENT_ENABLE_ACRYLICBLURBEHIND = 4, WCA_ACCENT_POLICY = 19, and the
            // gradient colour is AABBGGRR: #0c1016 at 55% so the blur is visible
            // through it instead of the window going black.
            let mut policy = AccentPolicy { state: 4, flags: 2, gradient_color: 0x8c16_100c, animation_id: 0 };
            let mut data = CompositionAttribData {
                attrib: 19,
                data: &mut policy as *mut AccentPolicy as *mut c_void,
                size: std::mem::size_of::<AccentPolicy>(),
            };
            f(hwnd, &mut data) != 0
        }
    }
}

use std::io::{BufRead, BufReader};
use files::{att_of, b64, human_size, Att, MAX_ATT, MAX_ATT_BYTES};
use slint::Model as _;
use std::sync::mpsc;

slint::slint! {
    import { ScrollView } from "std-widgets.slint";

    // A reply is drawn as rows of cells: a line of prose is one cell, a table row is one
    // cell per column. Nothing here is styled beyond the bubble's own font and colour.
    // One cell of a reply: its words, and where it sits in its table. A table is drawn as
    // one grid, so a cell has to say its own row and column; prose is a block with no cells.
    export struct Cell {
        text: string,
        row: int,
        col: int,
        // The width this cell's column is allowed. Without it a cell has no width constraint,
        // so it never wraps: the column simply grows to the longest line and a long note runs
        // leftwards across the table instead of folding inside its own column.
        w: length,
    }

    // A line of prose (kind 0) or a whole table (kind 1). One grid per table is what lets a
    // column take the width its content needs and lets the rows share one set of edges.
    export struct Block {
        kind: int,
        text: string,
        cells: [Cell],
        cols: int,
    }

    // One file waiting to be sent with the next message. The name and the size are the
    // file's own; the × removes it. Nothing here is decided by the screen but removal.
    export struct Chip {
        name: string,
        size: string,
    }

    // One file in the projects folder: its name, its size, and what the file itself
    // says about itself. A file that will not parse is a row too, with the reason.
    export struct WRow {
        name: string,
        size: string,
        note: string,
    }

    // One report the shell has already written: the title it gave itself and when.
    export struct RRow {
        title: string,
        when: string,
    }

    // A sidebar entry: the screen it opens and its name in both languages. Only the
    // five screens that exist are listed. A label with no screen behind it is a button
    // that lies about being reachable, so there are none.
    export struct Tab {
        screen: int,
        ar: string,
        en: string,
    }

    // One file the person attached, as the transcript draws it: a thumbnail for an image,
    // a named chip for a document or a recording. `thumb` is empty when the file is not an
    // image or cannot be read, and the chip is drawn from the name alone.
    export struct Pic {
        name: string,
        kind: string,
        path: string,
        thumb: image,
    }

    export struct Msg {
        mine: bool,
        // The first line the program writes into a new conversation. It is not a message from
        // the model and not a message from him, so it is not drawn as a bubble: the page draws
        // it as the opening block, and it leaves as soon as the conversation has anything else.
        opening: bool,
        text: string,
        model: string,
        tokens: int,
        image: string,
        picture: image,
        blocks: [Block],
        // What the engine left out of this message and why. Under the bubble, never on it:
        // the bubble is the person's own words, and a mark there would read as theirs.
        note: string,
        // The files this message carried. The model received them; until now the transcript
        // did not, which is why a person who attached a picture concluded it never arrived.
        pics: [Pic],
    }

    // One line of the history column: either a day, or a conversation.
    //
    // A day is a row with nothing but a label in it, and a conversation carries its own
    // title, the time of its last message, how many messages it holds, and whether it is
    // the one open in the column beside it. The two are one list because the page draws
    // them in one flow - a header, then the conversations of that day, then the next day -
    // and a second list beside the first would have to be kept in step with it.
    export struct Conv {
        head: bool,
        label: string,
        id: string,
        title: string,
        when: string,
        count: int,
        sel: bool,
        // The row asking whether it should be removed. Nothing is removed on one press:
        // the row turns into the question, and the question has to be answered.
        ask: bool,
    }

    // One tier of the local model, exactly as the engine lists it. Nothing here is a
    // guess: the size, the name and whether it is the chosen one all come from /v1/local.
    export struct TierRow {
        id: string,
        label: string,
        size: string,
        // Tokens per second, peak RAM and the Arabic score, in the engine's own measured
        // numbers. Megabytes alone say how long the download is, not whether the model is
        // worth having: these three are what the choice is actually about.
        facts: string,
        action: string,
        selected: bool,
    }

    export struct KeyRow {
        id: string,
        label: string,
        state: string,
        callable: bool,
        // What the provider itself said on the last check, already redacted by the engine.
        // The row shows this line rather than a paraphrase of it.
        detail: string,
        // 0 nothing measured, 1 the provider answered, 2 the provider refused.
        light: int,
        // The provider's own icon file, shipped in the payload beside the shell, and whether
        // this build has one. A provider with no usable mark keeps the letter mark, which is
        // said out loud in the sources file rather than replaced with a drawn imitation.
        has-mark: bool,
        mark-image: image,
        // Where a person gets a key for this provider, and what to call that link. Empty
        // when the catalogue has no page for it: a control that opens nothing is worse than
        // no control, so the row draws none.
        site: string,
        site-label: string,
        // The first letter of the name, for the mark. There are no brand assets in this
        // product and inventing a provider's logo would be a claim it did not make, so the
        // mark is a letter on a colour derived from the id: the same provider is always the
        // same colour, and nothing pretends to be a trademark.
        mark: string,
        tint: color,
        // The store's own fingerprint: the first eight hex characters of the key's hash. The
        // engine hands it out precisely so a person can tell one stored key from another; it
        // is not the key and cannot be turned back into one. There is no copy control on it,
        // because there is nothing on the row that could be copied.
        fingerprint: string,
        // Whether the store holds a key for this provider. It decides which controls the row
        // offers: a row with no key gets one control, not three that answer "no key".
        has-key: bool,
        // How many models the merged data file attributes to this provider, and whether a list
        // exists behind that number. 324 of 446 providers have a count and no list, and a
        // control that opens onto nothing is the defect this flag removes.
        models-count: int,
        models-listed: bool,
    }

    export struct ModelRow {
        label: string,
        sub: string,
        provider: string,
        model: string,
        base: string,
        kind: string,
        // The size axis this row's band belongs to, and where it sits on it: "gb" for a local
        // tier's bytes on disk, "param" for a hosted model's parameter count. 9 means the row
        // has no size at all - the two fixed entries and the keyless chain.
        axis: string,
        band: int,
        // Whether this model is offered in the chat and the arena. Everything is on until a
        // person unticks it, so an install that never opened this page behaves as before.
        ticked: bool,
    }

    export struct LogRow {
        event: string,
        detail: string,
    }

    export struct Card {
        name: string,
        output: string,
        error: string,
        // The five parts the reference gives every card: a letter in its own colour,
        // the card's number, the model, one line of measured facts, the answer, and
        // the judge's average at the foot.
        badge: string,
        tone: int,
        order: string,
        meta: string,
        verdict: string,
        h: int,
        full_h: int,
    }

    // One line of the judge's table: the model, the average its reviews gave it, and
    // how many reviews that average came from. Nothing here is computed in the shell:
    // the engine's table is the source, and an empty line says so rather than showing
    // a zero.
    export struct ScoreRow {
        name: string,
        avg: string,
        got: string,
    }

    // The section marks, copied from the iced build's nav_icon() rather than
    // invented: the same rounded rectangles at the same sizes, so the two builds
    // show the same five drawings. Nothing here is a font glyph.
    // The nine marks, drawn from the old rail's own geometry (shell-push src/rail.rs:
    // a 24-unit box, stroked at 1.6, no fill). They were five rectangles and a
    // catch-all three-line glyph for every kind above four, which made Arena, Log,
    // Settings and About wear the same icon.
    component NavMark inherits Path {
        in property <int> kind: 0;
        in property <color> tint: #ffffff;
        width: 15px; height: 15px;
        viewbox-width: 24; viewbox-height: 24;
        stroke: tint; stroke-width: 1.6px; fill: transparent;
        // chat: the bubble with its tail
        commands: kind == 0 ? "M7 4 H17 A3 3 0 0 1 20 7 V13 A3 3 0 0 1 17 16 H12.5 L8 20 V16 H7 A3 3 0 0 1 4 13 V7 A3 3 0 0 1 7 4 Z"
            // workspace: four tiles
            : kind == 1 ? "M3.5 3.5 H10.5 V10.5 H3.5 Z M13.5 3.5 H20.5 V10.5 H13.5 Z M3.5 13.5 H10.5 V20.5 H3.5 Z M13.5 13.5 H20.5 V20.5 H13.5 Z"
            // core: the hexagon
            : kind == 2 ? "M12 2.8 L20.2 7.5 V16.9 L12 21.2 L3.8 16.9 V7.5 Z"
            // reports: the document and its three lines
            : kind == 3 ? "M7.6 3.4 H16.4 A2.6 2.6 0 0 1 19 6 V17.4 A2.6 2.6 0 0 1 16.4 20 H7.6 A2.6 2.6 0 0 1 5 17.4 V6 A2.6 2.6 0 0 1 7.6 3.4 Z M8.6 8.4 H15.4 M8.6 12 H15.4 M8.6 15.6 H12.8"
            // keys: the key
            : kind == 4 ? "M4.6 12 A3.4 3.4 0 1 1 11.4 12 A3.4 3.4 0 1 1 4.6 12 M11.4 12 H20.5 M17.4 12 V15 M20 12 V14.2"
            // arena: three columns
            : kind == 5 ? "M3.4 5.9 A1.7 1.7 0 0 1 5.1 4.2 H6.3 A1.7 1.7 0 0 1 8 5.9 V18.1 A1.7 1.7 0 0 1 6.3 19.8 H5.1 A1.7 1.7 0 0 1 3.4 18.1 Z M9.7 5.9 A1.7 1.7 0 0 1 11.4 4.2 H12.6 A1.7 1.7 0 0 1 14.3 5.9 V18.1 A1.7 1.7 0 0 1 12.6 19.8 H11.4 A1.7 1.7 0 0 1 9.7 18.1 Z M16 5.9 A1.7 1.7 0 0 1 17.7 4.2 H18.9 A1.7 1.7 0 0 1 20.6 5.9 V18.1 A1.7 1.7 0 0 1 18.9 19.8 H17.7 A1.7 1.7 0 0 1 16 18.1 Z"
            // log: the clock
            : kind == 6 ? "M12 3.6 A8.4 8.4 0 1 1 11.99 3.6 M12 7.4 V12 L15.3 13.9"
            // settings: the sliders
            : kind == 7 ? "M4 8.2 H13.6 M18.2 8.2 H20.5 M4 15.8 H7.2 M11.6 15.8 H20.5 M13.6 8.2 A2.2 2.2 0 1 1 18.2 8.2 A2.2 2.2 0 1 1 13.6 8.2 M7 15.8 A2.2 2.2 0 1 1 11.4 15.8 A2.2 2.2 0 1 1 7 15.8"
            // about: the circled i
            : "M12 3.4 A8.6 8.6 0 1 1 11.99 3.4 M12 11.2 V16.4 M12 7.9 A0.95 0.95 0 1 1 11.99 7.9";
    }


    // The transcript's own marks: copy, retry, edit. Drawn the way the navigation icons
    // are - one 24-unit box, one 1.6 stroke, no fill, the same tint - so the window keeps
    // one icon language rather than a second style beside the first. Nothing here is a
    // glyph from a system font: a font glyph is a different weight on every machine.
    component Glyph inherits Path {
        in property <int> kind: 0;
        // A brush, not a colour: the caller passes the page's own ink, which is a brush.
        in property <brush> tint: #ffffff;
        width: 15px; height: 15px;
        viewbox-width: 24; viewbox-height: 24;
        stroke: tint; stroke-width: 1.6px; fill: transparent;
        // copy: the sheet in front, and the corner of the one behind it
        // retry: a circle open at the top right, with a head on the open end
        // edit: a pencil, its tip at the bottom left
        // history: the clock; new: a plus; project: the folder with a plus inside it.
        commands: kind == 0 ? "M9 3 H19 A2 2 0 0 1 21 5 V15 A2 2 0 0 1 19 17 H9 A2 2 0 0 1 7 15 V5 A2 2 0 0 1 9 3 Z M5 7 V19 A2 2 0 0 0 7 21 H17"
            : kind == 1 ? "M16 5.07 A8 8 0 1 1 12 4 M12 4 L8.5 7.5 M12 4 L12 7.5"
            : kind == 2 ? "M4 20 L4.8 16.2 L16.4 4.6 H19.4 V7.6 L7.8 19.2 Z M15 6 L18 9"
            : kind == 3 ? "M12 15 V3 M8 7 L12 3 L16 7 M5 13 V19 A2 2 0 0 0 7 21 H17 A2 2 0 0 0 19 19 V13"
            : kind == 4 ? "M4 12.5 L9.5 18 L20 6"
            : kind == 5 ? "M12 5 V19 M5 12 H19"
            : kind == 6 ? "M12 3.6 A8.4 8.4 0 1 1 11.99 3.6 M12 7.4 V12 L15.3 13.9"
            : kind == 7 ? "M3.6 8.2 A2.2 2.2 0 0 1 5.8 6 H9.4 L11.6 8.6 H18.2 A2.2 2.2 0 0 1 20.4 10.8 V17.2 A2.2 2.2 0 0 1 18.2 19.4 H5.8 A2.2 2.2 0 0 1 3.6 17.2 Z"
            : "M4 12.5 L9.5 18 L20 6";
    }

    // ---- النواة: the model page ----
    export struct CoreLevel {
        name: string,
        elev: string,
        active: bool,
        on: bool,
    }

    // One line in the record, the history or an element's own fields.
    export struct CoreRow {
        head: bool,
        a: string,
        b: string,
        c: string,
        color: color,
    }

    export struct CoreChip {
        code: string,
        label: string,
    }

    export struct CoreLabel {
        x: float,
        y: float,
        text: string,
        w: float,
    }

    // One line of the engineering palette: a section head, or a tool with its shortcut.
    // `act` is the tool's own name in core/tools.rs, so the page never invents an action
    // the machine does not know.
    export struct PalRow {
        head: bool,
        ar: string,
        key: string,
        act: string,
        ready: bool,
    }

    export component AppWindow inherits Window {
        title: "Continuum";
        // The product's own mark, the same one the exe resource carries, so the title bar
        // and the taskbar show Continuum and not a generic window.
        icon: @image-url("../icon-c.png");
        // A still is taken by drawing the window into a bitmap (PrintWindow). A
        // transparent window has nothing to draw there, so the picture came back black
        // with a white strip where the surface ends. PROTO_OPAQUE paints an opaque
        // surface for stills, the same flag the iced shell reads; on screen the window
        // keeps its transparent background.
        in property <bool> solid: false;
        // The transcript's two heights, readable from Rust. The scroll bar is drawn only when
        // the content is taller than the box it sits in, and a two-pixel line at 45% over a
        // gradient is not something a pixel scan can be trusted to find: the numbers say
        // whether the bar's condition holds, and the frame says whether it was drawn.
        in property <length> bar-content-h: transcript-body.height;
        in property <length> bar-box-h: transcript-box.height;
        background: root.solid ? #0a0f16 : transparent;
        // No fixed width or height: the window follows the size it is given, the person
        // can resize it, and the layout is drawn for the width it actually has. A fixed
        // 1600x1000 here is what made the window refuse to adjust on a smaller screen.
        preferred-width: 1600px;
        preferred-height: 1000px;
        in property <image> bg;
        // The nine screens the old interface carries, in its order. About is the ninth
        // and wears the Info mark, the one the old rail defined and never showed.
        in-out property <[Tab]> shown-tabs: [
            { screen: 0, ar: "المحادثة", en: "Chat" },
            { screen: 5, ar: "الساحة", en: "Arena" },
            { screen: 1, ar: "مساحة العمل", en: "Workspace" },
            { screen: 2, ar: "النواة", en: "Core" },
            { screen: 3, ar: "التقارير", en: "Reports" },
            { screen: 4, ar: "المفاتيح", en: "Keys" },
            { screen: 6, ar: "السجل", en: "Log" },
            { screen: 7, ar: "الإعدادات", en: "Settings" },
            { screen: 8, ar: "حول", en: "About" },
        ];
        in-out property <string> rail-query;
        callback rail_filter(string);
        in property <[Tab]> tabs: [
            { screen: 0, ar: "المحادثة", en: "Chat" },
            { screen: 5, ar: "الساحة", en: "Arena" },
            { screen: 1, ar: "مساحة العمل", en: "Workspace" },
            { screen: 2, ar: "النواة", en: "Core" },
            { screen: 3, ar: "التقارير", en: "Reports" },
            { screen: 4, ar: "المفاتيح", en: "Keys" },
            { screen: 6, ar: "السجل", en: "Log" },
            { screen: 7, ar: "الإعدادات", en: "Settings" },
            { screen: 8, ar: "حول", en: "About" },
        ];
        // The full-window tint is on by default and off only for the frame test that
        // separates a gradient artefact from a surface one (PROTO_NO_OVERLAY=1).
        in property <bool> overlay: true;
        in property <[Msg]> messages;
        // ---- the conversation history: a real column, its rows read off disk -------------
        // Every conversation the person has had, newest first, grouped by the day of its
        // last message. It is not a menu of sample names: each row is a file on disk, and
        // the title is the first words of that conversation.
        in property <[Conv]> convs;
        in property <string> conv-count;
        in-out property <string> conv-query;
        // The list of conversations starts folded away: the chat opens on the conversation
        // itself, and the one control in the rail brings the list in and takes it away.
        in-out property <bool> conv-open: false;
        in property <string> conv-sel;
        // Where the column's own search field is, and what it is searching.
        callback conv_filter(string);
        callback conv_pick(string);
        callback conv_new();
        // Copy the file the person picks into the projects folder. A copy, never an overwrite.
        callback project_add();
        callback conv_delete(string);
        callback conv_ask(string);
        // Renaming: the row becomes a field, and the name it is given is appended to the
        // conversation's own file as a title line - the file is never rewritten.
        in-out property <string> conv-renaming;
        in-out property <string> conv-rename-draft;
        callback conv_rename_begin(string);
        callback conv_rename_done(string);
        callback conv_rename_cancel();
        callback conv_cancel();
        callback conv_toggle();
        in property <string> status;
        // The line that says what is happening, in the place the answer will be.
        in property <string> pending;
        // The name follows the interface language: the Latin word in English,
        // the Arabic one in Arabic. It is one property so every place that shows
        // the name shows the same thing.
        in property <string> lang: "ar";
        // Which way the app draws: "rtl", "ltr", or empty to follow the language - Arabic
        // reads right to left and English left to right. This is its own setting, not a
        // consequence of the language, because a person can read English and still want the
        // rail on the right. Everything that sits at an edge follows this, not the language.
        in-out property <string> dir: "";
        property <bool> is-rtl: root.dir == "rtl" || (root.dir != "ltr" && root.lang != "en");
        callback dir_pick(string);
        // ---- النواة: one model, two views, one toolbar ----
        in-out property <image> core-img;
        // The sheets the file states, as one line with the current one marked, and which
        // one that is. A press on the line walks to the next sheet.
        in-out property <string> core-sheet-line;
        in-out property <int> core-sheet-i;
        in property <bool> core-has-model;
        in property <bool> core-demo;
        in property <string> core-name;
        in property <string> core-sync;
        in property <string> core-status;
        in property <bool> core-3d: true;
        in property <bool> core-solid: true;
        in property <bool> core-details;
        in property <bool> core-profile;
        in property <bool> core-clock;
        in property <bool> core-detail-open;
        in property <[CoreLevel]> core-levels;
        in property <[CoreRow]> core-rows;
        in property <[CoreRow]> core-history;
        in property <[CoreRow]> core-detail-rows;
        in property <[CoreRow]> core-dim-rows;
        in property <[CoreLabel]> core-labels;
        // A press, a drag or a release on the drawing. kind: 1 down, 2 move, 3 up.
        callback core_fit_toggle();
        callback core_pointer(x: float, y: float, kind: int, button: int);
        // The wheel, with where the pointer is: the 3D view zooms at the pointer.
        callback core_wheel(dy: float, ctrl: bool, x: float, y: float);
        callback core_double(x: float, y: float);
        callback core_enter();
        // The opening block: the line, its three offers, and which one was pressed.
        in property <string> open-line: "";
        in property <[string]> open-options: [];
        callback opening_choose(int);
        callback core_mode(bool);
        callback core_flag(string);
        callback core_sheet(int);
        callback core_level(int);
        callback core_eye(int);
        // ---- القايمة الهندسية وسطر الأوامر: the page's own tool list, its command line
        // and its drafting aids. Every rule lives in core/tools.rs; this side draws what it
        // is told and hands every key over untouched, so a shortcut and a palette press
        // cannot disagree and a row that does nothing cannot look like work.
        in-out property <bool> level-open: false;
        in property <bool> pal-docked: false;
        in property <bool> bar-fixed: true;
        in property <[PalRow]> pal-rows;
        in property <string> cmd-buf;
        in property <string> cmd-note;
        in property <string> stat-level;
        in property <string> stat-sheet;
        in property <string> stat-scale;
        in property <string> stat-units;
        in property <string> stat-zoom;
        in property <string> stat-coords;
        in property <bool> aid-osnap: true;
        in property <bool> aid-ortho: false;
        in property <bool> aid-grid: false;
        in property <bool> aid-polar: false;
        callback core_key(text: string, shift: bool, ctrl: bool) -> bool;
        callback core_tool(act: string);
        callback core_aid(which: int);
        callback core_scale(i: int);
        callback core_look(docked: bool, bar_fixed: bool);
        callback core_size(w: float, h: float);
        callback core_row_pick(int);
        callback core_fit();
        callback core_solid_make();
        // The zoom slider's own value, 0 far to 1 close, and the call that applies it. The
        // wheel is unchanged; this is the same zoom for a person with no wheel.
        in-out property <float> core-zoom: 0.5;
        callback core_zoom_set(float);
        in property <string> core-def-key;
        in property <[CoreChip]> core-kind-chips;
        in property <string> core-def-kind;
        in-out property <string> core-def-term;
        callback core_term_set(string);
        callback core_kind_set(string);
        callback core_def_save();
        // The loader: a drawing comes in through the dialog or a drop, and the engine
        // answers with a model, or with a refusal that names its own reason.
        callback core_open_pick();
        callback core_open(string);
        callback core_drop(data-transfer);
        // The refusal the page is showing, and the engine's own words under it.
        in property <string> core-note;
        in property <string> core-note-detail;
        // What one frame costs: milliseconds, the rate that implies, and the sample factor
        // in use. No console and no debug build. It is part of the details layer rather than
        // a line on the drawing, so it is hidden until detail is asked for - the control for
        // exactly this already exists, and a number in the corner of a drawing that cannot be
        // turned off is a debug overlay by another name.
        in property <string> core-perf;
        property <string> app-name: root.lang == "en" ? "Continuum" : "كونتينيوم";

        in-out property <string> draft;
        // The one-line answer to "was it copied", shown under the conversation and cleared a
        // moment later. A control that does something without saying so is a control a person
        // presses twice.
        in-out property <string> copy-note;
        in-out property <int> screen: 0;
        in property <[Card]> cards;
        // The judge's panel and the page's own header, all of it read from the run the
        // engine wrote: the counts, the reasons, the winner and the table.
        in property <[ScoreRow]> scores;
        in property <string> arena-head;
        in property <string> judge-state;
        in property <string> judge-head;
        // What used to sit inside the table's rows: the counts. The reference's table is one
        // row per answer with one number, so the rest of the story goes below it.
        in property <string> judge-counts;
        in property <string> judge-reasons;
        in property <string> judge-winner;
        // What the composer asks: "ask the five" is words, "ask 5" is a form.
        in property <string> arena-ask: "اسأل الخمسة…";
        // The row's geometry comes from the count the page holds, not from a fixed card
        // width that assumes a number: five cards at a width chosen for five would be
        // pushed under the rail on a narrow window, and a row that clips its own last card
        // is a page telling the person there are four.
        property <length> cards-area: root.col-w - 273px;
        property <length> card-gap: 10px;
        // One row of four, as his reference draws it: a card is the strip divided by four,
        // whatever number of answers the run holds.
        property <length> card-w: Math.max(140px, Math.min(360px,
            (root.cards-area - 3 * root.card-gap) / 4));
        in property <string> arena-status;
        in property <string> arena-engine;
        in-out property <bool> arena-details: false;
        in-out property <bool> arena-granted: false;
        in property <bool> arena-can-approve: false;
        // How many models the engine lists for this install, beside the word الساحة.
        in property <string> arena-count-text: "";
        // How many models go in one round. Amr's choice: two to eight, four unless he says
        // otherwise, and the next model after them is the judge.
        in-out property <int> arena-pick: 4;
        in-out property <bool> arena-menu: false;
        // More than one row of four: the swap control exists only when it does something.
        in property <bool> arena-has-more: false;
        // Which row of four is in front of him. A view over the same run, so swapping
        // never throws away an answer that was already given.
        in-out property <bool> arena-page-two: false;
        // The verdict in words, and whether it is the judge's own decision or the review
        // ranking standing in for one. The two are never drawn the same way.
        in property <string> arena-verdict-line: "";
        in property <bool> arena-verdict-real: false;
        // The engine asked for permission. The send control says so and, pressed again,
        // records the permission and runs the question it was holding.
        in property <bool> arena-need-permission: false;
        in property <[KeyRow]> keys;
        in-out property <string> key-draft;
        in property <string> key-status;
        in-out property <string> key-sel;
        // The search box, and the models the selected provider lists. Both are the engine's
        // answers: the filter is applied to the engine's own table, and the model list is the
        // provider's own catalogue read through the engine.
        in-out property <string> key-filter;
        in property <[ModelRow]> key-models;
        // Which size band the list is filtered to: -1 is all of them. The axis is the
        // quantity the band means - bytes for a local tier, parameters for a hosted model -
        // and it is printed, because the same band number is a different claim on each.
        in-out property <int> key-band: -1;
        in property <string> key-size-axis: "";
        // How many of the models in this list state no size at all. Visible, because it is
        // the number that says how much of the list we actually know.
        in property <string> key-unknown: "";
        in property <string> key-ticked-note: "";
        // How many of the provider's models the list is showing, said on the screen rather than
        // only in the header: "5 من 6" is a fact a person can act on.
        in property <string> key-shown-note: "";
        in property <bool> key-all-ticked: true;
        callback keys_band(int);
        callback key_tick_model(string, string, bool);
        callback key_tick_all(bool);
        // Instrumentation: what the card actually receives when it is pressed.
        callback card_press(float, float);
        // The popup's own state. One provider at a time: pressing a row fills these and opens
        // it, pressing outside closes it and the row is a row again.
        // Which half of the list is showing: every provider, or the ones with a stored key.
        // A filter over the same rows, not a second page - same marks, same press.
        in-out property <bool> keys-saved-only;
        in property <string> keys-saved-count;
        in-out property <bool> key-pop;
        in property <string> key-pop-name;
        in property <string> key-pop-site;
        in property <string> key-pop-fingerprint;
        in property <bool> key-pop-has-key;
        // What the engine last said about this provider's key, in the popup: a key that has
        // never been verified is a fact a person needs before they debug a model.
        in property <string> key-pop-state;
        in property <string> key-pop-detail;
        // Verified or not, drawn as a dot on the key field rather than as a sentence under it.
        in property <bool> key-pop-verified;
        in-out property <bool> key-pop-confirm-del;
        // The provider's own mark for the popup, and a search over the models: 1,463 rows with
        // no way in is a wall, not a list.
        in property <image> key-pop-mark;
        // The letter the list card falls back to, and its tint: the popup's round tile is the
        // same tile, so a provider with no logo is not a hole in the card.
        in property <string> key-pop-mark-letter;
        in property <color> key-pop-tint: #8a93a3;
        in-out property <string> key-model-filter;
        callback keys_models_filter(string);
        callback keys_saved_only_set(bool);
        callback keys_pop(string);
        in-out property <string> key-models-status;
        callback keys_filter(string);
        callback keys_models_load(string);
        callback key_pick_model(string, string, string, string);
        in property <[LogRow]> logs;
        // One sentence about the old shell's keys, when there was anything to say: kept apart
        // from the log rows because the page reloads those from the engine's files and would
        // replace it.
        in property <string> migrate-note;
        in property <string> log-status;
        callback keys_save(string, string);
        callback keys_check(string);
        callback keys_delete(string);
        // Replace: the row asks, the engine side selects it and puts the paste field in reach.
        // The markup cannot assign key-status itself - it is an in property from Rust.
        callback keys_replace(string);
        callback logs_load();
        in property <string> auto-state;
        in property <string> auto-words;
        in property <string> auto-when;
        in property <string> auto-note;
        in property <string> local-state;
        in-out property <[TierRow]> tiers;
        // True while the engine says "preparing": the only state in which the row offers a
        // stop, because a control that stops nothing is worse than no control.
        in property <bool> local-busy: false;
        callback local_pick(string);
        callback local_cancel();
        // Whether anything of the engine is on the disk at all, and the two presses of the
        // delete: the first names what goes, the second is the confirmation.
        in property <bool> local-on-disk: false;
        in-out property <bool> local-delete-armed: false;
        callback local_delete();
        // A downloaded update waiting for his press. Nothing installs on its own: the
        // prompt and the Settings line are the only two ways in.
        in-out property <bool> update-open: false;
        in property <bool> update-ready: false;
        in property <string> update-version: "";
        in property <string> update-line: "";
        in property <bool> update-applying: false;
        callback update_load();
        callback update_apply();
        callback update_later();
        in property <string> local-url;
        callback local_load();
        in property <string> terms-count;
        in-out property <string> term-draft;
        in property <string> term-status;
        callback terms_add(string);
        callback settings_load();
        // Where this install keeps its data, how big it is, and what is in it. The shell
        // resolves the folder itself - the Logs page already reads the engine's own folder
        // to tail its output - so this needs no route of the engine's to say where the
        // files are.
        in property <string> storage-path;
        in property <string> storage-size;
        in property <string> storage-facts;
        in property <string> storage-status;
        callback storage_load();
        callback storage_open();
        // The move and the clear, each one press and each one reported in the section while
        // it runs and when it stops.
        callback storage_move();
        callback storage_clear();
        // The clear asks twice: the first press arms it and says exactly what will go, the
        // second does it. Nothing is deleted on a single press.
        in-out property <bool> clear-armed: false;
        // The full wipe, which he ordered and named himself: every one of the app's own files,
        // two confirmations, and the exact list said before the second press and after it.
        // It sits beside the clear and is not a bigger version of it - the clear takes session
        // data, this takes the program.
        callback storage_wipe();
        in-out property <bool> wipe-armed: false;
        // The list, in full, on one press: what a wipe would remove before it runs, and what it
        // did remove after. His words are "names exactly what it deletes", and a count is not a
        // name, so the names are always one press away.
        callback storage_wipe_list();
        // Which language the mic asks for. Shown in Settings and nowhere else: he called a
        // switch beside the mic عك, and the choice belongs where a person looks for settings.
        in-out property <string> voice-lang: "ar";
        callback voice_lang_pick(string);
        // The engine, above the chat where he asked for it: whether it is running, and one
        // control that stops it or starts it.
        in-out property <string> engine-state-line: "";
        in-out property <bool> engine-up: false;
        // A start is in flight: the button says so and is not pressable, the same shape the
        // shell uses for any control that is not available right now.
        in-out property <bool> engine-starting: false;
        callback engine_refresh();
        callback engine_toggle();
        callback settings_revoke(string);
        in-out property <bool> menu-open: false;
        in-out property <bool> pick-open: false;
        // The log strip at the top of the conversation: closed by default, opened by a
        // press on its own three rules, closed by a second press or by a press anywhere else.
        in-out property <bool> chat-log-open: false;
        in property <[ModelRow]> model-rows;
        in-out property <string> chosen-label: root.lang == "en" ? "Automatic" : "تلقائي";
        in-out property <string> chosen-provider: "";
        in-out property <string> chosen-model: "";
        in-out property <string> chosen-base: "";
        in-out property <string> chosen-kind: "auto";
        callback pick_model(string, string, string, string, string);
        in-out property <bool> auto-on: false;
        in property <string> auto-revoke-status;
        callback lang_pick(string);
        in-out property <string> arena-draft;
        in-out property <string> judge-draft;
        // Where a press on the arena's or the judge's microphone answers. The chat's note line
        // is drawn on the chat screen only, so routing those presses to it put their words and
        // their failures in a box nobody on this page can see.
        in-out property <string> arena-note;
        in-out property <string> judge-note;
        // What the judge answered a question put to it alone - not the verdict on a round.
        in-out property <string> judge-answer;
        callback judge_ask(string);
        callback arena_mic();
        callback judge_mic();
        // The picture beside his name, once he has chosen one. Empty means he has not, and
        // the pill draws exactly what it drew before.
        in property <image> avatar;
        in-out property <string> arena-words: "شغل الموافقة تلقائي";
        callback arena_grant(string);
        callback send(string);
        callback msg_copy(string);
        callback msg_retry(int);
        callback msg_edit(int);
        // The full path of the last export. It is not part of the sentence under the
        // controls - a path is data, and a sentence made of data is unreadable - but it is
        // one press away, on the line that names the file.
        in-out property <string> export-path;
        callback copy_path();
        callback copy_all();
        // The whole conversation as one file a person can open without us: the words, then the
        // pictures, and a line that says how many pictures did not make it in.
        callback share_all();
        // The files waiting for the next message, and the two ways one arrives: the
        // system dialog behind the + , and a file dropped on the window.
        in-out property <[Chip]> chips;
        in property <string> attach-note;
        callback attach_pick();
        callback chip_remove(int);
        // The drop payload is opaque in Slint code: the area hands it here and the host
        // reads the paths out of it.
        callback drop_files(data-transfer);
        callback mic();
        // While a recording runs: the pill's own state, and the level the capture thread
        // measured, 0.0 to 1.0. Both are written from Rust; the markup only draws them.
        in-out property <bool> mic-on: false;
        // What the live line has heard so far, drawn in the pill in place of "listening…". Empty
        // until a word is committed, and cleared when the press ends: it is a reading aid, not
        // the transcript, and the composer gets the transcript.
        in-out property <string> live-text: "";
        // His own picture, opened to look at rather than to replace. A press on the avatar
        // shows it; a second press within the beat opens the chooser instead, because a
        // person's photograph should feel like theirs and not like a button that replaces it.
        in-out property <bool> avatar-open: false;
        callback avatar_tap();
        // A press on the head's menu button, for the log: a frame cannot tell a press that
        // opened the four from a default that had them open already.
        callback head_pressed();
        callback head_hit(int);
        callback head_x(length);
        callback head_bounds(int, int, int, int);
        callback head_item(int);
        callback head_picked();
        // What the meter draws. The capture thread reports a peak from 0 to 1 and a speaking
        // voice sits near a tenth of that, so the raw number moved the bars by a pixel or two
        // and the meter looked dead. Five times, clamped, and each bar has its own span below.
        out property <float> level-now: min(1.0, root.mic-level * 5.0);
        in-out property <float> mic-level: 0.0;
        // Pressing a thumbnail opens the file with the system's own handler.
        callback open_media(string);
        callback arena_run(string);
        callback arena_swap();
        callback arena_pick_set(int);
        // Put the question to one model: the card that was pressed.
        callback arena_ask_one(int, string);
        // Pressing the picture in the account row chooses another one.
        callback avatar_pick();
        callback arena_approve();
        // The workspace: the files in the projects folder, as the folder itself has them.
        in-out property <[WRow]> workspace-rows;
        in property <string> workspace-status;
        // The reports: the files this shell has already written, newest first.
        in-out property <[RRow]> report-rows;
        in property <string> report-status;
        in property <string> report-title;
        in property <string> report-question;
        in property <string> report-answer;
        // About: the version the app is, the updater's own answer, and the developer block.
        in property <string> about-version;
        // The build's own facts, for the panel that carries them. The date is the payload's
        // own build.txt, written by the same step that writes version.txt, and it is labelled
        // as the publication date it is. When the payload carries no stamp the row is not
        // drawn at all: a file's timestamp under the word "published" is a wrong date with a
        // right name, which is worse than no row.
        in property <string> about-built: "";
        in property <bool> about-has-built: false;
        // The geometry kernel this payload ships, read from its own version file beside the
        // binary rather than typed here, and its licence, which travels with the source offer.
        in property <string> about-kernel: "";
        in property <bool> about-has-kernel: false;
        // The running stack, read at start rather than typed here, and the day this copy was
        // written to disk, which is the only date a payload can answer for.
        in property <string> about-env: "";
        in property <string> about-note;
        // The developer block arrives rather than being there already: it starts a little low
        // and clear, and rises into place when the page is opened. Driven from Rust so it
        // replays every time the tab is pressed, not only on the first draw.
        in-out property <bool> about-in: false;
        in property <string> log-copied;
        callback workspace_load();
        callback reports_load();
        callback report_pick(int);
        callback about_load();
        callback about_update();
        callback open_link(string);
        callback logs_copy();
        in property <brush> ink: root.light ? #0b0f14 : #ffffff;
        in property <brush> dim: root.light ? #5a616b : #ffffff9e;

        // ---- the palette: one role per intention, both themes in one place -----------------
        // The dark value is the one the app has today, so nothing below moves in dark; the
        // light value holds the same relationship instead of inverting it - the page is the
        // quietest surface, a card sits above the page, an edge is just visible against the
        // card it borders, ink is the strongest value on screen. One expression per role
        // means a page cannot read half a theme: it reads the role or it reads nothing.
        in property <bool> light: false;
        in property <brush> page: root.light ? (root.light-veil ? #ffffffc4 : #f7f8fa) : #0a0f16;
        in property <brush> rail: root.light ? #ffffffef : #0c101696;
        in property <brush> panel: root.light ? #ffffff : #0c1016a8;
        in property <brush> fill-rest: root.light ? #00000008 : #ffffff10;
        in property <brush> fill-hover: root.light ? #00000014 : #ffffff1a;
        in property <brush> fill-strong: root.light ? #00000022 : #ffffff26;
        in property <brush> hairline: root.light ? #0000001a : #ffffff1f;
        in property <brush> hairline-strong: root.light ? #00000026 : #ffffff26;
        in property <brush> edge-hover: root.light ? #0000003d : #ffffff3d;
        // Ink, four steps. The light steps are darker as the surface is lighter, and the
        // floor is ink-muted: 10px text needs 4.5:1 against the card it sits on.
        in property <brush> ink-strong: root.light ? #0b0f14 : #ffffff;
        in property <brush> ink-body: root.light ? #2a2f36 : #ffffffd6;
        in property <brush> ink-dim: root.light ? #5a616b : #ffffff9e;
        in property <brush> ink-muted: root.light ? #6b7280 : #ffffff73;
        // A caption is small text, and small text is what decides a theme: in light it takes
        // the running-text value rather than the quiet one, so the foot line keeps the strength
        // it has in dark instead of fading to a whisper on a white card.
        in property <brush> ink-caption: root.light ? #2a2f36 : #ffffff9e;
        // A control that must look pressable on a light page: a white face with a visible edge,
        // not a grey capsule on a grey page, which reads as disabled.
        in property <brush> control-face: root.light ? #ffffff : #ffffff12;
        // A pill or a button sitting on a card: a shade below the card in both themes.
        in property <brush> control: root.light ? #f0f1f3 : #0c101680;
        // Meaning, not decoration: the same three the app already uses, with a light value that
        // keeps them legible on a white card rather than glowing on it.
        in property <brush> good: root.light ? #1f7a45 : #8fe3a8;
        in property <brush> warn: root.light ? #8a5a00 : #ffcf8a;
        in property <brush> bad: root.light ? #b3261e : #ff8f8f;
        in property <brush> bad-edge: root.light ? #b3261e99 : #ff8f8f99;
        // The one control that acts. In dark it was 60% opaque, which measured 16.5 luma
        // against a 29.1 page and read as an outline rather than a button; in light a
        // grey circle on a near-white page read as disabled. Both are the same defect.
        in property <brush> accent: root.light ? #2f5fd0 : #4a7ef0;
        // A glyph drawn on the accent: white in both themes, because the accent is the
        // one fill that is never a surface.
        in property <brush> on-accent: #ffffff;
        // A thumbnail chip, and the sheet that floats above everything.
        in property <brush> chip: root.light ? #ffffff : #0c1016cc;
        in property <brush> sheet: root.light ? #ffffffee : #05070bd9;
        // The card a provider opens into, and the four things inside it. They were literal
        // colours written for the dark page, so in the light theme the card stayed #0e131b and
        // its own text - white at 8-70% - vanished into it. The dark values are the ones that
        // were there, unchanged; only the light column is new.
        in property <brush> pop-card: root.light ? #ffffff : #0e131b;
        in property <brush> pop-field: root.light ? #f1f3f6 : #ffffff08;
        in property <brush> pop-line: root.light ? #c9cfd8 : #ffffff73;
        in property <brush> pop-dim: root.light ? #5f6773 : #ffffffa6;
        // Four more, and they exist for one reason: the literals they replace are not the same
        // shade as the four above, so folding them together would move the dark theme. Each
        // dark value below is exactly the literal that was in the card.
        in property <brush> pop-sunken: root.light ? #eef0f3 : #0b0f15f2;
        in property <brush> pop-faint: root.light ? #8b93a0 : #ffffff59;
        in property <brush> pop-muted: root.light ? #b9c1cc : #ffffff4d;
        in property <brush> pop-button: root.light ? #eef1f5 : #ffffff1f;
        in property <brush> pop-button-line: root.light ? #c9cfd8 : #ffffff33;
        in property <brush> pop-button-line-hover: root.light ? #b9c1cc : #ffffff3d;
        // The veil a modal draws over the page. Light used `sheet`, which is white at 93% and
        // bleached the page behind the card; a veil is dark in both themes, and translucent in
        // both so the page still reads through it.
        in property <brush> scrim: root.light ? #00000059 : #05070bd9;
        // The ends and the lit middle of a gradient rule.
        in property <brush> rule: root.light ? #00000000 : #ffffff00;
        in property <brush> glow: root.light ? #00000026 : #ffffff66;
        // A panel on a light page needs an edge to read as a panel: the rail is 254.7 on a
        // 247.9 page, which separates by 6.8 luma and nothing else.
        in property <brush> rail-edge: root.light ? #00000026 : #ffffff1f;
        in property <brush> shadow: root.light ? #0000001f : #00000000;
        // Whether the light page keeps the blurred picture faintly behind it. Off is a plain
        // light page; on is a designed look, and it is the owner's to choose.
        in property <bool> light-veil: false;
        // Which About hero is drawn: 0 restrained, 1 bolder. One property so both are the same
        // page and the same frame size, and only the composition differs.
        in property <int> about-variant: 1;

        // system glass behind everything when the platform gives it; the picture
        // is the fallback for a dull desktop, and the switch is one flag
        Image { source: root.bg; x: 0; y: 0; width: parent.width; height: parent.height; }
        // In light the blurred picture behind is not the page: a page is a surface, and a
        // dark photograph under light cards made the title unreadable. The picture stays in
        // dark, where it is the page.
        if root.light : Rectangle {
            x: 0; y: 0; width: parent.width; height: parent.height; background: page;
        }
        // The dark veil belongs to the dark theme: drawn over a light page it turned the page
        // grey and made every white card sit on a disabled-looking screen.
        if root.overlay && !root.light : Rectangle {
            x: 0; y: 0; width: parent.width; height: parent.height;
            background: @radial-gradient(circle at 720px 400px, #06080c59 0%, #06080c85 45%, #06080cd2 100%);
        }

        // ---- the history column -----------------------------------------------------------
        // A real second column, not a sheet floating over the conversation: it sits beside
        // the rail at the same y and the same height, with the same surface, the same edge,
        // the same 16 radius and the same lit top edge, so the two read as one product. The
        // conversation keeps its own column, which shrinks by exactly this width.
        if root.screen == 0 && root.conv-open : Rectangle {
            // Below the row, not over it: at y 8 the panel was drawn across the head's own
            // menu button and model pill, which is the row this lane is still fixing.
            x: root.hist-x; y: 56px;
            width: root.hist-w; height: 519px;
            border-radius: 16px;
            background: rail;
            border-width: 1px; border-color: rail-edge;
            // In light a panel needs its own shadow to read as a panel; in dark the same
            // shadow would grey the page, so it is zero there, exactly as the rail does it.
            drop-shadow-blur: root.light ? 22px : 0px;
            drop-shadow-offset-y: root.light ? 6px : 0px;
            drop-shadow-color: shadow;
            clip: true;
            Rectangle {
                x: 1px; y: 1px; width: parent.width - 2px; height: 1px;
                background: @linear-gradient(90deg, rule 0%, glow 22%, glow 78%, rule 100%);
            }
            // The word, the number of conversations, and the one control that starts another.
            Text {
                x: 10px; y: 0; height: 36px; width: parent.width - 84px;
                vertical-alignment: center;
                text: root.lang == "en" ? "Conversations" : "المحادثات";
                color: ink; font-size: 13px;
                horizontal-alignment: root.is-rtl ? right : left;
            }
            if root.conv-count != "" : Text {
                x: root.is-rtl ? 40px : parent.width - 100px; y: 0; height: 36px; width: 52px;
                vertical-alignment: center;
                text: root.conv-count; color: root.dim; font-size: 10.5px;
                horizontal-alignment: root.is-rtl ? left : right;
            }
            // New conversation: a plus, on the same face a small control takes here.
            Rectangle {
                x: root.is-rtl ? 8px : parent.width - 36px; y: 8px; width: 28px; height: 20px;
                border-radius: 10px;
                background: newc.has-hover ? fill-hover : fill-rest;
                border-width: 1px; border-color: hairline;
                Path {
                    x: 8px; y: 4px; width: 12px; height: 12px;
                    viewbox-width: 12; viewbox-height: 12;
                    stroke: newc.has-hover ? root.ink : root.dim; stroke-width: 1.4px; fill: transparent;
                    commands: "M6 1 V11 M1 6 H11";
                }
                newc := TouchArea {
                    x: -4px; y: -6px; width: parent.width + 8px; height: parent.height + 12px;
                    clicked => { root.conv_new(); }
                }
            }
            // The same search field the rail carries: one control, drawn once, twice used.
            Rectangle {
                x: 10px; y: 36px; width: parent.width - 20px; height: 26px;
                border-radius: 8px; background: fill-rest;
                border-width: 1px; border-color: hairline;
                TextInput {
                    x: 8px; y: 0; width: parent.width - 16px; height: 26px;
                    vertical-alignment: center;
                    color: ink; font-size: 11.5px;
                    horizontal-alignment: root.is-rtl ? right : left;
                    single-line: true;
                    text <=> root.conv-query;
                    edited => { root.conv_filter(root.conv-query); }
                }
                if root.conv-query == "" : Text {
                    x: 8px; y: 0; width: parent.width - 16px; height: 26px;
                    vertical-alignment: center;
                    text: root.lang == "en" ? "Search conversations" : "بحث في المحادثات";
                    color: root.dim; font-size: 11px;
                    horizontal-alignment: root.is-rtl ? right : left;
                }
            }
            // The list: a day, its conversations, the next day. A row is 44 and a day is 24,
            // the row's radius 10 and its padding the rail's own.
            ScrollView {
                x: 6px; y: 68px; width: parent.width - 12px; height: parent.height - 110px;
                VerticalLayout {
                    spacing: 1px;
                    alignment: start;
                    for c[i] in root.convs : Rectangle {
                        height: c.head ? 24px : 44px;
                        // A width the layout does not produce: the row is the panel's own
                        // width less its two 6px insets, written here so the scroll view has
                        // nothing to measure it from.
                        width: root.hist-w - 24px;
                        // The row's own press area comes first, so the two controls drawn
                        // after it - the × and the two answers - sit above it and take their
                        // own presses instead of the row swallowing them.
                        // Two press areas, side by side and never overlapping: the row's
                        // own, which opens the conversation, and the × at its edge, which
                        // asks about removing it. Neither sits over the other, so a press
                        // cannot be taken by the wrong one.
                        crow := TouchArea {
                            x: root.is-rtl ? 54px : 0px;
                            width: parent.width - 54px;
                            // While this row is being renamed its press area is off, so the
                            // field inside it takes the click and the caret instead.
                            enabled: root.conv-renaming != c.id;
                            clicked => { if (!c.head && !c.ask) { root.conv_pick(c.id); } }
                        }
                        // The pencil sits beside the ×, each with its own area, and the row's
                        // own press area starts after both.
                        ren := TouchArea {
                            x: root.is-rtl ? 30px : parent.width - 50px; y: 13px;
                            width: 20px; height: 18px;
                            enabled: !c.head && !c.ask && root.conv-renaming == "";
                            clicked => { root.conv_rename_begin(c.id); }
                        }
                        border-radius: c.head ? 0px : 10px;
                        background: c.sel ? fill-strong
                            : ((crow.has-hover || del.has-hover || ren.has-hover) && !c.head ? fill-rest : transparent);
                        // The conversation the column beside it is showing, marked on the
                        // reading edge the way the rail marks the page that is open.
                        if c.sel : Rectangle {
                            x: root.is-rtl ? parent.width - 2px : 0px; y: 8px;
                            width: 2px; height: parent.height - 16px;
                            border-radius: 1px; background: accent;
                        }
                        // A conversation that is being removed asks first, in place, and the
                        // question is answered with two words rather than by leaving the app.
                        if c.head : Text {
                            x: 4px; y: 0; height: 24px; width: parent.width - 8px;
                            vertical-alignment: center;
                            text: c.label; color: ink-muted; font-size: 10px;
                            horizontal-alignment: root.is-rtl ? right : left;
                        }
                        if !c.head && !c.ask && root.conv-renaming != c.id : Text {
                            x: 10px; y: 6px; height: 18px; width: parent.width - 20px;
                            vertical-alignment: center;
                            text: c.title; color: c.sel ? ink : ink-body; font-size: 12px;
                            horizontal-alignment: root.is-rtl ? right : left;
                            overflow: elide;
                        }
                        if !c.head && !c.ask && root.conv-renaming != c.id : Text {
                            x: 10px; y: 24px; height: 14px; width: parent.width - 20px;
                            vertical-alignment: center;
                            text: c.when; color: ink-muted; font-size: 10px;
                            horizontal-alignment: root.is-rtl ? right : left;
                        }
                        if !c.head && c.ask : Text {
                            // The question keeps clear of the two answers drawn at the row's
                            // far edge, so the words and the buttons never sit on each other.
                            x: root.is-rtl ? 92px : 10px; y: 0; height: 44px; width: parent.width - 102px;
                            vertical-alignment: center;
                            text: root.lang == "en" ? "Delete this conversation?" : "تحذف المحادثة؟";
                            color: ink; font-size: 11.5px;
                            horizontal-alignment: root.is-rtl ? right : left;
                        }
                        if !c.head && c.ask : Rectangle {
                            x: root.is-rtl ? 8px : parent.width - 38px; y: 12px; width: 34px; height: 20px;
                            border-radius: 10px; background: bad-edge;
                            Text {
                                x: 0; y: 2px; width: parent.width;
                                text: root.lang == "en" ? "Delete" : "احذف";
                                color: on-accent; font-size: 9.5px; horizontal-alignment: center;
                            }
                            TouchArea { clicked => { root.conv_delete(c.id); } }
                        }
                        if !c.head && c.ask : Rectangle {
                            x: root.is-rtl ? 48px : parent.width - 78px; y: 12px; width: 34px; height: 20px;
                            border-radius: 10px; background: fill-rest;
                            border-width: 1px; border-color: hairline;
                            Text {
                                x: 0; y: 2px; width: parent.width;
                                text: root.lang == "en" ? "Keep" : "سيبها";
                                color: ink-body; font-size: 9.5px; horizontal-alignment: center;
                            }
                            TouchArea { clicked => { root.conv_cancel(); } }
                        }
                        // The remove control appears on the row under the pointer, never on
                        // every row at once: a column of × is a column that looks like a bin.
                        if !c.head && !c.ask && root.conv-renaming != "" && root.conv-renaming == c.id : Rectangle {
                            x: 6px; y: 0; width: parent.width - 12px; height: 44px;
                            background: transparent;
                            TextInput {
                                // Clear of the two answers drawn at the row's far edge.
                                x: root.is-rtl ? 56px : 6px; y: 9px;
                                width: parent.width - 62px; height: 26px;
                                vertical-alignment: center;
                                color: ink; font-size: 12px;
                                horizontal-alignment: root.is-rtl ? right : left;
                                single-line: true;
                                text <=> root.conv-rename-draft;
                                accepted => { root.conv_rename_done(root.conv-rename-draft); }
                            }
                            Rectangle {
                                x: root.is-rtl ? 6px : parent.width - 30px; y: 11px; width: 20px; height: 20px;
                                border-radius: 10px; background: fill-rest;
                                Text { x: 0; y: 0; width: parent.width; text: "✓"; color: good; font-size: 11px; horizontal-alignment: center; }
                                TouchArea { clicked => { root.conv_rename_done(root.conv-rename-draft); } }
                            }
                            Rectangle {
                                x: root.is-rtl ? 30px : parent.width - 54px; y: 11px; width: 20px; height: 20px;
                                border-radius: 10px; background: fill-rest;
                                Text { x: 0; y: -1px; width: parent.width; text: "×"; color: ink-muted; font-size: 12px; horizontal-alignment: center; }
                                TouchArea { clicked => { root.conv_rename_cancel(); } }
                            }
                        }
                        if !c.head && !c.ask && root.conv-renaming == "" && (crow.has-hover || ren.has-hover) : Rectangle {
                            x: root.is-rtl ? 30px : parent.width - 50px; y: 13px; width: 20px; height: 18px;
                            border-radius: 9px;
                            background: ren.has-hover ? fill-strong : fill-rest;
                            Path {
                                x: 5px; y: 5px; width: 10px; height: 10px;
                                viewbox-width: 10; viewbox-height: 10;
                                stroke: ink-muted; stroke-width: 1.2px; fill: transparent;
                                commands: "M1 9 L2.6 5.2 L7 0.8 L9.2 3 L4.8 7.4 Z";
                            }
                            TouchArea { clicked => { root.conv_rename_begin(c.id); } }
                        }
                        // The × press area is declared outside the condition below so the
                        // row can ask whether the pointer is on it; it is enabled only on a
                        // row that is neither a day nor already asking.
                        del := TouchArea {
                            x: root.is-rtl ? 6px : parent.width - 26px; y: 13px;
                            width: 20px; height: 18px;
                            enabled: !c.head && !c.ask;
                            clicked => { root.conv_ask(c.id); }
                        }
                        if !c.head && !c.ask && (crow.has-hover || del.has-hover || ren.has-hover) : Rectangle {
                            x: root.is-rtl ? 6px : parent.width - 26px; y: 13px; width: 20px; height: 18px;
                            border-radius: 9px;
                            background: del.has-hover ? fill-strong : fill-rest;
                            Text {
                                x: 0; y: -1px; width: parent.width;
                                text: "×"; color: ink-muted; font-size: 12px; horizontal-alignment: center;
                            }
                        }
                    }
                }
            }
            // The row that folded the column away used to live here, at the column's foot.
            // There is one control for the list now and it is in the rail, so this column
            // carries nothing of its own that opens or closes it.
        }
        // The way back to the column is in the rail, drawn after it: one control that opens
        // the list and closes it, in the same place in both states.

        // ---- the rail: the old app's own numbers, not approximations of them.
        // From shell-push src/rail.rs, measured off the approved frame: panel 184 x 519
        // at 8,8 with radius 16; header 36; search 26; nine rows of 38 with 2 between,
        // radius 10, icon 15 with an 8 gap; a rule; the account row 32.
        Rectangle {
            // The rail is on the reading edge: right in a right-to-left layout, left in a
            // left-to-right one. Everything inside it that sits at an edge follows the same
            // flag, which is what makes the rows flip instead of only their words.
            x: root.is-rtl ? parent.width - 8px - 184px : 8px; y: 8px;
            width: 184px; height: 519px;
            border-radius: 16px;
            background: rail;
            border-width: 1px; border-color: rail-edge;
            // The shadow is what makes it a panel rather than a tinted half of the page; in
            // dark it is zero, so the rail there is the pixel it always was.
            drop-shadow-blur: root.light ? 22px : 0px;
            drop-shadow-offset-y: root.light ? 6px : 0px;
            drop-shadow-color: shadow;
            Rectangle {
                x: 1px; y: 1px; width: parent.width - 2px; height: 1px;
                background: @linear-gradient(90deg, rule 0%, glow 22%, glow 78%, rule 100%);
            }
            Text {
                x: 10px; y: 0px; height: 36px; width: parent.width - 20px;
                vertical-alignment: center;
                text: root.app-name; color: ink; font-size: 13px; horizontal-alignment: root.is-rtl ? right : left;
            }
            // The search the old rail carries, and it does something: it filters the nine
            // rows as you type, because a field that searches nothing is decoration.
            Rectangle {
                x: 10px; y: 36px; width: parent.width - 20px; height: 26px;
                border-radius: 8px; background: fill-rest;
                border-width: 1px; border-color: hairline;
                TextInput {
                    x: 8px; y: 0px; width: parent.width - 16px; height: 26px;
                    vertical-alignment: center;
                    color: ink; font-size: 11.5px; horizontal-alignment: root.is-rtl ? right : left;
                    single-line: true;
                    text <=> root.rail-query;
                    edited => { root.rail_filter(root.rail-query); }
                }
                // An empty field with no words in it does not say what it is.
                if root.rail-query == "" : Text {
                    x: 8px; y: 0px; width: parent.width - 16px; height: 26px;
                    vertical-alignment: center;
                    text: root.lang == "en" ? "Search" : "بحث…";
                    color: root.dim; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left;
                }
            }
            VerticalLayout {
                x: 10px; y: 68px; width: parent.width - 20px;
                spacing: 2px;
                alignment: start;
                for tab in root.shown-tabs : Rectangle {
                    height: 38px;
                    border-radius: 10px;
                    // every entry here opens a screen; there are no labels left
                    background: root.screen == tab.screen ? fill-hover : transparent;
                    // The word starts after the mark, on whichever side the mark took. It used
                    // to start at 9px in both directions while the mark was at 9px on the left
                    // in one and on the right in the other, so the mark sat on the first letters
                    // in English and the last ones in Arabic: pressing من الشمال moved the
                    // symbols onto the words, and switching to English left them there.
                    Text {
                        x: root.is-rtl ? 35px : 32px; y: 0; height: 38px; vertical-alignment: center;
                        width: root.is-rtl ? parent.width - 35px - 24px - 8px : parent.width - 32px - 31px - 4px;
                        text: root.lang == "en" ? tab.en : tab.ar;
                        color: root.screen == tab.screen ? ink : dim;
                        font-size: 12px;
                        horizontal-alignment: root.is-rtl ? right : left;
                        overflow: elide;
                    }
                    // How many models there are, beside the word, on the far edge of
                    // the row. The engine's number, not a constant: nothing here counts
                    // anything the engine did not list.
                    if tab.screen == 5 && root.arena-count-text != "" : Text {
                        // The count sits at the far edge from the mark, not on top of it.
                        x: root.is-rtl ? 9px : parent.width - 31px; y: 0; height: 38px; width: 22px;
                        vertical-alignment: center;
                        text: root.arena-count-text; color: root.screen == tab.screen ? ink : dim;
                        font-size: 11px; horizontal-alignment: center;
                    }
                    NavMark {
                        // the icon sits on the reading edge: right in Arabic, left in English
                        x: !root.is-rtl ? 9px : parent.width - 9px - 15px; y: 11.5px;
                        kind: tab.screen;
                        tint: root.screen == tab.screen ? ink : dim;
                    }
                    TouchArea {
                        clicked => {
                            // the highlight follows the screen, and the screen is the tab
                            root.screen = tab.screen;
                            if (tab.screen == 1) { root.workspace_load(); }
                            if (tab.screen == 3) { root.reports_load(); }
                            if (tab.screen == 6) { root.logs_load(); }
                            if (tab.screen == 7) { root.settings_load(); root.local_load(); root.terms_add(""); root.engine_refresh(); }
                            if (tab.screen == 8) { root.about_load(); }
                        }
                    }
                }
            }
            // a rule, then the account row, the way the old rail ends
            Rectangle {
                x: 10px; y: parent.height - 32px - 12px - 9px; width: parent.width - 20px; height: 1px;
                background: fill-hover;
            }
            Rectangle {
                x: 10px; y: parent.height - 32px - 12px; width: parent.width - 20px; height: 32px;
                border-radius: 10px; background: fill-rest;
                // The word is local in both languages: it names where the model runs, not a
                // word to be translated.
                Text {
                    x: 36px; y: 0; height: 32px; width: parent.width - 44px; vertical-alignment: center;
                    text: "amr · local"; color: ink; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left;
                }
                // The face beside the name, and it is here rather than in the header: Amr
                // pointed at this row - "amr · local" - and said the avatar belongs next to
                // it. One face in the application, at the end of the rail, not two.
                Rectangle {
                    // At the row's far end from the words, in both languages: the face is the
                    // first thing read in one direction and the last in the other, and either
                    // way it must not sit on top of the name.
                    x: 6px; y: 4px; width: 24px; height: 24px;
                    border-radius: 12px;
                    background: fill-hover;
                    border-width: 1px; border-color: hairline;
                    clip: true;
                    if root.avatar.width > 0 : Image {
                        x: 0; y: 0; width: parent.width; height: parent.height;
                        source: root.avatar; image-fit: cover;
                    }
                    if root.avatar.width <= 0 : Text {
                        x: 0; y: 0; width: parent.width; height: parent.height;
                        vertical-alignment: center; horizontal-alignment: center;
                        text: "A"; color: ink; font-size: 11px; font-weight: 600;
                    }
                }
                // A press anywhere in the row's left end chooses another picture, from the
                // gallery or the files, and whatever he picks becomes this avatar.
                TouchArea {
                    x: root.is-rtl ? parent.width - 40px : 0px; y: 0; width: 40px; height: parent.height;
                    clicked => { root.avatar-tap(); }
                }
            }
        }

        // ---- the one control for the list, inside the rail ----
        // It opens the column and closes it, and it stays in the same place in both states.
        // Drawn after the rail because in this tree z-order is declaration order: declared
        // before it, the rail's own panel would sit on top of it and eat the press.
        if root.screen == 0 : Rectangle {
            x: root.is-rtl ? root.width - 192px + 6px : 162px;
            y: 14px;
            width: 24px; height: 24px;
            border-radius: 12px;
            background: listc.has-hover ? fill-hover : transparent;
            Path {
                x: 6px; y: 8px; width: 12px; height: 8px;
                viewbox-width: 12; viewbox-height: 8;
                stroke: listc.has-hover ? root.ink : root.dim; stroke-width: 1.3px; fill: transparent;
                commands: "M1 1 L6 6 L11 1";
            }
            listc := TouchArea { clicked => { root.conv_toggle(); } }
        }

        // ---- the list the pill opens ----
        // Automatic is the first row and not only the word in the pill, and choosing it
        // clears provider, model and base together, so no stale model survives behind it.
        // Declared here, after the chat and its composer: in this tree z-order is
        // declaration order, and a sheet declared before the list it covers eats its presses.
        if root.pick-open && root.screen == 0 : Rectangle {
            x: 0; y: 0; width: parent.width; height: parent.height;
            background: transparent;
            TouchArea { clicked => { root.pick-open = false; } }
            Rectangle {
                // Under the control that opens it and on the same edge: it used to open on the
                // opposite side of the conversation from its own pill, which reads as a panel
                // that belongs to something else. Narrow enough to be a menu rather than a
                // slab, and never taller than the automatic row plus three models, so it ends
                // above the conversation instead of running down it.
                // Under the pill, on the same left edge, opening into the empty left of the
                // window rather than over the words: the conversation's own bubbles start at
                // the reading edge on the right, and this panel never reaches them.
                // Under the pill itself now, not at the column's left edge: it was opening on
                // the far side of the conversation from the control that opens it.
                x: 58px;
                y: 48px;
                width: 300px;
                // Tall enough for four rows and no taller, and the rows inside scroll: a fixed
                // cap squeezed every row into half a line, which is what printed one model's
                // name through the row beneath it.
                height: min(240px, 20px + root.model-rows.length * 46px);
                border-radius: 14px;
                // Opaque, because it opens over the conversation: `panel` is 66% by design and
                // the rows of the transcript read straight through the menu in the frame.
                background: sheet;
                border-width: 1px; border-color: hairline-strong;
                Rectangle {
                    x: 1px; y: 1px; width: parent.width - 2px; height: 1px;
                    background: @linear-gradient(90deg, rule 0%, glow 22%, glow 78%, rule 100%);
                }
                ScrollView {
                    x: 1px; y: 9px; width: parent.width - 2px; height: parent.height - 18px;
                VerticalLayout {
                    width: parent.width;
                    spacing: 0px;
                    for row in root.model-rows : Rectangle {
                        height: 46px;
                        border-radius: 10px;
                        background: row-area.has-hover ? fill-hover : transparent;
                        Text {
                            x: 10px; y: 6px; width: parent.width - 20px; height: 16px;
                            text: row.label; color: root.ink; font-size: 12px;
                            horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                        }
                        Text {
                            x: 10px; y: 23px; width: parent.width - 20px; height: 14px;
                            text: row.sub; color: root.dim; font-size: 10px;
                            horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                        }
                        // The one in force. Two ticks in a list would be a lie about what
                        // answers, so the mark follows the stored pick exactly.
                        if row.kind == root.chosen-kind && row.model == root.chosen-model : Path {
                            x: root.is-rtl ? parent.width - 24px : 12px; y: 19px;
                            width: 12px; height: 10px;
                            viewbox-width: 12; viewbox-height: 10;
                            stroke: accent; stroke-width: 1.8px; fill: transparent;
                            commands: "M1 5 L4.5 8.5 L11 1.5";
                        }
                        row-area := TouchArea {
                            clicked => {
                                root.pick_model(row.label, row.provider, row.model, row.base, row.kind);
                                root.pick-open = false;
                            }
                        }
                    }
                }
                }
            }
        }

        // The picture, enlarged, on its own dimmed sheet. A press anywhere closes it; the
        // sheet is inside the window so it needs no second window and no dialog.
        if root.avatar-open && root.avatar.width > 0 : Rectangle {
            x: 0; y: 0; width: parent.width; height: parent.height;
            background: sheet;
            animate opacity { duration: 160ms; }
            Image {
                width: min(parent.width - 160px, 520px);
                height: self.width;
                x: (parent.width - self.width) / 2;
                y: (parent.height - self.height) / 2;
                source: root.avatar; image-fit: contain;
            }
            TouchArea { clicked => { root.avatar-open = false; } }
        }

        // ---- the column: centred in what the sidebar leaves ----
        // left edge 24, right edge parent.width - 24 - 176 - 24; equal gaps.
        // The history column takes its width out of the conversation column rather than
        // sitting on top of it: a panel that covers the words is a panel a person closes.
        // It is on the reading edge, beside the rail, which is where the applications he
        // compares this to put their list, and it folds away to nothing.
        property <length> hist-w: 252px;
        // The column sits on the edge opposite the rail - the rail is on the reading edge,
        // so the list opens at the window's left in Arabic and at its right in English - and
        // its width comes out of the conversation column. Because the column starts folded
        // away, the chat opens at the full width and opening the list moves nothing but the
        // chat's own width.
        property <length> hist-span: (root.conv-open && root.screen == 0) ? root.hist-w + 8px : 0px;
        property <length> hist-x: root.is-rtl
            ? 8px
            : root.width - 8px - root.hist-w;
        // The engineering palette's own width, and nothing outside the Core: form A docks
        // the list inside the window, so the drawing column starts after it and is that much
        // narrower. In form B it is zero and the column is exactly what it was. This pair is
        // the one thin connection between the palette and the page's layout.
        property <length> pal-w: root.screen == 2 && root.pal-docked && !root.core-profile && !root.core-clock ? 208px : 0px;
        property <length> col-x: (root.is-rtl ? 24px + root.hist-span : 200px) + root.pal-w;
        property <length> col-w: root.width - 224px - root.hist-span - root.pal-w;
        // The wall the chat's own controls live on: inside the chat's area, at its left
        // edge, so nothing sits above the chat and nothing is tucked into a bottom corner.
        property <length> wall-w: 136px;
        // The conversation's column, and the composer's. One axis: what he writes sits exactly
        // under the messages, at the same width. The bubbles were hugging the far right of a
        // 1240 band while the input sat centred in the middle of the same band, so his text and
        // the field he types into were 345px apart with dead space between them.
        // 520: the width the pill already had, and now the width a bubble may grow to as well,
        // so the field he types into and the words above it are one column at one width. The
        // 52 on the reading edge is the plus button, which stays outside the pill where it is.
        property <length> conv-w: min(root.col-w, 720px);
        property <length> conv-x: root.col-x + (root.col-w - self.conv-w) / 2;
        // The transcript's own box, written once. The column draws with it and the root-level
        // wheel target is placed with it, and two hand-written copies of a number are a bug
        // waiting for the first person who moves one of them: the target would sit outside the
        // box and nothing would fail.
        property <length> transcript-y: 92px;
        property <length> transcript-h: root.height - 190px;
        // The transcript's own scroll. Both containers in this toolkit read a written
        // viewport and ignored the write - measured: a real max-y of ~1658 and a viewport-y
        // that stayed 0 after every assignment - so the offset is a property here, written
        // by the wheel, the drag and the follow rule, and read by one `y`.
        in-out property <length> chat-scroll: 0px;
        in-out property <bool> chat-follow: true;
        // The head's own menu, beside the pill's and the log's: one flag per popover, so a
        // press that opens one closes the others and nothing is left open behind a screen.
        in-out property <bool> head-menu: false;
        // The wheel and the drag, as they arrive, for the log: a silent handler and a handler
        // that never ran look identical from a frame.
        callback scrolled(length);
        // One scroll step, in one place: the wheel, the drag and the frames hook all call
        // this, so a hook that moves the view proves the same arithmetic the wheel uses.
        public function scroll-by(d: length) {
            root.chat-scroll = clamp(root.chat-scroll + d, 0px, max(0px, transcript-body.height - transcript-box.height));
            root.chat-follow = root.chat-scroll >= max(0px, transcript-body.height - transcript-box.height) - 1px;
            root.chat-scrolling = true;
        }
        property <bool> chat-scrolling: false;
        // The bar fades a moment after the last movement: a still transcript carries nothing
        // that is not saying something, and a moving one says there is more.
        Timer {
            interval: 600ms;
            running: root.chat-scrolling;
            triggered => { root.chat-scrolling = false; }
        }

        // ---- what answers, above the chat ----
        // He asked for both halves and got neither: automatic is the mode the app already
        // opens on, and the control that says which one is answering - and lets him pick a
        // model instead - was gone. It was not lost to a rewrite: `pick_model` and the row
        // list were both still here, with nothing drawing them, because the button was
        // removed when automatic became the default and the choice went out with it.
        // The engine's control is not drawn here: it is a card in Settings, where he asked
        // for it twice. What used to be a pill at this spot is that card now.

        // The transcript scrolls itself. The rows sit in a clipped box and their offset is a
        // property this file owns, so "the newest row is in view" is one subtraction rather
        // than a request to a container that may or may not honour it.
        transcript-box := Rectangle {
            visible: root.screen == 0 && !root.menu-open;
            // Below the pill: the head moved onto this column's edge, and a transcript that
            // starts under it puts the pill on top of the newest row's own marks.
            x: root.conv-x; y: root.transcript-y;
            width: root.conv-w;
            height: root.transcript-h;
            clip: true;
            background: transparent;
            transcript-body := VerticalLayout {
                y: -root.chat-scroll;
                width: parent.width;
                // As tall as the column when the conversation is shorter, and as tall as its
                // own rows when it is longer, with the rows aligned to the end: a short
                // conversation sits on the composer instead of hanging from the top and
                // leaving a tall void above the box a person types in.
                height: max(parent.height, self.preferred-height);
                spacing: 14px;
                alignment: end;
                // The newest row is the bottom of the content, so following it is this one
                // subtraction. When the person has scrolled up, the view stays where they put
                // it and only the clamp moves it.
                changed height => {
                    root.chat-scroll = root.chat-follow
                        ? max(0px, self.height - parent.height)
                        : min(root.chat-scroll, max(0px, self.height - parent.height));
                }
                for m[i] in root.messages : Rectangle {
                    // The opening is the page's block, not a bubble: it is drawn below, in the
                    // middle of the empty column, and this row would be an empty pill.
                    visible: !m.opening;
                    // The row is as tall as what it holds. It used to be a fixed 100px,
                    // so a long answer ran over the rows below it, and the model line -
                    // drawn at a fixed 78px from the top - sat inside the answer where
                    // nobody could read it. A layout gives the row its height, and the
                    // line follows the last line of the reply. The layout does the work
                    // rather than a fixed height.
                    width: parent.width - 8px;
                    background: transparent;
                    VerticalLayout {
                        spacing: 6px;
                        alignment: start;
                        if m.mine : VerticalLayout {
                            spacing: 4px;
                            alignment: end;
                            // What was attached, above the words it came with: a thumbnail
                            // for a picture, a named chip for a document or a recording.
                            // Sized here rather than by the file, so a tall photo cannot
                            // break the row the way a fixed bubble height once did.
                            if m.pics.length > 0 : HorizontalLayout {
                                alignment: end;
                                spacing: 6px;
                                // Ten files are the engine's limit, and ten tiles of one
                                // size would run out of the bubble and over the rail. The
                                // tiles share what the bubble has, and stop shrinking at a
                                // size where the name is still the point.
                                for p in m.pics : Rectangle {
                                    property <length> side: min(104px,
                                        (470px - 6px * (m.pics.length - 1)) / max(1, m.pics.length));
                                    width: side; height: side;
                                    border-radius: 10px; background: chip;
                                    border-width: 1px; border-color: hairline-strong;
                                    if p.thumb.width > 0 : Image {
                                        x: 4px; y: 4px;
                                        width: parent.width - 8px; height: parent.height - 8px - min(22px, parent.height / 4);
                                        source: p.thumb;
                                        image-fit: cover;
                                    }
                                    if p.thumb.width <= 0 : Path {
                                        // A page for a document, a wave for a recording:
                                        // drawn, not a font glyph.
                                        x: parent.width / 2 - parent.width * 0.11;
                                        y: parent.height * 0.22;
                                        width: parent.width * 0.22; height: parent.width * 0.26;
                                        viewbox-width: 22; viewbox-height: 26;
                                        stroke: root.dim; stroke-width: 1.4px; fill: transparent;
                                        commands: p.kind == "audio"
                                            ? "M1 13 H5 L9 8 V18 L5 13 H1 M13 9 A6 6 0 0 1 13 17 M16 6 A10 10 0 0 1 16 20"
                                            : "M3 1 H13 L19 7 V25 H3 Z M13 1 V7 H19 M7 12 H15 M7 16 H15 M7 20 H12";
                                    }
                                    Text {
                                        x: 5px; y: parent.height - min(22px, parent.height / 4) - 2px;
                                        width: parent.width - 10px;
                                        text: p.name; color: root.dim;
                                        font-size: min(10px, parent.width / 4.5);
                                        horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                                    }
                                    TouchArea { clicked => { open_media(p.path); } }
                                }
                            }
                            HorizontalLayout {
                                alignment: end;
                                // The bubble takes the width of what was written, up to the
                                // composer's own 520, and wraps beyond it: one column, one
                                // maximum width, so the field he types into is exactly as wide
                                // as the widest thing he wrote. A fixed width made a five-word
                                // message a wide empty box; preferred-width is the single-line
                                // width of the text, which does not depend on the width given.
                                Rectangle {
                                    width: min(root.conv-w, body.preferred-width + 28px);
                                    height: max(40px, body.preferred-height + 20px);
                                    border-radius: 12px; background: fill-hover;
                                    body := Text {
                                        x: 14px; y: 10px; width: min(470px - 28px, self.preferred-width);
                                        text: m.text; color: root.ink; font-size: 13px; wrap: word-wrap;
                                    }
                                }
                            }
                            // What the engine left out of this message, under the bubble
                            // and not on it: the bubble is the person's own words, and a
                            // mark there would read as something they wrote. It stays with
                            // the message it belongs to, so scrolling back still shows it.
                            if m.note != "" : Text {
                                width: 470px;
                                text: m.note; color: warn; font-size: 11px;
                                wrap: word-wrap; horizontal-alignment: root.is-rtl ? right : left;
                            }
                        }
                        // right-to-left: the answer reads from the same edge as the
                        // question, one row at a time. The syntax the model writes -
                        // pipes, asterisks, dashes - never reaches this point; md.rs
                        // took it out and left rows of cells.
                        // Every answer sits in one column of 720, whatever the model and
                        // whatever the length: a short answer and a long one start at the same
                        // edge and end at the same edge, so a conversation scrolls as a column
                        // rather than a ragged staircase. The label and the controls hang from
                        // that column, not from the text's own end.
                        if !m.mine : HorizontalLayout {
                            alignment: root.is-rtl ? end : start;
                            VerticalLayout {
                            width: 720px;
                            spacing: 2px;
                            alignment: start;
                            // A reply is blocks in the order it was written. Prose keeps the
                            // bubble's width. A table is one grid: a grid row takes the height
                            // of its tallest cell - which a horizontal layout does not give,
                            // and a long cell's text used to run over the row below it - and a
                            // column takes the width its own content needs, with every row
                            // sharing those edges.
                            for b in m.blocks : VerticalLayout {
                                spacing: 2px;
                                if b.kind == 0 : Text {
                                    text: b.text; color: root.ink; font-size: 13px;
                                    wrap: word-wrap; vertical-alignment: top;
                                    horizontal-alignment: root.is-rtl ? right : left;
                                }
                                if b.kind == 1 : GridLayout {
                                    // This Slint's GridLayout takes no `columns`: a child's own
                                    // row and col place it, and the grid is as wide as the
                                    // highest col it is given.
                                    spacing: 8px;
                                    for c in b.cells : Text {
                                        row: c.row; col: c.col;
                                        width: c.w;
                                        text: c.text; color: root.ink; font-size: 13px;
                                        wrap: word-wrap; vertical-alignment: top;
                                        horizontal-alignment: root.is-rtl ? right : left;
                                    }
                                }
                            }
                            }
                        }
                        if !m.mine && m.image != "" : HorizontalLayout {
                            alignment: end;
                            Image {
                                width: 240px; height: 240px;
                                source: m.picture; image-fit: contain;
                            }
                        }
                        if !m.mine && m.model != "" : HorizontalLayout {
                            alignment: root.is-rtl ? end : start;
                            Text {
                                width: 720px;
                                text: m.model + " · " + m.tokens + (root.lang == "en" ? " tokens" : " توكن");
                                color: root.dim; font-size: 10px;
                                horizontal-alignment: root.is-rtl ? right : left;
                            }
                        }
                        // The controls under the message, on the side the message is on and
                        // always drawn. They are marks, not words: the same 24-unit box and
                        // the same stroke as the navigation icons, at one size, so the row
                        // reads at a glance and the window keeps one icon language.
                        // The bubble is 470 wide and sits at the reading edge; the controls
                        // belong under its edge, not under the row's. A row is the whole
                        // column, so aligning inside the row put them 400px away from the
                        // message they act on. They are clustered inside a box of the
                        // bubble's own width, hung from the same edge as the bubble.
                        // In RTL both kinds hang from the right: the person's bubble and the
                        // answer's text block both start there, and `start` is the window's left
                        // edge whatever the direction - which is how an answer's controls ended
                        // up 800px from the answer.
                        HorizontalLayout {
                            alignment: (m.mine || root.is-rtl) ? end : start;
                            HorizontalLayout {
                            width: m.mine ? 470px : 720px;
                            alignment: (m.mine || root.is-rtl) ? end : start;
                            spacing: 4px;
                            Rectangle {
                                width: 28px; height: 28px; border-radius: 14px;
                                background: cp.pressed ? fill-strong : (cp.has-hover ? fill-hover : transparent);
                                animate background { duration: 120ms; }
                                Glyph {
                                    x: (parent.width - 15px) / 2; y: (parent.height - 15px) / 2;
                                    kind: 0; tint: cp.has-hover ? root.ink : root.dim;
                                }
                                cp := TouchArea { clicked => { root.msg_copy(m.text); } }
                            }
                            if m.mine : Rectangle {
                                width: 28px; height: 28px; border-radius: 14px;
                                background: ed.pressed ? fill-strong : (ed.has-hover ? fill-hover : transparent);
                                animate background { duration: 120ms; }
                                Glyph {
                                    x: (parent.width - 15px) / 2; y: (parent.height - 15px) / 2;
                                    kind: 2; tint: ed.has-hover ? root.ink : root.dim;
                                }
                                ed := TouchArea { clicked => { root.msg_edit(i); } }
                            }
                            if !m.mine : Rectangle {
                                width: 28px; height: 28px; border-radius: 14px;
                                background: rt.pressed ? fill-strong : (rt.has-hover ? fill-hover : transparent);
                                animate background { duration: 120ms; }
                                Glyph {
                                    x: (parent.width - 15px) / 2; y: (parent.height - 15px) / 2;
                                    kind: 1; tint: rt.has-hover ? root.ink : root.dim;
                                }
                                rt := TouchArea { clicked => { root.msg_retry(i); } }
                            }
                            }
                        }
                    }
                }
                if root.pending != "" : Rectangle {
                    height: 24px;
                    width: parent.width - 8px;
                    background: transparent;
                    Text {
                        x: 0; y: 2px; width: parent.width;
                        text: root.pending; color: root.dim; font-size: 12px;
                        horizontal-alignment: root.is-rtl ? right : left; wrap: no-wrap; overflow: elide;
                    }
                }
            }
            // The bar: the only sign that there is more above or below. It is at the reading
            // edge, has no track and no arrows, and fades when nothing is moving.
            if transcript-body.height > parent.height : Rectangle {
                property <length> bar-h: max(28px, parent.height * parent.height / max(1px, transcript-body.height));
                x: root.is-rtl ? parent.width - 3px : 1px;
                y: (parent.height - self.bar-h) * (root.chat-scroll / max(1px, transcript-body.height - parent.height));
                width: 2px;
                height: self.bar-h;
                border-radius: 1px;
                background: root.ink;
                opacity: root.chat-scrolling ? 0.45 : 0.0;
                animate opacity { duration: 240ms; }
            }
        }

        // the empty state: one quiet line, centred in the column
        if root.messages.length == 0 && root.screen == 0 && !root.menu-open : Text {
            x: root.col-x; y: parent.height / 2 - 30px;
            width: root.col-w;
            text: root.lang == "en" ? "Type a message, or ask about your project." : "اكتب رسالة، أو اسأل عن مشروعك.";
            color: root.dim; font-size: 13px;
            horizontal-alignment: center;
        }

        // ---- under the whole conversation: one control for all of it, and the line that
        // says the last thing that happened. It sits above the composer, so it is in reach
        // without scrolling to the end of the transcript.
        if root.screen == 0 && !root.menu-open && root.messages.length > 0 : Rectangle {
            x: root.conv-x;
            y: composer.y - 30px;
            width: root.conv-w; height: 24px;
            background: transparent;
            // The whole conversation, in one press: the same copy mark as under a message,
            // at the reading edge of the column. The line beside it says what happened,
            // which is also how the mark explains itself the first time it is used.
            Rectangle {
                x: root.is-rtl ? parent.width - 28px : 0px; y: -2px;
                width: 28px; height: 28px; border-radius: 14px;
                background: ca.pressed ? fill-strong : (ca.has-hover ? fill-hover : transparent);
                animate background { duration: 120ms; }
                Glyph {
                    x: (parent.width - 15px) / 2; y: (parent.height - 15px) / 2;
                    kind: 0; tint: ca.has-hover ? root.ink : root.dim;
                }
                ca := TouchArea { clicked => { root.copy_all(); } }
            }
            // Beside it, the export: the same conversation as one file, which is what a person
            // needs when the words have to leave the app - a bug report, a handover, a backup.
            Rectangle {
                x: root.is-rtl ? parent.width - 62px : 34px; y: -2px;
                width: 28px; height: 28px; border-radius: 14px;
                background: sa.pressed ? fill-strong : (sa.has-hover ? fill-hover : transparent);
                animate background { duration: 120ms; }
                Glyph {
                    x: (parent.width - 15px) / 2; y: (parent.height - 15px) / 2;
                    kind: 3; tint: sa.has-hover ? root.ink : root.dim;
                }
                sa := TouchArea { clicked => { root.share_all(); } }
            }
            // The line that says what happened. It names the folder in a word and the file in
            // full, never elided: a person told "saved" who cannot read the name of the file has
            // been told nothing. The full path is not in the sentence; pressing the line copies it.
            if root.copy-note != "" : Rectangle {
                x: root.is-rtl ? 0px : 36px; y: 0; width: 470px; height: 24px;
                background: transparent;
                Text {
                    width: parent.width; height: parent.height;
                    vertical-alignment: center;
                    text: root.copy-note;
                    color: na.has-hover && root.export-path != "" ? root.ink : root.dim;
                    font-size: 10.5px;
                    horizontal-alignment: root.is-rtl ? right : left;
                    overflow: elide;
                }
                na := TouchArea {
                    clicked => { if (root.export-path != "") { root.copy_path(); } }
                }
            }
        }

        // ---- the opening: the first sentence of the product, in the middle of the page ----
        // It used to be one more transcript row, so the first thing a person reads sat on the
        // composer in 10 px dim grey - the smallest type on the page, in the place a message
        // from someone else would sit. The line and its three offers are the page's own block
        // now: centred in the empty space above the composer, in the app's own palette, and
        // each offer is a pill that can be pressed. It goes the moment the conversation has
        // anything else in it, because the opening is a way in, not a message to keep.
        if root.screen == 0 && !root.menu-open && root.messages.length == 1 && root.messages[0].opening : Rectangle {
            x: root.conv-x;
            width: root.conv-w;
            // The empty space runs from the top of the column to the composer; the block sits
            // in the middle of it rather than on the box.
            y: (parent.height - 96px) / 2 - self.height / 2;
            height: open-col.preferred-height;
            background: transparent;
            open-col := VerticalLayout {
                x: 20px;
                width: parent.width - 40px;
                spacing: 10px;
                alignment: start;
                Text {
                    width: parent.width;
                    text: root.open-line;
                    color: root.ink;
                    font-size: 17px;
                    horizontal-alignment: center;
                    wrap: word-wrap;
                }
                for o[k] in root.open-options : Rectangle {
                    width: parent.width;
                    height: 42px;
                    border-radius: 21px;
                    background: oc.has-hover ? fill-strong : chip;
                    border-width: 1px;
                    border-color: hairline-strong;
                    animate background { duration: 120ms; }
                    Text {
                        x: 16px;
                        width: parent.width - 32px;
                        height: parent.height;
                        vertical-alignment: center;
                        text: o;
                        color: root.ink;
                        font-size: 14px;
                        horizontal-alignment: root.is-rtl ? right : left;
                        overflow: elide;
                    }
                    oc := TouchArea { clicked => { root.opening_choose(k); } }
                }
            }
        }

        // ---- the input: small, inside the column, mic inside, plus outside ----
        composer := Rectangle {
            visible: root.screen == 0;
            x: root.conv-x;
            // Anchored at the bottom, so the pill grows upward and the line being typed never
            // moves off the bottom of the window.
            y: parent.height - 54px - self.height;
            width: root.conv-w;
            // One line is 42px; it grows with the words up to three lines and stops there, and
            // past that the field scrolls to keep the caret in view. The height comes from a
            // mirror of the text with the field's own font and width, because a field cannot
            // measure itself.
            height: min(max(42px, measure.preferred-height + 20px), 108px);
            border-radius: 21px;
            clip: true;
            background: panel;
            border-width: 1px;
            // While the microphone is on, the pill carries the accent: the state is visible
            // at the width of the window and not only in a 10px note.
            border-color: root.mic-on ? bad-edge : hairline-strong;
            Rectangle {
                x: 1px; y: 1px; width: parent.width - 2px; height: 1px;
                background: @linear-gradient(90deg, rule 0%, glow 22%, glow 78%, rule 100%);
            }
            // The same words, in the same font, at the same width, drawn invisibly: this is
            // what tells the pill how tall to be. A TextInput does not report its own height.
            measure := Text {
                x: 14px; y: 10px; width: parent.width - 80px;
                text: root.draft;
                wrap: word-wrap;
                font-size: 12px;
                opacity: 0;
            }
            Text {
                // The placeholder while the field is empty, and the microphone's own state
                // while it is recording. What is typed is drawn by the field itself, in its own
                // colour, with its own caret, so this line never draws the draft a second time.
                x: 14px; y: 12px; width: parent.width - (root.mic-on ? 130px : 80px);
                visible: root.draft == "";
                // While the microphone is on, the pill says what it has heard instead of saying
                // that it is listening: the words are the answer to "is it working", and the
                // meter beside them says the rest. What he types still wins - the line is only
                // drawn while the field is empty.
                text: root.mic-on
                    ? (root.live-text != ""
                        ? root.live-text
                        : (root.lang == "en" ? "listening…" : "بسمعك…"))
                    : (root.lang == "en" ? "Type a message…" : "اكتب رسالة…");
                color: root.dim;
                font-size: 12px;
                horizontal-alignment: root.is-rtl ? right : left;
                overflow: elide;
            }
            // the microphone, inside the pill at its right end
            Rectangle {
                x: root.is-rtl ? parent.width - 34px : 10px; y: parent.height - 33px; width: 24px; height: 24px;
                border-radius: 12px;
                // A press that shows nothing reads as a press that did not land. The control
                // lightens under the pointer, darkens while it is held, and the pill's own
                // border takes the accent the moment recording starts.
                background: mic-area.pressed ? fill-strong : (mic-area.has-hover ? fill-hover : transparent);
                // A microphone, drawn: the capsule, the cradle, the stem and the base.
                // What was here before was a stem and a U, which read as a download arrow.
                Path {
                    x: 5px; y: 4px; width: 14px; height: 16px;
                    viewbox-width: 14; viewbox-height: 16;
                    stroke: root.mic-on ? bad : root.dim; stroke-width: 1.4px; fill: transparent;
                    commands: "M7 1 A2.5 2.5 0 0 1 9.5 3.5 V8 A2.5 2.5 0 0 1 4.5 8 V3.5 A2.5 2.5 0 0 1 7 1 Z M3 7.5 V8.5 A4 4 0 0 0 11 8.5 V7.5 M7 12.5 V14.2 M4.6 14.2 H9.4";
                }
                mic-area := TouchArea { x: -3px; y: -3px; width: parent.width + 6px; height: parent.height + 6px; clicked => { root.mic(); } }
            }
            // The microphone's language, on the control itself. A person speaking English
            // into an Arabic-set mic had nothing on screen telling him so, and the first
            // English sentence came back as an Arabic model's guess. One press flips it.
            Rectangle {
                x: root.is-rtl ? parent.width - 62px : 36px;
                y: parent.height - 33px; width: 26px; height: 24px;
                border-radius: 12px;
                background: lang-area.has-hover ? fill-hover : transparent;
                border-width: 1px; border-color: hairline;
                Text {
                    x: 0; y: 6px; width: parent.width;
                    text: root.voice-lang == "en" ? "EN" : "ع";
                    color: root.dim; font-size: 9.5px; horizontal-alignment: center;
                }
                lang-area := TouchArea {
                    clicked => { root.voice_lang_pick(root.voice-lang == "en" ? "ar" : "en"); }
                }
            }
            // The level: four bars whose height is the peak of what the microphone is
            // hearing right now, measured on the capture thread and drawn here. They stand
            // on the pill's bottom edge and grow with his voice, so a press that is working
            // never looks like a press that did nothing.
            Rectangle {
                visible: root.mic-on;
                x: root.is-rtl ? parent.width - 96px : 61px; width: 3px; border-radius: 2px;
                height: 3px + 16px * level-now;
                y: parent.height - 11px - self.height;
                background: bad;
                animate height { duration: 90ms; }
            }
            Rectangle {
                visible: root.mic-on;
                x: root.is-rtl ? parent.width - 89px : 54px; width: 3px; border-radius: 2px;
                height: 3px + 10px * level-now;
                y: parent.height - 11px - self.height;
                background: bad;
                animate height { duration: 90ms; }
            }
            Rectangle {
                visible: root.mic-on;
                x: root.is-rtl ? parent.width - 82px : 47px; width: 3px; border-radius: 2px;
                height: 3px + 18px * level-now;
                y: parent.height - 11px - self.height;
                background: bad;
                animate height { duration: 90ms; }
            }
            Rectangle {
                visible: root.mic-on;
                x: root.is-rtl ? parent.width - 75px : 40px; width: 3px; border-radius: 2px;
                height: 3px + 8px * level-now;
                y: parent.height - 11px - self.height;
                background: bad;
                animate height { duration: 90ms; }
            }
            // A real field: a real colour, so the caret it draws is visible, and a press
            // puts the cursor where the press landed. The transparent field under a mirror
            // of itself was why typing here felt like nothing was happening.
            TextInput {
                x: 14px; y: 10px; width: parent.width - 80px;
                height: max(22px, parent.height - 20px);
                text <=> root.draft;
                color: root.ink;
                font-size: 12px;
                wrap: word-wrap;
                single-line: false;
                horizontal-alignment: root.is-rtl ? right : left;
                vertical-alignment: top;
                // Enter sends, Shift+Enter inserts a newline. The key is handled before the
                // field sees it, so no newline lands first and then gets sent with the message.
                // An empty draft does nothing: Enter on nothing is not an empty message.
                key-pressed(event) => {
                    if (event.text == "\n") {
                        if (event.modifiers.shift) {
                            // Let the field insert the newline itself. The composer wraps and
                            // grows with its content, so the newline is visible.
                            return EventResult.reject;
                        }
                        if (root.draft != "") {
                            root.send(root.draft);
                            root.draft = "";
                        }
                        return EventResult.accept;
                    }
                    return EventResult.reject;
                }
                // Kept for the case where a platform delivers Enter as `accepted` rather than
                // as a key: the empty-draft guard is what stops it sending twice.
                accepted => {
                    if (root.draft != "") { root.send(root.draft); root.draft = ""; }
                }
            }
        }
        // the plus, outside the pill on its right
        Rectangle {
            visible: root.screen == 0;
            x: root.conv-x + root.conv-w + 10px;
            y: parent.height - 96px;
            width: 42px; height: 42px;
            border-radius: 21px;
            // The same two states the microphone has, and a hit area three pixels larger than
            // the circle on every side: a control that is only exactly as big as it looks is a
            // control that misses when a thumb lands a little wide.
            background: plus-area.pressed ? fill-strong : (plus-area.has-hover ? fill-hover : #0c101680);
            border-width: 1px; border-color: hairline;
            Text { x: 0; y: 9px; width: parent.width; text: "＋"; color: root.dim; font-size: 16px; horizontal-alignment: center; }
            // The button that was a picture until now: it opens the system's own file
            // dialog, which is the only way to name a file without typing its path.
            plus-area := TouchArea { x: -3px; y: -3px; width: parent.width + 6px; height: parent.height + 6px; clicked => { root.attach-pick(); } }
        }

        // The send, on the pill's other side from the plus: a drawn arrow that appears with
        // the first character and leaves with the last. Enter still adds a line, because this
        // field wraps and grows and a field that wraps cannot take Enter as send; the arrow is
        // the control that always sends, and he asked for one by name.
        if root.screen == 0 && root.draft != "" : Rectangle {
            x: root.conv-x - 52px;
            y: parent.height - 96px;
            width: 42px; height: 42px;
            border-radius: 21px;
            background: send-btn.pressed ? fill-strong : (send-btn.has-hover ? fill-hover : accent);
            border-width: 1px; border-color: hairline;
            Path {
                x: 13px; y: 12px; width: 16px; height: 18px;
                viewbox-width: 14; viewbox-height: 16;
                stroke: on-accent; stroke-width: 1.6px; fill: transparent;
                commands: root.is-rtl ? "M13 8 H2 M6 3 L1 8 L6 13" : "M1 8 H12 M8 3 L13 8 L8 13";
            }
            send-btn := TouchArea { x: -3px; y: -3px; width: parent.width + 6px; height: parent.height + 6px; clicked => { root.send(root.draft); root.draft = ""; } }
        }

        // The files waiting for the next message: one line above the input, each with its
        // own size and a × . It is above the pill so it never pushes the send line down.
        if root.screen == 0 && (root.chips.length > 0 || root.attach-note != "") : Rectangle {
            x: root.conv-x;
            y: parent.height - 132px;
            width: root.conv-w; height: 30px;
            background: transparent;
            HorizontalLayout {
                alignment: end;
                spacing: 6px;
                for c[idx] in root.chips : Rectangle {
                    height: 24px;
                    width: 132px;
                    border-radius: 12px;
                    background: panel;
                    border-width: 1px; border-color: hairline-strong;
                    Text {
                        x: 10px; y: 4px; width: parent.width - 34px;
                        text: c.name + " · " + c.size;
                        color: root.dim; font-size: 10px;
                        horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                    }
                    Text {
                        x: root.is-rtl ? parent.width - 22px : 6px; y: 2px; width: 16px;
                        text: "×"; color: root.dim; font-size: 13px;
                        horizontal-alignment: center;
                    }
                    TouchArea { clicked => { root.chip-remove(idx); } }
                }
                if root.attach-note != "" : Text {
                    text: root.attach-note; color: #ff9e9e; font-size: 10px;
                    horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                }
            }
        }

        // Dropping a file on the window is the other way in: same path, same rules.
        dropper := DropArea {
            x: 0; y: 0; width: parent.width; height: parent.height;
            dropped(event) => { root.drop-files(event.data); return event.proposed-action; }
        }
        // ---- the log strip: three graduated rules, and the last three engine rows under them ----
        // A new surface, not a moved one. The chat had log text only inside the transcript - the
        // grey model line under a bubble and the orange line a refusal prints - and neither is a
        // strip. This is one: three rules of decreasing length at the top of the conversation, on
        // the left and running left-to-right against the app's Arabic layout, the way the
        // applications he compares this to lay out a status strip. One press opens the last three
        // engine rows under it, a second press closes it, and a press anywhere else closes it.
        // No scrim, no second window, and the transcript is untouched.
        if root.chat-log-open && root.screen == 0 : Rectangle {
            x: 0; y: 0; width: parent.width; height: parent.height;
            background: transparent;
            // Anywhere else closes it, and this is declared before the panel so the panel's own
            // rows sit above it and keep their presses.
            TouchArea { clicked => { root.chat-log-open = false; } }
            Rectangle {
                // A small popover, not a wide card: 300px, rows of 22 and a step down in type,
                // because the whole cluster - rules and panel - is one element and he judged it
                // unreasonably big in a 1600px window.
                // Below the control that opened it, not over it: the pill runs to y 82 and a
                // panel at 44 printed «تلقائي» and its chevron across the first log row. Same
                // line as the model menu, so the two popovers share one left column.
                // Above the status line now, not below a control at the top: the control that
                // opens it lives at the bottom, and a panel that opens away from its own button
                // reads as belonging to nothing.
                x: root.col-x + 8px;
                y: parent.height - 48px - max(56px, 10px + min(3, root.logs.length) * 22px);
                width: 300px;
                // A real minimum, not a bigger number: defined by its content, the panel was a
                // 10px sliver whenever no rows had arrived, so a press flipped a flag and drew
                // nothing. 56 is one row of log plus the card's own padding, and the empty state
                // below says why it is empty instead of leaving a blank card.
                height: max(56px, 10px + min(3, root.logs.length) * 22px);
                border-radius: 10px;
                background: sheet;
                border-width: 1px; border-color: hairline-strong;
                // The last three rows, placed by their own index rather than by a layout: a
                // layout with hidden children spaced them 40 then 26 and pushed the third row
                // past the card's edge. Three rows, three fixed lines, no arithmetic in a
                // layout engine that is not doing the arithmetic the way this file assumes.
                if root.logs.length == 0 : Text {
                    x: 10px; y: 0; width: parent.width - 20px; height: parent.height;
                    vertical-alignment: center;
                    text: root.lang == "en" ? "No log lines yet" : "مفيش سطور لوج لسه";
                    color: root.dim; font-size: 10px;
                    horizontal-alignment: root.is-rtl ? right : left;
                }
                for row[i] in root.logs : Rectangle {
                    visible: i >= root.logs.length - 3;
                    x: 7px;
                    y: 5px + (i - (root.logs.length - 3)) * 22px;
                    width: parent.width - 14px;
                    height: 22px;
                    background: transparent;
                    Text {
                        x: 0; y: 0; width: parent.width; height: 22px;
                        text: row.event + "  " + row.detail;
                        color: root.dim; font-size: 9.5px;
                        font-family: "DejaVu Sans Mono";
                        horizontal-alignment: left; vertical-alignment: center;
                        overflow: elide;
                    }
                }
            }
        }

        Text {
            visible: root.screen == 0;
            x: root.col-x; y: parent.height - 44px; width: root.col-w;
            text: root.status; color: root.dim; font-size: 11px;
            horizontal-alignment: center;
        }
        // The engine log lives here now: it is a diagnostic, not a feature, and its place is
        // with the application's state rather than above the conversation beside the person's
        // own controls. Same popover, opened from below - the only way to see engine rows is
        // still here and still one press away.
        if root.screen == 0 : Rectangle {
            x: root.is-rtl ? root.col-x + 6px : root.col-x + root.col-w - 104px;
            y: parent.height - 52px; width: 98px; height: 20px;
            border-radius: 6px;
            background: log-btn.has-hover ? fill-hover : transparent;
            Glyph { x: 3px; y: 2.5px; kind: 6; tint: root.dim; }
            Text {
                x: 22px; y: 0; width: parent.width - 24px; height: 20px;
                vertical-alignment: center;
                text: root.lang == "en" ? "engine log" : "سجل المحرك";
                color: root.dim; font-size: 9.5px;
                horizontal-alignment: root.is-rtl ? right : left;
            }
            log-btn := TouchArea {
                clicked => {
                    root.chat-log-open = !root.chat-log-open;
                    if (root.chat-log-open) { root.pick-open = false; root.logs_load(); }
                }
            }
        }

        // ---- the settings: what the engine has recorded, said plainly ----
        //
        // One column that flows, inside a ScrollView, so the page is laid out for the
        // window it actually has rather than for the 1600x1000 it was drawn against.
        // Every card is as tall as what it holds and sits under the card before it, and
        // the two cards that used to be pinned to the bottom of the page - the language
        // and the interface - are in the same flow as the rest. Nothing here is placed at
        // a y measured from parent.height, and no card is placed at a y measured from
        // another card's height: at the smallest window the page scrolls to the cards
        // that do not fit, and at the default window they all sit in one column.
        if root.screen == 7 : Rectangle {
            x: 0; y: 0; width: parent.width; height: parent.height;
            background: transparent;
            Text {
                x: root.col-x; y: 28px; width: root.col-w;
                text: root.lang == "en" ? "Settings" : "الإعدادات"; color: root.ink; font-size: 15px; horizontal-alignment: root.is-rtl ? right : left;
            }
            ScrollView {
                x: root.col-x; y: 58px; width: root.col-w; height: parent.height - 70px;
                VerticalLayout {
                    spacing: 14px;
                    alignment: start;

                    // ---- النواة: where the palette sits and where the command line sits. Two
                    // choices, both saved the moment they are pressed, and the Core page reads
                    // them on its next frame. Form A docks the list and floats the line; form B
                    // floats the list and fixes the line. B is the default: it is what was
                    // chosen when the two were shown side by side.
                    Rectangle {
                        border-radius: 12px; background: panel;
                        border-width: 1px; border-color: hairline;
                        VerticalLayout {
                            padding: 12px; spacing: 10px;
                            Text {
                                text: root.lang == "en" ? "Core: palette and command line" : "النواة: القايمة وسطر الأوامر";
                                color: root.ink; font-size: 11.5px;
                                horizontal-alignment: root.is-rtl ? right : left;
                            }
                            HorizontalLayout {
                                spacing: 8px;
                                Rectangle {
                                    height: 30px; border-radius: 10px; horizontal-stretch: 1;
                                    background: root.pal-docked ? accent : fill-rest;
                                    border-width: 1px; border-color: hairline;
                                    Text {
                                        x: 0; y: 0; width: parent.width; height: parent.height;
                                        vertical-alignment: center; horizontal-alignment: center;
                                        text: root.lang == "en" ? "Palette docked" : "قايمة مثبتة";
                                        color: root.pal-docked ? #ffffff : root.ink; font-size: 10.5px;
                                    }
                                    TouchArea { clicked => { root.core_look(true, root.bar-fixed); } }
                                }
                                Rectangle {
                                    height: 30px; border-radius: 10px; horizontal-stretch: 1;
                                    background: root.pal-docked ? fill-rest : accent;
                                    border-width: 1px; border-color: hairline;
                                    Text {
                                        x: 0; y: 0; width: parent.width; height: parent.height;
                                        vertical-alignment: center; horizontal-alignment: center;
                                        text: root.lang == "en" ? "Palette floating" : "قايمة عايمة";
                                        color: root.pal-docked ? root.ink : #ffffff; font-size: 10.5px;
                                    }
                                    TouchArea { clicked => { root.core_look(false, root.bar-fixed); } }
                                }
                            }
                            HorizontalLayout {
                                spacing: 8px;
                                Rectangle {
                                    height: 30px; border-radius: 10px; horizontal-stretch: 1;
                                    background: root.bar-fixed ? accent : fill-rest;
                                    border-width: 1px; border-color: hairline;
                                    Text {
                                        x: 0; y: 0; width: parent.width; height: parent.height;
                                        vertical-alignment: center; horizontal-alignment: center;
                                        text: root.lang == "en" ? "Command bar fixed" : "سطر الأمر ثابت";
                                        color: root.bar-fixed ? #ffffff : root.ink; font-size: 10.5px;
                                    }
                                    TouchArea { clicked => { root.core_look(root.pal-docked, true); } }
                                }
                                Rectangle {
                                    height: 30px; border-radius: 10px; horizontal-stretch: 1;
                                    background: root.bar-fixed ? fill-rest : accent;
                                    border-width: 1px; border-color: hairline;
                                    Text {
                                        x: 0; y: 0; width: parent.width; height: parent.height;
                                        vertical-alignment: center; horizontal-alignment: center;
                                        text: root.lang == "en" ? "Command line floating" : "سطر الأمر عائم";
                                        color: root.bar-fixed ? root.ink : #ffffff; font-size: 10.5px;
                                    }
                                    TouchArea { clicked => { root.core_look(root.pal-docked, false); } }
                                }
                            }
                        }
                    }

                    // ---- an update already on the disk. Quiet, one line, and it applies
                    // only when pressed: a declined prompt must never be a dead end.
                    if root.update-ready : Rectangle {
                        border-radius: 12px; background: panel;
                        border-width: 1px; border-color: hairline;
                        HorizontalLayout {
                            padding-left: 12px; padding-right: 12px;
                            padding-top: 10px; padding-bottom: 10px;
                            spacing: 8px;
                            Text {
                                text: root.update-version; color: root.ink; font-size: 11.5px;
                                horizontal-alignment: root.is-rtl ? right : left; vertical-alignment: center;
                                overflow: elide; horizontal-stretch: 1;
                            }
                            Rectangle {
                                width: 72px; height: 26px; border-radius: 13px;
                                background: root.update-applying ? #ffffff14 : accent;
                                border-width: 1px; border-color: hairline-strong;
                                Text {
                                    x: 0; y: 6px; width: parent.width;
                                    text: root.update-applying
                                        ? (root.lang == "en" ? "applying…" : "بيتحدّث…")
                                        : (root.lang == "en" ? "Apply" : "تطبيق");
                                    color: root.ink; font-size: 10px; horizontal-alignment: center;
                                }
                            // One press target for the strip, declared last, reading its own mouse-x:
                // the same shape that measurably takes a press in the head row. A TouchArea
                // nested inside a button rectangle never took one here.
                probe-b := TouchArea {
                    x: 300px; y: 10px; width: 100px; height: 40px;
                    clicked => { root.head_hit(32); }
                }
                            }
                        }
                    }

                    // ---- the engine: whether it is running, and the one control that starts
                    // or stops it. It lives here, not over the chat: he asked for it off the
                    // conversation twice, and this is the page a person looks in for it.
                    Rectangle {
                        border-radius: 12px; background: panel;
                        border-width: 1px; border-color: hairline;
                        VerticalLayout {
                            padding-left: 12px; padding-right: 12px;
                            padding-top: 10px; padding-bottom: 10px;
                            spacing: 6px;
                            alignment: start;
                            Text {
                                text: root.lang == "en" ? "Engine" : "المحرّك"; color: root.ink; font-size: 12px; horizontal-alignment: root.is-rtl ? right : left;
                            }
                            HorizontalLayout {
                                spacing: 8px;
                                Text {
                                    text: root.engine-state-line; color: root.dim; font-size: 11px;
                                    horizontal-alignment: root.is-rtl ? right : left; vertical-alignment: center;
                                    overflow: elide; horizontal-stretch: 1;
                                }
                                Rectangle {
                                    width: 64px; height: 24px; border-radius: 12px;
                                    background: root.engine-starting ? #ffffff14 : (root.engine-up ? control : accent);
                                    border-width: 1px; border-color: hairline-strong;
                                    Text {
                                        x: 0; y: 5px; width: parent.width;
                                        text: root.engine-starting
                                            ? (root.lang == "en" ? "starting…" : "بيبدأ…")
                                            : (root.engine-up ? (root.lang == "en" ? "Stop" : "وقف") : (root.lang == "en" ? "Start" : "شغل"));
                                        color: root.ink; font-size: 10px; horizontal-alignment: center;
                                    }
                                    eng-area := TouchArea {
                                        enabled: !root.engine-starting;
                                        mouse-cursor: root.engine-starting ? not-allowed : pointer;
                                        clicked => { root.engine_toggle(); }
                                    }
                                }
                            }
                        }
                    }

                    // ---- automation: the state the engine recorded, and the one control
                    // that takes authority away. The revoke button and both notes live
                    // inside the panel, so a note that wraps to two lines makes the card
                    // taller instead of running over the card below it.
                    Rectangle {
                        border-radius: 12px; background: panel;
                        border-width: 1px; border-color: hairline;
                        VerticalLayout {
                            padding-left: 12px; padding-right: 12px;
                            padding-top: 10px; padding-bottom: 10px;
                            spacing: 6px;
                            alignment: start;
                            Text {
                                text: root.lang == "en" ? "Automation" : "التشغيل التلقائي"; color: root.ink; font-size: 12px; horizontal-alignment: root.is-rtl ? right : left;
                            }
                            Text {
                                text: root.auto-state; color: root.dim; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                            Text {
                                text: root.auto-words; color: root.dim; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                            if root.auto-when != "" : Text {
                                text: root.auto-when; color: ink-muted; font-size: 10px; horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                            if root.auto-note != "" : Text {
                                text: root.auto-note; color: root.dim; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                            // Taking authority away is the easy direction, so this control
                            // exists and carries his own sentence; nothing here opens the gate.
                            if root.auto-on : HorizontalLayout {
                                alignment: end;
                                Rectangle {
                                    width: 150px; height: 34px;
                                    border-radius: 17px; background: fill-rest;
                                    border-width: 1px; border-color: hairline-strong;
                                    Text { x: 0; y: 9px; width: parent.width; text: root.lang == "en" ? "Revoke" : "اسحب الإذن"; color: root.ink; font-size: 11px; horizontal-alignment: center; }
                                    TouchArea { clicked => { root.settings_revoke(root.auto-words); } }
                                }
                            }
                            if root.auto-revoke-status != "" : Text {
                                text: root.auto-revoke-status; color: root.dim; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                        }
                    }

                    // ---- storage: where this install's data lives, how big it is, the way to
                    // the folder, the move and the clear. The move tells the engine where the
                    // data went by writing the pointer the launcher reads; the clear stops the
                    // engine first and removes the session data only. Every number here is
                    // measured on this machine.
                    Rectangle {
                        border-radius: 12px; background: panel;
                        border-width: 1px; border-color: hairline;
                        VerticalLayout {
                            padding-left: 12px; padding-right: 12px;
                            padding-top: 10px; padding-bottom: 10px;
                            spacing: 6px;
                            alignment: start;
                            Text {
                                text: root.lang == "en" ? "Storage" : "التخزين"; color: root.ink; font-size: 12px; horizontal-alignment: root.is-rtl ? right : left;
                            }
                            Text {
                                text: root.lang == "en" ? "Data folder" : "مكان البيانات";
                                color: ink-muted; font-size: 10px; horizontal-alignment: root.is-rtl ? right : left;
                            }
                            Text {
                                text: root.storage-path; color: root.ink; font-size: 11px;
                                horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                            Text {
                                text: root.storage-size; color: root.dim; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                            Text {
                                text: root.storage-facts; color: root.dim; font-size: 10px; horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                            // What a clear takes and what it keeps, on the card rather than only in
                            // the answer it gives afterwards: a person reads this before pressing,
                            // and a label that says "everything" over a control that keeps his
                            // models and his runs is the same lie as one that said "local data"
                            // over a control that deleted the program.
                            Text {
                                text: root.lang == "en"
                                    ? "Clear local removes: settings · session · key store · logs · update state · cache"
                                    : "«امسح المحلي» بيشيل: الإعدادات · الجلسة · مخزن المفاتيح · السجلات · حالة التحديث · الكاش";
                                color: ink-muted; font-size: 10px;
                                horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                            Text {
                                text: root.lang == "en"
                                    ? "It keeps: models · knowledge · run journals · audit trail"
                                    : "وبيسيب: الموديلات · المعرفة · سجلات التشغيل · سجل التتبع";
                                color: ink-muted; font-size: 10px;
                                horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                            // The full wipe says what it is on the card, in the same place and
                            // the same size as the clear: it removes the program's own files,
                            // and a person should read that before pressing either one.
                            Text {
                                text: root.lang == "en"
                                    ? "Full wipe removes the program's own files: everything in the install folder except the exe that is running, and the data folder with it - which includes the downloaded models, English and Metro, so they would have to be downloaded again."
                                    : "«مسح كامل» بيشيل ملفات البرنامج نفسها: كل حاجة في مجلد التثبيت ما عدا الملف اللي شغّال دلوقتي، ومعاهم مجلد البيانات. يعني الموديلات اللي اتنزّلت (موديل الإنجليزي وموديل المترو) هتتمسح كمان وهتحتاج تنزّلها تاني.";
                                color: ink-muted; font-size: 10px;
                                horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                            HorizontalLayout {
                                alignment: end;
                                spacing: 8px;
                                Rectangle {
                                    width: 150px; height: 32px;
                                    border-radius: 16px;
                                    background: move-folder.pressed ? fill-strong : (move-folder.has-hover ? fill-hover : fill-rest);
                                    border-width: 1px; border-color: move-folder.has-hover ? edge-hover : hairline-strong;
                                    Text { x: 0; y: 8px; width: parent.width; text: root.lang == "en" ? "Move data…" : "انقل البيانات…"; color: root.ink; font-size: 11px; horizontal-alignment: center; }
                                    move-folder := TouchArea { clicked => { root.storage_move(); } }
                                }
                                Rectangle {
                                    width: 150px; height: 32px;
                                    border-radius: 16px;
                                    background: open-folder.pressed ? fill-strong : (open-folder.has-hover ? fill-hover : fill-rest);
                                    border-width: 1px; border-color: open-folder.has-hover ? edge-hover : hairline-strong;
                                    Text { x: 0; y: 8px; width: parent.width; text: root.lang == "en" ? "Open folder" : "افتح المجلد"; color: root.ink; font-size: 11px; horizontal-alignment: center; }
                                    open-folder := TouchArea { clicked => { root.storage_open(); } }
                                }
                                // The clear, armed by one press and done by the second. The
                                // label changes between the two, so a person can see which
                                // press they are on.
                                Rectangle {
                                    width: 150px; height: 32px;
                                    border-radius: 16px;
                                    background: root.clear-armed
                                        ? (clear-press.pressed ? #7a2a2a : #5c1f1f)
                                        : (clear-press.pressed ? fill-strong : (clear-press.has-hover ? fill-hover : fill-rest));
                                    border-width: 1px;
                                    border-color: root.clear-armed ? #a34545 : (clear-press.has-hover ? edge-hover : hairline-strong);
                                    Text {
                                        x: 0; y: 8px; width: parent.width;
                                        text: root.clear-armed
                                            ? (root.lang == "en" ? "Confirm clear" : "أكّد المسح")
                                            : (root.lang == "en" ? "Clear local…" : "امسح المحلي…");
                                        color: root.ink; font-size: 11px; horizontal-alignment: center;
                                    }
                                    clear-press := TouchArea { clicked => { root.storage_clear(); } }
                                }
                                Rectangle {
                                    width: 150px; height: 32px;
                                    border-radius: 16px;
                                    background: root.wipe-armed
                                        ? (wipe-press.pressed ? #7a2a2a : #5c1f1f)
                                        : (wipe-press.pressed ? fill-strong : (wipe-press.has-hover ? fill-hover : fill-rest));
                                    border-width: 1px;
                                    border-color: root.wipe-armed ? #a34545 : (wipe-press.has-hover ? edge-hover : hairline-strong);
                                    Text {
                                        x: 0; y: 8px; width: parent.width;
                                        text: root.wipe-armed
                                            ? (root.lang == "en" ? "Confirm full wipe" : "أكّد المسح الكامل")
                                            : (root.lang == "en" ? "Full wipe…" : "مسح كامل…");
                                        color: root.ink; font-size: 11px; horizontal-alignment: center;
                                    }
                                    wipe-press := TouchArea { clicked => { root.storage_wipe(); } }
                                }
                            }
                            HorizontalLayout {
                                alignment: end;
                                Rectangle {
                                    width: 150px; height: 30px;
                                    border-radius: 15px;
                                    background: list-press.pressed ? fill-strong : (list-press.has-hover ? fill-hover : fill-rest);
                                    border-width: 1px; border-color: list-press.has-hover ? edge-hover : hairline-strong;
                                    Text { x: 0; y: 7px; width: parent.width; text: root.lang == "en" ? "Show the list…" : "اعرض القائمة…"; color: root.ink; font-size: 11px; horizontal-alignment: center; }
                                    list-press := TouchArea { clicked => { root.storage_wipe_list(); } }
                                }
                            }
                            if root.storage-status != "" : Text {
                                text: root.storage-status; color: root.dim; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                        }
                    }

                    // ---- the language the microphone asks for. One stored value, read by
                    // the mic path where it used to send "auto"; Arabic by default so a fresh
                    // install hears his own language without choosing anything.
                    Rectangle {
                        border-radius: 12px; background: panel;
                        border-width: 1px; border-color: hairline;
                        VerticalLayout {
                            padding-left: 12px; padding-right: 12px;
                            padding-top: 10px; padding-bottom: 10px;
                            spacing: 6px;
                            alignment: start;
                            Text {
                                text: root.lang == "en" ? "Microphone language" : "لغة الميكروفون";
                                color: root.ink; font-size: 12px; horizontal-alignment: root.is-rtl ? right : left;
                            }
                            Text {
                                text: root.lang == "en"
                                    ? "What the microphone asks the engine to transcribe as. Arabic unless you choose otherwise."
                                    : "اللغة اللي الميك بيطلب من المحرّك يكتب بيها. العربي هي الافتراضية إلا لو اخترت غير كده.";
                                color: root.dim; font-size: 10.5px;
                                horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                            HorizontalLayout {
                                alignment: end;
                                spacing: 8px;
                                Rectangle {
                                    width: 96px; height: 30px; border-radius: 15px;
                                    background: root.voice-lang == "ar" ? fill-hover : fill-rest;
                                    border-width: 1px; border-color: root.voice-lang == "ar" ? edge-hover : hairline-strong;
                                    Text { x: 0; y: 7px; width: parent.width; text: root.lang == "en" ? "Arabic" : "العربية"; color: root.ink; font-size: 11px; horizontal-alignment: center; }
                                    TouchArea { clicked => { root.voice_lang_pick("ar"); } }
                                }
                                Rectangle {
                                    width: 96px; height: 30px; border-radius: 15px;
                                    background: root.voice-lang == "en" ? fill-hover : fill-rest;
                                    border-width: 1px; border-color: root.voice-lang == "en" ? edge-hover : hairline-strong;
                                    Text { x: 0; y: 7px; width: parent.width; text: "English"; color: root.ink; font-size: 11px; horizontal-alignment: center; }
                                    TouchArea { clicked => { root.voice_lang_pick("en"); } }
                                }
                            }
                        }
                    }

                    // ---- the local model: one row per tier the engine pins, then the
                    // state line and the stop control for the download the person started.
                    Rectangle {
                        border-radius: 12px; background: panel;
                        border-width: 1px; border-color: hairline;
                        VerticalLayout {
                            padding-left: 12px; padding-right: 12px;
                            padding-top: 10px; padding-bottom: 10px;
                            spacing: 6px;
                            alignment: start;
                            Text {
                                text: root.lang == "en" ? "Local model" : "الموديل المحلي"; color: root.ink; font-size: 12px; horizontal-alignment: root.is-rtl ? right : left;
                            }
                            // The tiers the engine pins, one row each. The name, the size and
                            // the three measured facts are the engine's own numbers; the
                            // button is the only thing this screen decides. The card grows
                            // with the list because the list is in the card's own column.
                            VerticalLayout {
                                spacing: 2px;
                                alignment: start;
                                for t in root.tiers : Rectangle {
                                    height: 44px;
                                    background: transparent;
                                    Text {
                                        x: root.is-rtl ? 0px : 128px; y: 4px; width: parent.width - 128px;
                                        text: t.label; color: root.ink; font-size: 11px;
                                        horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                                    }
                                    Text {
                                        x: root.is-rtl ? 0px : 128px; y: 21px; width: parent.width - 128px;
                                        text: t.facts; color: root.dim; font-size: 9.5px;
                                        horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                                    }
                                    Text {
                                        x: root.is-rtl ? parent.width - 122px : 56px; y: 11px; width: 66px;
                                        text: t.size; color: root.dim; font-size: 10px;
                                        horizontal-alignment: root.is-rtl ? right : left;
                                    }
                                    Rectangle {
                                        x: root.is-rtl ? parent.width - 52px : 0px; y: 10px; width: 52px; height: 24px;
                                        border-radius: 12px;
                                        background: t.selected ? fill-hover : #0c101680;
                                        border-width: 1px; border-color: hairline-strong;
                                        Text {
                                            x: 0; y: 5px; width: parent.width;
                                            text: t.action; color: root.ink; font-size: 10px;
                                            horizontal-alignment: center;
                                        }
                                        TouchArea { clicked => { root.local_pick(t.id); } }
                                    }
                                }
                            }
                            HorizontalLayout {
                                spacing: 8px;
                                Text {
                                    text: root.local-state; color: root.dim; font-size: 11px;
                                    horizontal-alignment: root.is-rtl ? right : left; vertical-alignment: center;
                                    overflow: elide; horizontal-stretch: 1;
                                }
                                // The download the person started is the download the person can stop.
                                if root.local-busy : Rectangle {
                                    width: 64px; height: 24px;
                                    border-radius: 12px; background: control;
                                    border-width: 1px; border-color: hairline-strong;
                                    Text {
                                        x: 0; y: 5px; width: parent.width;
                                        text: root.lang == "en" ? "Stop" : "أوقف"; color: root.ink; font-size: 10px;
                                        horizontal-alignment: center;
                                    }
                                    TouchArea { clicked => { root.local_cancel(); } }
                                }
                                // Deleting the engine is two presses of one button: the first
                                // names what goes and how much disk comes back, the second is
                                // the confirmation. Same pattern as the clear below, because a
                                // second dialog would be a second thing to learn.
                                if root.local-on-disk || root.local-delete-armed : Rectangle {
                                    width: 120px; height: 24px;
                                    border-radius: 12px;
                                    background: root.local-delete-armed ? accent : control;
                                    border-width: 1px; border-color: hairline-strong;
                                    Text {
                                        x: 0; y: 5px; width: parent.width;
                                        text: root.local-delete-armed
                                            ? (root.lang == "en" ? "Confirm delete" : "أكّد المسح")
                                            : (root.lang == "en" ? "Delete the engine" : "امسح المحرّك");
                                        color: root.ink; font-size: 10px; horizontal-alignment: center;
                                    }
                                    TouchArea { clicked => { root.local_delete(); } }
                                }
                            }
                        }
                    }

                    // ---- the vocabulary: the count the engine reports, the field and the
                    // button that adds one, and the last answer from that route.
                    Rectangle {
                        border-radius: 12px; background: panel;
                        border-width: 1px; border-color: hairline;
                        VerticalLayout {
                            padding-left: 12px; padding-right: 12px;
                            padding-top: 10px; padding-bottom: 10px;
                            spacing: 6px;
                            alignment: start;
                            Text {
                                text: root.lang == "en" ? "Vocabulary" : "المصطلحات"; color: root.ink; font-size: 12px; horizontal-alignment: root.is-rtl ? right : left;
                            }
                            Text {
                                text: root.terms-count; color: root.dim; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                            HorizontalLayout {
                                spacing: 8px;
                                alignment: end;
                                Rectangle {
                                    width: 200px; height: 30px;
                                    border-radius: 15px; background: control;
                                    border-width: 1px; border-color: hairline-strong;
                                    TextInput {
                                        x: 10px; y: 6px; width: parent.width - 20px; height: 18px;
                                        text <=> root.term-draft;
                                        color: root.ink; font-size: 11px; single-line: true;
                                        accepted => { root.terms_add(root.term-draft); }
                                    }
                                    if root.term-draft == "" : Text {
                                        x: 10px; y: 7px; width: parent.width - 20px;
                                        text: root.lang == "en" ? "New term" : "مصطلح جديد"; color: root.dim; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left;
                                    }
                                }
                                Rectangle {
                                    width: 80px; height: 30px;
                                    border-radius: 15px; background: fill-hover;
                                    border-width: 1px; border-color: hairline-strong;
                                    Text { x: 0; y: 7px; width: parent.width; text: root.lang == "en" ? "Add" : "أضف"; color: root.ink; font-size: 11px; horizontal-alignment: center; }
                                    TouchArea { clicked => { root.terms_add(root.term-draft); } }
                                }
                            }
                            if root.term-status != "" : Text {
                                text: root.term-status; color: root.dim; font-size: 10px;
                                horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                        }
                    }

                    // ---- the language, and it takes effect at once: the interface opens
                    // Arabic unless a person chooses English here, and the choice is this
                    // shell's own key so the other interface cannot leave it in the wrong
                    // language.
                    Rectangle {
                        border-radius: 12px; background: panel;
                        border-width: 1px; border-color: hairline;
                        VerticalLayout {
                            padding-left: 12px; padding-right: 12px;
                            padding-top: 10px; padding-bottom: 10px;
                            spacing: 8px;
                            alignment: start;
                            Text {
                                text: root.lang == "en" ? "Interface language" : "لغة الواجهة"; color: root.ink; font-size: 12px; horizontal-alignment: root.is-rtl ? right : left;
                            }
                            HorizontalLayout {
                                spacing: 8px;
                                alignment: start;
                                Rectangle {
                                    width: 96px; height: 24px; border-radius: 12px;
                                    background: root.lang != "en" ? fill-hover : transparent;
                                    border-width: 1px; border-color: hairline-strong;
                                    Text { x: 0; y: 5px; width: parent.width; text: "العربية"; color: root.ink; font-size: 11px; horizontal-alignment: center; }
                                    TouchArea { clicked => { root.lang_pick("ar"); } }
                                }
                                Rectangle {
                                    width: 96px; height: 24px; border-radius: 12px;
                                    background: root.lang == "en" ? fill-hover : transparent;
                                    border-width: 1px; border-color: hairline-strong;
                                    Text { x: 0; y: 5px; width: parent.width; text: "English"; color: root.ink; font-size: 11px; horizontal-alignment: center; }
                                    TouchArea { clicked => { root.lang_pick("en"); } }
                                }
                            }
                        }
                    }

                    // ---- which way the app draws. Its own setting, not a consequence of
                    // the language: a person can read English and still want the rail on the
                    // right, and Arabic on the left. Automatic follows the language.
                    Rectangle {
                        border-radius: 12px; background: panel;
                        border-width: 1px; border-color: hairline;
                        VerticalLayout {
                            padding-left: 12px; padding-right: 12px;
                            padding-top: 10px; padding-bottom: 10px;
                            spacing: 8px;
                            alignment: start;
                            Text {
                                text: root.lang == "en" ? "Direction" : "اتجاه الواجهة"; color: root.ink; font-size: 12px; horizontal-alignment: root.is-rtl ? right : left;
                            }
                            Text {
                                text: root.lang == "en"
                                    ? "Where the rail and the text sit. Automatic follows the language."
                                    : "فين القائمة والكلام. «تلقائي» يمشي مع اللغة.";
                                color: root.dim; font-size: 10.5px; horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                            }
                            HorizontalLayout {
                                spacing: 8px;
                                alignment: start;
                                Rectangle {
                                    width: 96px; height: 24px; border-radius: 12px;
                                    background: root.dir == "" ? fill-hover : transparent;
                                    border-width: 1px; border-color: hairline-strong;
                                    Text { x: 0; y: 5px; width: parent.width; text: root.lang == "en" ? "Automatic" : "تلقائي"; color: root.ink; font-size: 10.5px; horizontal-alignment: center; }
                                    TouchArea { clicked => { root.dir_pick(""); } }
                                }
                                Rectangle {
                                    width: 96px; height: 24px; border-radius: 12px;
                                    background: root.dir == "rtl" ? fill-hover : transparent;
                                    border-width: 1px; border-color: hairline-strong;
                                    Text { x: 0; y: 5px; width: parent.width; text: root.lang == "en" ? "Right to left" : "من اليمين"; color: root.ink; font-size: 10.5px; horizontal-alignment: center; }
                                    TouchArea { clicked => { root.dir_pick("rtl"); } }
                                }
                                Rectangle {
                                    width: 96px; height: 24px; border-radius: 12px;
                                    background: root.dir == "ltr" ? fill-hover : transparent;
                                    border-width: 1px; border-color: hairline-strong;
                                    Text { x: 0; y: 5px; width: parent.width; text: root.lang == "en" ? "Left to right" : "من الشمال"; color: root.ink; font-size: 10.5px; horizontal-alignment: center; }
                                    TouchArea { clicked => { root.dir_pick("ltr"); } }
                                }
                            }
                        }
                    }

                    // The interface switch is gone with the second interface: one window
                    // ships, so there is nothing to choose and a control that offered a
                    // choice would be offering a file that is not in the install.

                }
            }
        }

        // ---- the log: the engine's own rows, newest first ----
        // ---- the workspace: the files in the projects folder, as the folder has them ----
        if root.screen == 1 : Rectangle {
            x: 0; y: 0; width: parent.width; height: parent.height;
            background: transparent;
            Text {
                x: root.col-x; y: 28px; width: root.col-w;
                text: root.lang == "en" ? "Workspace" : "مساحة العمل"; color: root.ink; font-size: 15px; horizontal-alignment: root.is-rtl ? right : left;
            }
            Text {
                x: root.col-x; y: 52px; width: root.col-w;
                text: root.workspace-status; color: root.dim; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
            }
            ScrollView {
                x: root.col-x; y: 76px; width: root.col-w; height: parent.height - 116px;
                VerticalLayout {
                    spacing: 6px;
                    alignment: start;
                    for row in root.workspace-rows : Rectangle {
                        height: 46px;
                        border-radius: 10px;
                        background: rail;
                        border-width: 1px; border-color: hairline;
                        Text {
                            x: 10px; y: 6px; width: parent.width - 20px;
                            text: row.name + "  " + row.size; color: root.ink; font-size: 12px;
                            horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                        }
                        Text {
                            x: 10px; y: 24px; width: parent.width - 20px;
                            text: row.note; color: root.dim; font-size: 10.5px;
                            horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                        }
                    }
                }
            }
        }

        // ---- the reports: the files this shell has already written, newest first ----
        if root.screen == 3 : Rectangle {
            x: 0; y: 0; width: parent.width; height: parent.height;
            background: transparent;
            Text {
                x: root.col-x; y: 28px; width: root.col-w;
                text: root.lang == "en" ? "Reports" : "التقارير"; color: root.ink; font-size: 15px; horizontal-alignment: root.is-rtl ? right : left;
            }
            Text {
                x: root.col-x; y: 52px; width: root.col-w;
                text: root.report-status; color: root.dim; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
            }
            ScrollView {
                x: root.col-x; y: 76px; width: root.col-w; height: 176px;
                VerticalLayout {
                    spacing: 6px;
                    alignment: start;
                    for row[i] in root.report-rows : Rectangle {
                        height: 34px;
                        border-radius: 10px;
                        background: rail;
                        border-width: 1px; border-color: hairline;
                        Text {
                            x: 10px; y: 8px; width: parent.width - 130px;
                            text: row.title; color: root.ink; font-size: 11.5px;
                            horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                        }
                        Text {
                            x: root.is-rtl ? parent.width - 124px : 10px; y: 8px; width: 114px;
                            text: row.when; color: root.dim; font-size: 10.5px;
                            horizontal-alignment: left; overflow: elide;
                        }
                        TouchArea { clicked => { root.report_pick(i); } }
                    }
                }
            }
            Rectangle {
                x: root.col-x; y: 264px; width: root.col-w; height: parent.height - 304px;
                border-radius: 14px;
                background: rail;
                border-width: 1px; border-color: hairline;
            }
            ScrollView {
                x: root.col-x + 12px; y: 276px; width: root.col-w - 24px; height: parent.height - 328px;
                VerticalLayout {
                    spacing: 8px;
                    alignment: start;
                    // the content's width is the flickable's, given here so a wrapped
                    // Text does not ask the layout for the width the layout gets from it
                    width: root.col-w - 24px;
                    Text {
                        width: parent.width;
                        text: root.report-title; color: root.ink; font-size: 12.5px;
                        horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                    }
                    Text {
                        width: parent.width;
                        text: root.report-question; color: root.dim; font-size: 11.5px;
                        horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                    }
                    Text {
                        width: parent.width;
                        text: root.report-answer; color: root.ink; font-size: 12px;
                        horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                    }
                }
            }
        }

        // ---- about: the version this app is, the updater's own answer, and who wrote it ----
        //
        // One column, centred, top to bottom: the app and its version, the one control that
        // does something, then the person. The links are controls with a shape and a press
        // state, not underlined text pretending to be one, and every value here is one the
        // person can check against the same page in a browser.
        if root.screen == 8 : Rectangle {
            // The content column, the same one every other page uses. Written first as the
            // whole window, which put the column under the rail's side of the screen: the
            // title centred on the window, the card pushed to the left edge and the update
            // control stranded against it. The picture from the frame step is what showed it.
            x: root.col-x; y: 0; width: root.col-w; height: parent.height;
            background: transparent;

            VerticalLayout {
                x: 0; y: 0; width: parent.width; height: parent.height;
                padding-top: 30px; padding-bottom: 26px;
                spacing: 6px;
                // The page is shorter than the window. Centring the whole layout floated the
                // foot strip into the middle of the page, which is worse than the empty band it
                // replaced - a foot belongs at the foot. So the block above it is what gets
                // centred, by two stretch spacers that split the spare height between them, and
                // the strip stays last.
                // No group alignment: the four stretch spacers between the bands own the spare
                // height, so the page fills the column from the hero to the foot instead of
                // clustering in the middle and leaving a band of nothing under it. The bands
                // that need centring across the width centre themselves.

                // The page is composed the way his own utility composes its About: a hero band
                // that fills the column, two equal panels under it, and a full-width strip at
                // the foot. Nothing floats, and every band spans the column.
                // The spare height, split: half above the hero, half under the panels. The
                // foot strip below is last in the layout, so it stays on the bottom edge.
                Rectangle { vertical-stretch: 1; }
                // ---- the hero ----
                // No stretch spacer above it. The page used to float in the middle of the
                // column: a stretch band over the hero and another over the foot pushed the
                // two panels into the centre and left a hole of about 170 points between them
                // and the foot strip, while every other page in this shell starts at the top
                // and runs down at a fixed rhythm. The picture is what showed it.
                // Five elements stacked with fixed gaps - a pill, a mark, a title, a tagline in
                // two languages and a family line - is five things doing the job of two, and it
                // is the first thing anyone sees. Two compositions, same page and same size:
                // one restrained, one bolder, and the owner picks.
                Rectangle {
                    width: parent.width; height: 178px;
                    opacity: root.about-in ? 1.0 : 0.0;
                    animate opacity { duration: 320ms; easing: ease-out; }

                    // ---- restrained: the mark and the name on one line, one tagline, one caption
                    if root.about-variant == 0 : Rectangle {
                        width: parent.width; height: parent.height;
                        Image {
                            x: root.is-rtl ? (parent.width - 210px) / 2 + 158px : (parent.width - 210px) / 2;
                            y: 34px; width: 52px; height: 52px;
                            source: @image-url("../icon-c.png"); image-fit: contain;
                        }
                        Text {
                            x: root.is-rtl ? (parent.width - 210px) / 2 : (parent.width - 210px) / 2 + 62px;
                            y: 34px; width: 148px; height: 52px; vertical-alignment: center;
                            text: root.lang == "en" ? "Continuum" : "كونتينيوم";
                            color: ink-strong; font-size: 30px; font-weight: 600;
                            horizontal-alignment: root.is-rtl ? right : left;
                        }
                        Text {
                            x: 0; y: 100px; width: parent.width;
                            text: "«سر حلاوتها في بساطتها»";
                            color: ink-strong; font-size: 15px; horizontal-alignment: center;
                        }
                        // The quote is the Arabic sentence; this is its translation, not a second
                        // Arabic line saying the same thing under the first.
                        Text {
                            x: 0; y: 126px; width: parent.width;
                            text: "The secret of its sweetness is its simplicity.";
                            color: ink-caption; font-size: 11.5px; horizontal-alignment: center;
                        }
                    }

                    // ---- bolder: the mark above the name, one sentence, nothing else
                    if root.about-variant == 1 : Rectangle {
                        width: parent.width; height: parent.height;
                        Image {
                            x: (parent.width - 76px) / 2; y: 0; width: 76px; height: 76px;
                            source: @image-url("../icon-c.png"); image-fit: contain;
                        }
                        Text {
                            x: 0; y: 80px; width: parent.width; height: 46px;
                            vertical-alignment: center;
                            text: root.lang == "en" ? "Continuum" : "كونتينيوم";
                            color: ink-strong; font-size: 38px; font-weight: 700;
                            horizontal-alignment: center; letter-spacing: -0.5px;
                        }
                        Text {
                            x: 0; y: 132px; width: parent.width;
                            text: "«سر حلاوتها في بساطتها»";
                            color: ink-dim; font-size: 14px; horizontal-alignment: center;
                        }
                    }
                }

                // The hero and the panels are one block: the space between them is a fixed
                // gap, not a share of the height. A stretch spacer here pushed the panels to
                // the middle of the window and left the top reading as its own island, which
                // is what made the page three bands with holes between them.
                Rectangle { height: 34px; }

                // ---- the two panels, sized to what is in them, side by side ----
                // Two boxes of 460 inside a 1168 column leave the leftover width in the
                // margins rather than inside the panels: a 671-wide panel holding four short
                // rows reads as an empty frame, and the eye looks at the frame.
                Rectangle {
                    width: parent.width; height: 176px;
                    // Left: where the product lives. Each row is a label over its own address,
                    // and the row itself is the control.
                    Rectangle {
                        x: (parent.width - 936px) / 2; y: 0;
                        width: 460px; height: 176px;
                        border-radius: 14px;
                        background: panel; border-width: 1px; border-color: hairline;
                        Text {
                            x: 18px; y: 16px; width: parent.width - 36px;
                            text: root.lang == "en" ? "DESTINATIONS" : "الوجهات";
                            color: ink-dim; font-size: 9.5px; letter-spacing: 1.5px;
                            horizontal-alignment: root.is-rtl ? right : left;
                        }
                        // Four controls of one width in one row. The name is on the control
                        // and the address is behind it: a label over a printed URL reads as text
                        // to copy, and four ragged rows left the panel looking like a directory
                        // dump rather than a product.
                        property <length> link-w: (self.width - 32px - 24px) / 4;
                        property <length> link-y: (self.height - 44px) / 2 + 8px;
                        Rectangle {
                            x: 16px; y: link-y; width: link-w; height: 44px; border-radius: 11px;
                            background: infinity-area.pressed ? fill-strong : (infinity-area.has-hover ? fill-hover : fill-rest);
                            border-width: 1px; border-color: infinity-area.has-hover ? edge-hover : hairline-strong;
                            animate background { duration: 120ms; }
                            Text {
                                width: parent.width; height: parent.height;
                                vertical-alignment: center; horizontal-alignment: center;
                                text: "Infinity"; color: ink-strong; font-size: 11px; overflow: elide;
                            }
                            infinity-area := TouchArea { clicked => { root.open_link("https://github.com/3mr10aa/Infinity_Share"); } }
                        }
                        Rectangle {
                            x: 16px + link-w + 8px; y: link-y; width: link-w; height: 44px; border-radius: 11px;
                            background: toolpro-area.pressed ? fill-strong : (toolpro-area.has-hover ? fill-hover : fill-rest);
                            border-width: 1px; border-color: toolpro-area.has-hover ? edge-hover : hairline-strong;
                            animate background { duration: 120ms; }
                            Text {
                                width: parent.width; height: parent.height;
                                vertical-alignment: center; horizontal-alignment: center;
                                text: "Tool Pro"; color: ink-strong; font-size: 11px; overflow: elide;
                            }
                            toolpro-area := TouchArea { clicked => { root.open_link("https://github.com/3mr10aa/Tool-Pro"); } }
                        }
                        Rectangle {
                            x: 16px + 2 * (link-w + 8px); y: link-y; width: link-w; height: 44px; border-radius: 11px;
                            background: github-area.pressed ? fill-strong : (github-area.has-hover ? fill-hover : fill-rest);
                            border-width: 1px; border-color: github-area.has-hover ? edge-hover : hairline-strong;
                            animate background { duration: 120ms; }
                            Text {
                                width: parent.width; height: parent.height;
                                vertical-alignment: center; horizontal-alignment: center;
                                text: "GitHub"; color: ink-strong; font-size: 11px; overflow: elide;
                            }
                            github-area := TouchArea { clicked => { root.open_link("https://github.com/3mr10aa"); } }
                        }
                        Rectangle {
                            x: 16px + 3 * (link-w + 8px); y: link-y; width: link-w; height: 44px; border-radius: 11px;
                            background: mail-area.pressed ? fill-strong : (mail-area.has-hover ? fill-hover : fill-rest);
                            border-width: 1px; border-color: mail-area.has-hover ? edge-hover : hairline-strong;
                            animate background { duration: 120ms; }
                            Text {
                                width: parent.width; height: parent.height;
                                vertical-alignment: center; horizontal-alignment: center;
                                text: root.lang == "en" ? "Email" : "إيميل"; color: ink-strong; font-size: 11px; overflow: elide;
                            }
                            mail-area := TouchArea { clicked => { root.open_link("mailto:3mr10aa@gmail.com"); } }
                        }
                    }
                    // Right: the build's own facts, label over value, the same shape.
                    Rectangle {
                        x: (parent.width - 936px) / 2 + 476px; y: 0;
                        width: 460px; height: 176px;
                        border-radius: 14px;
                        background: panel; border-width: 1px; border-color: hairline;
                        Text {
                            x: 18px; y: 16px; width: parent.width - 36px;
                            text: root.lang == "en" ? "SYSTEM AND BUILD" : "البناء والنظام";
                            color: ink-dim; font-size: 9.5px; letter-spacing: 1.5px;
                            horizontal-alignment: root.is-rtl ? right : left;
                        }
                        // The family the build belongs to is a fact about the build, so it sits
                        // with the version and the environment rather than under the title.
                        Text {
                            x: 18px; y: 16px; width: parent.width - 36px;
                            text: "Continuum Family"; color: ink-muted; font-size: 9.5px; letter-spacing: 1px;
                            horizontal-alignment: root.is-rtl ? left : right;
                        }
                        Text { x: 18px; y: 34px; width: parent.width - 36px; text: root.lang == "en" ? "Version" : "النسخة"; color: ink-dim; font-size: 9.5px; horizontal-alignment: root.is-rtl ? right : left; }
                        Text { x: 18px; y: 47px; width: parent.width - 36px; text: root.about-version; color: ink-strong; font-size: 12px; horizontal-alignment: root.is-rtl ? right : left; }
                        Text { x: 18px; y: 70px; width: parent.width - 36px; text: root.lang == "en" ? "Environment" : "البيئة"; color: ink-dim; font-size: 9.5px; horizontal-alignment: root.is-rtl ? right : left; }
                        Text { x: 18px; y: 83px; width: parent.width - 36px; text: root.about-env; color: ink-strong; font-size: 12px; horizontal-alignment: root.is-rtl ? right : left; overflow: elide; }
                        // The publication date, and only when the payload carries one. The
                        // label says what the value is: this is the day the build was published,
                        // stamped by the build, not the timestamp of the file a copy left behind.
                        if root.about-has-built : Text {
                            x: 18px; y: 106px; width: parent.width - 36px;
                            text: root.lang == "en" ? "Published" : "تاريخ النشر";
                            color: ink-dim; font-size: 9.5px;
                            horizontal-alignment: root.is-rtl ? right : left;
                        }
                        if root.about-has-built : Text {
                            x: 18px; y: 119px; width: parent.width - 36px; text: root.about-built;
                            color: ink-strong; font-size: 12px;
                            horizontal-alignment: root.is-rtl ? right : left;
                        }
                        // The kernel's name and version are not shown: Amr asked for the words
                        // "المحرّك الهندسي" to go, and a version number with no label above it is
                        // a number nobody can read. The source button stays - the library's
                        // licence wants its source reachable from the thing that ships, not only
                        // in a commit message - and it says what it is on its own face.
                        if root.about-has-kernel : Rectangle {
                            x: root.is-rtl ? 18px : parent.width - 18px - 78px; y: 145px;
                            width: 78px; height: 24px; border-radius: 12px;
                            background: kernel-area.pressed ? fill-strong : (kernel-area.has-hover ? fill-hover : fill-rest);
                            border-width: 1px; border-color: kernel-area.has-hover ? edge-hover : hairline-strong;
                            animate background { duration: 120ms; }
                            Text {
                                width: parent.width; height: parent.height;
                                vertical-alignment: center; horizontal-alignment: center;
                                text: root.lang == "en" ? "Source" : "المصدر"; color: ink-strong; font-size: 10px;
                            }
                            kernel-area := TouchArea { clicked => { root.open_link("https://github.com/wrong-nebula/sculta"); } }
                        }
                    }
                }

                // The gap the stretch band used to make: the foot follows the panels at the
                // same distance the panels follow the hero, instead of being pinned to the
                // bottom edge with a hole above it.
                Rectangle { height: 34px; }

                Rectangle { vertical-stretch: 1; }
                // ---- the foot: one strip, the panels' width, one centred line ----
                // It used to span the whole column for a single short line, with the update
                // control hanging under it as a second, smaller foot. At the panels' width
                // its edges line up with the two cards above it, and the control sits inside
                // the same band at the trailing end, so the page closes on the grid it
                // opened with.
                Rectangle {
                    x: (parent.width - 936px) / 2;
                    width: 936px; height: 44px;
                    border-radius: 12px;
                    background: panel; border-width: 1px; border-color: hairline;
                    Text {
                        width: parent.width; height: parent.height;
                        vertical-alignment: center; horizontal-alignment: center;
                        text: root.lang == "en" ? "One window. One workspace." : "شباك واحد، ومساحة عمل واحدة.";
                        color: ink-caption; font-size: 11px;
                    }
                    // The update control, quiet, at the trailing end of the same strip.
                    Rectangle {
                        x: root.is-rtl ? 8px : parent.width - 8px - 180px; y: 8px;
                        width: 180px; height: 28px; border-radius: 9px;
                        background: touch.pressed ? fill-strong : (touch.has-hover ? fill-hover : control-face);
                        border-width: 1px; border-color: touch.has-hover ? edge-hover : hairline-strong;
                        animate background { duration: 120ms; }
                        Text {
                            width: parent.width; height: parent.height; vertical-alignment: center;
                            text: root.lang == "en" ? "Check for updates" : "التحقق من التحديث";
                            color: ink-strong; font-size: 11px; horizontal-alignment: center;
                        }
                        touch := TouchArea { clicked => { root.about_update(); } }
                    }
                }
                if root.about-note != "" : Text {
                    width: parent.width;
                    text: root.about-note; color: ink-dim; font-size: 11px;
                    horizontal-alignment: center; wrap: word-wrap;
                }
            }
        }

        // ---- النواة: the model page. One model, two views, one toolbar, and the
        // record, the history and the details in the same place.
        if root.screen == 2 : FocusScope {
            x: 0; y: 0; width: parent.width; height: parent.height;
            init => { self.focus(); root.core_enter(); }

            // The head: the two icon tabs at the reading end, the sync stamp, the name.
            Rectangle {
                x: !root.is-rtl ? root.col-x : root.col-x + root.col-w - 26px;
                y: 16px; width: 26px; height: 26px; border-radius: 8px;
                background: root.core-profile ? #ffffff24 : transparent;
                // profile: three stacked layers, the record's own mark
                Rectangle { x: 7px; y: 8px; width: 12px; height: 2px; background: root.core-profile ? #ffffffff : #ffffffa6; }
                Rectangle { x: 5px; y: 12px; width: 16px; height: 2px; background: root.core-profile ? #ffffffff : #ffffffa6; }
                Rectangle { x: 7px; y: 16px; width: 12px; height: 2px; background: root.core-profile ? #ffffffff : #ffffffa6; }
                TouchArea { clicked => { root.core_flag("profile"); } }
            }
            Rectangle {
                x: !root.is-rtl ? root.col-x + 30px : root.col-x + root.col-w - 56px;
                y: 16px; width: 26px; height: 26px; border-radius: 8px;
                background: root.core-clock ? #ffffff24 : transparent;
                // the clock: a ring and a hand
                Rectangle { x: 6px; y: 6px; width: 14px; height: 14px; border-radius: 7px; border-width: 1.4px; border-color: root.core-clock ? #ffffffff : #ffffffa6; background: transparent; }
                Rectangle { x: 12.4px; y: 9px; width: 1.4px; height: 5px; background: root.core-clock ? #ffffffff : #ffffffa6; }
                TouchArea { clicked => { root.core_flag("clock"); } }
            }
            Text {
                x: !root.is-rtl ? root.col-x + 62px : root.col-x;
                y: 22px; width: 180px;
                text: (root.lang == "en" ? "last sync  " : "آخر مزامنة  ") + (root.core-sync == "" ? "—" : root.core-sync);
                color: root.dim; font-size: 10.5px; horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
            }
            Text {
                x: root.col-x; y: 18px; width: root.col-w - 250px;
                text: root.core-name; color: root.ink; font-size: 13px;
                horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
            }
            Text {
                x: root.col-x; y: 38px; width: root.col-w;
                text: root.core-demo
                    ? (root.lang == "en" ? "demo project · demonstration data, not from an engine and not a measurement" : "مشروع تجريبي · بيانات للعرض، مش من محرك ومش قياس")
                    : root.core-status;
                color: root.core-demo ? #e9c46aff : root.dim; font-size: 10.5px;
                horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
            }

            // The capsule: 3D and 2D, and beside it in the plan the one control that
            // opens the extra layers. Detail is hidden until it is asked for.
            //
            // It is hidden on the clock and the profile, which replace the drawing rather
            // than sit beside it: a toggle that switches a view that is not on screen is a
            // control that does nothing, and on those two tabs it sat alone in the middle
            // of the header as an orphan. The header reserves nothing for it there.
            if !root.core-profile && !root.core-clock : Rectangle {
                x: root.col-x + (root.col-w - 92px) / 2; y: 58px; width: 92px; height: 32px;
                border-radius: 16px; background: #ffffff0b; border-width: 1px; border-color: #ffffff12;
                Rectangle {
                    x: root.core-3d ? 3px : 45px; y: 3px; width: 42px; height: 26px;
                    border-radius: 13px; background: #ffffff24;
                }
                Text {
                    x: 3px; y: 3px; width: 42px; height: 26px; vertical-alignment: center;
                    text: "3D"; color: root.core-3d ? #ffffffff : #ffffff9e; font-size: 11px; horizontal-alignment: center;
                }
                Text {
                    x: 47px; y: 3px; width: 42px; height: 26px; vertical-alignment: center;
                    text: "2D"; color: root.core-3d ? #ffffff9e : #ffffffff; font-size: 11px; horizontal-alignment: center;
                }
                TouchArea { x: 3px; y: 3px; width: 42px; height: 26px; clicked => { root.core_mode(true); } }
                TouchArea { x: 47px; y: 3px; width: 42px; height: 26px; clicked => { root.core_mode(false); } }
            }
            if !root.core-profile && !root.core-clock : Rectangle {
                x: root.col-x + (root.col-w - 92px) / 2 - 200px; y: 58px; width: 92px; height: 32px;
                border-radius: 10px; background: #ffffff0f; border-width: 1px; border-color: #ffffff14;
                Text {
                    x: 0; y: 0; width: 92px; height: 32px; vertical-alignment: center;
                    text: root.lang == "en" ? "open drawing" : "افتح رسمة";
                    color: #ffffffd0; font-size: 11px; horizontal-alignment: center;
                }
                TouchArea { clicked => { root.core_open_pick(); } }
            }
            if root.core-has-model && !root.core-profile && !root.core-clock : Rectangle {
                x: root.col-x + (root.col-w - 92px) / 2 - 100px; y: 58px; width: 92px; height: 32px;
                border-radius: 10px; background: #ffffff0f; border-width: 1px; border-color: #ffffff14;
                Text {
                    x: 0; y: 0; width: 92px; height: 32px; vertical-alignment: center;
                    text: root.lang == "en" ? "make solid" : "اعمل سوليد";
                    color: #ffffffd0; font-size: 11px; horizontal-alignment: center;
                }
                TouchArea { clicked => { root.core_solid_make(); } }
            }
            // The zoom, for a desktop with no trackpad: a slider on the column's trailing edge,
            // up for closer and down for further. It drives the same zoom the wheel does, so
            // the two cannot disagree, and it is drawn only on the Core page.
            // The zoom slider sits on the drawing's own edge, not the column's: with the
            // palette docked the column is wider than the canvas, and a slider left on the
            // column's edge floats in empty space with nothing it belongs to.
            if !root.core-profile && !root.core-clock : Rectangle {
                x: root.is-rtl ? root.col-x + root.col-w - 176px - 26px : root.col-x + 176px + 8px;
                y: parent.height / 2 - 80px;
                width: 18px; height: 160px;
                background: transparent;
                Rectangle {
                    x: 7px; y: 0; width: 4px; height: parent.height; border-radius: 2px;
                    background: #ffffff26;
                }
                Rectangle {
                    x: 2px; y: (1.0 - root.core-zoom) * (parent.height - 14px);
                    width: 14px; height: 14px; border-radius: 7px;
                    background: zoom-drag.pressed || zoom-drag.has-hover ? #ffffffff : #ffffffcc;
                }
                zoom-drag := TouchArea {
                    moved => {
                        root.core-zoom = min(1.0, max(0.0, 1.0 - self.mouse-y / self.height));
                        root.core_zoom_set(root.core-zoom);
                    }
                    clicked => {
                        root.core-zoom = min(1.0, max(0.0, 1.0 - self.mouse-y / self.height));
                        root.core_zoom_set(root.core-zoom);
                    }
                }
            }
            if !root.core-3d : Rectangle {
                x: root.col-x + (root.col-w - 92px) / 2 + 100px; y: 58px; width: 86px; height: 32px;
                border-radius: 10px; background: root.core-details ? #ffffff1f : transparent;
                border-width: 1px; border-color: #ffffff14;
                Text {
                    x: 0; y: 0; width: 86px; height: 32px; vertical-alignment: center;
                    text: (root.lang == "en" ? "Details " : "التفاصيل ") + (root.core-details ? "▾" : "▸");
                    color: root.core-details ? #ffffffff : #ffffff9e; font-size: 11px; horizontal-alignment: center;
                }
                TouchArea { clicked => { root.core_flag("details"); } }
            }

            // Solid or edges, where a person can see it and press it. The state is the
            // one Shift+S already flips, so the shortcut and the control cannot disagree:
            // both call the same flag. It sits at the reading edge under the model's name,
            // and it is only shown in the solid view, because in the plan it would change
            // nothing and a control that does nothing is worse than no control.
            if root.core-3d && root.core-has-model && !root.core-profile && !root.core-clock : Rectangle {
                // The reading edge, which is the right in English and the right in
                // Arabic too: the model's name sits there, and the level strip below it.
                x: root.lang == "en" ? root.col-x : root.col-x + root.col-w - 96px;
                y: 58px; width: 96px; height: 32px;
                border-radius: 10px; background: #ffffff0b; border-width: 1px; border-color: #ffffff12;
                // Which half is which follows the reading direction: solid is the left
                // segment in English and the right one in Arabic, so the word a person
                // reads first is the state the page is in.
                Rectangle {
                    x: root.core-solid == (root.lang == "en") ? 3px : 49px;
                    y: 3px; width: 44px; height: 26px;
                    border-radius: 8px; background: #ffffff24;
                }
                Text {
                    x: root.lang == "en" ? 3px : 49px; y: 3px; width: 44px; height: 26px; vertical-alignment: center;
                    text: root.lang == "en" ? "Solid" : "سوليد";
                    color: root.core-solid ? #ffffffff : #ffffff9e; font-size: 11px; horizontal-alignment: center;
                }
                Text {
                    x: root.lang == "en" ? 49px : 3px; y: 3px; width: 44px; height: 26px; vertical-alignment: center;
                    text: root.lang == "en" ? "Edges" : "حواف";
                    color: root.core-solid ? #ffffff9e : #ffffffff; font-size: 11px; horizontal-alignment: center;
                }
                TouchArea { x: root.lang == "en" ? 3px : 49px; y: 3px; width: 44px; height: 26px; clicked => { if !root.core-solid { root.core_flag("solid"); } } }
                TouchArea { x: root.lang == "en" ? 49px : 3px; y: 3px; width: 44px; height: 26px; clicked => { if root.core-solid { root.core_flag("solid"); } } }
            }

            // The levels: a chip that says which level the plan is on, and the list it opens.
            // The list used to stand over the drawing the whole time, which is a panel eating
            // the plan it is meant to serve. It is closed until it is asked for, and it opens
            // under the chip that asked for it, so nothing covers the drawing that was not
            // called. Each row keeps its eye and its own 40px, so no two rows sit on each other.
            if root.core-has-model && !root.core-profile && !root.core-clock : Rectangle {
                x: !root.is-rtl ? root.col-x : root.col-x + root.col-w - 156px;
                y: 58px; width: 156px; height: 26px; border-radius: 9px;
                background: root.level-open ? root.fill-hover : root.fill-rest;
                border-width: 1px; border-color: root.hairline;
                Text {
                    x: 10px; y: 0; width: parent.width - 34px; height: parent.height;
                    vertical-alignment: center; overflow: elide;
                    text: root.stat-level == "" ? (root.lang == "en" ? "Level" : "المستوى") : root.stat-level;
                    color: root.ink-body; font-size: 10.5px;
                    horizontal-alignment: root.is-rtl ? right : left;
                }
                Text {
                    x: parent.width - 22px; y: 0; width: 16px; height: parent.height;
                    vertical-alignment: center; horizontal-alignment: center;
                    text: root.level-open ? "▴" : "▾"; color: root.ink-muted; font-size: 9px;
                }
                TouchArea { clicked => { root.level-open = !root.level-open; } }
            }
            if root.level-open && root.core-has-model && !root.core-profile && !root.core-clock : Rectangle {
                x: !root.is-rtl ? root.col-x : root.col-x + root.col-w - 156px;
                y: 88px; width: 156px;
                height: Math.min(parent.height - 200px, 10px + root.core-levels.length * 40px);
                border-radius: 12px; background: root.pop-card;
                border-width: 1px; border-color: root.hairline;
                for lv[i] in root.core-levels : Rectangle {
                    x: 6px; y: 6px + i * 40px; width: parent.width - 12px; height: 36px;
                    border-radius: 9px; background: lv.active ? root.fill-hover : transparent;
                    Text {
                        x: 8px; y: 3px; width: parent.width - 34px;
                        text: lv.name; color: lv.active ? root.ink : root.ink-body; font-size: 11px;
                        horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                    }
                    Text {
                        x: 8px; y: 19px; width: parent.width - 34px;
                        text: lv.elev; color: root.ink-muted; font-size: 9px;
                        horizontal-alignment: root.is-rtl ? right : left;
                    }
                    // the eye: a ring with a pupil, filled when the level is on
                    Rectangle {
                        x: !root.is-rtl ? parent.width - 26px : 10px; y: 13px; width: 12px; height: 8px;
                        border-radius: 6px; border-width: 1.2px;
                        border-color: lv.on ? root.ink-body : root.ink-muted;
                        background: lv.on ? root.fill-hover : transparent;
                        TouchArea { clicked => { root.core_eye(i); } }
                    }
                    Rectangle {
                        x: !root.is-rtl ? 0 : parent.width - 2px; y: 8px; width: 2px; height: 20px;
                        border-radius: 1px; background: lv.active ? root.accent : transparent;
                    }
                    TouchArea { clicked => { root.core_level(i); } }
                }
            }

            // ---- سطر الأوامر: the line AutoCAD keeps. In form B it is a fixed bar under the
            // drawing; in form A it floats over the drawing above the status bar. What is
            // typed is what runs, and what ran is said beside it.
            if !root.core-profile && !root.core-clock : Rectangle {
                x: root.bar-fixed ? root.col-x : (root.is-rtl ? root.col-x + 10px : root.col-x + 186px);
                y: root.bar-fixed ? parent.height - 90px : parent.height - 126px;
                width: root.bar-fixed ? root.col-w : Math.min(root.col-w - 200px, 560px);
                height: 26px;
                border-radius: 13px;
                background: root.pop-card;
                border-width: 1px;
                border-color: root.hairline;
                Text {
                    x: 12px; y: 0; width: parent.width - 24px; height: parent.height;
                    vertical-alignment: center;
                    text: root.cmd-buf == "" ? (root.lang == "en" ? "type a command" : "اكتب أمر") : "> " + root.cmd-buf;
                    color: root.cmd-buf == "" ? root.ink-muted : root.ink;
                    font-size: 11px;
                    horizontal-alignment: root.is-rtl ? right : left;
                    overflow: elide;
                }
            }
            if !root.core-profile && !root.core-clock && root.cmd-note != "" : Text {
                x: root.bar-fixed ? root.col-x : (root.is-rtl ? root.col-x + 10px : root.col-x + 186px);
                y: root.bar-fixed ? parent.height - 112px : parent.height - 148px;
                width: Math.min(root.col-w - 40px, 620px);
                text: root.cmd-note;
                color: root.ink-dim; font-size: 10px;
                horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
            }

            // ---- الشريط السفلي: the level, the sheet, the scale, the unit, the four aids,
            // the zoom and the coordinates. Each aid is a real state in core/tools.rs, and
            // the four are AutoCAD's F3/F8/F9/F10 modes.
            if !root.core-profile && !root.core-clock : Rectangle {
                x: root.col-x; y: parent.height - 60px; width: root.col-w; height: 20px;
                background: transparent;
                Text {
                    x: 2px; y: 0; width: 96px; height: parent.height; vertical-alignment: center;
                    text: root.stat-level; color: root.ink-dim; font-size: 9.5px;
                    horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                }
                Text {
                    x: 100px; y: 0; width: 118px; height: parent.height; vertical-alignment: center;
                    text: root.stat-sheet; color: root.ink-dim; font-size: 9.5px;
                    horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                }
                Text {
                    x: 220px; y: 0; width: 64px; height: parent.height; vertical-alignment: center;
                    text: root.stat-scale; color: root.ink-dim; font-size: 9.5px;
                    horizontal-alignment: root.is-rtl ? right : left;
                }
                Text {
                    x: 286px; y: 0; width: 54px; height: parent.height; vertical-alignment: center;
                    text: root.stat-units; color: root.ink-dim; font-size: 9.5px;
                    horizontal-alignment: root.is-rtl ? right : left;
                }
                Text {
                    x: 344px; y: 0; width: 22px; height: parent.height; vertical-alignment: center;
                    text: "F3"; color: root.aid-osnap ? root.accent : root.ink-muted; font-size: 9.5px;
                    horizontal-alignment: center;
                    TouchArea { clicked => { root.core_aid(0); } }
                }
                Text {
                    x: 368px; y: 0; width: 22px; height: parent.height; vertical-alignment: center;
                    text: "F8"; color: root.aid-ortho ? root.accent : root.ink-muted; font-size: 9.5px;
                    horizontal-alignment: center;
                    TouchArea { clicked => { root.core_aid(1); } }
                }
                Text {
                    x: 392px; y: 0; width: 22px; height: parent.height; vertical-alignment: center;
                    text: "F9"; color: root.aid-grid ? root.accent : root.ink-muted; font-size: 9.5px;
                    horizontal-alignment: center;
                    TouchArea { clicked => { root.core_aid(2); } }
                }
                Text {
                    x: 416px; y: 0; width: 22px; height: parent.height; vertical-alignment: center;
                    text: "F10"; color: root.aid-polar ? root.accent : root.ink-muted; font-size: 9.5px;
                    horizontal-alignment: center;
                    TouchArea { clicked => { root.core_aid(3); } }
                }
                Text {
                    x: 444px; y: 0; width: 56px; height: parent.height; vertical-alignment: center;
                    text: root.stat-zoom; color: root.ink-dim; font-size: 9.5px;
                    horizontal-alignment: root.is-rtl ? right : left;
                }
                Text {
                    x: 506px; y: 0; width: parent.width - 510px; height: parent.height; vertical-alignment: center;
                    text: root.stat-coords; color: root.ink-muted; font-size: 9.5px;
                    horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                }
            }

            // The sheets the file states, in one line: the page draws one at a time, and a
            // press on the line walks to the next. One text node, not six: the compiler has
            // one gigabyte of memory here and a row of elements it generates for each one.
            if root.core-has-model && !root.core-profile && !root.core-clock && root.core-sheet-line != "" : Rectangle {
                x: !root.is-rtl ? root.col-x + 176px : root.col-x;
                y: parent.height - 34px; width: root.col-w - 176px; height: 26px;
                background: root.fill-rest; border-radius: 8px;
                border-width: 1px; border-color: root.hairline;
                Text {
                    x: 10px; width: parent.width - 20px; height: parent.height;
                    vertical-alignment: center; horizontal-alignment: left;
                    text: root.core-sheet-line; color: root.ink-body; font-size: 10px;
                    overflow: elide;
                }
                TouchArea { clicked => { root.core_sheet(-1); } }
            }
            // The drawing: the buffer the rasteriser filled, at the size it was given.
            if root.core-has-model && !root.core-profile && !root.core-clock : Rectangle {
                x: !root.is-rtl ? root.col-x + 176px : root.col-x;
                y: 100px; width: root.col-w - 176px; height: parent.height - 124px;
                background: transparent;
                changed width => { root.core_size(self.width / 1px, self.height / 1px); }
                changed height => { root.core_size(self.width / 1px, self.height / 1px); }
                Image {
                    x: 0; y: 0; width: parent.width; height: parent.height;
                    source: root.core-img; image-fit: fill;
                }
                for lab in root.core-labels : Text {
                    // The box follows the text: a fixed width cut a room's name, and a
                    // bigger constant would cut the next longer name the same way.
                    x: lab.x * 1px - (lab.w / 2) * 1px;
                    y: lab.y * 1px - 8px;
                    // The box is wider than the words it holds: a box the width of the words
                    // elided them - RETRACTABLE SEATING came out RETRACTABLE... - and nothing
                    // the file says is ever shortened. Too small to read is a reason to zoom,
                    // never a reason to cut.
                    width: (lab.w * 2.6) * 1px;
                    text: lab.text; color: #f2f4f8cc; font-size: 10px; horizontal-alignment: center; overflow: clip;
                }
                TouchArea {
                    x: 0; y: 0; width: parent.width; height: parent.height;
                    pointer-event(e) => {
                        if (e.kind == PointerEventKind.down) {
                            root.core_pointer(self.pressed-x / 1px, self.pressed-y / 1px, 1, e.button == PointerEventButton.middle ? 2 : 1);
                        }
                        if (e.kind == PointerEventKind.move) {
                            root.core_pointer(self.mouse-x / 1px, self.mouse-y / 1px, 2, e.button == PointerEventButton.middle ? 2 : 1);
                        }
                        if (e.kind == PointerEventKind.up) {
                            root.core_pointer(self.mouse-x / 1px, self.mouse-y / 1px, 3, 0);
                        }
                    }
                    double-clicked => { root.core_double(self.mouse-x / 1px, self.mouse-y / 1px); }
                    scroll-event(e) => {
                        root.core_wheel(e.delta-y / 1px, e.modifiers.control, self.mouse-x / 1px, self.mouse-y / 1px);
                        return EventResult.accept;
                    }
                }
            }

            // What a frame costs, on the page, with the details layer: milliseconds, the
            // rate those imply, and the sample factor the frame was drawn at. The number's
            // home is core-frame-log.txt beside the journal, because that is the copy that
            // gets sent back; this is only the glance.
            if root.core-details && root.core-perf != "" && !root.core-profile && !root.core-clock : Text {
                x: root.lang == "en" ? root.col-x + 8px : root.col-x + root.col-w - 200px;
                y: parent.height - 26px; width: 192px; height: 14px;
                text: root.core-perf; color: #ffffff6b; font-size: 9.5px;
                horizontal-alignment: root.lang == "en" ? left : right;
            }

            // A refusal is drawn as a refusal: the reason in Arabic, and the engine's own
            // words under it, because the engine's message is the fact and the sentence is
            // only the reading of it. Never an empty model in place of a reason.
            if root.core-note != "" : Rectangle {
                x: root.lang == "en" ? root.col-x : root.col-x + root.col-w - 392px;
                y: parent.height - 104px; width: 392px; height: root.core-note-detail == "" ? 56px : 78px;
                border-radius: 12px; background: #0c1117d9; border-width: 0px;
                Text {
                    x: 12px; y: 8px; width: parent.width - 24px; height: 34px;
                    text: root.core-note; color: #dfe7efd9; font-size: 11px; wrap: word-wrap;
                    horizontal-alignment: root.lang == "en" ? left : right;
                }
                // The press area is declared last so it sits on top of the words it belongs to:
                // in this tree z-order is declaration order, and a press on the sentence is
                // what walks the boxes the drawing has.
                TouchArea {
                    clicked => { root.core_fit_toggle(); }
                }
                if root.core-note-detail != "" : Text {
                    x: 12px; y: 44px; width: parent.width - 24px; height: 28px;
                    text: root.core-note-detail; color: #ffffff59; font-size: 9.5px; wrap: word-wrap;
                    horizontal-alignment: root.lang == "en" ? left : right;
                }
            }

            // The dimensions table: what the model actually measures, for the level the
            // plan is drawn at. It is part of the details layer, so it appears with it.
            if root.core-has-model && root.core-details && !root.core-3d && !root.core-profile && !root.core-clock : Rectangle {
                x: root.col-x; y: parent.height - 176px; width: 392px; height: 152px;
                border-radius: 12px; background: #101520f2; border-width: 1px; border-color: #ffffff24;
                Text {
                    x: 10px; y: 6px; width: parent.width - 20px;
                    text: root.lang == "en" ? "dimensions · measured from the geometry" : "جدول الأبعاد · مقاسة من الرسم";
                    color: #ffffffb0; font-size: 10px; horizontal-alignment: root.lang == "en" ? left : right;
                }
                ScrollView {
                    x: 8px; y: 24px; width: parent.width - 16px; height: parent.height - 32px;
                    VerticalLayout {
                        spacing: 1px; alignment: start;
                        for row in root.core-dim-rows : Rectangle {
                            height: 22px;
                            Text {
                                x: 4px; y: 0; width: parent.width - 8px; height: 22px; vertical-alignment: center;
                                text: row.a + "   " + row.b + (row.c == "" ? "" : "   " + row.c);
                                color: #ffffffcc; font-size: 10px;
                                horizontal-alignment: root.lang == "en" ? left : right; overflow: elide;
                            }
                        }
                        if root.core-dim-rows.length == 0 : Text {
                            text: root.lang == "en" ? "nothing measured on this level" : "مفيش مقاسات على المستوى ده";
                            color: #ffffff7d; font-size: 10.5px; horizontal-alignment: center;
                        }
                    }
                }
            }

            // The record: every element by level, its number, its kind and its type.
            if root.core-has-model && root.core-profile : Rectangle {
                x: root.col-x; y: 100px; width: root.col-w; height: parent.height - 124px;
                border-radius: 14px; background: rail; border-width: 1px; border-color: #ffffff1f;
                ScrollView {
                    x: 8px; y: 8px; width: parent.width - 16px; height: parent.height - 16px;
                    VerticalLayout {
                        spacing: 2px; alignment: start;
                        for row[i] in root.core-rows : Rectangle {
                            height: row.head ? 30px : 26px;
                            border-radius: 8px;
                            background: row.head ? #ffffff0b : transparent;
                            Rectangle {
                                x: !root.is-rtl ? 8px : parent.width - 16px; y: 9px;
                                width: 8px; height: 8px; border-radius: 2px;
                                background: row.color;
                            }
                            Text {
                                x: 22px; y: 0; width: parent.width - 130px; height: parent.height; vertical-alignment: center;
                                text: row.head ? row.a + "   " + row.b : row.a + "   " + row.b;
                                color: row.head ? #ffffffff : #ffffffd0; font-size: row.head ? 11.5px : 11px;
                                horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                            }
                            Text {
                                x: root.is-rtl ? parent.width - 104px : 22px; y: 0; width: 82px; height: parent.height; vertical-alignment: center;
                                text: row.head ? row.c : row.c;
                                color: #ffffff7d; font-size: 9.5px;
                                horizontal-alignment: root.lang == "en" ? right : left; overflow: elide;
                            }
                            if !row.head : TouchArea { clicked => { root.core_row_pick(i); } }
                        }
                    }
                }
            }

            // The one thing a person must be able to do with what the reader could not
            // name: say what it is, once, and have it apply from then on.
            if root.core-profile && root.core-def-key != "" : Rectangle {
                x: root.col-x; y: parent.height - 132px; width: root.col-w; height: 112px;
                border-radius: 12px; background: #101520f2; border-width: 1px; border-color: #ffffff24;
                Text {
                    x: 12px; y: 8px; width: parent.width - 24px;
                    text: (root.lang == "en" ? "what is  " : "إيه هو  ") + root.core-def-key;
                    color: #ffffffb0; font-size: 10.5px; horizontal-alignment: root.lang == "en" ? left : right; overflow: elide;
                }
                Rectangle {
                    x: 12px; y: 28px; width: parent.width - 24px; height: 30px; border-radius: 8px;
                    background: #ffffff0f; border-width: 1px; border-color: #ffffff1f;
                    TextInput {
                        x: 8px; y: 4px; width: parent.width - 16px; height: 22px;
                        text: root.core-def-term; font-size: 12px;
                        color: #ffffffff; single-line: true;
                        edited => { root.core_term_set(self.text); }
                    }
                }
                for chip[i] in root.core-kind-chips : Rectangle {
                    x: 12px + i * 74px; y: 64px; width: 68px; height: 22px; border-radius: 6px;
                    background: root.core-def-kind == chip.code ? #4f8ef7ff : #ffffff0f;
                    Text {
                        x: 0; y: 0; width: 68px; height: 22px; vertical-alignment: center;
                        text: chip.label; color: root.core-def-kind == chip.code ? #ffffffff : #ffffffb0; font-size: 10px; horizontal-alignment: center;
                    }
                    TouchArea { clicked => { root.core_kind_set(chip.code); } }
                }
                Rectangle {
                    x: parent.width - 78px; y: 64px; width: 66px; height: 22px; border-radius: 6px;
                    background: #ffffff1f;
                    Text { x: 0; y: 0; width: 66px; height: 22px; vertical-alignment: center;
                        text: root.lang == "en" ? "save" : "احفظ"; color: #ffffffff; font-size: 10.5px; horizontal-alignment: center; }
                    TouchArea { clicked => { root.core_def_save(); } }
                }
            }

            // The clock: what has happened to this model, newest first.
            if root.core-has-model && root.core-clock : Rectangle {
                x: root.col-x; y: 100px; width: root.col-w; height: parent.height - 124px;
                border-radius: 14px; background: rail; border-width: 1px; border-color: #ffffff1f;
                ScrollView {
                    x: 8px; y: 8px; width: parent.width - 16px; height: parent.height - 16px;
                    VerticalLayout {
                        spacing: 2px; alignment: start;
                        for row in root.core-history : Rectangle {
                            height: 40px; border-radius: 8px;
                            Text {
                                x: 10px; y: 5px; width: parent.width - 20px;
                                text: row.a; color: #ffffffff; font-size: 11.5px;
                                horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                            }
                            Text {
                                x: 10px; y: 21px; width: parent.width - 20px;
                                text: row.b + (row.c == "" ? "" : "  ·  " + row.c); color: #ffffff7d; font-size: 9.5px;
                                horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                            }
                        }
                        if root.core-history.length == 0 : Text {
                            text: root.lang == "en" ? "nothing has happened to this model yet" : "مفيش أحداث على الموديل لسه";
                            color: #ffffff7d; font-size: 11px; horizontal-alignment: center;
                        }
                    }
                }
            }

            // The element a press landed on: its own fields, in the file's own order.
            if root.core-detail-open && !root.core-profile : Rectangle {
                x: !root.is-rtl ? root.col-x : root.col-x + root.col-w - 320px;
                y: parent.height - 190px; width: 320px; height: 166px;
                border-radius: 12px; background: #101520f2; border-width: 1px; border-color: #ffffff1f;
                ScrollView {
                    x: 10px; y: 8px; width: parent.width - 20px; height: parent.height - 16px;
                    VerticalLayout {
                        spacing: 1px; alignment: start;
                        for row in root.core-detail-rows : Rectangle {
                            height: row.head ? 26px : 22px;
                            Text {
                                x: 0; y: 0; width: parent.width; height: parent.height; vertical-alignment: center;
                                text: row.head ? row.a + "   " + row.b : row.a + "   " + row.b;
                                color: row.head ? #ffffffff : #ffffffb0; font-size: row.head ? 11.5px : 10.5px;
                                horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                            }
                        }
                    }
                }
                // the × closes the panel, and the selection with it
                Rectangle {
                    x: !root.is-rtl ? parent.width - 24px : 8px; y: 6px; width: 16px; height: 16px; border-radius: 8px;
                    background: #ffffff14;
                    Text { x: 0; y: 0; width: 16px; height: 16px; text: "×"; color: #ffffffcc; font-size: 11px; horizontal-alignment: center; vertical-alignment: center; }
                    TouchArea { clicked => { root.core_flag("clear"); } }
                }
            }

            // Drawn after the canvas, not before it: a floating panel that the drawing is
            // painted over is a panel nobody can read, and in Arabic the column starts exactly
            // where the panel sits.
            // ---- القايمة الهندسية: eleven sections, every tool with its shortcut. Form A
            // docks it inside the window, where the column has already moved over for it;
            // form B floats it over the drawing's own edge. One list, drawn once, and the
            // saved setting decides only where it sits.
            //
            // The rows are placed by arithmetic, not by a layout: every row is one ROW_H tall
            // and starts at index times ROW_H, so no row can sit on another and the list's own
            // height is the count times ROW_H. A layout here squeezed the rows into whatever
            // height the flickable offered, which cut the words in half - a list that cannot be
            // read is not a list.
            if !root.core-profile && !root.core-clock : Rectangle {
                x: root.pal-docked
                    ? root.col-x - 208px
                    : (root.is-rtl ? root.col-x + 10px : root.col-x + 186px);
                y: 96px;
                width: 208px;
                height: Math.min(parent.height - 220px, 600px);
                border-radius: 12px;
                background: root.pal-docked ? root.panel : root.pop-card;
                border-width: 1px;
                border-color: root.pal-docked ? root.hairline : root.hairline-strong;
                clip: true;
                // The list is dragged, and a list with no bar needs a mark that says it moves:
                // one dot on the trailing edge, its place taken from the flickable's own
                // scroll. No bar anywhere in the page, as the design says.
                if palcol.height > pal.height + 1px : Rectangle {
                    x: parent.width - 7px;
                    y: 6px + (pal.viewport-y / (palcol.height - pal.height)) * (parent.height - 34px);
                    width: 3px; height: 22px; border-radius: 2px;
                    background: root.ink-muted;
                }
                pal := Flickable {
                    x: 4px; y: 4px; width: parent.width - 8px; height: parent.height - 8px;
                    content-width: self.width;
                    content-height: palcol.height;
                    palcol := Rectangle {
                        width: parent.width;
                        height: root.pal-rows.length * 21px;
                        for r[i] in root.pal-rows : Rectangle {
                            y: i * 21px; width: parent.width; height: 21px;
                            background: r.head ? transparent : (rowtap.has-hover && r.ready ? root.fill-hover : transparent);
                            // The name on the reading edge, the shortcut on the other, so a
                            // long name never runs into its own key: each half elides on its own.
                            Text {
                                x: root.is-rtl ? 58px : 6px;
                                width: parent.width - 64px; height: parent.height;
                                vertical-alignment: center;
                                text: r.ar;
                                color: r.head ? root.ink-muted : (r.ready ? root.ink-body : root.ink-muted);
                                font-size: r.head ? 9.5px : 10.5px;
                                horizontal-alignment: root.is-rtl ? right : left;
                                overflow: elide;
                            }
                            if !r.head : Text {
                                x: root.is-rtl ? 6px : parent.width - 58px;
                                width: 52px; height: parent.height;
                                vertical-alignment: center;
                                text: r.key;
                                color: root.ink-muted; font-size: 9px;
                                horizontal-alignment: root.is-rtl ? left : right;
                                overflow: elide;
                            }
                            rowtap := TouchArea { clicked => { root.core_tool(r.act); } }
                        }
                    }
                }
            }

            // A drawing dropped on the page is opened by the page: the same road the
            // dialog takes, so a drop cannot arrive as a message attachment instead.
            DropArea {
                x: 0; y: 0; width: parent.width; height: parent.height;
                dropped(event) => { root.core_drop(event.data); return event.proposed-action; }
            }

            // Shift+S: solid and edges, the shortcut the frame asks for. Everything else
            // goes to core/tools.rs unchanged: one machine, so a typed alias and a palette
            // press run the same command, and a key the machine does not take is left to
            // the page rather than swallowed.
            key-pressed(event) => {
                if (event.modifiers.shift && (event.text == "S" || event.text == "s")) {
                    root.core_flag("solid");
                    return EventResult.accept;
                }
                if (root.core_key(event.text, event.modifiers.shift, event.modifiers.control)) {
                    return EventResult.accept;
                }
                return EventResult.reject;
            }
        }

        if root.screen == 6 : Rectangle {
            x: 0; y: 0; width: parent.width; height: parent.height;
            background: transparent;
            Text {
                x: root.col-x; y: 28px; width: root.col-w;
                text: root.lang == "en" ? "Log" : "السجل"; color: root.ink; font-size: 15px; horizontal-alignment: root.is-rtl ? right : left;
            }
            Text {
                x: root.col-x; y: 52px; width: root.col-w;
                text: root.log-status; color: root.dim; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left;
            }
            if root.migrate-note != "" : Text {
                x: root.col-x; y: 68px; width: root.col-w;
                text: root.migrate-note; color: root.ink; font-size: 11px;
                horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
            }
            // One control for the whole log: the text the page is holding, at once.
            Rectangle {
                x: root.col-x; y: 20px; width: 104px; height: 26px;
                border-radius: 8px; background: fill-rest;
                border-width: 1px; border-color: hairline;
                Text {
                    width: parent.width; height: parent.height; vertical-alignment: center;
                    text: root.lang == "en" ? "Copy all" : "انسخ الكل";
                    color: root.ink; font-size: 10.5px; horizontal-alignment: center;
                }
                TouchArea { clicked => { root.logs_copy(); } }
            }
            if root.log-copied != "" : Text {
                x: root.col-x; y: 52px; width: root.col-w - 120px;
                text: root.log-copied; color: root.ink; font-size: 10.5px; horizontal-alignment: left;
            }
            Rectangle {
                x: root.col-x; y: 76px; width: root.col-w; height: parent.height - 116px;
                border-radius: 14px;
                background: rail;
                border-width: 1px; border-color: hairline;
            }
            ScrollView {
                x: root.col-x + 10px; y: 88px; width: root.col-w - 20px; height: parent.height - 140px;
                VerticalLayout {
                    spacing: 4px;
                    for row in root.logs : Rectangle {
                        height: 26px;
                        width: root.col-w - 40px;
                        border-radius: 6px;
                        background: fill-rest;
                        Text {
                            x: 10px; y: 6px; width: parent.width - 20px;
                            text: row.event + "  " + row.detail;
                            color: root.dim; font-size: 11px;
                            font-family: "DejaVu Sans Mono";
                            horizontal-alignment: root.is-rtl ? right : left;
                            overflow: elide;
                        }
                    }
                }
            }
        }

        // ---- the keys: every state here is the engine's own record ----
        // ---- the keys: a list of providers, and a popup that holds everything about one ----
        //
        // He rejected this page twice. The second time was about space: a row that held a name,
        // a state sentence, a reserved slot for a fingerprint that was usually empty, and three
        // buttons, over a panel below that duplicated the popup we should have had. Now a row is
        // the provider's own mark and its name, and pressing either opens the popup. The popup
        // holds the site link, the key field, the actions, the fingerprint and the models.
        if root.screen == 4 : Rectangle {
            x: 0; y: 0; width: parent.width; height: parent.height;
            background: transparent;

            Text {
                x: root.col-x; y: 20px; width: root.col-w;
                text: root.lang == "en" ? "Keys" : "المفاتيح"; color: root.ink; font-size: 15px;
                horizontal-alignment: root.is-rtl ? right : left;
            }
            Text {
                x: root.col-x; y: 42px; width: root.col-w;
                // The reassurance only. What a card on his own screen does is not the app's to
                // tell him; that the key is stored in the engine and never comes back is a fact
                // he cannot see for himself, and it is why a write-only field is safe to use.
                text: root.lang == "en"
                    ? "The key is stored in the engine and never comes back to this screen."
                    : "المفتاح بيتخزن في المحرّك ومش بيرجع للشاشة تاني.";
                color: root.dim; font-size: 11px;
                horizontal-alignment: root.is-rtl ? right : left;
            }

            // The switch: every provider, or the ones with a stored key, with the count on the
            // second so the number is visible without pressing it. The only new control on the
            // page - the rows and the popup are unchanged by it.
            Rectangle {
                x: root.col-x; y: 68px; width: root.col-w; height: 34px; border-radius: 17px;
                background: panel; border-width: 1px; border-color: hairline;

                Rectangle {
                    x: root.is-rtl ? parent.width / 2 : 0; y: 0; width: parent.width / 2; height: parent.height; border-radius: 17px;
                    background: root.keys-saved-only ? transparent : fill-hover;
                    Text {
                        width: parent.width; height: parent.height;
                        vertical-alignment: center; horizontal-alignment: center;
                        text: root.lang == "en" ? "All providers" : "كل المزوّدين";
                        color: root.keys-saved-only ? root.dim : root.ink; font-size: 11px;
                    }
                    TouchArea { clicked => { root.keys-saved-only = false; root.keys_filter(root.key-filter); } }
                }
                Rectangle {
                    x: root.is-rtl ? 0 : parent.width / 2; y: 0; width: parent.width / 2; height: parent.height; border-radius: 17px;
                    background: root.keys-saved-only ? fill-hover : transparent;
                    // The label and the count are two elements laid out in sequence with a real
                    // gap, not one string and not two anchored to the same rect. The count sits
                    // on the leading side of the label, which in RTL is to its left.
                    HorizontalLayout {
                        alignment: center;
                        spacing: 6px;
                        Text {
                            vertical-alignment: center;
                            text: root.lang == "en" ? "Saved keys" : "المفاتيح المحفوظة";
                            color: root.keys-saved-only ? root.ink : root.dim; font-size: 11px;
                        }
                        Text {
                            vertical-alignment: center;
                            text: root.keys-saved-count;
                            color: root.keys-saved-only ? root.ink : root.dim; font-size: 10px;
                        }
                    }
                    TouchArea { clicked => { root.keys-saved-only = true; root.keys_filter(root.key-filter); } }
                }
            }

            // The search: hundreds of providers, and a person arrives knowing the one they have.
            Rectangle {
                x: root.col-x;

                // 62px was the switch's own y, so the hint drew straight over the segment's
                // label: three layers of text in one rect. The header is a sequence now -
                // title, hint, switch, search, list - with the gaps between them.
                y: 116px;
                width: root.col-w; height: 34px; border-radius: 17px;
                background: panel; border-width: 1px; border-color: hairline-strong;
                if root.key-filter == "" : Text {
                    x: 14px; y: 8px; width: parent.width - 28px;
                    text: root.lang == "en" ? "Search the providers" : "دوّر على مزوّد";
                    color: ink-muted; font-size: 12px;
                    horizontal-alignment: root.is-rtl ? right : left;
                }
                TextInput {
                    x: 14px; y: 7px; width: parent.width - 28px; height: 18px;
                    text <=> root.key-filter;
                    color: root.ink; font-size: 12px; single-line: true;
                    edited => { root.keys_filter(root.key-filter); }
                }
            }

            // The list: a grid of cards across the page width, each card the provider's mark
            // and its name and nothing else. Two rejections in a row were about space that told
            // him nothing - the first a band between a name and its controls, the second a strip
            // of names down one edge with the other half of the page empty. A grid uses the
            // width and keeps the card minimal.
            keys-list := ScrollView {
                x: root.col-x + 20px; y: 162px; width: root.col-w - 40px;
                height: parent.height - 166px;
                // The cards are placed by arithmetic, not by a grid. A grid in this toolkit
                // collapses the columns it has no children for, so a row that is not full has
                // nothing to hang off and the card lands at the box's left whatever the
                // direction - which is what a saved tab holding one provider showed. A plain
                // container with a computed x and y puts the first card on the reading edge and
                // keeps every row the same height.
                // A layout holds the grid, and the grid keeps its own arithmetic inside it.
                // Measured: a ScrollView whose child was a plain Rectangle with absolutely
                // positioned cards did not scroll at all - the wheel and a drag left it where it
                // was, with ninety providers and 1110 points of content in an 834-point viewport.
                // The popup's list, whose child is a VerticalLayout, scrolls. So the content is a
                // layout now, and the cards are positioned inside it exactly as before.
                VerticalLayout {
                    width: parent.width;
                    cards := Rectangle {
                    width: root.col-w - 40px;
                    // How many cards fit: the card is 200 and the gap 10, so the count follows
                    // the window rather than a number chosen for one screenshot.
                    property <int> ncols: max(1, floor((self.width + 10px) / 210px));
                    property <int> nrows: (root.keys.length + self.ncols - 1) / self.ncols;
                    // The container is at least as tall as the list: a scroll view centres what
                    // it holds when that is shorter than the window, which put a single saved
                    // card in the middle of the page instead of the first row.
                    height: self.nrows * 74px;
                    if root.keys.length == 0 : Text {
                        width: parent.width; y: 40px;
                        text: root.lang == "en"
                            ? "No provider here yet. Search for one above, or press one of the saved keys."
                            : "مفيش مزوّد هنا لسه. دوّر على واحد فوق، أو افتح واحد من المفاتيح المحفوظة.";
                        color: ink-dim; font-size: 11.5px; horizontal-alignment: center;
                    }
                    for row[i] in root.keys : Rectangle {
                        // The card keeps its own width instead of taking the whole column:
                        // with one saved provider the single card stretched the full page
                        // for a mark and a name. The width is the one ncols counts in.
                        width: 200px; height: 64px;
                        // In Arabic the first card is on the reading edge and a row that is not
                        // full hangs off the same edge: the slot is counted from the right.
                        x: root.is-rtl
                           ? cards.width - (Math.mod(i, cards.ncols) + 1) * 210px + 10px
                           : Math.mod(i, cards.ncols) * 210px;
                        // Division is not integer division: without the floor each card in a
                        // row sat a few pixels lower than the one before it.
                        y: Math.floor(i / cards.ncols) * 74px;
                        border-radius: 10px;
                        background: card-area.has-hover ? fill-rest : panel;
                        border-width: 1px; border-color: hairline;

                        if row.has-mark : Image {
                            x: root.is-rtl ? parent.width - 44px : 12px; y: 16px;
                            width: 32px; height: 32px;
                            source: row.mark-image;
                            image-fit: contain;
                        }
                        if !row.has-mark : Rectangle {
                            x: root.is-rtl ? parent.width - 44px : 12px; y: 16px;
                            width: 32px; height: 32px; border-radius: 16px;
                            background: row.tint.with-alpha(0.18);
                            border-width: 1px; border-color: row.tint.with-alpha(0.5);
                            Text {
                                width: parent.width; height: parent.height;
                                vertical-alignment: center; horizontal-alignment: center;
                                text: row.mark; color: row.tint; font-size: 13px; font-weight: 600;
                            }
                        }
                        Text {
                            x: root.is-rtl ? 12px : 52px;
                            y: root.keys-saved-only && row.fingerprint != "" ? 18px : 24px;
                            width: parent.width - 66px;
                            text: row.label; color: root.ink; font-size: 12px;
                            horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                        }
                        // The state and its age, on the card itself. A key that was refused,
                        // or answered three days ago, has to read that way where he looks - not
                        // in a log and not only inside the popup.
                        if row.detail != "" : Text {
                            x: root.is-rtl ? 12px : 52px; y: 40px;
                            width: parent.width - 66px;
                            text: row.detail; color: row.light == 2 ? #e08b8b : root.dim;
                            font-size: 9.5px;
                            horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                        }
                        // The saved view is the one place the card carries a second line: the
                        // masked fingerprint, so the provider, its mark and the key it holds
                        // are on one card without opening anything. The mask is the store's
                        // own: it never shows the key, only the short hash the store keeps.
                        if root.keys-saved-only && row.fingerprint != "" : Text {
                            x: root.is-rtl ? 12px : 52px; y: 38px;
                            width: parent.width - 66px;
                            text: row.fingerprint; color: root.dim; font-size: 10px;
                            horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                        }
                        // One marker for a stored key, at full strength: at 7px and half
                        // opacity the dot was there and did not read, so a person still had
                        // to open providers one by one to find where their keys are.
                        if row.has-key : Rectangle {
                            x: root.is-rtl ? 10px : parent.width - 18px; y: 10px;
                            width: 8px; height: 8px; border-radius: 4px;
                            background: row.light == 1 ? #8fd8a2 : (row.light == 2 ? #e08b8b : #d8dee8);
                        }
                        // The mark is a link, so it behaves like one: a press on it opens the
                        // provider's own page in the system's browser, the same open_link the
                        // popup's mark uses. The card body still opens the popup, so nothing is
                        // lost - but a person who presses the logo expecting the provider is no
                        // longer sent somewhere else.
                        card-area := TouchArea {
                            clicked => {
                                root.keys_pop(row.id);
                                root.keys_models_load(row.id);
                            }
                        }
                        // The mark is a link on every provider, branded or not, and it is
                        // declared after the card's own area so the press lands on it: in this
                        // tree the later element takes the press, and a link under the card was
                        // a link a person could not press. A provider with no logo used to have
                        // no link at all - the tile was a picture - so someone with no key for
                        // it had no way to reach the page that gives them one. The tile and the
                        // letter tile are the same press, in the same place.
                        if row.site != "" : Rectangle {
                            x: root.is-rtl ? parent.width - 48px : 8px; y: 12px;
                            width: 40px; height: 40px; border-radius: 8px;
                            background: mark-hit.has-hover ? #ffffff18 : transparent;
                            mark-hit := TouchArea {
                                clicked => { root.open_link(row.site); }
                            }
                        }
                    }
                }
            }
            }

            // ---- the popup: everything about one provider, over the list, not beside it ----
            if root.key-pop : Rectangle {
                x: 0; y: 0; width: parent.width; height: parent.height;
                background: scrim;
                // Outside the card: closes it. Declared BEFORE the card, so the card sits on top -
                // which the comment always claimed and the code did not do. Declared after it, this
                // invisible area covered the whole popup and every press inside the card closed it
                // instead of reaching the control: measured, a press at the tick wrote nothing and
                // the card vanished.
                TouchArea {
                    clicked => { root.key-pop = false; }
                }
                // The card. Narrow, because it holds one provider: a name, a link, a field and
                // three actions. Pressing the dimmed area outside it closes it.
                Rectangle {
                    // The card's height is the window's (below), so its y is measured from that
                    // same height: with a y worked out for a 420 card, the bottom of the card sat
                    // off the window and the list ended at an edge with no border under it.
                    x: (parent.width - 560px) / 2; y: (parent.height - self.height) / 2;
                    // 460 elided long model ids at the same point, so two different models read
                    // as one row twice. The card is wide enough for the ids a provider actually
                    // uses.
                    width: 560px;
                    // The bands are computed from what is actually there, not reserved for a
                    // value that may be absent: a fixed 420 with absolute rows left a band of
                    // nothing between the key field and the list whenever a line was missing.
                    property <length> y-fp: 76px;
                    property <length> y-field: root.key-pop-fingerprint != "" ? 116px : 76px;
                    property <length> y-act: y-field + 42px;
                    property <length> y-note: y-act + 36px;
                    property <length> y-count: root.key-status != "" ? y-note + 34px : y-act + 34px;
                    property <length> y-search: y-count + 24px;
                    property <length> y-master: y-search + 34px;
                    property <length> y-bands: y-master + 24px;
                    property <length> y-list: y-bands + 26px;
                    // As tall as its content needs, with a floor so a short list is still a
                    // card, and the window as its ceiling - past that the list scrolls inside,
                    // which is what keeps a long list from clipping without an empty panel
                    // under six models.
                    property <length> list-need: max(60px, (root.key-models.length * 28) * 1px + 8px);
                    height: min(max(y-list + list-need + 26px, 300px), parent.height - 40px);
                    border-radius: 14px;
                    background: pop-card;
                    border-width: 1px; border-color: hairline-strong;
                    // The card swallows the pointer for its whole rect. Declared first, so every
                    // control inside it is still above it: the thing that closes a popup must
                    // never be reachable through the popup.
                    card-guard := TouchArea {
                        clicked => { root.card_press(self.mouse-x / 1px, self.mouse-y / 1px); }
                    }

                    property <string> pid: root.key-sel;
                    property <bool> has-key: false;

                    // The provider's own mark, at the head, and it is the control that reaches
                    // the provider's site: that is what he asked for. The button below stays
                    // because a mark alone is not obviously pressable to everyone.
                    // The round tile, always: the logo when there is one, and the same letter
                    // tile the list card draws when there is not. Drawn only when a logo existed,
                    // a provider without one had no tile and no link inside the card at all -
                    // the only way to its page was a press on a picture that was not there.
                    Rectangle {
                        x: root.is-rtl ? parent.width - 52px : 20px; y: 14px;
                        width: 32px; height: 32px; border-radius: 16px;
                        background: root.key-pop-mark.width > 0 ? transparent : root.key-pop-tint.with-alpha(0.18);
                        border-width: root.key-pop-mark.width > 0 ? 0px : 1px;
                        border-color: root.key-pop-tint.with-alpha(0.5);
                        if root.key-pop-mark.width > 0 : Image {
                            width: parent.width; height: parent.height;
                            source: root.key-pop-mark; image-fit: contain;
                        }
                        if root.key-pop-mark.width <= 0 : Text {
                            width: parent.width; height: parent.height;
                            vertical-alignment: center; horizontal-alignment: center;
                            text: root.key-pop-mark-letter; color: root.key-pop-tint;
                            font-size: 13px; font-weight: 600;
                        }
                        mark-area := TouchArea {
                            clicked => { if (root.key-pop-site != "") { root.open_link(root.key-pop-site); } }
                        }
                    }
                    // And the link said out loud, inside the card, where he looks for it. The
                    // tile is a press nobody can see; this is the sentence that says so.
                    if root.key-pop-site != "" : Rectangle {
                        x: root.is-rtl ? 20px : 64px; y: 42px;
                        width: parent.width - 84px; height: 18px;
                        border-radius: 6px;
                        background: link-area.has-hover ? fill-hover : transparent;
                        Text {
                            width: parent.width; height: 18px; vertical-alignment: center;
                            text: root.lang == "en" ? "Open the provider's page" : "فتح صفحة المزوّد";
                            color: root.accent; font-size: 10.5px;
                            horizontal-alignment: root.is-rtl ? right : left;
                        }
                        link-area := TouchArea {
                            clicked => { root.open_link(root.key-pop-site); }
                        }
                    }
                    Text {
                        x: root.is-rtl ? 20px : 64px; y: 18px; width: parent.width - 84px;
                        text: root.key-pop-name; color: root.ink; font-size: 15px; font-weight: 600;
                        horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                    }
                    // The masked fingerprint of the stored key. No copy control: there is
                    // nothing here to copy, and the key itself never comes back.
                    if root.key-pop-fingerprint != "" : Rectangle {
                        x: 20px; y: y-fp; width: parent.width - 40px; height: 28px;
                        border-radius: 8px; background: pop-field;
                        border-width: 1px; border-color: hairline;
                        Rectangle {
                            x: root.is-rtl ? parent.width - 18px : 10px; y: 13px;
                            width: 8px; height: 8px; border-radius: 4px;
                            border-width: 1.5px; border-color: pop-line; background: transparent;
                        }
                        Rectangle {
                            x: root.is-rtl ? parent.width - 28px : 17px; y: 13px;
                            width: 7px; height: 1.5px; background: pop-line;
                        }
                        Text {
                            x: root.is-rtl ? 10px : 28px; y: 7px; width: parent.width - 38px;
                            text: root.key-pop-fingerprint; color: pop-dim; font-size: 11px;
                            letter-spacing: 0.6px;
                            horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                        }
                    }
                    // The key field.
                    Rectangle {
                        x: 20px; y: y-field; width: parent.width - 40px; height: 34px;
                        border-radius: 10px; background: pop-sunken;
                        border-width: 1px; border-color: hairline-strong;
                        if root.key-draft == "" : Text {
                            x: 12px; y: 9px; width: parent.width - 24px;
                            text: root.lang == "en" ? "paste the provider's key here" : "حط مفتاح المزوّد هنا";
                            color: pop-faint; font-size: 11.5px;
                            horizontal-alignment: root.is-rtl ? right : left;
                        }
                        TextInput {
                            x: 12px; y: 8px; width: parent.width - 40px; height: 18px;
                            text <=> root.key-draft;
                            input-type: password;
                            color: root.ink; font-size: 12px; single-line: true;
                            accepted => { root.keys_save(root.key-sel, root.key-draft); }
                        }
                        // Verified or not, on the field it describes: a dot, not a sentence.
                        if root.key-pop-has-key : Rectangle {
                            x: root.is-rtl ? 14px : parent.width - 24px; y: 14px;
                            width: 7px; height: 7px; border-radius: 4px;
                            background: root.key-pop-verified ? #8fd8a2 : pop-muted;
                        }
                    }
                    // The actions: check, save, delete. Delete only where there is something to
                    // delete.
                    // One primary action: save when there is nothing stored, verify when there
                    // is. Two equal buttons made the person choose a verb before they had a key.
                    Rectangle {
                        x: root.is-rtl ? parent.width - 102px : 20px;
                        y: y-act; width: 82px; height: 28px; border-radius: 14px;
                        background: pri-area.pressed ? fill-strong : (pri-area.has-hover ? fill-hover : pop-button);
                        border-width: 1px; border-color: pri-area.has-hover ? pop-button-line-hover : pop-button-line;
                        Text {
                            width: parent.width; height: parent.height;
                            vertical-alignment: center; horizontal-alignment: center;
                            text: root.key-pop-has-key
                                ? (root.lang == "en" ? "Verify" : "تحقق")
                                : (root.lang == "en" ? "Save" : "احفظ");
                            color: root.ink; font-size: 10.5px;
                        }
                        pri-area := TouchArea {
                            clicked => {
                                if (root.key-pop-has-key && root.key-draft == "") {
                                    root.keys_check(root.key-sel);
                                } else {
                                    root.keys_save(root.key-sel, root.key-draft);
                                }
                            }
                        }
                    }
                    if root.key-pop-has-key : Rectangle {
                        x: root.is-rtl ? parent.width - 182px : 110px;
                        y: y-act; width: 72px; height: 28px; border-radius: 14px;
                        background: dls-area.pressed ? #e08b8b2e : (dls-area.has-hover ? #e08b8b1f : pop-field);
                        border-width: 1px; border-color: dls-area.has-hover ? #e08b8b80 : hairline;
                        Text {
                            width: parent.width; height: parent.height;
                            vertical-alignment: center; horizontal-alignment: center;
                            text: root.lang == "en" ? "Delete" : "احذف"; color: #e0a0a0; font-size: 10.5px;
                        }
                        dls-area := TouchArea { clicked => { root.key-pop-confirm-del = true; } }
                    }
                    // The engine's own last words, and only when it said something: a stored
                    // key that has never been checked is shown by its fingerprint, not by a
                    // sentence underneath it.
                    if root.key-status != "" : Text {
                        x: 20px; y: y-note; width: parent.width - 40px; height: 30px;
                        text: root.key-status; color: root.dim; font-size: 10.5px;
                        horizontal-alignment: root.is-rtl ? right : left;
                        vertical-alignment: top; wrap: word-wrap;
                    }
                    // Deleting asks once, here, naming the provider and saying it is permanent -
                    // not a dialog on top of a dialog.
                    if root.key-pop-confirm-del : Rectangle {
                        x: 20px; y: y-note; width: parent.width - 40px; height: 34px; border-radius: 10px;
                        background: #e08b8b1f; border-width: 1px; border-color: #e08b8b80;
                        Text {
                            x: 10px; y: 9px; width: parent.width - 140px;
                            text: (root.lang == "en" ? "Delete the key for " : "حذف مفتاح ")
                                  + root.key-pop-name + (root.lang == "en" ? " for good?" : " نهائي؟");
                            color: #e0a0a0; font-size: 10.5px;
                            horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                        }
                        Rectangle {
                            x: root.is-rtl ? 10px : parent.width - 126px; y: 4px;
                            width: 56px; height: 26px; border-radius: 13px;
                            background: #e08b8b33;
                            Text {
                                width: parent.width; height: parent.height;
                                vertical-alignment: center; horizontal-alignment: center;
                                text: root.lang == "en" ? "Delete" : "امسح"; color: #ffb3b3; font-size: 10.5px;
                            }
                            yes-area := TouchArea {
                                clicked => { root.key-pop-confirm-del = false; root.keys_delete(root.key-sel); }
                            }
                        }
                        Rectangle {
                            x: root.is-rtl ? 74px : parent.width - 62px; y: 4px;
                            width: 56px; height: 26px; border-radius: 13px;
                            background: #ffffff10;
                            Text {
                                width: parent.width; height: parent.height;
                                vertical-alignment: center; horizontal-alignment: center;
                                text: root.lang == "en" ? "Keep" : "سيب"; color: root.ink; font-size: 10.5px;
                            }
                            no-area := TouchArea { clicked => { root.key-pop-confirm-del = false; } }
                        }
                    }
                    // The models this provider lists, where a list exists. A provider with a
                    // count and no list says so rather than opening onto nothing.
                    // The count and the master tick, in one line: the count is doing work here
                    // rather than sitting in a row of its own.
                    if root.key-models-status != "" : Text {
                        x: 20px; y: y-count; width: parent.width - 40px;
                        text: root.key-models-status; color: root.dim; font-size: 10.5px;
                        horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                    }
                    // A search over the models, because 1,463 rows with no way in is a wall.
                    Rectangle {
                        x: 20px; y: y-search; width: parent.width - 40px; height: 28px; border-radius: 8px;
                        background: pop-sunken; border-width: 1px; border-color: hairline-strong;
                        if root.key-model-filter == "" : Text {
                            x: 10px; y: 6px; width: parent.width - 20px;
                            text: root.lang == "en" ? "search the models" : "دوّر في الموديلات";
                            color: pop-faint; font-size: 10.5px;
                            horizontal-alignment: root.is-rtl ? right : left;
                        }
                        TextInput {
                            x: 10px; y: 5px; width: parent.width - 20px; height: 18px;
                            text <=> root.key-model-filter;
                            color: root.ink; font-size: 11px; single-line: true;
                            edited => { root.keys_models_filter(root.key-model-filter); }
                        }
                    }
                    // One master control over the list: everything on, or everything off, and
                    // the count beside it so the state of the whole list is one glance.
                    Rectangle {
                        x: 20px; y: y-master; width: parent.width - 40px; height: 20px;
                        background: transparent;
                        Rectangle {
                            x: root.is-rtl ? parent.width - 14px : 0px; y: 3px;
                            width: 14px; height: 14px; border-radius: 4px;
                            background: root.key-all-ticked ? accent : transparent;
                            border-width: 1px;
                            border-color: root.key-all-ticked ? accent : hairline-strong;
                            if root.key-all-ticked : Glyph {
                                x: 2px; y: 1px; width: 10px; height: 12px;
                                kind: 4; tint: #0b0f15;
                            }
                            all-tick := TouchArea { clicked => { root.key_tick_all(!root.key-all-ticked); } }
                        }
                        Text {
                            x: root.is-rtl ? 0px : 22px; y: 0;
                            width: parent.width - 22px; height: 20px;
                            vertical-alignment: center;
                            text: root.lang == "en" ? "All the models" : "كل الموديلات";
                            color: root.ink; font-size: 10.5px;
                            horizontal-alignment: root.is-rtl ? right : left;
                        }
                        Text {
                            x: root.is-rtl ? 0px : parent.width - 150px; y: 0;
                            width: 150px; height: 20px;
                            vertical-alignment: center;
                            text: root.key-ticked-note; color: root.dim; font-size: 10px;
                            horizontal-alignment: root.is-rtl ? left : right;
                        }
                    }
                    // The size bands. Each axis names its own quantity and its own buckets, and
                    // a model that states no size sits in its own bucket rather than in a band
                    // guessed from its name.
                    Rectangle {
                        x: 20px; y: y-bands; width: parent.width - 40px; height: 22px;
                        background: transparent;
                        property <[string]> bands: root.key-size-axis == "gb"
                            ? (root.lang == "en"
                                ? ["All", "under 1 GB", "1-3 GB", "3-6 GB", "over 6 GB"]
                                : ["الكل", "أقل من 1 جيجا", "1-3 جيجا", "3-6 جيجا", "أكبر من 6"])
                            : (root.lang == "en"
                                ? ["All", "up to 7B", "8-30B", "over 30B", root.key-unknown]
                                : ["الكل", "حتى 7B", "8-30B", "أكبر من 30B", root.key-unknown]);
                        for lab[i] in bands : Rectangle {
                            x: root.is-rtl ? parent.width - 96px - i * 100px : i * 100px;
                            y: 0; width: 96px; height: 22px; border-radius: 11px;
                            background: (i == 0 ? root.key-band == -1 : root.key-band == i - 1)
                                ? fill-strong : transparent;
                            border-width: 1px;
                            border-color: (i == 0 ? root.key-band == -1 : root.key-band == i - 1)
                                ? accent : hairline-strong;
                            Text {
                                width: parent.width; height: parent.height;
                                vertical-alignment: center; horizontal-alignment: center;
                                text: lab; color: root.ink; font-size: 9.5px; overflow: elide;
                            }
                            chip := TouchArea { clicked => { root.keys_band(i == 0 ? -1 : i - 1); } }
                        }
                    }
                    if root.key-shown-note != "" : Text {
                        x: 20px; y: parent.height - 20px; width: parent.width - 40px; height: 14px;
                        text: root.key-shown-note; color: root.dim; font-size: 9.5px;
                        horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                    }
                    ScrollView {
                        x: 20px; y: y-list; width: parent.width - 40px; height: parent.height - y-list - 26px;
                        VerticalLayout {
                            spacing: 2px;
                            width: parent.width;
                            for m in root.key-models : Rectangle {
                                height: 26px; width: parent.width;
                                border-radius: 6px;
                                background: mrow.has-hover ? #ffffff12 : transparent;
                                // The pick area is declared first, so the tick sits on top of it:
                                // the other way round the row swallowed the tick and the model
                                // was chosen instead of offered, which is what two clicks proved.
                                mrow := TouchArea {
                                    x: 0px; y: 0px; width: parent.width - 60px; height: parent.height;
                                    clicked => { root.key-pick-model(m.label, m.provider, m.model, m.base); }
                                }
                                Text {
                                    // 66 points short of the row: 60 for the tick's own area and
                                    // 6 for the gap, in both directions.
                                    x: 6px; y: 5px; width: parent.width - 66px;
                                    text: m.label; color: root.ink; font-size: 11px;
                                    horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                                }
                                // The tick is the offer: ticked models are what the chat and the
                                // arena list. Pressing it does not choose the model, and pressing
                                // the name does not tick it - the two are separate on purpose.
                                // The mark is 14px; the thing you press is 24, centred on it, so
                                // a press aimed by eye lands on the control rather than beside it.
                                Rectangle {
                                    // The whole trailing end of the row is the control: 60 points
                                    // wide and the row's full height, with the mark drawn inside it.
                                    // A 14-point mark with a 24-point target was still a press that
                                    // missed, measured: the press fell through to the card.
                                    //
                                    // The same end in both directions, and the row reserves it:
                                    // the label's width stops 66 points short (see below), so in
                                    // English the press area no longer sits on the first letters of
                                    // the model name - pressing a name's first character used to
                                    // tick the model instead of picking it.
                                    x: parent.width - 60px;
                                    y: 0px; width: 60px; height: parent.height;
                                    background: tick-hit.has-hover ? #ffffff12 : transparent;
                                    border-radius: 6px;
                                    Rectangle {
                                        x: 41px; y: 6px;
                                        width: 14px; height: 14px; border-radius: 4px;
                                        background: m.ticked ? accent : transparent;
                                        border-width: 1px;
                                        border-color: m.ticked ? accent : hairline-strong;
                                        if m.ticked : Glyph {
                                            x: 2px; y: 1px; width: 10px; height: 12px;
                                            kind: 4; tint: #0b0f15;
                                        }
                                    }
                                    tick-hit := TouchArea {
                                        clicked => { root.key_tick_model(m.provider, m.model, !m.ticked); }
                                    }
                                }

                            }
                        }
                    }
                }
            }
        }

        if root.screen == 5 : Rectangle {
            x: 0; y: 0; width: parent.width; height: parent.height;
            background: transparent;

            // The title at the right edge, and the engine's own count beside it.
            Text {
                x: root.col-x + 142px; y: 27px; width: root.col-w - 550px;
                text: root.arena-head; color: root.dim; font-size: 11px; horizontal-alignment: root.is-rtl ? right : left;
            }
            // The other four, as his reference has it: a control at the far end of the story bar,
            // not a pill under the cards. Height 30, padding 0 12, radius 10, white .06.
            if root.arena-has-more : Rectangle {
                x: root.col-x; y: 20px; width: 130px; height: 30px;
                border-radius: 10px; background: #ffffff0f;
                Text {
                    x: 12px; y: 0; height: parent.height; width: parent.width - 24px;
                    vertical-alignment: center;
                    text: root.lang == "en" ? "swap models" : "بدّل النماذج";
                    color: root.ink; font-size: 11px; horizontal-alignment: center;
                }
                TouchArea { clicked => { root.arena-swap(); } }
            }
            // The title, and its count. The count is the whole set: pressing it puts the question
            // to every model the engine lists, not only the four in the row. It is the one place on
            // the page where the number of models already lives, so it is where the control lives.
            Text {
                x: root.col-x + root.col-w - 160px; y: 24px; width: 160px;
                text: root.lang == "en" ? "Arena" : "الساحة";
                color: root.ink; font-size: 15px; horizontal-alignment: root.is-rtl ? right : left;
            }
            // The round's own size, chosen here. His words: a popup with a nicely drawn arrow
            // and the model count written on it, two to eight, four by default. The arrow is
            // two strokes and not a glyph, so it is the same shape on every machine.
            Rectangle {
                x: root.col-x + root.col-w - 218px; y: 19px; width: 72px; height: 30px;
                border-radius: 10px;
                background: root.arena-menu ? #ffffff24 : #ffffff10;
                border-width: 1px;
                border-color: root.arena-menu ? #ffffff40 : #ffffff1a;
                Text {
                    x: 8px; y: 0; height: parent.height; width: 34px; vertical-alignment: center;
                    // The number on the pill is the round's size, read from the choice itself:
                    // a second string that another part of the page also writes was showing a
                    // number nobody chose.
                    text: {root.arena-pick}; color: root.ink; font-size: 13px;
                    horizontal-alignment: center;
                }
                Path {
                    x: 46px; y: 11px; width: 12px; height: 8px;
                    commands: "M 0 0 L 6 7 L 12 0";
                    stroke: root.ink; stroke-width: 1.6px; fill: transparent;
                }
                TouchArea { clicked => { root.arena-menu = !root.arena-menu; } }
            }
            // The list itself, under the pill, and only while it is open.
            if root.arena-menu : Rectangle {
                x: root.col-x + root.col-w - 218px; y: 53px; width: 72px;
                height: 7 * 30px + 8px;
                border-radius: 10px; background: #151a22;
                border-width: 1px; border-color: #ffffff2e;
                drop-shadow-blur: 12px; drop-shadow-color: #00000066; drop-shadow-offset-y: 4px;
                for n in [2, 3, 4, 5, 6, 7, 8] : Rectangle {
                    x: 4px; y: 4px + (n - 2) * 30px; width: parent.width - 8px; height: 30px;
                    border-radius: 7px;
                    background: root.arena-pick == n ? #ffffff1f : transparent;
                    Text {
                        x: 0; y: 0; width: parent.width; height: parent.height;
                        vertical-alignment: center; horizontal-alignment: center;
                        text: n; color: root.ink; font-size: 13px;
                    }
                    TouchArea {
                        clicked => {
                            root.arena-pick = n;
                            root.arena-menu = false;
                            root.arena_pick_set(n);
                        }
                    }
                }
            }

            // ---- the judge's panel, at the left end of the content ----
            Rectangle {
                x: root.col-x; y: 56px; width: 261px; height: parent.height - 212px;
                border-radius: 12px; background: panel;
                border-width: 1px; border-color: hairline;
                // Where the table starts: pinned above the button, so the reasons above it take
                // whatever height is left instead of the column ending in empty panel.
                // The rows are a table, not a list spread down the column: one line each, adjacent,
                // directly under the verdict. Whatever height is left under them stays empty.
                property <length> table-top: 176px;
                property <length> table-step: 32px;

                Text {
                    x: 12px; y: 10px; width: parent.width - 24px;
                    text: root.lang == "en" ? "Judge · " + root.judge-state : "الحكم · " + root.judge-state;
                    color: root.ink; font-size: 12px; horizontal-alignment: root.is-rtl ? right : left;
                }
                // The engine's raw line, inside the panel where it belongs, not hanging off the
                // window's edge below it.
                if root.arena-engine != "" : Text {
                    x: 12px; y: 10px; width: 54px;
                    text: root.arena-details ? (root.lang == "en" ? "Hide" : "إخفاء") : (root.lang == "en" ? "Details" : "التفاصيل");
                    color: root.ink; font-size: 10px; horizontal-alignment: left;
                    TouchArea { clicked => { root.arena-details = !root.arena-details; } }
                }
                if root.arena-details && root.arena-engine != "" : Text {
                    x: 12px; y: parent.height - 118px; width: parent.width - 24px; height: 26px;
                    text: root.arena-engine; color: ink-muted; font-size: 9px;
                    horizontal-alignment: left; wrap: word-wrap; overflow: elide;
                }
                Text {
                    x: 12px; y: 30px; width: parent.width - 24px;
                    text: root.judge-head; color: root.dim; font-size: 10px; horizontal-alignment: root.is-rtl ? right : left;
                }
                // The judge's own words, or the sentence that says what fills them. It
                // scrolls inside its frame rather than pushing the table down.
                // The judge's words, starting where a person starts reading. A ScrollView put the
                // short ones on the box's floor, which read as text floating in the middle of the
                // panel; the Flickable keeps them at the top and still scrolls the long ones.
                Flickable {
                    x: 12px; y: 48px; width: parent.width - 24px; height: 84px;
                    content-width: self.width;
                    content-height: reasons-text.height;
                    interactive: reasons-text.height > self.height;
                    reasons-text := Text {
                        width: parent.width;
                        text: root.judge-reasons;
                        color: #ffffffc7; font-size: 10px; wrap: word-wrap; horizontal-alignment: root.is-rtl ? right : left;
                    }
                }
                if root.judge-winner != "" : Text {
                    x: 12px; y: 136px; width: parent.width - 24px;
                    text: root.judge-winner; color: good; font-size: 10px; horizontal-alignment: root.is-rtl ? right : left;
                }
                // Which kind of answer this is: the judge's own decision, or the review
                // ranking standing in for one. Never the same colour, never the same words.
                if root.arena-verdict-line != "" : Text {
                    x: 12px; y: 150px; width: parent.width - 24px; height: 24px;
                    text: root.arena-verdict-line;
                    color: root.arena-verdict-real ? good : warn;
                    font-size: 9px; horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
                }
                // The score table: one line per answer, the engine's average and how many
                // reviews it came from, in the order the judge ranked them.
                for row[i] in root.scores : Rectangle {
                    x: 12px; y: table-top + i * table-step; width: parent.width - 24px; height: table-step;
                    background: transparent;
                    // the reference's divider between one ranking row and the next
                    Rectangle {
                        x: 0; y: parent.height - 1px; width: parent.width; height: 1px;
                        background: #ffffff0f;
                    }
                    Text {
                        x: 0; y: 8px; width: parent.width - 44px;
                        text: row.name; color: #ffffffcc; font-size: 10px;
                        horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                    }
                    // One number, as his reference draws it. The count of reviews that produced
                    // it is below the table with the rest of the counts, not in the row.
                    Text {
                        x: root.is-rtl ? parent.width - 42px : 8px; y: 8px; width: 42px;
                        text: row.avg; color: root.dim; font-size: 10px;
                        horizontal-alignment: root.is-rtl ? left : right;
                    }
                }
                if root.scores.length == 0 : Text {
                    x: 12px; y: table-top; width: parent.width - 24px;
                    text: root.lang == "en" ? "The table fills after the first run." : "الجدول بيتملا بعد أول جولة.";
                    color: #ffffff59; font-size: 10px; horizontal-alignment: root.is-rtl ? right : left;
                }
                // The counts, below the table and not in its rows: the reference's silhouette is
                // a letter and a number per line, and everything else is the panel's footnote.
                if root.judge-counts != "" : Text {
                    x: 12px; y: table-top + root.scores.length * table-step + 8px;
                    width: parent.width - 24px;
                    text: root.judge-counts; color: #ffffff59; font-size: 9px;
                    horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                }

                // The verdict: the only control on this page that executes a model's
                // output. It is dead until a run is waiting for approval, and the engine
                // is the one that refuses a second approval.
                Rectangle {
                    x: 12px; y: parent.height - 84px; width: parent.width - 24px; height: 34px;
                    border-radius: 10px;
                    background: root.arena-can-approve ? accent : #ffffff0a;
                    border-width: 1px;
                    border-color: root.arena-can-approve ? #7aa2ffb3 : hairline;
                    Text {
                        x: 0; y: 9px; width: parent.width;
                        text: root.lang == "en" ? "Pick the best" : "اختر الأفضل";
                        color: root.arena-can-approve ? #ffffff : root.dim;
                        font-size: 12px; horizontal-alignment: center;
                    }
                    TouchArea { clicked => { if (root.arena-can-approve) { root.arena-approve(); } } }
                }

                // Asking again: a real field, so another question can be put to the arena
                // without going back to the capsule. Pressing enter sends it as a new round.
                Rectangle {
                    x: 12px; y: parent.height - 44px; width: parent.width - 24px; height: 32px;
                    border-radius: 16px; background: #ffffff0d;
                    border-width: 1px; border-color: hairline;
                    if root.judge-draft == "" : Text {
                        // Beside the mic, not under it: the words end where the mic begins, so
                        // the row reads as words and a control rather than two things stacked.
                        x: 34px; y: 8px; width: parent.width - 72px;
                        text: root.lang == "en" ? "ask again…" : "اسأل تاني…";
                        color: root.dim; font-size: 10px; horizontal-alignment: root.is-rtl ? right : left;
                    }
                    TextInput {
                        x: 34px; y: 6px; width: parent.width - 72px; height: 20px;
                        text <=> root.judge-draft;
                        color: root.ink; font-size: 10px; single-line: true;
                        horizontal-alignment: root.is-rtl ? right : left;
                        accepted => { root.judge-ask(root.judge-draft); root.judge-draft = ""; }
                    }
                    Rectangle {
                        x: root.is-rtl ? parent.width - 28px : 8px; y: 6px; width: 20px; height: 20px;
                        border-radius: 10px; background: transparent;
                        Path {
                            x: 4px; y: 3px; width: 12px; height: 14px;
                            viewbox-width: 14; viewbox-height: 16;
                            stroke: root.dim; stroke-width: 1.4px; fill: transparent;
                            commands: "M7 1 A2.5 2.5 0 0 1 9.5 3.5 V8 A2.5 2.5 0 0 1 4.5 8 V3.5 A2.5 2.5 0 0 1 7 1 Z M3 7.5 V8.5 A4 4 0 0 0 11 8.5 V7.5 M7 12.5 V14.2 M4.6 14.2 H9.4";
                        }
                        TouchArea { clicked => { root.judge-mic(); } }
                    }
                }
                if root.judge-answer != "" : Rectangle {
                    x: 12px; y: parent.height - 108px; width: parent.width - 24px; height: 20px;
                    border-radius: 6px; background: #ffffff0d;
                    Text {
                        x: 6px; y: 4px; width: parent.width - 12px;
                        text: root.judge-answer; color: root.ink; font-size: 10px;
                        horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                    }
                }
                if root.judge-note != "" : Text {
                    x: 12px; y: parent.height - 60px; width: parent.width - 24px;
                    text: root.judge-note; color: #ff9e9e; font-size: 10px;
                    horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                }
            }

            // ---- the cards: one row of four, nearest the judge first ----
            // His reference draws the arena as four cards in one row with the judge as a separate
            // column; the other four are reached with «بدّل النماذج» at the top of the page. A card
            // is at least 180 high and grows with its answer, and never stretches to fill.
            Rectangle {
                x: root.col-x + 273px; y: 56px;
                width: root.cards-area; height: parent.height - 212px;
                background: transparent;
                // One row, anchored at the top of the strip: a short answer stays a short card.
                property <length> row-h: self.height;
                for card[i] in root.cards : Rectangle {
                    x: i * (root.card-w + root.card-gap);
                    y: 0;
                    width: root.card-w;
                    // One height for the whole row, and the taller of the two shapes: the
                    // reference's row reads as a row because every card ends where the others
                    // do, and an answer is cut at the same line in all of them. A card that
                    // grew with its own answer made a ragged row and a different cut on each
                    // card, which is what the four-card frame showed.
                    // The row fills the strip between the header and the ask bar, as his
                    // reference does, with a floor so a short window does not collapse the
                    // cards into strips. The empty foot under a short answer is then the
                    // card's own quiet rather than a number anyone picked.
                    height: max(240px, row-h);
                    border-radius: 12px; background: panel;
                    border-width: 1px; border-color: hairline;

                    // the letter, in its own colour, at the card's right edge
                    Rectangle {
                        x: root.is-rtl ? parent.width - 34px : 12px; y: 10px; width: 22px; height: 22px;
                        border-radius: 11px;
                        background: card.tone == 0 ? #f26a4ad9
                            : card.tone == 1 ? #5a8ef0d9
                            : card.tone == 2 ? #7ac98ad9
                            : card.tone == 3 ? #c06ae0d9
                            : #e8b83ad9;
                        Text {
                            x: 0; y: 3px; width: parent.width;
                            text: card.badge; color: #ffffff; font-size: 11px; horizontal-alignment: center;
                        }
                    }
                    // the card's number, beside the letter
                    Text {
                        x: root.is-rtl ? parent.width - 60px : 38px; y: 14px; width: 22px;
                        text: card.order; color: glow; font-size: 9px; horizontal-alignment: root.is-rtl ? right : left;
                    }
                    // the model's name, right-aligned toward the letter
                    Text {
                        x: 10px; y: 13px; width: parent.width - 74px;
                        text: card.name; color: root.ink; font-size: 10.5px;
                        horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                    }
                    // one line of measured facts: the engine's latency and its tokens
                    Text {
                        x: 10px; y: 34px; width: parent.width - 20px;
                        text: card.meta; color: #ffffff6b; font-size: 9px;
                        horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                    }
                    // The answer, scrolling inside the card when it is long, and starting at the
                    // top where a person starts reading.
                    Flickable {
                        x: 10px; y: 50px; width: parent.width - 20px; height: parent.height - 84px;
                        content-width: self.width;
                        content-height: answer.height;
                        interactive: answer.height > self.height;
                        answer := Text {
                            width: parent.width;
                            text: card.error != "" ? card.error : card.output;
                            color: card.error != "" ? bad : ink-body;
                            font-size: 10px; wrap: word-wrap; horizontal-alignment: root.is-rtl ? right : left;
                        }
                    }
                    // the judge's average for this panel, at its foot
                    Text {
                        x: 10px; y: parent.height - 28px; width: parent.width - 20px;
                        text: card.verdict; color: #ffffff6b; font-size: 9px;
                        horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                    }
                    // A press puts the question in the capsule to this model alone, so the
                    // judge can single one out rather than only compare all of them.
                    TouchArea { clicked => { root.arena-ask-one(i, root.arena-draft); } }
                }
            }

            // The engine's own answer to the last action: a state chip under the page title,
            // where a person looks first, rather than a line under the cards that the cards
            // themselves clipped. A truncated status is worse than no status.
            // The chip is for the one state a person has to act on: a round waiting for the
            // approval press. Everything else it used to say is already in the quiet line
            // beside it - the counts - and his reference's header is that one line.
            if root.arena-status != "" && root.arena-can-approve : Rectangle {
                // On the story line with the title and the count, not under it: the bar is one
                // line in his reference, and a chip below it landed on the control beside it.
                x: root.col-x + root.col-w - 400px; y: 22px;
                width: Math.min(232px, status-label.width + 24px); height: 24px;
                border-radius: 12px; background: fill-rest;
                border-width: 1px; border-color: hairline;
                status-label := Text {
                    x: 12px; y: 0; height: 24px; width: Math.min(208px, status-label.preferred-width);
                    vertical-alignment: center;
                    text: root.arena-status; color: ink-dim; font-size: 10px;
                    horizontal-alignment: root.is-rtl ? right : left;
                }
            }

            // What a press on this capsule's microphone has to say, above it: the words it
            // heard, or why it heard nothing.
            if root.arena-note != "" : Text {
                x: root.col-x + (root.col-w - 520px) / 2; y: parent.height - 116px;
                width: 520px; height: 16px;
                text: root.arena-note; color: #ff9e9e; font-size: 10px;
                horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
            }

            // ---- the ask-the-models capsule, at the foot, where the chat's composer lives ----
            Rectangle {
                x: root.col-x + (root.col-w - 520px) / 2;
                y: parent.height - 96px;
                width: 520px; height: 42px;
                border-radius: 21px;
                background: panel;
                border-width: 1px; border-color: hairline-strong;
                Rectangle {
                    x: 1px; y: 1px; width: parent.width - 2px; height: 1px;
                    background: @linear-gradient(90deg, rule 0%, glow 22%, glow 78%, rule 100%);
                }
                // The words that say what the field is, while it is empty. They are not a
                // copy of what is typed: the field below draws its own text, in its own
                // colour, with its own caret.
                if root.arena-draft == "" : Text {
                    x: 44px; y: 12px; width: parent.width - 96px;
                    text: root.arena-ask;
                    color: root.dim;
                    font-size: 12px; horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                }
                // the microphone, inside the pill at its right end
                Rectangle {
                    x: root.is-rtl ? parent.width - 34px : 10px; y: 9px; width: 24px; height: 24px;
                    border-radius: 12px; background: transparent;
                    Path {
                        x: 5px; y: 4px; width: 14px; height: 16px;
                        viewbox-width: 14; viewbox-height: 16;
                        stroke: root.dim; stroke-width: 1.4px; fill: transparent;
                        commands: "M7 1 A2.5 2.5 0 0 1 9.5 3.5 V8 A2.5 2.5 0 0 1 4.5 8 V3.5 A2.5 2.5 0 0 1 7 1 Z M3 7.5 V8.5 A4 4 0 0 0 11 8.5 V7.5 M7 12.5 V14.2 M4.6 14.2 H9.4";
                    }
                    TouchArea { clicked => { root.arena-mic(); } }
                }
                // A real field: a real colour, so the caret it draws is visible, and a
                // press anywhere on it puts the cursor where the press landed. The
                // transparent field under a mirror of itself was why the bar felt dead.
                TextInput {
                    x: 44px; y: 10px; width: parent.width - 96px; height: 22px;
                    text <=> root.arena-draft;
                    color: root.ink; font-size: 12px; single-line: true;
                    horizontal-alignment: root.is-rtl ? right : left;
                    accepted => { root.arena-run(root.arena-draft); }
                }
                // The send: a drawn arrow, and pressing it starts the round with what is
                // in the field. No press on this page is inert any more - but it is the chat
                // bar's own behaviour, so like the chat's arrow it appears with the first
                // character and leaves with the last, and the capsule holds the words and the
                // microphone only until there is something to send. The one exception is the
                // permission press, which has to be visible to be pressable.
                Rectangle {
                    visible: root.arena-draft != "" || root.arena-need-permission;
                    x: 8px; y: 9px; width: 26px; height: 24px;
                    border-radius: 12px;
                    // The same two states as the chat's controls: a press that shows nothing
                    // reads as a press that did not land, and this one is the only control on
                    // the page that spends a run.
                    background: send-area.pressed ? #ffffff3d
                        : (root.arena-need-permission ? accent
                        : root.arena-draft == "" ? (send-area.has-hover ? fill-hover : transparent) : #ffffff2e);
                    Path {
                        x: 6px; y: 4px; width: 14px; height: 16px;
                        viewbox-width: 14; viewbox-height: 16;
                        // A key, not an arrow, while the press is the permission.
                        stroke: root.arena-need-permission || root.arena-draft != "" ? root.ink : root.dim;
                        stroke-width: 1.5px; fill: transparent;
                        commands: root.arena-need-permission
                            ? "M5 8 A3 3 0 1 1 8 11 V14 H11 M8 11 H11"
                            : "M1 8 H12 M8 3 L13 8 L8 13";
                    }
                    send-area := TouchArea { x: -3px; y: -3px; width: parent.width + 6px; height: parent.height + 6px; clicked => { root.arena-run(root.arena-draft); } }
                }
            }
            // the plus, outside the capsule on its right, as the chat's composer has it
            Rectangle {
                x: root.col-x + (root.col-w - 520px) / 2 + 520px + 10px;
                y: parent.height - 96px;
                width: 42px; height: 42px;
                border-radius: 21px;
                background: control;
                border-width: 1px; border-color: hairline;
                Text { x: 0; y: 9px; width: parent.width; text: "＋"; color: root.dim; font-size: 16px; horizontal-alignment: center; }
                TouchArea { clicked => { root.attach-pick(); } }
            }
        }
        // ---- a downloaded update, waiting for his press -------------------------
        // The updater used to install on every start and close the copy he had open, in the
        // middle of his work. Nothing installs now unless this card is pressed, and «بعدين»
        // keeps it out of the way for the rest of the session - the next start asks again.
        if root.update-open : Rectangle {
            x: 0; y: 0; width: parent.width; height: parent.height;
            // The app's own dimmed sheet, the one the enlarged picture already uses. The card
            // stays `panel` like every other surface in the tree; what was wrong is that the
            // scrim was a flat black wash thin enough to let the composer read through it.
            background: sheet;
            animate opacity { duration: 160ms; }
            // window carrying the version and what is happening, with the two answers at its
            // trailing end, in the same glass the popovers use and the app's own accent.
        }
        // The side list covers the row, so the row is not left open behind it.
        changed conv-open => {
            if (root.conv-open) { root.head-menu = false; }
        }
        // ---- the update strip: a root-level sibling, declared last ----
        // Inside the wash it never took a press: two probes in there, one as a direct child
        // of the overlay and one inside the strip, both silent, while the head row above it
        // logged every press. Root-level and last is the shape that measurably works here.
        // The wash stays where it was; only the strip moved out of it.
        if root.update-open : Rectangle {
            x: (parent.width - 760px) / 2;
            // Under the head row, not across it: the row is the app's own line and a
            // prompt does not get to sit on top of it.
            y: 64px;
            width: 760px; height: 76px;
            border-radius: 14px;
            background: sheet;
            border-width: 1px; border-color: hairline-strong;
            // The accent edge on the reading side, the one mark this tree uses to say
            // "this is the app talking", not a colour invented for one dialog.
            Rectangle {
                x: root.is-rtl ? parent.width - 3px : 0px; y: 12px;
                width: 3px; height: parent.height - 24px; border-radius: 2px;
                background: accent;
            }
            Text {
                // On the side the answers are not: in a right-to-left strip the two buttons
                // take the left end, so the words start where they end and never run under
                // them. Both boxes are the same width, so the strip is symmetric.
                x: root.is-rtl ? 244px : 16px; y: 10px; width: parent.width - 260px; height: 18px;
                text: root.update-version; color: root.ink; font-size: 12px;
                vertical-alignment: center;
                horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
            }
            // Two lines, not an ellipsis: this is the sentence that says what pressing
            // does, and a cut sentence tells him less than no sentence.
            Text {
                x: root.is-rtl ? 244px : 16px; y: 30px; width: parent.width - 260px; height: 36px;
                text: root.update-line; color: root.dim; font-size: 11px;
                vertical-alignment: top;
                horizontal-alignment: root.is-rtl ? right : left; wrap: word-wrap;
            }
            Rectangle {
                x: root.is-rtl ? 16px : parent.width - 16px - 96px; y: 23px;
                width: 96px; height: 30px; border-radius: 15px;
                background: fill-rest;
                border-width: 1px; border-color: hairline-strong;
                Text { x: 0; y: 8px; width: parent.width; text: root.lang == "en" ? "Later" : "بعدين"; color: root.ink; font-size: 11px; horizontal-alignment: center; }

            }
            Rectangle {
                x: root.is-rtl ? 120px : parent.width - 16px - 96px - 8px - 116px; y: 23px;
                width: 116px; height: 30px; border-radius: 15px;
                background: root.update-applying ? #ffffff14 : accent;
                border-width: 1px; border-color: hairline-strong;
                Text {
                    x: 0; y: 8px; width: parent.width;
                    text: root.update-applying
                        ? (root.lang == "en" ? "applying…" : "بيتحدّث…")
                        : (root.lang == "en" ? "Update now" : "حدّث دلوقتي");
                    color: root.ink; font-size: 11px; horizontal-alignment: center;
                }
                TouchArea { enabled: !root.update-applying; clicked => { root.update_apply(); } }
            }
        }
        // The strip's press target: declared after the strip, at root level, and last.
        // Measured with two probes at the same point: the one declared last takes the press,
        // and a TouchArea inside the strip took nothing even when the strip was drawn last.
        if root.update-open : Rectangle {
            x: (parent.width - 760px) / 2; y: 64px; width: 760px; height: 76px;
            background: transparent;
            strip-hit := TouchArea {
                clicked => {
                    if root.is-rtl {
                        if strip-hit.mouse-x >= 16px && strip-hit.mouse-x < 112px {
                            root.update_later();
                        } else if strip-hit.mouse-x >= 120px && strip-hit.mouse-x < 236px && !root.update-applying {
                            root.update_apply();
                        }
                    } else {
                        if strip-hit.mouse-x >= parent.width - 112px && strip-hit.mouse-x < parent.width - 16px {
                            root.update_later();
                        } else if strip-hit.mouse-x >= parent.width - 236px && strip-hit.mouse-x < parent.width - 120px && !root.update-applying {
                            root.update_apply();
                        }
                    }
                }
            }
        }
        // The wheel and the drag, at root level and last of all. Measured: four wheel-ups move
        // the transcript from messages 112-120 to 103-114, and the head row's band is identical
        // pixel for pixel before and after. The numbers behind the clamp, read from the app:
        // box 786, body 11233, preferred 11233, clamp 10447. Measured in this shell,
        // input reaches root-level elements and is ignored inside a nested container - the
        // same rule that cost two hours on the head row and one on the update strip. It sits
        // over the transcript box exactly, and writes the same scroll offset as before.
    // The wheel and the drag, under the rows: a scroll event a row did not take
    // reaches this, and a press on a row's own mark still belongs to the row.
    transcript-keys := TouchArea {
        // Over the transcript box exactly: same x, y, width and height as the column.
        //
        // Only on the chat. It is declared after the pages, so while it was always on it took
        // every press that landed in the transcript's band on every other page too - including
        // the arena's ask bar, whose top edge sits inside that band. That is Amr's "I press
        // approve and send and nothing happens": the press reached this area and never the
        // field under it.
        enabled: root.screen == 0;
        x: root.conv-x; y: root.transcript-y;
        width: root.conv-w; height: root.transcript-h;
        property <length> drag-from: 0px;
        property <bool> drag-now: false;
        pointer-event(e) => {
            if (e.kind == PointerEventKind.up) { self.drag-now = false; }
        }
        moved => {
            if (self.pressed) {
                if (!self.drag-now) { self.drag-now = true; self.drag-from = self.mouse-y; }
                root.scroll-by(-(self.mouse-y - self.drag-from));
                self.drag-from = self.mouse-y;
            } else {
                self.drag-now = false;
            }
        }
        scroll-event(event) => {
            if (event.delta-y != 0) {
                root.scrolled(event.delta-y);
                // A wheel-up arrives as a positive delta and means "earlier", and the
                // offset is measured downward from the top, so the sign flips here.
                root.scroll-by(-event.delta-y);
                return accept;
            }
            reject
        }
    }
        // A press anywhere else closes the row: the cost is that the first press on anything
        // else closes the row and does not also do its own job, which is what the model menu
        // does too.
        //
        // ORDER, and it is not the order you would guess. This layer has to be declared AFTER
        // every other root-level press target and BEFORE the head: declared before the
        // transcript's wheel target it never sees the press at all (that target is declared last
        // of the root's children and takes it), and declared after the head it would swallow the
        // head's own presses. So the tail of this component reads: transcript target, then this
        // layer, then the head. Every press target in this shell has cost a debugging session to
        // this same rule; when you add one, place it against this list, not against the drawing.
        if root.head-menu && root.screen == 0 : Rectangle {
            x: 0; y: 0; width: parent.width; height: parent.height;
            background: transparent;
            TouchArea { clicked => { root.head-menu = false; } }
        }
        // ---- the head: one press target, and the row read from where the press landed ----
        //
        // What was broken: every item in the row had its own TouchArea, and none of them ever
        // took a press - measured with a probe on the same pixels that did, so the presses
        // reached the window and the row did not take them. What works, measured twice, is one
        // TouchArea filling the row's own rectangle. So there is one, declared last, and it
        // reads its own mouse-x to say which of the row's six targets the press belongs to.
        // The row itself is drawn first, unchanged: same places, same sizes, same type.
        if root.screen == 0 && !root.menu-open : Rectangle {
            x: 0; y: 0; width: parent.width; height: 56px;
            background: transparent;
            // The menu button. Drawn as it was; the press that flips the flag comes from the
            // one TouchArea at the bottom of this block, by the x it landed on.
            Rectangle {
                x: 24px; y: 16px; width: 26px; height: 26px;
                border-radius: 7px;
                background: head-area.has-hover && head-area.mouse-x >= 24px && head-area.mouse-x < 52px ? fill-hover : transparent;
                for d in [ { x: 12px, y: 6px }, { x: 12px, y: 12px }, { x: 12px, y: 18px } ] : Rectangle {
                    x: d.x; y: d.y; width: 2px; height: 2px; border-radius: 1px;
                    background: root.light ? ink-muted : root.dim;
                }
            }
            // The model pill: what answers, in the same row. Behind the menu button again: the
            // four were kept on screen only because a press could not reach them, and a press
            // reaches them now - so the row he asked for is the row that ships.
            if root.head-menu : Rectangle {
                x: 58px; y: 15px; width: 124px; height: 28px;
                border-radius: 14px;
                background: head-area.has-hover && head-area.mouse-x >= 58px && head-area.mouse-x < 184px ? fill-hover : control;
                border-width: 1px; border-color: hairline;
                Text {
                    x: root.is-rtl ? 12px : 30px; y: 0; height: parent.height;
                    vertical-alignment: center; width: parent.width - 44px;
                    text: root.chosen-label; color: root.ink; font-size: 11.5px;
                    horizontal-alignment: root.is-rtl ? right : left; overflow: elide;
                }
                Path {
                    x: root.is-rtl ? 8px : parent.width - 22px; y: 11px; width: 12px; height: 8px;
                    viewbox-width: 12; viewbox-height: 8;
                    stroke: root.dim; stroke-width: 1.3px; fill: transparent;
                    commands: "M1 1 L6 6 L11 1";
                }
            }
            // The four, in his order, on the same line, and only while the menu is open.
            if root.head-menu : Rectangle {
                x: 190px; y: 15px; width: 62px; height: 28px;
                background: head-area.has-hover && head-area.mouse-x >= 190px && head-area.mouse-x < 254px ? fill-hover : transparent;
                border-radius: 7px;
                Text { x: 0; y: 0; width: parent.width; height: parent.height; vertical-alignment: center;
                       text: root.lang == "en" ? "Controls" : "التحكم"; color: dim; font-size: 11.5px;
                       horizontal-alignment: center; }
            }
            if root.head-menu : Rectangle {
                x: 258px; y: 15px; width: 58px; height: 28px;
                background: head-area.has-hover && head-area.mouse-x >= 254px && head-area.mouse-x < 320px ? fill-hover : transparent;
                border-radius: 7px;
                Text { x: 0; y: 0; width: parent.width; height: parent.height; vertical-alignment: center;
                       text: root.lang == "en" ? "Engine" : "المحرك"; color: dim; font-size: 11.5px;
                       horizontal-alignment: center; }
            }
            if root.head-menu : Rectangle {
                x: 322px; y: 15px; width: 48px; height: 28px;
                background: head-area.has-hover && head-area.mouse-x >= 320px && head-area.mouse-x < 372px ? fill-hover : transparent;
                border-radius: 7px;
                Text { x: 0; y: 0; width: parent.width; height: parent.height; vertical-alignment: center;
                       text: root.lang == "en" ? "File" : "الملف"; color: dim; font-size: 11.5px;
                       horizontal-alignment: center; }
            }
            if root.head-menu : Rectangle {
                x: 376px; y: 15px; width: 76px; height: 28px;
                background: head-area.has-hover && head-area.mouse-x >= 372px && head-area.mouse-x < 456px ? fill-hover : transparent;
                border-radius: 7px;
                Text { x: 0; y: 0; width: parent.width; height: parent.height; vertical-alignment: center;
                       text: root.lang == "en" ? "Chat log" : "سجل الشات"; color: dim; font-size: 11.5px;
                       horizontal-alignment: center; }
            }
            // The one press target. Last, so nothing in the row is above it, and it covers the
            // row's own rectangle, which is the shape that measurably takes a press here.
            head-area := TouchArea {
                clicked => {
                    root.head_x(head-area.mouse-x);
                    if head-area.mouse-x < 52px {
                        root.head_pressed();
                        root.head-menu = !root.head-menu;
                    } else if root.head-menu && head-area.mouse-x < 186px {
                        // The menu itself is opened from Rust, which is also where the line
                        // that says it opened is printed: one place decides, one place says so.
                        root.chat-log-open = false;
                        root.head_picked();
                    } else if root.head-menu && head-area.mouse-x < 254px {
                        root.head_item(0);
                    } else if root.head-menu && head-area.mouse-x < 320px {
                        root.head_item(1);
                    } else if root.head-menu && head-area.mouse-x < 372px {
                        root.head_item(2);
                    } else if root.head-menu && head-area.mouse-x < 456px {
                        root.head_item(3);
                    }
                    // Choosing anything in the row closes it, and so does the pill: everything
                    // past the dots. The dots themselves are how it opens and closes.
                    if root.head-menu && head-area.mouse-x >= 52px {
                        root.head-menu = false;
                    }
                }
            }
        }
    }

}

/// The window's size and place come from the shell's own prefs file, never from
/// a literal in the layout: a saved size is what the person left behind.
/// The interface language, set once from the prefs file the shell already reads.
static LANG_EN: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// The number a dimension is written with, as the drawing writes it.
///
/// The file states a measurement and, sometimes, its own text for it. A measurement is not
/// rounded to whole millimetres: 1234.5 is 1234.5, and a number on the screen that the file
/// does not hold is the one thing this page is not allowed to show. The file's own text wins
/// when it has one, and "<>" inside it is the file's way of saying "the measurement goes here".
fn dim_number(measured: Option<f64>, said: &str) -> String {
    let measured = measured
        .map(|m| {
            // Three decimals settles the floating noise a converter leaves behind
            // (350.0000000013 is 350) without rounding away a number the file means.
            let s = format!("{m:.3}");
            s.trim_end_matches('0').trim_end_matches('.').to_string()
        })
        .unwrap_or_default();
    let said = said.trim();
    if said.is_empty() {
        measured
    } else {
        said.replace("<>", &measured)
    }
}

fn trf(arabic: String, english: String) -> String {
    if en() { english } else { arabic }
}

fn en() -> bool {
    LANG_EN.load(std::sync::atomic::Ordering::Relaxed)
}

/// One place that decides between the two languages for a line the Rust side
/// writes. The Arabic stays the default, so a build with no prefs is Arabic.
fn tr(ar: &str, english: &str) -> String {
    if en() { english.to_string() } else { ar.to_string() }
}

/// The desktop's usable rectangle, as Windows reports it: (x, y, width, height) in
/// physical pixels, without the taskbar. Read before the window exists so a saved
/// size larger than the screen is clamped instead of asked for: the system cuts a
/// window that does not fit, and the layout is then measured against a surface the
/// person cannot see. No crate is added for this - user32 is called directly.
#[cfg(windows)]
fn work_area() -> Option<(i64, i64, i64, i64)> {
    #[repr(C)]
    struct Rect {
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
    }
    #[link(name = "user32")]
    extern "system" {
        fn SystemParametersInfoW(action: u32, param: u32, data: *mut Rect, win_ini: u32) -> i32;
    }
    const SPI_GETWORKAREA: u32 = 0x0030;
    let mut r = Rect { left: 0, top: 0, right: 0, bottom: 0 };
    let ok = unsafe { SystemParametersInfoW(SPI_GETWORKAREA, 0, &mut r, 0) };
    if ok == 0 {
        return None;
    }
    let (w, h) = (r.right as i64 - r.left as i64, r.bottom as i64 - r.top as i64);
    if w <= 0 || h <= 0 {
        return None;
    }
    Some((r.left as i64, r.top as i64, w, h))
}

#[cfg(not(windows))]
fn work_area() -> Option<(i64, i64, i64, i64)> {
    None
}

/// The size the layout was drawn for, used when the prefs file names none.
const DRAWN_W: i64 = 1600;
const DRAWN_H: i64 = 1000;

fn apply_prefs(ui: &AppWindow) {
    let path = std::env::var("PROTO_PREFS").unwrap_or_default();
    let raw = std::fs::read_to_string(&path).ok();
    let v = raw
        .as_deref()
        .and_then(|s| serde_json::from_str::<serde_json::Value>(s).ok());
    let n = |k: &str| v.as_ref().and_then(|x| x.get(k)).and_then(|x| x.as_i64());

    // The saved size, or the drawn one when the saved one is not a size the person can
    // have meant. Below the smallest window the layout works in, or larger than the work
    // area, it returns to the default; it is not pushed up to the minimum and it is not
    // cut down to the screen. A size exactly at the minimum is a size they can have meant,
    // and it is left alone - that is the case an off-by-one turns into a wrong fallback.
    let area_for_size = work_area();
    let (mut w, mut h) = usable_saved_size((n("width"), n("height")), area_for_size)
        .unwrap_or((DRAWN_W, DRAWN_H));
    // The client size is not the window size: a 1600x1000 client measured 1616x1039 on a
    // real desktop, so the title bar and borders are 16 wide and 39 tall. Clamping the
    // client to the work area and then letting the system place the window put the bottom
    // 63 pixels off a 1080-tall screen, which is how the Settings card at the bottom of the
    // page became unreachable.
    const FRAME_W: i64 = 16;
    const FRAME_H: i64 = 39;
    // A window whose title bar sits on the very top edge reads as a window that lost its
    // frame rather than one that was placed. The offset is the gap that makes it look put
    // there; it is only applied when the work area has the room for it.
    const EDGE: i64 = 12;
    let area = work_area();
    if let Some((_, _, aw, ah)) = area {
        w = w.min(aw - FRAME_W);
        h = h.min(ah - FRAME_H);
    }
    let _ = ui.window().set_size(slint::PhysicalSize::new(w as u32, h as u32));
    // The prefs are a preference, not the truth: a window wider than the display is
    // clamped by the system, and Slint went on laying out for the width it had asked
    // for, so the sidebar was drawn past the edge of the surface that existed (measured
    // on a 1024x768 desktop: layout 1400, surface 984, sidebar at 1110 and invisible).
    // The window is told the size it actually got, and the layout follows that.
    let actual = ui.window().size();
    if actual.width != w as u32 || actual.height != h as u32 {
        let _ = ui.window().set_size(actual);
    }
    // The position is always set, not only when one was saved: with no saved position the
    // system cascades the window, and a window that nearly fills the screen then hangs off
    // the bottom. A centred position clamped to the work area cannot.
    let (mut x, mut y) = match (n("x"), n("y")) {
        (Some(x), Some(y)) => (x, y),
        _ => match area {
            Some((ax, ay, aw, ah)) => (ax + (aw - w - FRAME_W).max(0) / 2,
                                      ay + (ah - h - FRAME_H).max(0) / 2 + EDGE),
            None => (0, 0),
        },
    };
    if let Some((ax, ay, aw, ah)) = area {
        x = x.clamp(ax, (ax + aw - w - FRAME_W).max(ax));
        y = y.clamp(ay + EDGE.min((ah - h - FRAME_H).max(0)),
                    (ay + ah - h - FRAME_H).max(ay));
    }
    let _ = ui.window().set_position(slint::PhysicalPosition::new(x as i32, y as i32));
    // The language this interface opens in. It is its own key, not the one the other
    // interface writes: that one had "en" left in it, and this shell read it and opened
    // an Arabic product in English with no control to change it. Arabic is the default
    // here, and the Settings row is how a person chooses otherwise.
    let lang = ui_lang(&v);
    ui.set_lang(lang.clone().into());
    LANG_EN.store(lang == "en", std::sync::atomic::Ordering::Relaxed);
    // Which way the app draws. Read here, beside the language, because the two decide
    // together where every edge is.
    ui.set_dir(ui_dir(&v).into());
    // The microphone's language, read here with the other two so a restart keeps it.
    ui.set_voice_lang(voice_lang().into());
    // The engine's state, asked once at open so the line above the chat is never a guess.
    {
        let up = http_with_timeout("GET", "/v1/health", None, 2).map(|(c, _)| c == 200).unwrap_or(false);
        ui.set_engine_up(up);
        ui.set_engine_state_line(if up {
            tr("المحرّك شغّال", "the engine is running").to_string()
        } else {
            tr("المحرّك واقف", "the engine is stopped").to_string()
        }.into());
    }

    // The pick, restored. Its label is resolved once the rows are known, because the label
    // is what the capsule shows and a row that no longer exists has no label.
    if let Some((provider, model, base, kind)) = stored_pick() {
        ui.set_chosen_provider(provider.into());
        ui.set_chosen_model(model.into());
        ui.set_chosen_base(base.into());
        ui.set_chosen_kind(kind.into());
    }
}

/// The language this interface opens in: its own key in the shared prefs, Arabic unless
/// the person chose English here.
/// Which way the app draws: "rtl", "ltr", or empty to follow the language. Its own key,
/// so a person who reads English and wants the rail on the right keeps that after a
/// restart, and a file that says something else opens on automatic rather than on a
/// direction nobody chose.
fn ui_dir(v: &Option<serde_json::Value>) -> String {
    match v.as_ref().and_then(|x| x.get("ui_dir")).and_then(|x| x.as_str()) {
        Some("rtl") => "rtl".to_string(),
        Some("ltr") => "ltr".to_string(),
        _ => String::new(),
    }
}

/// The language the microphone asks the engine for. Arabic unless the person chose
/// otherwise, and a value the engine does not know is Arabic rather than a guess: with the
/// detector gone, "auto" means Arabic, so sending it would make English unreachable from the
/// window. That is why this is a real language and not "auto".
/// Which input device the microphone opens: the one he picked, or Windows' default when he
/// has not picked one. Read from the same prefs the language is read from.
fn voice_device() -> u32 {
    let raw = std::fs::read_to_string(prefs_path()).unwrap_or_default();
    let v: serde_json::Value = serde_json::from_str(&raw).unwrap_or(serde_json::Value::Null);
    match v.get("voice_device").and_then(|x| x.as_i64()) {
        Some(i) if i >= 0 => i as u32,
        _ => 0xFFFF_FFFF,
    }
}

fn voice_lang() -> String {
    let path = std::env::var("PROTO_PREFS").unwrap_or_default();
    if path.is_empty() {
        return "ar".to_string();
    }
    let v: serde_json::Value = std::fs::read_to_string(&path).ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or(serde_json::Value::Null);
    match v.get("voice_lang").and_then(|x| x.as_str()) {
        Some("en") => "en".to_string(),
        _ => "ar".to_string(),
    }
}

/// The script a piece of text is written in: Latin, Arabic, or neither. Digits and
/// punctuation are neither, so a message of numbers does not vote.
fn script_of(text: &str) -> Option<&'static str> {
    let mut latin = 0usize;
    let mut arabic = 0usize;
    for c in text.chars() {
        if c.is_ascii_alphabetic() {
            latin += 1;
        } else if ('\u{0600}'..='\u{06FF}').contains(&c) || ('\u{0750}'..='\u{077F}').contains(&c) {
            arabic += 1;
        }
    }
    match (latin, arabic) {
        (0, 0) => None,
        (l, a) if l > a => Some("en"),
        (_, a) if a > 0 => Some("ar"),
        _ => None,
    }
}

/// The language the mic should use when the person has not chosen one: the script of what
/// they have been typing. The last twelve of their own messages vote, and a tie or no
/// messages at all is Arabic - the default this install ships with. This is the half of the
/// language item that needs no control on screen: a foreign user who types English gets
/// English without touching anything, and an Arabic message switches it back.
fn voice_lang_from_typing() -> Option<&'static str> {
    let (rows, _bad) = load_chat();
    let mut latin = 0usize;
    let mut arabic = 0usize;
    let mut seen = 0usize;
    for m in rows.iter().rev() {
        let mine = m.get("mine").and_then(|x| x.as_bool()).unwrap_or(false);
        if !mine {
            continue;
        }
        let Some(text) = m.get("text").and_then(|x| x.as_str()) else { continue };
        if let Some(which) = script_of(text) {
            if which == "en" { latin += 1 } else { arabic += 1 }
            seen += 1;
            if seen >= 12 {
                break;
            }
        }
    }
    if latin > arabic { Some("en") } else { None }
}

/// The language the mic asks for, decided in one place: an explicit choice in Settings wins
/// and sticks; with no choice, the script of what the person types decides; with neither,
/// Arabic.
fn voice_lang_effective() -> String {
    let path = std::env::var("PROTO_PREFS").unwrap_or_default();
    if !path.is_empty() {
        if let Ok(raw) = std::fs::read_to_string(&path) {
            if let Ok(v) = serde_json::from_str::<serde_json::Value>(&raw) {
                match v.get("voice_lang").and_then(|x| x.as_str()) {
                    Some("en") => return "en".to_string(),
                    Some("ar") => return "ar".to_string(),
                    _ => {}
                }
            }
        }
    }
    match voice_lang_from_typing() {
        Some("en") => "en".to_string(),
        _ => "ar".to_string(),
    }
}

fn ui_lang(v: &Option<serde_json::Value>) -> String {
    match v.as_ref().and_then(|x| x.get("ui_lang")).and_then(|x| x.as_str()) {
        Some("en") => "en".to_string(),
        _ => "ar".to_string(),
    }
}

/// Write one key of this interface's own settings where it reads them back, leaving every
/// other key in the file alone - the same rule the window size follows.
fn save_ui_key(key: &str, value: &str) {
    let path = std::env::var("PROTO_PREFS").unwrap_or_default();
    if path.is_empty() {
        return;
    }
    let mut v: serde_json::Value = std::fs::read_to_string(&path)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_else(|| serde_json::json!({}));
    let Some(obj) = v.as_object_mut() else { return };
    obj.insert(key.to_string(), serde_json::json!(value));
    let tmp = format!("{path}.tmp");
    if std::fs::write(&tmp, serde_json::to_string_pretty(&v).unwrap_or_default()).is_ok() {
        let _ = std::fs::rename(&tmp, &path);
    }
}

/// Write the language choice where this interface reads it, leaving every other key in
/// the file alone - the same rule the window size follows.
fn save_ui_lang(lang: &str) {
    save_ui_key("ui_lang", lang);
}

/// The model pick, written down so a restart does not forget it.
///
/// The rule: no stored pick means automatic, always - a fresh install and a machine that
/// has never chosen both open on it. A stored pick means that pick, restored on start.
/// All four fields are written together because a half-restored row (a model with no
/// provider, a base URL with no model) is worse than automatic: it looks like a choice and
/// sends something nobody chose.
fn save_pick(provider: &str, model: &str, base: &str, kind: &str) {
    let path = std::env::var("PROTO_PREFS").unwrap_or_default();
    if path.is_empty() {
        return;
    }
    let mut v: serde_json::Value = std::fs::read_to_string(&path)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_else(|| serde_json::json!({}));
    let Some(obj) = v.as_object_mut() else { return };
    obj.insert("model_pick".into(), serde_json::json!({
        "provider": provider, "model": model, "base_url": base, "kind": kind,
    }));
    let tmp = format!("{path}.tmp");
    if std::fs::write(&tmp, serde_json::to_string_pretty(&v).unwrap_or_default()).is_ok() {
        let _ = std::fs::rename(&tmp, &path);
    }
}

/// The pick as it was written down, or nothing. Nothing is the normal answer: a machine
/// that has never chosen has no pick, and automatic is what it opens on.
fn stored_pick() -> Option<(String, String, String, String)> {
    let path = std::env::var("PROTO_PREFS").unwrap_or_default();
    let text = std::fs::read_to_string(path).ok()?;
    let v: serde_json::Value = serde_json::from_str(&text).ok()?;
    let pick = v.get("model_pick")?;
    let field = |k: &str| pick.get(k).and_then(|x| x.as_str()).map(|s| s.to_string());
    let kind = field("kind")?;
    if kind.trim().is_empty() {
        return None;
    }
    // All four, or automatic: a row identity with a hole in it is not a row.
    Some((field("provider")?, field("model")?, field("base_url")?, kind))
}

/// The label a stored pick resolves to in this list, or nothing when the row is gone.
/// Pure, so the same decision can be printed by the test instead of only happening.
fn resolve_pick(kind: &str, model: &str, rows: &[ModelRow]) -> Option<String> {
    if kind == "auto" {
        return rows.iter().find(|r| r.kind == "auto").map(|r| r.label.to_string());
    }
    rows.iter()
        .find(|r| match kind {
            "named" | "local" => !model.is_empty() && r.model == model,
            _ => r.kind == kind,
        })
        .map(|r| r.label.to_string())
}

/// The smallest window the layout still works in.
const MIN_W: u32 = 900;
const MIN_H: u32 = 600;

/// A saved size, when it is one the window can actually open at. None means the window
/// opens at the default: the saved value was below the smallest window the layout works
/// in, or larger than the work area, and neither is a size the person can have meant.
/// Exactly at the minimum is valid, and so is exactly the largest that fits.
fn usable_saved_size(saved: (Option<i64>, Option<i64>),
                     area: Option<(i64, i64, i64, i64)>) -> Option<(i64, i64)> {
    const FRAME_W: i64 = 16;
    const FRAME_H: i64 = 39;
    let (w, h) = match saved {
        (Some(w), Some(h)) => (w, h),
        _ => return None,
    };
    if w < MIN_W as i64 || h < MIN_H as i64 {
        return None;
    }
    if let Some((_, _, aw, ah)) = area {
        if w > aw - FRAME_W || h > ah - FRAME_H {
            return None;
        }
    }
    Some((w, h))
}

/// Every engine call runs here, on a thread of its own: the window never waits on a
/// socket. `work` talks to the engine and returns what it got; `apply` runs on the UI
/// thread with the window and puts that on screen. Neither may capture anything that is
/// not `Send` - reach the models through the window inside `apply`.
fn off<T, W, A>(ui_weak: slint::Weak<AppWindow>, work: W, apply: A)
where
    T: Send + 'static,
    W: FnOnce() -> T + Send + 'static,
    A: FnOnce(&AppWindow, T) + Send + 'static,
{
    std::thread::spawn(move || {
        let out = work();
        let _ = slint::invoke_from_event_loop(move || {
            if let Some(ui) = ui_weak.upgrade() {
                apply(&ui, out);
            }
        });
    });
}

/// The size and place the window is left at, written back into the prefs the launcher
/// and the other interface share. Only the four keys this owns are touched; everything
/// else in that file is left as it was.
fn save_window_size(w: u32, h: u32, x: i32, y: i32) {
    let path = std::env::var("PROTO_PREFS").unwrap_or_default();
    if path.is_empty() {
        return;
    }
    let mut v: serde_json::Value = std::fs::read_to_string(&path)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_else(|| serde_json::json!({}));
    let Some(obj) = v.as_object_mut() else { return };
    obj.insert("width".into(), serde_json::json!(w));
    obj.insert("height".into(), serde_json::json!(h));
    obj.insert("x".into(), serde_json::json!(x));
    obj.insert("y".into(), serde_json::json!(y));
    let tmp = format!("{path}.tmp");
    if std::fs::write(&tmp, serde_json::to_string_pretty(&v).unwrap_or_default()).is_ok() {
        let _ = std::fs::rename(&tmp, &path);
    }
}

/// The keys page reads the engine's own table, off the UI thread, and again after anything
/// that changes it. The rows cross the thread as plain data; the marks are attached on the
/// event loop, and the whole table is kept where the search box can narrow it without asking
/// the engine once per keystroke.
fn reload_keys(ui_weak: slint::Weak<AppWindow>) {
    off(ui_weak, load_providers, move |ui, rows: Vec<KeyData>| {
        let first = rows.first().map(|r| r.id.clone());
        if let Ok(mut store) = key_store().lock() {
            *store = rows;
        }
        let saved = key_store().lock().map(|s| s.iter().filter(|r| r.has_key).count()).unwrap_or(0);
        ui.set_keys_saved_count(digits(&format!("{saved}")).into());
        let shown = filter_keys(&ui.get_key_filter().to_lowercase(), ui.get_keys_saved_only());
        ui.set_keys(std::rc::Rc::new(slint::VecModel::from(shown)).into());
        if ui.get_key_sel().is_empty() {
            if let Some(id) = first {
                ui.set_key_sel(id.clone().into());
                ui.invoke_keys_models_load(id.into());
            }
        }
    });
}

/// The rows whose id or name carries the search text, as the window draws them. An empty
/// needle shows everything, in the engine's order, because that order is the catalogue's.
/// The models the open popup is showing, before the search narrows them. Kept here rather
/// than re-asked of the engine: 1,463 rows are already in hand, and a search that costs a
/// request per keystroke is a search nobody uses.
fn model_store() -> &'static std::sync::Mutex<Vec<ModelRow>> {
    static STORE: std::sync::OnceLock<std::sync::Mutex<Vec<ModelRow>>> = std::sync::OnceLock::new();
    STORE.get_or_init(|| std::sync::Mutex::new(Vec::new()))
}

/// The models whose name carries the search text, as the popup draws them.
fn filter_models(needle: &str, band: i32) -> Vec<ModelRow> {
    // let-else rather than a match: the match's arms let the compiler infer the guard as `!`,
    // which is how a working filter became a hard error the moment it was touched.
    let Ok(store) = model_store().lock() else { return Vec::new() };
    let needle = needle.trim().to_lowercase();
    // The generated struct is not Clone, so each row is rebuilt from its own fields. Written as
    // a loop rather than a chain: the chain's types were inferred through the guard and the
    // compiler settled on `!`, which turned a working filter into a hard error the moment it
    // was touched.
    let mut out: Vec<ModelRow> = Vec::new();
    for m in store.iter() {
        // The band is the list's own band, never a band worked out here: a model that states
        // no size is only ever in band 4.
        let in_band = band < 0 || m.band == band;
        if in_band && (needle.is_empty() || m.label.to_lowercase().contains(&needle)) {
            out.push(ModelRow {
                label: m.label.clone(), sub: m.sub.clone(), provider: m.provider.clone(),
                model: m.model.clone(), base: m.base.clone(), kind: m.kind.clone(),
                axis: m.axis.clone(), band: m.band,
                // Read from the file each time: the store is what the provider said, and the
                // tick is what the person said, and the second one changes without the first.
                ticked: is_ticked(&m.provider, &m.model),
            });
        }
    }
    out
}

/// Puts the keys list on screen from the store, and with it the three things a person needs
/// to trust the list: how many of the visible models are ticked, which axis the bands mean,
/// and how many models state no size at all.
fn refresh_key_models(ui: &AppWindow) {
    let band = ui.get_key_band();
    let needle = ui.get_key_model_filter().to_lowercase();
    let mut shown = filter_models(&needle, band);
    // The rows in the store carry the tick they were built with; the ticks file is what a press
    // changes. Reading it here is what makes the count, the master tick and every row agree with
    // the file the press just wrote. Without it the press lands and the file changes while the
    // page keeps drawing the old flags - a control that answers the mouse and looks dead, which
    // is worse than a dead one: the person presses twice and then stops trusting the page.
    for row in &mut shown {
        row.ticked = is_ticked(row.provider.as_str(), row.model.as_str());
    }
    let axis = shown.iter().map(|r| r.axis.to_string()).find(|a| !a.is_empty()).unwrap_or_default();
    let unknown = shown.iter().filter(|r| r.axis == "param" && r.band == 4).count();
    let ticked = shown.iter().filter(|r| r.ticked).count();
    let total = shown.len();
    ui.set_key_models(std::rc::Rc::new(slint::VecModel::from(shown)).into());
    ui.set_key_size_axis(axis.into());
    ui.set_key_unknown(
        if unknown > 0 {
            trf(format!("مش معروف · {}", digits(&format!("{unknown}"))), format!("not known · {unknown}"))
        } else {
            trf("مش معروف".to_string(), "not known".to_string())
        }.into());
    ui.set_key_ticked_note(
        trf(format!("محدَّد {} من {}", digits(&format!("{ticked}")), digits(&format!("{total}"))),
            format!("{ticked} of {total} ticked")).into());
    ui.set_key_all_ticked(total > 0 && ticked == total);
    let all = model_store().lock().map(|s| s.len()).unwrap_or(0);
    ui.set_key_shown_note(
        if all == 0 {
            String::new()
        } else if total == all {
            trf(format!("بيّن كل الـ {}", digits(&format!("{all}"))), format!("showing all {all}")).into()
        } else {
            trf(format!("بيّن {} من {}", digits(&format!("{total}")), digits(&format!("{all}"))),
                format!("showing {total} of {all}")).into()
        }.into());
}

fn filter_keys(needle: &str, saved_only: bool) -> Vec<KeyRow> {
    let store = match key_store().lock() {
        Ok(store) => store,
        Err(_) => return Vec::new(),
    };
    let needle = needle.trim().to_lowercase();
    let picked: Vec<KeyData> = store.iter()
        .filter(|r| !saved_only || r.has_key)
        .filter(|r| needle.is_empty()
                    || r.id.to_lowercase().contains(&needle)
                    || r.label.to_lowercase().contains(&needle))
        .map(|r| KeyData {
            id: r.id.clone(), label: r.label.clone(), state: r.state.clone(),
            callable: r.callable, detail: r.detail.clone(), light: r.light,
            site: r.site.clone(), site_label: r.site_label.clone(),
            mark: r.mark.clone(), tint: r.tint,
            fingerprint: r.fingerprint.clone(), has_key: r.has_key,
            models_count: r.models_count, models_listed: r.models_listed,
        })
        .collect();
    to_key_rows(picked)
}

// The clipboard has no API in Slint 1.19, so it goes through the Windows clipboard
// directly. Nothing is linked at build time that a machine might not have: user32 is
// always there, and a failure to copy says so instead of pretending.
#[cfg(windows)]
mod clip {
    use std::ffi::c_void;
    type Hwnd = *mut c_void;
    #[link(name = "user32")]
    extern "system" {
        fn OpenClipboard(h: Hwnd) -> i32;
        fn EmptyClipboard() -> i32;
        fn SetClipboardData(fmt: u32, mem: *mut c_void) -> *mut c_void;
        fn CloseClipboard() -> i32;
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn GlobalAlloc(flags: u32, bytes: usize) -> *mut c_void;
        fn GlobalLock(mem: *mut c_void) -> *mut c_void;
        fn GlobalUnlock(mem: *mut c_void) -> i32;
    }
    pub fn copy(text: &str) -> bool {
        let utf16: Vec<u16> = text.encode_utf16().chain(std::iter::once(0)).collect();
        let bytes = utf16.len() * 2;
        unsafe {
            if OpenClipboard(std::ptr::null_mut()) == 0 {
                return false;
            }
            EmptyClipboard();
            let mem = GlobalAlloc(0x0042, bytes); // GMEM_MOVEABLE | GMEM_ZEROINIT
            if mem.is_null() {
                CloseClipboard();
                return false;
            }
            let dst = GlobalLock(mem) as *mut u16;
            if dst.is_null() {
                CloseClipboard();
                return false;
            }
            std::ptr::copy_nonoverlapping(utf16.as_ptr(), dst, utf16.len());
            GlobalUnlock(mem);
            let ok = !SetClipboardData(13, mem).is_null(); // CF_UNICODETEXT
            CloseClipboard();
            ok
        }
    }
}
#[cfg(not(windows))]
mod clip {
    pub fn copy(_text: &str) -> bool {
        false
    }
}

// Recording. Windows' own waveIn API, resolved from winmm - no crate for a recorder.
// 16 kHz, mono, 16-bit: what the engine's transcribe route wants, and small enough that
// a minute is under two megabytes.
//
// The device only ever writes into buffers it was handed with waveInAddBuffer. A buffer
// that is prepared and started without being added is never filled: Windows throws the
// audio away and dwBytesRecorded stays zero, which is what made every press in the last
// trial end as "too short". So the buffers are queued here, and the capture thread hands
// each one straight back as it fills, which also means a long press keeps recording
// instead of stopping when the first buffer is full.
#[cfg(windows)]
mod rec {
    use std::ffi::c_void;
    use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
    use std::sync::{mpsc, Arc, Mutex};

    type HWaveIn = *mut c_void;

    #[repr(C)]
    struct WaveFormatEx {
        tag: u16,
        channels: u16,
        rate: u32,
        avg_bytes: u32,
        block_align: u16,
        bits: u16,
        cb_size: u16,
    }

    #[repr(C)]
    struct WaveHdr {
        data: *mut u8,
        len: u32,
        recorded: u32,
        user: usize,
        flags: u32,
        loops: u32,
        next: *mut WaveHdr,
        reserved: usize,
    }

    const WAVE_MAPPER: u32 = 0xFFFF_FFFF;
    const WAVE_FORMAT_PCM: u16 = 1;
    const CALLBACK_NULL: u32 = 0;
    const WHDR_DONE: u32 = 0x0000_0001;
    /// The bit the driver requires on a header it is handed again. Clearing the flags before
    /// a re-add wiped this too, and every re-add after the first full buffer failed in
    /// silence: the queue drained and the recording stopped growing while the meter moved.
    const WHDR_PREPARED: u32 = 0x0000_0002;

    /// One queued buffer: a fifth of a second at 16 kHz mono 16-bit. Two seconds was right for
    /// a recording that was only ever sent once it ended; a live line that arrives in two-second
    /// lumps is a line that updates twice a sentence. The same eight seconds of cushion, in more
    /// and smaller buffers, which every driver on Windows takes.
    const CHUNK: usize = 16_000 * 2 / 5;
    /// How many sit in the device at once. The capture thread tops them up every 20 ms, so
    /// this is the cushion for a slow tick and not the length of a recording.
    const CHUNKS: usize = 40;
    /// Sixty seconds of speech, the same ceiling the single buffer had.
    const MAX_BYTES: usize = 16_000 * 2 * 60;
    /// What counts as speech worth transcribing: 0.4 s at 16 kHz mono 16-bit, 12 800
    /// bytes. The number before this was 16_000 / 4, a quarter of a second, which is not a
    /// word in any language and rejected a press that had barely started. The sentence the
    /// person sees is unchanged; the bar for it moved to where a person can reach it.
    const MIN_BYTES: usize = 16_000 * 2 * 4 / 10;

    /// What Windows says an input device is called, so the screen can name the one it opened
    /// instead of saying "the microphone" about a device nobody chose.
    #[repr(C)]
    struct WaveInCapsW {
        mid: u16,
        pid: u16,
        version: u32,
        name: [u16; 32],
        formats: u32,
        channels: u16,
        reserved: u16,
    }

    static OPENED: Mutex<String> = Mutex::new(String::new());

    /// Every input device this machine has, in the order Windows numbers them. Empty when
    /// there is none - the screen then says so instead of offering a list of nothing.
    pub fn devices() -> Vec<String> {
        let n = unsafe { waveInGetNumDevs() };
        let mut out = Vec::new();
        for i in 0..n as usize {
            let mut caps = WaveInCapsW {
                mid: 0, pid: 0, version: 0, name: [0; 32], formats: 0, channels: 0, reserved: 0,
            };
            let rc = unsafe { waveInGetDevCapsW(i, &mut caps, std::mem::size_of::<WaveInCapsW>() as u32) };
            if rc != 0 { continue; }
            let len = caps.name.iter().position(|&c| c == 0).unwrap_or(caps.name.len());
            out.push(String::from_utf16_lossy(&caps.name[..len]));
        }
        out
    }

    /// The name of the device the current (or last) recording opened.
    pub fn opened() -> String {
        OPENED.lock().map(|g| g.clone()).unwrap_or_default()
    }

    #[link(name = "winmm")]
    extern "system" {
        fn waveInGetNumDevs() -> u32;
        fn waveInGetDevCapsW(device: usize, caps: *mut WaveInCapsW, size: u32) -> u32;
        fn waveInOpen(handle: *mut HWaveIn, device: u32, fmt: *const WaveFormatEx,
                      callback: usize, instance: usize, flags: u32) -> u32;
        fn waveInPrepareHeader(handle: HWaveIn, hdr: *mut WaveHdr, size: u32) -> u32;
        fn waveInAddBuffer(handle: HWaveIn, hdr: *mut WaveHdr, size: u32) -> u32;
        fn waveInStart(handle: HWaveIn) -> u32;
        fn waveInStop(handle: HWaveIn) -> u32;
        fn waveInReset(handle: HWaveIn) -> u32;
        fn waveInUnprepareHeader(handle: HWaveIn, hdr: *mut WaveHdr, size: u32) -> u32;
        fn waveInClose(handle: HWaveIn) -> u32;
    }

    /// The device and the buffers it writes into, held as one value so the thread that
    /// drains it owns both. A device handle and the raw pointers inside the headers are not
    /// `Send` on their own; the capture thread is the only thing that touches them after
    /// `start` returns, which is what makes this sound.
    struct Device {
        handle: HWaveIn,
        bufs: Vec<(Box<WaveHdr>, Vec<u8>)>,
    }

    unsafe impl Send for Device {}

    /// The window's half of a recording: the switch the capture thread reads, the level it
    /// last measured, and the clip it sends back. The device and its buffers never leave the
    /// capture thread.
    struct Session {
        stop: Arc<AtomicBool>,
        level: Arc<AtomicU32>,
        clip: mpsc::Receiver<Result<Vec<u8>, String>>,
        worker: std::thread::JoinHandle<()>,
    }

    static SESSION: Mutex<Option<Session>> = Mutex::new(None);

    /// Where the tap waits between being asked for and the device opening. The press asks for
    /// it before the capture thread exists, because the thread is what fills it.
    static TAP: Mutex<Option<mpsc::Sender<Vec<u8>>>> = Mutex::new(None);

    /// A receiver of the audio as it arrives. Called once per press, before `start`, and
    /// nothing at all happens when the device then refuses to open: the receiver disconnects
    /// and the live line ends by itself.
    pub fn tap() -> Option<mpsc::Receiver<Vec<u8>>> {
        let (tx, rx) = mpsc::channel();
        if let Ok(mut held) = TAP.lock() {
            *held = Some(tx);
        }
        Some(rx)
    }

    pub fn recording() -> bool {
        SESSION.lock().map(|g| g.is_some()).unwrap_or(false)
    }

    /// The loudest sample the capture thread saw since its last tick, 0.0 to 1.0: what the
    /// pill's meter draws. Zero when nothing is recording, so the meter falls the moment a
    /// press ends.
    pub fn level() -> f32 {
        SESSION
            .lock()
            .ok()
            .and_then(|g| g.as_ref().map(|s| f32::from_bits(s.level.load(Ordering::Relaxed))))
            .unwrap_or(0.0)
    }

    /// Open the default input, queue the buffers, start, and hand the device to a thread
    /// that drains it. Every failure is the driver's own code, carried up so the screen can
    /// say what happened instead of nothing.
    pub fn start(device: u32) -> Result<(), String> {
        let fmt = WaveFormatEx {
            tag: WAVE_FORMAT_PCM,
            channels: 1,
            rate: 16_000,
            avg_bytes: 16_000 * 2,
            block_align: 2,
            bits: 16,
            cb_size: 0,
        };
        let mut handle: HWaveIn = std::ptr::null_mut();
        let rc = unsafe {
            waveInOpen(&mut handle, device, &fmt, 0, 0, CALLBACK_NULL)
        };
        if rc != 0 {
            return Err(format!("waveInOpen {rc}"));
        }
        if let Ok(mut g) = OPENED.lock() {
            let all = devices();
            *g = if device == WAVE_MAPPER {
                all.into_iter().next().unwrap_or_default()
            } else {
                all.get(device as usize).cloned().unwrap_or_default()
            };
        }
        let size = std::mem::size_of::<WaveHdr>() as u32;
        let mut device = Device { handle, bufs: Vec::with_capacity(CHUNKS) };
        for _ in 0..CHUNKS {
            let mut buf = vec![0u8; CHUNK];
            let mut hdr: Box<WaveHdr> = Box::new(WaveHdr {
                data: buf.as_mut_ptr(),
                len: CHUNK as u32,
                recorded: 0,
                user: 0,
                flags: 0,
                loops: 0,
                next: std::ptr::null_mut(),
                reserved: 0,
            });
            let rc = unsafe { waveInPrepareHeader(device.handle, &mut *hdr, size) };
            if rc != 0 {
                release(&mut device, size);
                return Err(format!("waveInPrepareHeader {rc}"));
            }
            let rc = unsafe { waveInAddBuffer(device.handle, &mut *hdr, size) };
            if rc != 0 {
                unsafe { waveInUnprepareHeader(device.handle, &mut *hdr, size) };
                release(&mut device, size);
                return Err(format!("waveInAddBuffer {rc}"));
            }
            device.bufs.push((hdr, buf));
        }
        let rc = unsafe { waveInStart(device.handle) };
        if rc != 0 {
            release(&mut device, size);
            return Err(format!("waveInStart {rc}"));
        }
        let stop = Arc::new(AtomicBool::new(false));
        let level = Arc::new(AtomicU32::new(0));
        let (tx, clip) = mpsc::channel();
        let tap = TAP.lock().ok().and_then(|mut held| held.take());
        let worker = {
            let stop = stop.clone();
            let level = level.clone();
            std::thread::spawn(move || {
                let out = drain(device, &stop, &level, tap);
                let _ = tx.send(out);
            })
        };
        if let Ok(mut held) = SESSION.lock() {
            *held = Some(Session { stop, level, clip, worker });
        }
        Ok(())
    }

    /// Ask the capture thread to stop and hand the clip back. This returns at once: the
    /// answer arrives on the receiver, so a driver that never answers cannot freeze the
    /// window the way the old two-second wait did.
    pub fn stop() -> mpsc::Receiver<Result<Vec<u8>, String>> {
        let taken = SESSION.lock().ok().and_then(|mut g| g.take());
        let Some(session) = taken else {
            let (tx, clip) = mpsc::channel();
            let _ = tx.send(Err("nothing is recording".to_string()));
            return clip;
        };
        session.stop.store(true, Ordering::Relaxed);
        let Session { clip, worker, .. } = session;
        // Joining belongs to a thread of its own: the capture thread closes the device and
        // sends the clip before it ends, and nothing on the window waits for it.
        std::thread::spawn(move || {
            let _ = worker.join();
        });
        clip
    }

    /// Unprepare and close on the way out of a failed start, so a refused device leaves no
    /// handle and no prepared header behind.
    fn release(device: &mut Device, size: u32) {
        for (hdr, _) in device.bufs.iter_mut() {
            unsafe { waveInUnprepareHeader(device.handle, &mut **hdr, size) };
        }
        unsafe { waveInClose(device.handle) };
    }

    /// The capture thread: hand every full buffer back and keep the queue topped up until
    /// the window says stop, then take what the driver still holds and close the device.
    fn drain(device: Device, stop: &AtomicBool, level: &AtomicU32,
             tap: Option<mpsc::Sender<Vec<u8>>>) -> Result<Vec<u8>, String> {
        let Device { handle, mut bufs } = device;
        let size = std::mem::size_of::<WaveHdr>() as u32;
        let mut pcm: Vec<u8> = Vec::with_capacity(MAX_BYTES);
        while !stop.load(Ordering::Relaxed) {
            let mut peak = 0u16;
            for (hdr, buf) in bufs.iter_mut() {
                if hdr.flags & WHDR_DONE == 0 {
                    continue;
                }
                let n = (hdr.recorded as usize).min(buf.len());
                if n > 0 {
                    peak = peak.max(peak_of(&buf[..n]));
                    // The live line hears the audio here, before it is even kept: a reader that
                    // is behind loses chunks and never holds up the driver.
                    if let Some(tx) = tap.as_ref() {
                        let _ = tx.send(buf[..n].to_vec());
                    }
                    if pcm.len() < MAX_BYTES {
                        let take = n.min(MAX_BYTES - pcm.len());
                        pcm.extend_from_slice(&buf[..take]);
                    }
                }
                // The same buffer goes straight back in: it is still prepared, and the
                // device has finished with it. WHDR_PREPARED stays - a header without it is
                // refused by the driver, and the refusal used to be dropped on the floor.
                hdr.flags = WHDR_PREPARED;
                hdr.recorded = 0;
                let rc = unsafe { waveInAddBuffer(handle, &mut **hdr, size) };
                if rc != 0 {
                    eprintln!("microphone: the driver refused a returned buffer ({rc})");
                }
            }
            let shown = if peak > 0 {
                peak as f32 / 32768.0
            } else {
                f32::from_bits(level.load(Ordering::Relaxed)) * 0.6
            };
            level.store(shown.to_bits(), Ordering::Relaxed);
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        unsafe {
            waveInStop(handle);
            // A reset is what makes the driver hand every queued buffer back with its
            // count; a stop alone leaves the last one open.
            waveInReset(handle);
        }
        let mut waited = 0;
        while bufs.iter().any(|(h, _)| h.flags & WHDR_DONE == 0) && waited < 1000 {
            std::thread::sleep(std::time::Duration::from_millis(10));
            waited += 10;
        }
        for (hdr, buf) in bufs.iter_mut() {
            let n = (hdr.recorded as usize).min(buf.len());
            if hdr.flags & WHDR_DONE != 0 && n > 0 && pcm.len() < MAX_BYTES {
                let take = n.min(MAX_BYTES - pcm.len());
                pcm.extend_from_slice(&buf[..take]);
            }
            unsafe { waveInUnprepareHeader(handle, &mut **hdr, size) };
        }
        unsafe { waveInClose(handle) };
        level.store(0f32.to_bits(), Ordering::Relaxed);
        // Nothing at all is a different fault from a press that was too short, and they are
        // fixed in different places: no bytes means the device the app opened is not the
        // microphone he spoke into. Saying "too short" there blames his press.
        if pcm.is_empty() {
            return Err("no_audio".to_string());
        }
        if pcm.len() < MIN_BYTES {
            return Err("too_short".to_string());
        }
        Ok(wav(&pcm))
    }

    /// The loudest sample in a chunk of 16-bit PCM, as a positive number.
    fn peak_of(bytes: &[u8]) -> u16 {
        bytes
            .chunks_exact(2)
            .map(|c| i16::from_le_bytes([c[0], c[1]]).unsigned_abs())
            .max()
            .unwrap_or(0)
    }

    /// A 44-byte RIFF header in front of the PCM the driver wrote.
    fn wav(pcm: &[u8]) -> Vec<u8> {
        let mut out = Vec::with_capacity(44 + pcm.len());
        let data_len = pcm.len() as u32;
        out.extend_from_slice(b"RIFF");
        out.extend_from_slice(&(36 + data_len).to_le_bytes());
        out.extend_from_slice(b"WAVEfmt ");
        out.extend_from_slice(&16u32.to_le_bytes());
        out.extend_from_slice(&1u16.to_le_bytes());
        out.extend_from_slice(&1u16.to_le_bytes());
        out.extend_from_slice(&16_000u32.to_le_bytes());
        out.extend_from_slice(&(16_000u32 * 2).to_le_bytes());
        out.extend_from_slice(&2u16.to_le_bytes());
        out.extend_from_slice(&16u16.to_le_bytes());
        out.extend_from_slice(b"data");
        out.extend_from_slice(&data_len.to_le_bytes());
        out.extend_from_slice(pcm);
        out
    }
}
#[cfg(not(windows))]
mod rec {
    use std::sync::mpsc;

    pub fn recording() -> bool {
        false
    }
    pub fn level() -> f32 {
        0.0
    }
    pub fn devices() -> Vec<String> {
        Vec::new()
    }
    pub fn opened() -> String {
        String::new()
    }
    pub fn start(_device: u32) -> Result<(), String> {
        // A harness on a platform with no recorder can still photograph the state the press
        // draws before the device is opened: this holds the open for a moment and then fails
        // the way it always does. Nothing on Windows reads this.
        if std::env::var("PROTO_MIC_SLOW").is_ok() {
            std::thread::sleep(std::time::Duration::from_millis(1500));
        }
        Err("recording runs on Windows only".to_string())
    }
    pub fn stop() -> mpsc::Receiver<Result<Vec<u8>, String>> {
        let (tx, clip) = mpsc::channel();
        let _ = tx.send(Err("recording runs on Windows only".to_string()));
        clip
    }
    /// No microphone, no live line. The press still answers; it just has nothing to say live.
    pub fn tap() -> Option<mpsc::Receiver<Vec<u8>>> {
        None
    }
}

/// What a voice attempt says when it did not produce text. One function, so the press
/// and the file-driven test cannot drift apart, and so no branch is ever silent.
fn voice_refusal(code: u32, msg: &str) -> String {
    // Lower-cased first: the engine says "No voice model is installed", and a
    // case-sensitive check missed it and fell through to the generic refusal - which is
    // the silent-in-the-important-way failure this line exists to prevent.
    let said = msg.to_lowercase();
    let missing_model = said.contains("voice model")
        || said.contains("voice_models")
        || said.contains("registry")
        || said.contains("not installed");
    // A missing binary and a missing model look identical to the person pressing the
    // button and are fixed in different places, so each says which one it is. Both carry
    // the engine's own sentence in brackets, and that sentence names the exact path that
    // was checked.
    let missing_binary = said.contains("whisper binary")
        || said.contains("whisper-cli")
        || said.contains("backend_not_built");
    // One rule for every branch below: the screen is Arabic, and the engine's own words go
    // to the log. A branch says what happened and what to do about it in Arabic; the raw
    // sentence, which is the engine's and is in English, is one line up in the log. The
    // branch decides rather than a match against the wording, because a differently worded
    // engine message used to put the quote back on the screen - and the transport branch
    // and the generic refusal put it there on every wording.
    if !msg.is_empty() {
        eprintln!("voice: the engine said: {msg}");
    }
    if code == 0 {
        // Nothing answered, so there is no engine sentence to act on: what a person needs
        // is that the app could not reach the engine, and where the detail is.
        tr("مش قادر أوصل للمحرّك — التفاصيل في سجل المحرّك.",
           "cannot reach the engine - the details are in the engine log").to_string()
    } else if missing_binary {
        tr("برنامج الصوت مش جوه النسخة دي، ومن غيره الميك مش هيشتغل.",
           "the whisper binary is not in this build, and the mic cannot work without it").to_string()
    } else if missing_model {
        tr("موديل الصوت مش متثبت أو مش في مكانه — نزّله من الإعدادات، وبعدها الميك شغّال.",
           "the voice model is not installed or not where it should be - download one from Settings and the mic works").to_string()
    } else if code == 200 {
        tr("مسمعتش كلام في التسجيل.", "no speech in the recording").to_string()
    } else {
        trf(format!("المحرّك رفض التسجيل ({code}) — التفاصيل في سجل المحرّك."),
            format!("the engine refused the recording ({code}) - the details are in the engine log")).to_string()
    }
}



/// Where a finished transcription goes: the chat's box, the arena's capsule, or the judge's
/// field. The note lines are separate for the same reason - a failure has to be visible on
/// the screen where the press happened.
fn put_text(ui: &AppWindow, field: u8, text: String) {
    match field {
        0 => ui.set_draft(text.into()),
        1 => ui.set_arena_draft(text.into()),
        _ => ui.set_judge_draft(text.into()),
    }
}

fn put_note(ui: &AppWindow, field: u8, line: String) {
    match field {
        0 => ui.set_attach_note(line.into()),
        1 => ui.set_arena_note(line.into()),
        _ => ui.set_judge_note(line.into()),
    }
}

/// Letters of the script a clip is supposed to have been spoken in.
fn arabic_letters(text: &str) -> usize {
    text.chars().filter(|c| ('\u{0600}'..='\u{06FF}').contains(c)).count()
}

fn latin_letters(text: &str) -> usize {
    text.chars().filter(|c| c.is_ascii_alphabetic()).count()
}

/// How much recognisable text a result carries: letters and digits, of any script.
fn recognisable(text: &str) -> usize {
    text.chars().filter(|c| c.is_alphanumeric()).count()
}

/// The Arabic model answered in Latin letters: it was the wrong model for what was said,
/// and the transcript is its guess at a language it does not know.
///
/// Predominantly Latin, not purely: the real failure this exists for came back as
/// "voice text soell أي نهر what for for you can do" - thirty Latin letters with two Arabic
/// words in the middle, so a check for "no Arabic at all" would never have fired on it. A
/// genuine Arabic transcript that happens to carry one English word stays well under the
/// ratio, which is what keeps the second pass rare.
fn wrong_script(text: &str, language: &str) -> bool {
    language.to_ascii_lowercase().starts_with("ar")
        && latin_letters(text) >= 3
        && latin_letters(text) > arabic_letters(text)
}

/// One clip through the engine, with the fallback that makes an Arabic-set microphone honest.
///
/// The shell sends a concrete language, never "auto" (the detector left the payload on
/// purpose), so an Arabic-set mic sends English speech to an Arabic CTC model and gets back
/// nonsense with no second chance. When that happens - and only then, because a second pass
/// costs a second full transcription of the same clip - the clip goes through the English
/// model too, and the result with more recognisable text wins. A refusal on the second pass
/// keeps the first answer: a fallback that can lose the answer it was rescuing is worse than
/// none.
fn transcribe_clip(bytes: &[u8], language: &str) -> Result<String, (u32, String)> {
    let ask = |lang: &str| -> Result<String, (u32, String)> {
        let body = serde_json::json!({ "audio_b64": b64(bytes), "language": lang });
        match http_with_timeout("POST", "/v1/audio/transcribe", Some(&body), HTTP_MODEL_TIMEOUT_SECONDS) {
            Ok((200, v)) => Ok(v.as_ref().and_then(|x| x.get("text")).and_then(|x| x.as_str())
                .unwrap_or("").trim().to_string()),
            Ok((code, v)) => {
                let msg = v.as_ref().and_then(|x| x.get("error"))
                    .and_then(|e| e.get("message")).and_then(|x| x.as_str())
                    .or_else(|| v.as_ref().and_then(|x| x.get("message")).and_then(|x| x.as_str()))
                    .unwrap_or("").to_string();
                Err((code as u32, msg))
            }
            Err(e) => Err((0, e)),
        }
    };
    let first = ask(language)?;
    if !wrong_script(&first, language) {
        return Ok(first);
    }
    match ask("en") {
        Ok(second) => {
            // The comparison is the app's own, not the engine's: whichever result carries more
            // recognisable text is the one the person is shown.
            let keep_second = recognisable(&second) > recognisable(&first);
            println!("VOICE fallback: {language} gave \"{first}\", en gave \"{second}\", kept {}",
                     if keep_second { "en" } else { language });
            Ok(if keep_second { second } else { first })
        }
        Err((code, why)) => {
            println!("VOICE fallback: en pass refused ({code}: {why}); keeping the {language} answer");
            Ok(first)
        }
    }
}

/// The live line of the press that is running, so the press that ends it can stop it. One at a
/// time, which is what one microphone is.
static LIVE_DONE: std::sync::Mutex<Option<std::sync::Arc<std::sync::atomic::AtomicBool>>> =
    std::sync::Mutex::new(None);

/// The live line: the same audio, decoded while he is still speaking.
///
/// It is an aid and never the answer. The whole-clip pass that runs when the press ends is what
/// puts text in the composer, because that one hears the sentence from its first word. This
/// thread only writes the pill, and every way it can fail is silent on purpose: a sentence about
/// a live path that could not start, printed in the middle of a dictation, is the app breaking
/// its own silence to say nothing useful.
///
/// The flag it returns is set when the press is over: a line that arrives after the composer has
/// the real transcript must not put itself back on screen.
fn live_start(ui_weak: slint::Weak<AppWindow>, field: u8, rx: mpsc::Receiver<Vec<u8>>)
    -> std::sync::Arc<std::sync::atomic::AtomicBool> {
    use std::sync::atomic::{AtomicBool, Ordering};
    let done = std::sync::Arc::new(AtomicBool::new(false));
    let finished = done.clone();
    std::thread::spawn(move || {
        if field != 0 {
            return;  // the chat's pill is the one that has a place to put a live line
        }
        let body = serde_json::json!({ "language": voice_lang_effective() });
        let Ok((code, opened)) = http_with_timeout("POST", "/v1/audio/stream/open", Some(&body), 10)
        else { return };
        if code != 200 {
            return;
        }
        let sid = opened.as_ref().and_then(|v| v.get("session")).and_then(|x| x.as_str())
            .unwrap_or("").to_string();
        if sid.is_empty() {
            return;
        }
        // One feed per hop: 0.8 s of 16 kHz mono 16-bit, which is the step the engine decodes on.
        const HOP_BYTES: usize = 16_000 / 5 * 2 * 4;
        let mut pending: Vec<u8> = Vec::new();
        loop {
            match rx.recv_timeout(std::time::Duration::from_millis(200)) {
                Ok(bytes) => pending.extend_from_slice(&bytes),
                Err(mpsc::RecvTimeoutError::Timeout) => {}
                Err(mpsc::RecvTimeoutError::Disconnected) => break,
            }
            if finished.load(Ordering::Relaxed) || pending.len() < HOP_BYTES {
                if finished.load(Ordering::Relaxed) {
                    break;
                }
                continue;
            }
            let chunk = std::mem::take(&mut pending);
            let body = serde_json::json!({ "session": sid, "pcm_b64": b64(&chunk) });
            let Ok((code, said)) = http_with_timeout("POST", "/v1/audio/stream/feed", Some(&body), 10)
            else { break };
            if code != 200 {
                break;
            }
            let text = said.as_ref().and_then(|v| v.get("text")).and_then(|x| x.as_str())
                .unwrap_or("").to_string();
            if text.is_empty() || finished.load(Ordering::Relaxed) {
                continue;
            }
            let weak = ui_weak.clone();
            let flag = finished.clone();
            let _ = slint::invoke_from_event_loop(move || {
                if flag.load(Ordering::Relaxed) {
                    return;
                }
                if let Some(ui) = weak.upgrade() {
                    ui.set_live_text(text.into());
                }
            });
        }
        // The press is over: the process goes, and so does the line - the whole-clip pass is
        // about to put the real one in the composer.
        let body = serde_json::json!({ "session": sid });
        let _ = http_with_timeout("POST", "/v1/audio/stream/close", Some(&body), 10);
        if !finished.load(Ordering::Relaxed) {
            let weak = ui_weak.clone();
            let _ = slint::invoke_from_event_loop(move || {
                if let Some(ui) = weak.upgrade() {
                    ui.set_live_text("".into());
                }
            });
        }
    });
    done
}

/// One press of a microphone, wherever it is: starts recording, stops and transcribes, or
/// says in Arabic why it cannot. The chat's pill also carries the accent and the meter while
/// it records; the arena and the judge have only their own line, so their press says what it
/// is doing there.
fn voice_press(ui_weak: slint::Weak<AppWindow>,
               mic_opening: std::sync::Arc<std::sync::atomic::AtomicBool>, field: u8) {
    let say = move |ui: &AppWindow, line: String| put_note(ui, field, line);
    let listening = |ui: &AppWindow| {
        if field == 0 {
            ui.set_mic_on(true);
            ui.set_mic_level(0.0);
        }
    };
    let idle = |ui: &AppWindow| {
        if field == 0 {
            ui.set_mic_on(false);
            ui.set_mic_level(0.0);
        }
    };
    if rec::recording() {
        let clip = rec::stop();
        // Nothing the live line says from here can be newer than the whole-clip answer that is
        // about to arrive, so it stops talking now rather than after it.
        if let Ok(held) = LIVE_DONE.lock() {
            if let Some(flag) = held.as_ref() {
                flag.store(true, std::sync::atomic::Ordering::Relaxed);
            }
        }
        if let Some(ui) = ui_weak.upgrade() {
            idle(&ui);
            say(&ui, tr("بجهّز التسجيل وبفرّغه…", "preparing the recording and transcribing…").to_string());
        }
        let ui_for_apply = ui_weak.clone();
        off(ui_weak.clone(), move || {
            let bytes = match clip.recv_timeout(std::time::Duration::from_secs(3)) {
                Ok(Ok(b)) => b,
                Ok(Err(e)) if e == "no_audio" => return VoiceOutcome::NoAudio(rec::opened()),
                Ok(Err(e)) if e == "too_short" => return VoiceOutcome::TooShort,
                Ok(Err(e)) => return VoiceOutcome::Stopped(e),
                Err(_) => {
                    return VoiceOutcome::Stopped(
                        "the microphone did not answer within three seconds".to_string(),
                    )
                }
            };
            match transcribe_clip(&bytes, &voice_lang_effective()) {
                Ok(text) => VoiceOutcome::Text(text),
                Err((code, msg)) => VoiceOutcome::Refused(code, msg),
            }
        }, move |ui, out| {
            let _ = &ui_for_apply;
            ui.set_live_text("".into());
            match out {
                VoiceOutcome::Text(text) if !text.is_empty() => {
                    put_text(ui, field, text);
                    put_note(ui, field, tr("اتكتب اللي قلته.", "what you said is in the box").to_string());
                }
                VoiceOutcome::Text(_) => {
                    put_note(ui, field, voice_refusal(200, ""));
                }
                VoiceOutcome::NoAudio(dev) => {
                    put_note(ui, field, no_audio_line(&dev));
                }
                VoiceOutcome::TooShort => {
                    put_note(ui, field, tr("التسجيل قصير جدًا — اضغط، اتكلّم، واضغط تاني.", "the recording is too short").to_string());
                }
                VoiceOutcome::Stopped(e) => {
                    put_note(ui, field, trf(format!("التسجيل وقف: {e}"), format!("recording stopped: {e}")));
                }
                // Never silence, and never a generic "try again": the engine's own reason,
                // and what to do about it when it is a missing model.
                VoiceOutcome::Refused(code, msg) => {
                    put_note(ui, field, voice_refusal(code, &msg));
                }
            }
        });
    } else if mic_opening.swap(true, std::sync::atomic::Ordering::SeqCst) {
        // A press while the device is still opening is not a second open.
        return;
    } else {
        // The press answers the press: the state is drawn before the device is touched.
        // waveInOpen and the eight buffers take seconds on a Bluetooth headset or a device
        // another program is holding, and while they ran the window drew nothing at all.
        if let Some(ui) = ui_weak.upgrade() {
            listening(&ui);
            say(&ui, tr("بسجّل… اضغط تاني لما تخلص.", "recording - press again when you are done").to_string());
        }
        // The live line starts with the recording and never decides the text that is kept: the
        // whole-clip pass below replaces it, because that one hears the sentence from its start.
        if field == 0 {
            if let Some(rx) = rec::tap() {
                let flag = live_start(ui_weak.clone(), field, rx);
                if let Ok(mut held) = LIVE_DONE.lock() {
                    *held = Some(flag);
                }
            }
        }
        let opening = mic_opening.clone();
        off(ui_weak.clone(), move || rec::start(voice_device()), move |ui, res| {
            opening.store(false, std::sync::atomic::Ordering::SeqCst);
            if let Err(e) = res {
                if field == 0 {
                    ui.set_mic_on(false);
                    ui.set_mic_level(0.0);
                }
                put_note(ui, field, trf(
                    format!("مش قادر أفتح الميكروفون ({e}) — اتأكد إنه متوصل ومش مستخدم في برنامج تاني."),
                    format!("cannot open the microphone ({e})"),
                ));
            }
        });
    }
}

/// The sentence for a device that opened and delivered nothing: the device's own name, and
/// the two things that cause it. It is not "the recording is too short" - that blamed his
/// press for a device the app had picked for him.
fn no_audio_line(dev: &str) -> String {
    let dev = if dev.is_empty() { tr("الافتراضي", "the default one").to_string() } else { dev.to_string() };
    trf(
        format!("الميك «{dev}» اتفتح بس مجاش منه صوت. اتأكد إنه هو جهاز التسجيل الافتراضي في ويندوز، وإن البرنامج مسموح له يستخدم الميك."),
        format!("the microphone \"{dev}\" opened but no audio arrived from it - check that it is Windows' default recording device and that this app is allowed to use the microphone"),
    )
}

/// What one press of the microphone produced, in the four shapes the screen can show. The
/// two failures are kept apart on purpose: a clip under the window's own minimum is a
/// different thing from a refusal that came back from the engine, and only the second one
/// carries the engine's sentence.
enum VoiceOutcome {
    Text(String),
    /// The device opened and not one byte arrived: the wrong device, or one the system is
    /// not letting this program hear.
    NoAudio(String),
    TooShort,
    Stopped(String),
    Refused(u32, String),
}

/// The prefs file the launcher and both interfaces share.
/// Where the conversation is kept: one JSON object per line, beside the preferences.
fn chat_log_path() -> std::path::PathBuf {
    match conv_current() {
        Some(id) => conversations_dir().join(format!("{id}.jsonl")),
        None => prefs_path().with_file_name("chat.jsonl"),
    }
}

/// The file the log is rotated to when it grows past its cap. Rotation is a rename, never a
/// rewrite: a rewrite that fails takes the whole conversation with it.
fn chat_log_rotated() -> std::path::PathBuf {
    match conv_current() {
        Some(id) => conversations_dir().join(format!("{id}.1.jsonl")),
        None => prefs_path().with_file_name("chat.1.jsonl"),
    }
}

// ---- the conversation store -------------------------------------------------------------
//
// One directory beside the preferences, one append-only file per conversation, in the line
// format the single chat log already used. There is no index and nothing is rewritten: the
// list the column shows is read off the files themselves, so a file copied in or restored
// from a backup appears in the column without a migration step, and a file removed by hand
// leaves nothing behind that claims it is still there.

/// Where the conversations live.
fn conversations_dir() -> std::path::PathBuf {
    prefs_path().with_file_name("conversations")
}

/// The conversation the window is on. A small file rather than a field in the preferences:
/// it is the one piece of state the store owns, and it sits with the files it names.
fn conv_current() -> Option<String> {
    let raw = std::fs::read_to_string(conversations_dir().join("current")).ok()?;
    let id = raw.trim().to_string();
    if id.is_empty() || !conversations_dir().join(format!("{id}.jsonl")).is_file() {
        return None;
    }
    Some(id)
}

fn conv_set_current(id: &str) {
    let dir = conversations_dir();
    let _ = std::fs::create_dir_all(&dir);
    let _ = std::fs::write(dir.join("current"), id.as_bytes());
}

/// One conversation as the column needs it, before the days are laid around it.
struct ConvFile {
    id: String,
    title: String,
    /// The last message's own timestamp, as the file wrote it.
    at: String,
    /// Every word in the file, folded once at scan time, so the search field searches the
    /// conversation and not only its name.
    body: String,
    count: usize,
}

/// The title a conversation takes from its own first words: the first message, cut at a
/// word boundary rather than through a word, with the sentence's own punctuation dropped.
/// A conversation whose first thing was an attachment is named by that file.
fn conv_title_of(text: &str, fallback: &str) -> String {
    let flat = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if flat.is_empty() {
        return fallback.to_string();
    }
    let mut out = String::new();
    for word in flat.split(' ') {
        let would = out.chars().count() + if out.is_empty() { 0 } else { 1 } + word.chars().count();
        if !out.is_empty() && would > 44 {
            break;
        }
        if !out.is_empty() {
            out.push(' ');
        }
        out.push_str(word);
    }
    let mut s: String = out.chars().take(46).collect();
    while s.ends_with(|c: char| "،,.؛;:".contains(c)) {
        s.pop();
    }
    s
}

/// The same letters written two ways are the same word: a search that misses «مقارنة»
/// because the file has «مقارنه» is a search that lies about the file.
fn fold_ar(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        let c = match ch {
            'أ' | 'إ' | 'آ' | 'ٱ' => 'ا',
            'ة' => 'ه',
            'ى' => 'ي',
            'ؤ' => 'و',
            'ئ' => 'ي',
            '\u{064B}'..='\u{0652}' | '\u{0670}' | '\u{0640}' => continue,
            other => other,
        };
        for low in c.to_lowercase() {
            out.push(low);
        }
    }
    out
}

/// Days since the epoch for a calendar date, and back again. The engine writes its
/// timestamps as a local ISO string; a day is the first ten characters of one.
fn days_from_civil(y: i64, m: u32, d: u32) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = (y - era * 400) as i64;
    let mp = if m > 2 { m - 3 } else { m + 9 } as i64;
    let doy = (153 * mp + 2) / 5 + d as i64 - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146097 + doe - 719468
}

fn civil_from_days(z: i64) -> (i64, u32, u32) {
    let z = z + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (if m <= 2 { y + 1 } else { y }, m, d)
}

fn today_days() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| (d.as_secs() / 86400) as i64)
        .unwrap_or(0)
}

/// The day a conversation belongs to, from its own last timestamp. An unreadable one is
/// today rather than nowhere: a row with no day would fall out of the list.
fn conv_day(at: &str) -> i64 {
    let b = at.as_bytes();
    if b.len() >= 10 {
        let y = at[0..4].parse::<i64>();
        let m = at[5..7].parse::<u32>();
        let d = at[8..10].parse::<u32>();
        if let (Ok(y), Ok(m), Ok(d)) = (y, m, d) {
            return days_from_civil(y, m, d);
        }
    }
    today_days()
}

const AR_MONTHS: [&str; 12] = [
    "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
    "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
];

fn conv_day_label(day: i64, en: bool) -> String {
    let today = today_days();
    if day == today {
        return if en { "Today".into() } else { "اليوم".into() };
    }
    if day == today - 1 {
        return if en { "Yesterday".into() } else { "أمس".into() };
    }
    let (_y, m, d) = civil_from_days(day);
    if en {
        const EN_MONTHS: [&str; 12] = [
            "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
        ];
        format!("{} {}", d, EN_MONTHS[(m as usize).saturating_sub(1).min(11)])
    } else {
        format!("{} {}", d, AR_MONTHS[(m as usize).saturating_sub(1).min(11)])
    }
}

/// The time a conversation's last message was written, as a clock face.
fn conv_clock(at: &str) -> String {
    if at.len() >= 16 {
        at[11..16].to_string()
    } else {
        String::new()
    }
}

/// Every conversation on disk, newest first by the time of its last message.
fn conv_scan() -> Vec<ConvFile> {
    let dir = conversations_dir();
    let mut out: Vec<ConvFile> = Vec::new();
    let Ok(entries) = std::fs::read_dir(&dir) else {
        return out;
    };
    for e in entries.flatten() {
        let path = e.path();
        if path.extension().and_then(|x| x.to_str()) != Some("jsonl") {
            continue;
        }
        let Some(id) = path.file_stem().and_then(|x| x.to_str()).map(|s| s.to_string()) else {
            continue;
        };
        let Ok(raw) = std::fs::read_to_string(&path) else {
            continue;
        };
        let mut named = String::new();
        let mut first_text = String::new();
        let mut first_file = String::new();
        let mut at = String::new();
        let mut count = 0usize;
        let mut body = String::new();
        for line in raw.lines() {
            let Ok(v) = serde_json::from_str::<serde_json::Value>(line) else {
                continue;
            };
            if let Some(t) = v.get("t").and_then(|x| x.as_str()) {
                if t == "title" {
                    if let Some(s) = v.get("text").and_then(|x| x.as_str()) {
                        named = s.to_string();
                    }
                }
                continue;
            }
            let text = v.get("text").and_then(|x| x.as_str()).unwrap_or("");
            if first_text.is_empty() && !text.trim().is_empty() {
                first_text = text.to_string();
            }
            if first_file.is_empty() {
                if let Some(f) = v
                    .get("files")
                    .and_then(|x| x.as_array())
                    .and_then(|a| a.first())
                    .and_then(|f| f.get("name"))
                    .and_then(|x| x.as_str())
                {
                    first_file = f.to_string();
                }
            }
            if let Some(s) = v.get("at").and_then(|x| x.as_str()) {
                at = s.to_string();
            }
            if !text.is_empty() {
                count += 1;
                body.push_str(&fold_ar(text));
                body.push(' ');
                if body.len() > 20000 {
                    body.truncate(20000);
                }
            }
        }
        if count == 0 && named.is_empty() {
            continue;
        }
        let fallback = if first_file.is_empty() {
            "محادثة جديدة".to_string()
        } else {
            first_file
        };
        let title = if named.is_empty() {
            conv_title_of(&first_text, &fallback)
        } else {
            named
        };
        out.push(ConvFile { id, title, at, body, count });
    }
    out.sort_by(|a, b| b.at.cmp(&a.at));
    out
}

/// The rows the column draws: a day, then the conversations of that day, then the next day.
/// A query that matches nothing produces no rows at all, which is the honest answer to it.
fn conv_rows(files: &[ConvFile], sel: &str, ask: &str, query: &str, en: bool) -> Vec<Conv> {
    let q = fold_ar(query.trim());
    let mut rows: Vec<Conv> = Vec::new();
    let mut last_day = i64::MIN;
    for f in files {
        if !q.is_empty() && !fold_ar(&f.title).contains(&q) && !f.body.contains(&q) {
            continue;
        }
        let day = conv_day(&f.at);
        if day != last_day {
            last_day = day;
            rows.push(Conv {
                head: true,
                label: conv_day_label(day, en).into(),
                id: "".into(),
                title: "".into(),
                when: "".into(),
                count: 0,
                sel: false,
                ask: false,
            });
        }
        rows.push(Conv {
            head: false,
            label: "".into(),
            id: f.id.clone().into(),
            title: f.title.clone().into(),
            when: conv_clock(&f.at).into(),
            count: f.count as i32,
            sel: f.id == sel,
            ask: f.id == ask,
        });
    }
    rows
}

/// A new conversation's name: the moment it was started, which is unique, sorts with the
/// others, and can be read by a person who opens the folder.
fn conv_new_id() -> String {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let (y, m, d) = civil_from_days((secs / 86400) as i64);
    let rem = secs % 86400;
    format!("{:04}-{:02}-{:02}-{:02}{:02}", y, m, d, rem / 3600, (rem % 3600) / 60)
}

/// The first run of a build that has conversations: the one chat log that existed before is
/// moved, not copied and not rewritten, into the store and becomes the conversation the
/// window is on. A rename keeps every byte it had, including the lines that will not parse.
fn conv_ensure() {
    let dir = conversations_dir();
    let _ = std::fs::create_dir_all(&dir);
    let has_any = std::fs::read_dir(&dir)
        .map(|it| it.flatten().any(|e| e.path().extension().and_then(|x| x.to_str()) == Some("jsonl")))
        .unwrap_or(false);
    if !has_any {
        let legacy = prefs_path().with_file_name("chat.jsonl");
        if legacy.is_file() {
            let (saved, _bad) = load_chat_at(&legacy);
            let at = saved
                .iter()
                .filter_map(|m| m.get("at").and_then(|x| x.as_str()))
                .next()
                .unwrap_or("");
            let id = if at.len() >= 10 { at[0..10].to_string() } else { "chat".to_string() };
            let to = dir.join(format!("{id}.jsonl"));
            if std::fs::rename(&legacy, &to).is_ok() {
                conv_set_current(&id);
                println!("chat: the one log became the first conversation, {}", to.display());
            }
        }
    }
    if conv_current().is_none() {
        if let Some(first) = conv_scan().first() {
            conv_set_current(&first.id.clone());
        }
    }
}

/// About two megabytes, which is months of conversation and still a file a person could open.
const CHAT_LOG_CAP: u64 = 2 * 1024 * 1024;

/// Everything that could be a secret, taken out before it is written rather than after it is
/// read. The chat is the person's own words, and people paste keys into chat boxes.
fn redact(text: &str) -> String {
    let session_token = std::env::var("PROTO_SESSION").ok()
        .and_then(|p| std::fs::read_to_string(p).ok())
        .and_then(|raw| serde_json::from_str::<serde_json::Value>(&raw).ok())
        .and_then(|v| v.get("token").and_then(|x| x.as_str()).map(|t| t.to_string()))
        .unwrap_or_default();
    redact_with(text, &session_token)
}

/// The same, with the engine's own token given rather than looked up, so it can be tested.
fn redact_with(text: &str, session_token: &str) -> String {
    let mut out = Vec::new();
    for word in text.split_inclusive(char::is_whitespace) {
        let bare = word.trim_end();
        let tail = &word[bare.len()..];
        out.push(format!("{}{}", mask_word(bare, &session_token), tail));
    }
    out.concat()
}

/// One word, masked if it looks like a credential: a known prefix, the engine's own session
/// token, or a long run of characters with both letters and digits in it.
fn mask_word(word: &str, session_token: &str) -> String {
    const MASK: &str = "•••";
    if word.is_empty() {
        return String::new();
    }
    if !session_token.is_empty() && word.contains(session_token) {
        return word.replace(session_token, MASK);
    }
    let prefixed = ["sk-", "ghp_", "gho_", "xoxb-", "AKIA", "AIza", "Bearer"];
    if prefixed.iter().any(|p| word.starts_with(p)) {
        return format!("{MASK}{}", "");
    }
    let core = word.trim_matches(|c: char| !c.is_ascii_alphanumeric() && c != '_' && c != '-');
    let long_enough = core.len() >= 32;
    let has_digit = core.chars().any(|c| c.is_ascii_digit());
    let has_upper = core.chars().any(|c| c.is_ascii_uppercase());
    let token_shaped = core.chars().all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-' || c == '=' || c == '+');
    if long_enough && has_digit && has_upper && token_shaped {
        return word.replace(core, MASK);
    }
    word.to_string()
}

/// One line appended. The file is opened for append and closed each time, so two windows
/// both add to it without a lock and without either losing what it wrote.
fn append_chat(entry: &serde_json::Value) {
    let path = chat_log_path();
    if path.as_os_str().is_empty() {
        return;
    }
    append_chat_at(&path, entry);
}

/// The append itself, on the path it is given, so a test can use its own file.
fn append_chat_at(path: &std::path::Path, entry: &serde_json::Value) {
    if let Ok(meta) = std::fs::metadata(path) {
        if meta.len() > CHAT_LOG_CAP {
            // Rotate, do not rewrite: the old file keeps everything it had, and a failed
            // rename leaves the log exactly where it was.
            let _ = std::fs::rename(path, path.with_file_name("chat.1.jsonl"));
        }
    }
    let mut line = serde_json::to_string(entry).unwrap_or_default();
    line.push('\n');
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(path) {
        use std::io::Write as _;
        let _ = f.write_all(line.as_bytes());
    }
}

/// The conversation as it was left, oldest first, with the set-aside note merged onto the
/// message it belongs to. A line that will not parse is skipped and counted: the file is
/// never rewritten, so nothing is lost by starting again from what does parse.
fn load_chat() -> (Vec<serde_json::Value>, usize) {
    load_chat_at(&chat_log_path())
}

/// The read itself, on the path it is given.
fn load_chat_at(path: &std::path::Path) -> (Vec<serde_json::Value>, usize) {
    let raw = match std::fs::read_to_string(path) {
        Ok(r) => r,
        Err(_) => return (Vec::new(), 0),
    };
    let mut out: Vec<serde_json::Value> = Vec::new();
    let mut bad = 0usize;
    for line in raw.lines() {
        if line.trim().is_empty() {
            continue;
        }
        let v: serde_json::Value = match serde_json::from_str(line) {
            Ok(v) => v,
            Err(_) => { bad += 1; continue; }
        };
        let note = v.get("note").and_then(|x| x.as_str());
        let id = v.get("id").and_then(|x| x.as_u64());
        if let (Some(note), Some(id), None) = (note, id, v.get("text")) {
            if let Some(existing) = out.iter_mut().rev().find(|m| m.get("id").and_then(|x| x.as_u64()) == Some(id)) {
                if let Some(obj) = existing.as_object_mut() {
                    obj.insert("note".into(), serde_json::json!(note));
                }
                continue;
            }
        }
        out.push(v);
    }
    (out, bad)
}

/// The next message number: one past the highest already in the file.
fn next_message_id() -> u64 {
    let (saved, _) = load_chat();
    saved.iter().filter_map(|m| m.get("id").and_then(|x| x.as_u64())).max().unwrap_or(0) + 1
}

/// A saved message, as the transcript draws it. A picture whose file is gone keeps its name
/// and its chip rather than vanishing from the history.
fn msg_from_saved(v: &serde_json::Value) -> Msg {
    let text = v.get("text").and_then(|x| x.as_str()).unwrap_or("");
    let files: Vec<Att> = v.get("files").and_then(|x| x.as_array()).cloned().unwrap_or_default()
        .iter()
        .map(|f| Att {
            path: f.get("path").and_then(|x| x.as_str()).unwrap_or("").to_string(),
            name: f.get("name").and_then(|x| x.as_str()).unwrap_or("").to_string(),
            size: 0,
            kind: f.get("kind").and_then(|x| x.as_str()).unwrap_or("").to_string(),
            mime: String::new(),
        })
        .collect();
    Msg {
        mine: v.get("mine").and_then(|x| x.as_bool()).unwrap_or(false),
        opening: v.get("opening").and_then(|x| x.as_bool()).unwrap_or(false),
        text: text.into(),
        model: v.get("model").and_then(|x| x.as_str()).unwrap_or("").into(),
        tokens: v.get("tokens").and_then(|x| x.as_i64()).unwrap_or(0) as i32,
        note: v.get("note").and_then(|x| x.as_str()).unwrap_or("").into(),
        image: "".into(),
        picture: slint::Image::default(),
        blocks: rows_of(text),
        pics: std::rc::Rc::new(slint::VecModel::from(pics_of(&files))).into(),
    }
}

/// The picture he chose for the account row, or nothing when he has not chosen one. The
/// file is copied beside the prefs when it is picked, so the avatar survives the original
/// being moved or deleted; a saved path that no longer resolves draws nothing rather than
/// an empty circle.
fn saved_avatar() -> Option<slint::Image> {
    let path = std::env::var("PROTO_PREFS").unwrap_or_default();
    let raw = std::fs::read_to_string(&path).ok()?;
    let v: serde_json::Value = serde_json::from_str(&raw).ok()?;
    let saved = v.get("avatar").and_then(|x| x.as_str()).unwrap_or("");
    if saved.is_empty() {
        return None;
    }
    let image = slint::Image::load_from_path(std::path::Path::new(saved)).ok()?;
    if image.size().width == 0 {
        return None;
    }
    Some(image)
}

/// Copies the picture he picked beside the prefs file and writes down where it went, so the
/// choice outlives the file it came from. Returns the path that was written.
fn keep_avatar(chosen: &str) -> Option<String> {
    let source = std::path::Path::new(chosen);
    let ext = source.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_else(|| "png".into());
    let target = prefs_path().with_file_name(format!("avatar.{ext}"));
    std::fs::copy(source, &target).ok()?;
    let path = std::env::var("PROTO_PREFS").unwrap_or_default();
    if path.is_empty() {
        return None;
    }
    let mut v: serde_json::Value = std::fs::read_to_string(&path).ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_else(|| serde_json::json!({}));
    if let Some(obj) = v.as_object_mut() {
        obj.insert("avatar".into(), serde_json::json!(target.to_string_lossy()));
    }
    let tmp = format!("{path}.tmp");
    std::fs::write(&tmp, serde_json::to_string_pretty(&v).unwrap_or_default()).ok()?;
    std::fs::rename(&tmp, &path).ok()?;
    Some(target.to_string_lossy().to_string())
}

fn prefs_path() -> std::path::PathBuf {
    std::path::PathBuf::from(std::env::var("PROTO_PREFS").unwrap_or_default())
}

/// The folder this shell writes one report into per arena turn, beside the prefs.
fn reports_dir() -> std::path::PathBuf {
    prefs_path().with_file_name("reports")
}

/// The line the chat opens with, in his own words (21:52 EET 21 December, Telegram 210801749),
/// and three things this build can actually do: a drawing read in the Core, the Arena, and a
/// file in the workspace. Nothing is offered here that the program cannot do.
/// The opening split into the line and the offers, so the page can draw the line as a
/// sentence and each offer as something to press. The words are the ones `opening_text`
/// writes, in the same order; only the "1) " in front of an offer is gone, because the pill
/// is what says it is the first thing to press.
fn opening_parts(text: &str) -> (String, Vec<String>) {
    let mut lines = text.lines();
    let head = lines.next().unwrap_or("").trim().to_string();
    let offers = lines
        .map(|l| l.trim())
        .filter(|l| !l.is_empty())
        .map(|l| {
            let mut rest = l;
            for mark in ["1)", "2)", "3)", "4)", "5)"] {
                if let Some(after) = rest.strip_prefix(mark) {
                    rest = after.trim();
                    break;
                }
            }
            rest.to_string()
        })
        .collect();
    (head, offers)
}

fn opening_text(en: bool) -> String {
    if en {
        "Hello, I am Continuum, here to help you, engineer — where shall we start?\n\
         1) Open a drawing in the Core and read it\n\
         2) Ask more than one model and compare (the Arena)\n\
         3) Ask me about a file in the workspace".to_string()
    } else {
        "أهلاً أنا كونتينيوم هنا لمساعدتك يا بشمهندس — تحب نبدأ بإيه؟\n\
         1) افتح رسمة في النواة وأقراها\n\
         2) اسأل أكتر من موديل ونقارن (الساحة)\n\
         3) اسألني عن ملف في مساحة العمل".to_string()
    }
}

/// The moment a report is written, in the shape the page already prints: the same
/// civil-from-days the conversation ids use, so no date library is needed for it.
fn stamp_now() -> String {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let (y, m, d) = civil_from_days((secs / 86400) as i64);
    let rem = secs % 86400;
    format!("{:04}-{:02}-{:02}T{:02}:{:02}:{:02}", y, m, d, rem / 3600, (rem % 3600) / 60, rem % 60)
}

/// One report per answered turn. The page existed and nothing ever wrote there - `reports_dir`
/// was read and printed and never written - so the tab was empty whatever the app did, and the
/// claim in the comment above it ("one report per arena turn") was true of the interface this
/// one replaced and of nothing here. A turn that answered writes one file, in the four fields
/// the page draws; a turn that failed writes none, because a failure is already on the note
/// line above the input and a report is what an answer left behind.
fn report_write_turn(question: &str, answer: &str, model: &str, tokens: u32) {
    let dir = reports_dir();
    let _ = std::fs::create_dir_all(&dir);
    let stamp = stamp_now();
    let name = stamp.replace(':', "-");
    let row = serde_json::json!({
        "ts": stamp,
        "title": format!("{model} · {tokens}"),
        "question": question,
        "answer": answer,
    });
    if let Ok(mut f) = std::fs::File::create(dir.join(format!("{name}.json"))) {
        use std::io::Write;
        let _ = f.write_all(serde_json::to_string_pretty(&row).unwrap_or_default().as_bytes());
        let _ = f.flush();
    }
}

/// What the person asked, read back from the conversation file by the message's own id. The
/// question is written to disk before the turn is sent, so it is there when the answer lands;
/// an id that is not in the file gives an empty question rather than a guess.
fn question_of_message(id: u64) -> String {
    let (saved, _) = load_chat();
    saved
        .iter()
        .find(|m| m.get("id").and_then(|x| x.as_u64()) == Some(id))
        .and_then(|m| m.get("text").and_then(|x| x.as_str()))
        .unwrap_or("")
        .to_string()
}

/// The reports already written, newest first: title, when, question, answer. Nothing
/// here is invented - a report is a file the shell wrote, and a file that will not parse
/// is named rather than skipped.
fn reports_rows() -> (Vec<(String, String, String, String)>, String) {
    let dir = reports_dir();
    let rd = match std::fs::read_dir(&dir) {
        Ok(r) => r,
        Err(_) => return (Vec::new(), trf(format!("مفيش تقارير لسة · {}", dir.display()), format!("no reports yet · {}", dir.display()))),
    };
    let mut rows: Vec<(String, String, String, String)> = Vec::new();
    let mut broken = 0usize;
    for e in rd.flatten() {
        let p = e.path();
        if p.extension().and_then(|x| x.to_str()) != Some("json") {
            continue;
        }
        match std::fs::read_to_string(&p).ok().and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok()) {
            Some(v) => {
                let g = |k: &str| v.get(k).and_then(|x| x.as_str()).unwrap_or("").to_string();
                let when = g("ts").replace('T', " ");
                rows.push((g("title"), when.chars().take(16).collect(), g("question"), g("answer")));
            }
            None => broken += 1,
        }
    }
    rows.sort_by(|a, b| b.1.cmp(&a.1));
    let status = if rows.is_empty() {
        trf(format!("مفيش تقارير لسة · {}", dir.display()), format!("no reports yet · {}", dir.display()))
    } else if broken > 0 {
        trf(format!("{} تقرير · و{broken} ملف مش مقروء", rows.len()), format!("{} reports · and {broken} file(s) that would not parse", rows.len()))
    } else {
        trf(format!("{} تقرير · {}", rows.len(), dir.display()), format!("{} reports · {}", rows.len(), dir.display()))
    };
    (rows, status)
}

/// The projects folder: the setting wins, then the folder beside the prefs, the same
/// order the other interface uses, so both show the same files.
fn projects_dir() -> std::path::PathBuf {
    if let Ok(p) = std::env::var("PROTO_PROJECTS") {
        if !p.trim().is_empty() {
            return std::path::PathBuf::from(p);
        }
    }
    let prefs = std::fs::read_to_string(prefs_path()).ok()
        .and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok());
    if let Some(p) = prefs.as_ref().and_then(|v| v.get("projects")).and_then(|x| x.as_str()) {
        if !p.trim().is_empty() {
            return std::path::PathBuf::from(p);
        }
    }
    prefs_path().with_file_name("projects")
}

/// The files in that folder, as the folder has them: name, size, and what the file says
/// about itself when it parses. A file that will not parse is a row with the reason.
fn workspace_rows() -> (Vec<(String, String, String)>, String) {
    let dir = projects_dir();
    let rd = match std::fs::read_dir(&dir) {
        Ok(r) => r,
        Err(_) => return (Vec::new(), trf(format!("المجلد مش موجود: {}", dir.display()), format!("the folder is not there: {}", dir.display()))),
    };
    let mut rows: Vec<(String, String, String)> = Vec::new();
    for e in rd.flatten() {
        let p = e.path();
        if !p.is_file() {
            continue;
        }
        let name = p.file_name().and_then(|x| x.to_str()).unwrap_or("").to_string();
        let size = e.metadata().map(|m| human_size(m.len())).unwrap_or_default();
        let note = match std::fs::read_to_string(&p).ok().and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok()) {
            Some(v) => {
                let n = |k: &str| v.get(k).and_then(|x| x.as_u64());
                let mut parts: Vec<String> = Vec::new();
                if let Some(c) = n("elements").or_else(|| n("element_count")) {
                    parts.push(trf(format!("{c} عنصر"), format!("{c} elements")));
                }
                if let Some(l) = n("levels").or_else(|| n("level_count")) {
                    parts.push(trf(format!("{l} مستوى"), format!("{l} levels")));
                }
                if let Some(u) = v.get("units").and_then(|x| x.as_str()) {
                    if !u.is_empty() {
                        parts.push(trf(format!("وحدة {u}"), format!("units {u}")));
                    }
                }
                if parts.is_empty() {
                    trf("ملف JSON مقروء".to_string(), "a JSON file that parses".to_string())
                } else {
                    parts.join(" · ")
                }
            }
            None => trf("مش مقروء كـ JSON".to_string(), "not readable as JSON".to_string()),
        };
        rows.push((name, size, note));
        if rows.len() >= 200 {
            break;
        }
    }
    rows.sort_by(|a, b| a.0.cmp(&b.0));
    let status = if rows.is_empty() {
        trf(format!("مفيش ملفات في {}", dir.display()), format!("no files in {}", dir.display()))
    } else {
        trf(format!("{} ملف · {}", rows.len(), dir.display()), format!("{} files · {}", rows.len(), dir.display()))
    };
    (rows, status)
}

/// One small file the payload carries, read from beside the exe or one folder up.
///
/// The installed layout puts the exe in `{app}\shell`, so a payload file is either beside it
/// or one folder above it. An empty answer means the file is not there, and every caller
/// treats that as "no row" rather than as an empty value to print.
fn payload_file(name: &str) -> String {
    let exe = std::env::current_exe().ok();
    let mut dirs: Vec<std::path::PathBuf> = Vec::new();
    if let Some(d) = exe.as_ref().and_then(|p| p.parent()) {
        dirs.push(d.to_path_buf());
        if let Some(up) = d.parent() {
            dirs.push(up.to_path_buf());
        }
    }
    for d in dirs {
        if let Ok(t) = std::fs::read_to_string(d.join(name)) {
            let t = t.trim().to_string();
            if !t.is_empty() {
                return t;
            }
        }
    }
    String::new()
}

/// The day this build was published, from the payload's own build.txt.
///
/// It is written by the same step that writes version.txt, so the number and the date cannot
/// disagree. Empty when the payload carries no stamp: the page then draws no date row at all,
/// because a file's own timestamp under the word "published" is a wrong date with a right name.
fn about_published() -> String {
    payload_file("build.txt")
}

/// The geometry kernel this payload ships: its own version file, and its licence beside it.
/// Nothing here is typed into the shell, so the row cannot drift away from the binary.
fn about_kernel() -> String {
    let version = payload_file("sculta/version.txt");
    if version.is_empty() {
        return String::new();
    }
    format!("Sculta {version} · GPL-3.0-or-later")
}

/// The version this app is: the payload's own version.txt, read from beside the exe.
fn about_version() -> String {
    let exe = std::env::current_exe().ok();
    let mut dirs: Vec<std::path::PathBuf> = Vec::new();
    if let Some(d) = exe.as_ref().and_then(|p| p.parent()) {
        dirs.push(d.to_path_buf());
        if let Some(up) = d.parent() {
            dirs.push(up.to_path_buf());
        }
    }
    for d in dirs {
        if let Ok(t) = std::fs::read_to_string(d.join("version.txt")) {
            let t = t.trim().to_string();
            if !t.is_empty() {
                return format!("Continuum {t}");
            }
        }
    }
    format!("Continuum {}", env!("CARGO_PKG_VERSION"))
}

/// Where the app lives: its own folder first, then the one above it. The installer's
/// state file and version.txt both sit in that folder, and neither is typed into the shell.
fn app_dirs() -> Vec<std::path::PathBuf> {
    let mut dirs = Vec::new();
    if let Some(d) = std::env::current_exe().ok().and_then(|p| p.parent().map(|d| d.to_path_buf())) {
        if let Some(up) = d.parent() {
            dirs.push(up.to_path_buf());
        }
        dirs.push(d);
    }
    dirs
}

/// The version this copy is, from version.txt beside the exe. The frame harness may name
/// one, because the build it runs is not an install and has no version.txt.
fn app_version() -> String {
    #[cfg(feature = "frames")]
    if let Ok(v) = std::env::var("PROTO_APP_VERSION") {
        if !v.trim().is_empty() {
            return v.trim().to_string();
        }
    }
    for d in app_dirs() {
        if let Ok(t) = std::fs::read_to_string(d.join("version.txt")) {
            let t = t.trim().to_string();
            if !t.is_empty() {
                return t;
            }
        }
    }
    // No fallback to the crate's own version: Cargo.toml said 0.4.4 while the build was 0.5.8,
    // so a copy shipped without version.txt told the person a version it was not. Amr's rule,
    // decided 20 Dec: a wrong number is worse than a missing one.
    tr("غير معروف", "unknown").to_string()
}

/// Is `candidate` a newer version than `current`? Compared field by field as numbers, so
/// 0.5.10 is newer than 0.5.9 and not older, which a string comparison gets wrong.
fn version_is_newer(candidate: &str, current: &str) -> bool {
    let parse = |v: &str| -> Vec<u64> {
        v.trim().trim_start_matches('v').split('.')
            .map(|p| p.chars().take_while(|c| c.is_ascii_digit()).collect::<String>())
            .map(|p| p.parse::<u64>().unwrap_or(0))
            .collect()
    };
    let a = parse(candidate);
    let b = parse(current);
    for i in 0..a.len().max(b.len()) {
        let x = a.get(i).copied().unwrap_or(0);
        let y = b.get(i).copied().unwrap_or(0);
        if x != y {
            return x > y;
        }
    }
    false
}

/// A downloaded update waiting for a press, or nothing. The installer lane's rule, kept
/// exactly: complete must be true, ready must be a non-empty version, and it must be newer
/// than this copy. A file that cannot be parsed, or that is missing a field, is nothing
/// waiting rather than an error to show - it is written while the app may be reading it.
fn update_waiting() -> Option<(String, u64, String)> {
    let mut paths: Vec<std::path::PathBuf> = Vec::new();
    #[cfg(feature = "frames")]
    if let Ok(p) = std::env::var("PROTO_UPDATE_STATE") {
        paths.push(std::path::PathBuf::from(p));
    }
    if paths.is_empty() {
        paths = app_dirs().into_iter().map(|d| d.join("data").join("update-state.json")).collect();
    }
    for path in paths {
        let Ok(text) = std::fs::read_to_string(&path) else { continue };
        let Ok(v) = serde_json::from_str::<serde_json::Value>(&text) else { return None };
        let complete = v.get("complete").and_then(|x| x.as_bool()).unwrap_or(false);
        let ready = v.get("ready").and_then(|x| x.as_str()).unwrap_or("").trim().to_string();
        if !complete || ready.is_empty() {
            return None;
        }
        if !version_is_newer(&ready, &app_version()) {
            return None;
        }
        let size = v.get("size").and_then(|x| x.as_u64()).unwrap_or(0);
        let failed = v.get("last_error").and_then(|x| x.as_str()).unwrap_or("").trim().to_string();
        return Some((ready, size, failed));
    }
    None
}

/// The prompt's sentence: what pressing does, in his words and with the number that is
/// known. A failed attempt says so and says the file is still there to try again.
fn update_sentence(version: &str, size: u64, failed: &str) -> String {
    if !failed.is_empty() {
        return trf(
            format!("التحديث {version} جاهز على الجهاز، وآخر محاولة فشلت: {failed} جرّب تاني من نفس الزرار، أو نزّل النسخة الكاملة من رابط التحميل."),
            format!("Update {version} is on this machine and the last attempt failed: {failed} Try again with the same button, or download the full copy from the download link."),
        );
    }
    let mib = size / (1 << 20);
    let size_line = if mib > 0 {
        trf(format!(" ({} ميجا)", digits(&mib.to_string())), format!(" ({mib} MiB)"))
    } else {
        String::new()
    };
    trf(
        format!("التحديث {version}{size_line} اتحمّل وخلص. التطبيق بيقفل البرنامج ويفتحه تاني على النسخة الجديدة؛ لحد ما تضغط، مفيش حاجة بتتغير."),
        format!("Update {version}{size_line} is downloaded and verified. Applying closes the app and opens it again on the new version; nothing changes until you press it."),
    )
}

/// Apply through the updater, never the setup file: update.ps1 -Apply re-checks the size and
/// the sha256 of what is on disk, closes the app politely, installs silently, checks
/// version.txt and relaunches. Starting the setup directly skips all of that.
fn update_apply_now() -> (i32, String) {
    let dir = match std::env::current_exe().ok().and_then(|p| p.parent().map(|d| d.to_path_buf())) {
        Some(d) => d,
        None => return (-1, trf("مش لاقي مكان البرنامج".to_string(), "cannot find where the app is".to_string())),
    };
    let script = dir.join("update.ps1");
    let script = if script.exists() {
        script
    } else {
        match dir.parent().map(|p| p.join("update.ps1")) {
            Some(p) if p.exists() => p,
            _ => {
                // The words on screen are for the person; the path is for whoever reads the log.
                eprintln!("update: no update.ps1 beside the app ({})", script.display());
                return (-1, trf(
                    "ملف التحديث مش موجود جنب البرنامج".to_string(),
                    "the updater file is not beside the app".to_string()));
            }
        }
    };
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let out = std::process::Command::new("powershell")
            .arg("-NoProfile").arg("-ExecutionPolicy").arg("Bypass")
            .arg("-File").arg(&script)
            .arg("-AppDir").arg(&dir)
            .arg("-Apply")
            .creation_flags(0x08000000)
            .output();
        return match out {
            Ok(o) => (o.status.code().unwrap_or(-1),
                      String::from_utf8_lossy(&o.stdout).trim().to_string()),
            Err(e) => (-1, format!("{e}")),
        };
    }
    #[cfg(not(windows))]
    {
        let _ = (&script, &dir);
        (-1, tr("التحديث بيتطبق على ويندوز بس", "applying an update is Windows-only").to_string())
    }
}

/// The updater's own answer, never a guess: exit 0 is up to date, 10 is a newer
/// version, 2 is an error, and the updater's own words are carried up as they are.
fn about_update() -> (i32, String) {
    let dir = match std::env::current_exe().ok().and_then(|p| p.parent().map(|d| d.to_path_buf())) {
        Some(d) => d,
        None => return (-1, trf("مش لاقي مكان البرنامج".to_string(), "cannot find where the app is".to_string())),
    };
    let script = dir.join("update.ps1");
    if !script.exists() {
        let up = dir.parent().map(|p| p.join("update.ps1"));
        let script = match up {
            Some(p) if p.exists() => p,
            _ => {
                eprintln!("update: no update.ps1 beside the app ({})", script.display());
                return (-1, trf(
                    "ملف التحديث مش موجود جنب البرنامج".to_string(),
                    "the updater file is not beside the app".to_string()));
            }
        };
        return run_updater(&script, &dir);
    }
    run_updater(&script, &dir)
}

fn run_updater(script: &std::path::Path, dir: &std::path::Path) -> (i32, String) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let out = std::process::Command::new("powershell")
            .arg("-NoProfile")
            .arg("-ExecutionPolicy")
            .arg("Bypass")
            .arg("-File")
            .arg(script)
            .arg("-AppDir")
            .arg(dir)
            .arg("-Check")
            .arg("-Force")
            .creation_flags(0x08000000)
            .output();
        return match out {
            Ok(o) => {
                let code = o.status.code().unwrap_or(-1);
                let text = String::from_utf8_lossy(&o.stdout).trim().to_string();
                let err = String::from_utf8_lossy(&o.stderr).trim().to_string();
                let said = match code {
                    0 => trf("البرنامج محدّث.".to_string(), "the app is up to date.".to_string()),
                    10 => trf("في إصدار أحدث على الإنترنت.".to_string(), "a newer version is published.".to_string()),
                    _ => trf(format!("المحدّث رجع بكود {code}"), format!("the updater returned {code}")),
                };
                let detail = if !text.is_empty() { text } else { err };
                (code, if detail.is_empty() { said } else { format!("{said} {detail}") })
            }
            Err(e) => (-1, trf(format!("مش قادر أشغّل المحدّث: {e}"), format!("cannot run the updater: {e}"))),
        };
    }
    #[cfg(not(windows))]
    {
        let _ = (script, dir);
        (-1, trf("المحدّث بيشتغل على ويندوز بس".to_string(), "the updater runs on Windows only".to_string()))
    }
}

/// A link is opened by the system's own handler, never by a browser this app chooses.
fn open_link(url: &str) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let _ = std::process::Command::new("cmd")
            .args(["/C", "start", "", url])
            .creation_flags(0x08000000)
            .spawn();
    }
    #[cfg(not(windows))]
    {
        let _ = std::process::Command::new("xdg-open").arg(url).spawn();
    }
}


// ---------------------------------------------------------------- النواة

/// One record row as the page draws it: a heading, an element, or one of an
/// element's own fields, with the colour its kind wears.
fn core_rows(rows: &[core::Row]) -> Vec<CoreRow> {
    rows.iter()
        .map(|r| CoreRow {
            head: r.kind == 0,
            a: r.a.clone().into(),
            b: r.b.clone().into(),
            c: r.c.clone().into(),
            color: core_tint(r.tint),
        })
        .collect()
}

fn core_tint(tint: i32) -> slint::Color {
    let (r, g, b) = match tint {
        1 => (0xe9, 0xec, 0xf3),
        2 => (0xec, 0xef, 0xf5),
        3 => (0x59, 0xb8, 0xad),
        4 => (0xb8, 0xc2, 0xdc),
        5 => (0x73, 0xc7, 0xf2),
        6 => (0x9e, 0xa8, 0xc0),
        7 => (0x8f, 0x95, 0xa6),
        8 => (0x4f, 0x8e, 0xf7),
        _ => return slint::Color::from_argb_u8(0, 0, 0, 0),
    };
    slint::Color::from_rgb_u8(r, g, b)
}

/// The cost of the last frame, in nanoseconds, and the drag's running totals. They are
/// statics because they are a measurement of the page, not part of the model.
static LAST_FRAME_NS: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
/// How many models one arena round asks. Amr's choice on the page: two to eight, four until he
/// says otherwise, and the model after them judges them.
static ARENA_PICK: std::sync::atomic::AtomicI32 = std::sync::atomic::AtomicI32::new(4);
static DRAG_FRAMES: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
static DRAG_NANOS: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

/// One frame's cost as the page says it: the milliseconds, the rate those imply, and the
/// sample factor the frame was drawn at. No words, so it reads the same in either
/// language, and the factor is the honest half of it: a 1x frame is a softer frame.
fn core_perf_line(ss: usize) -> String {
    let ns = LAST_FRAME_NS.load(std::sync::atomic::Ordering::Relaxed);
    if ns == 0 {
        return String::new();
    }
    let ms = ns as f64 / 1e6;
    let rate = if ms > 0.0 { 1000.0 / ms } else { 0.0 };
    format!("{ms:.1} ms · {rate:.0}/s · {ss}×")
}

/// The drag's own numbers, written once when the button comes up: how many frames the
/// drag drew, what one cost on average, and the rate that is. It goes beside the page's
/// journal, in the app's own folder, and nowhere else.
fn core_perf_log(c: &core::Core, frames: u64, nanos: u64) {
    let Some(dir) = core::journal_path().and_then(|p| p.parent().map(|d| d.to_path_buf())) else { return };
    let _ = std::fs::create_dir_all(&dir);
    let avg_ms = nanos as f64 / frames.max(1) as f64 / 1e6;
    let rate = if avg_ms > 0.0 { 1000.0 / avg_ms } else { 0.0 };
    let line = format!(
        "{}  {}x{}  {}x  {} frames  {:.1} ms each  {:.1}/s  {}\n",
        c.synced, c.view.0, c.view.1, c.ss_used, frames, avg_ms, rate, c.name
    );
    use std::io::Write;
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(dir.join("core-frame-log.txt")) {
        let _ = f.write_all(line.as_bytes());
    }
}

/// Everything the page shows, set from the one state it has.
fn core_apply(ui: &AppWindow, c: &mut core::Core) {
    ui.set_core_has_model(c.loaded);
    ui.set_core_demo(c.demo);
    ui.set_core_name(c.name.clone().into());
    ui.set_core_sync(c.synced.clone().into());
    // Set with the frame below, because how many numbers fit is a fact about the frame.
    ui.set_core_note(c.note.clone().into());
    ui.set_core_note_detail(c.note_detail.clone().into());
    ui.set_core_3d(c.mode_3d);
    ui.set_core_solid(c.solid);
    ui.set_core_details(c.details);
    ui.set_core_profile(c.profile);
    ui.set_core_clock(c.clock);
    let levels: Vec<CoreLevel> = c
        .level_rows()
        .into_iter()
        .map(|l| CoreLevel { name: l.name.into(), elev: l.elev.into(), active: l.active, on: l.on })
        .collect();
    ui.set_core_levels(slint::ModelRc::new(slint::VecModel::from(levels)));
    // One line: every sheet the file states, the one on the page marked with brackets.
    let mut line = String::new();
    for (i, name) in c.sheets.iter().enumerate() {
        if !line.is_empty() {
            line.push_str("   ·   ");
        }
        if i == c.sheet_i {
            line.push('[');
            line.push_str(name);
            line.push(']');
        } else {
            line.push_str(name);
        }
    }
    ui.set_core_sheet_line(slint::SharedString::from(line));
    ui.set_core_sheet_i(c.sheet_i as i32);

    let rows = core_rows(&c.profile_rows());
    ui.set_core_rows(slint::ModelRc::new(slint::VecModel::from(rows)));
    let hist = core_rows(&c.history);
    ui.set_core_history(slint::ModelRc::new(slint::VecModel::from(hist)));
    let dims = if c.details {
        let rows = c.dimension_rows();
        core_rows(&rows)
    } else {
        Vec::new()
    };
    ui.set_core_dim_rows(slint::ModelRc::new(slint::VecModel::from(dims)));
    let det = core_rows(&c.detail_rows());
    ui.set_core_detail_rows(slint::ModelRc::new(slint::VecModel::from(det)));
    // The status bar's own facts, from the page's state and nowhere else: the level the
    // plan is on, the sheet, the zoom, and the file's own unit. A field with nothing
    // behind it says so rather than showing a zero that looks like a measurement.
    ui.set_stat_level(if c.plan_level.is_empty() { "—".to_string() } else { c.plan_level.clone() }.into());
    let sheet = if c.sheets.is_empty() {
        "—".to_string()
    } else {
        let name = c.sheets.get(c.sheet_i).cloned().unwrap_or_default();
        format!("{}/{} {}", c.sheet_i + 1, c.sheets.len(), name)
    };
    ui.set_stat_sheet(sheet.into());
    let z = if c.mode_3d { c.zoom } else { c.plan_zoom };
    ui.set_stat_zoom(format!("{:.2}x", z).into());
    let units = c.model.as_ref().map(|m| m.units.clone()).unwrap_or_default();
    ui.set_stat_units(slint::SharedString::from(if units.is_empty() { "—".to_string() } else { units }));
    if ui.get_stat_scale().as_str().is_empty() {
        ui.set_stat_scale(core::tools::SCALES[7].into());
    }
    if c.picked.is_none() {
        ui.set_stat_coords(format!("x —   y —").into());
    }
    ui.set_core_detail_open(c.picked.is_some() && !c.profile && !c.clock);
    ui.set_core_def_key(c.def_key.clone().into());
    ui.set_core_def_kind(c.def_kind.clone().into());
    if ui.get_core_def_term().as_str() != c.def_term {
        ui.set_core_def_term(c.def_term.clone().into());
    }
    let started = std::time::Instant::now();
    let frame = c.frame();
    let frame_ns = started.elapsed().as_nanos() as u64;
    if frame.is_some() {
        LAST_FRAME_NS.store(frame_ns, std::sync::atomic::Ordering::Relaxed);
        if c.dragging {
            DRAG_FRAMES.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
            DRAG_NANOS.fetch_add(frame_ns, std::sync::atomic::Ordering::Relaxed);
        } else {
            // The button is up: one line for the record, in the app's own folder, so the
            // numbers on his machine can be sent without a console or a debug build.
            let n = DRAG_FRAMES.swap(0, std::sync::atomic::Ordering::Relaxed);
            let ns = DRAG_NANOS.swap(0, std::sync::atomic::Ordering::Relaxed);
            if n > 0 {
                core_perf_log(c, n, ns);
            }
        }
    }
    // The strip says how many dimensions carry a number the page could not write at this
    // zoom. A number that is missing from the plan is never missing from the sentence.
    let mut status = c.status.clone();
    if !c.mode_3d && c.hidden_numbers > 0 {
        status = format!(
            "{} · {}",
            status,
            trf(
                format!("{} بُعد من غير رقم على التكبير ده", c.hidden_numbers),
                format!("{} dim without a number at this zoom", c.hidden_numbers)
            )
        );
    }
    ui.set_core_status(status.into());
    ui.set_core_perf(core_perf_line(c.ss_used).into());
    let labels: Vec<CoreLabel> = c
        .labels
        .iter()
        .map(|l| CoreLabel { x: l.x, y: l.y, text: l.text.clone().into(), w: l.w })
        .collect();
    ui.set_core_labels(slint::ModelRc::new(slint::VecModel::from(labels)));
    if let Some(f) = frame {
        let buf = slint::SharedPixelBuffer::<slint::Rgba8Pixel>::clone_from_slice(&f.rgba, f.width, f.height);
        ui.set_core_img(slint::Image::from_rgba8(buf));
    }
}

/// A path as the geometry route's query takes it. A Windows path carries spaces,
/// backslashes and a colon, and a raw one cuts the query at the first space, so the
/// engine is asked about a path nobody named. Everything but an unreserved byte is
/// percent-encoded.
fn query_escape(path: &str) -> String {
    let mut out = String::with_capacity(path.len() + 8);
    for b in path.as_bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => out.push(*b as char),
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}

/// The engine's refusal as the page says it: an Arabic sentence for the reason the
/// engine gave, and the engine's own message kept underneath it. The sentence is a
/// reading of the code, never a replacement for the message: a DXF with nothing
/// recognisable carries the layers it saw in that message, and those are the fact.
fn core_refusal(code: &str, message: &str) -> (String, String) {
    let line = match code {
        "dwg_no_converter" => "الـDWG ماتقراش: مفيش محوّل dwg2dxf على الجهاز ده، والملف زي ما هو. الرسمة مش فاضية — المحوّل هو الناقص.",
        "dwg_convert_failed" => "الـDWG ماتقراش: المحوّل اشتغل ووقف. السبب تحت، والملف زي ما هو.",
        "ifc_needs_cloud" => "الـIFC مالوش قارئ على الجهاز ده: بيتقرأ على السحابة بـAutodesk Model Derivative.",
        "rvt_needs_product" => "ملف Revit بيتقرأ جوه Revit نفسه، والقارئ ده متسجّل إنه مااتجربش. مش هيفتح هنا.",
        "no_reader" => "الامتداد ده مالوش قارئ في النسخة دي.",
        "unsupported_format" => "الصفحة دي بتفتح DXF، والامتداد اللي جالك مش DXF.",
        "no_path" => "مفيش ملف متحدد.",
        "not_found" => "مفيش ملف بالمسار ده على الجهاز.",
        "not_a_file" => "المسار ده مش ملف.",
        "no_entities" => "الملف اتقرأ ومفيهوش أي عنصر في الموديل سبيس.",
        "no_elements" => "الملف اتقرأ بس مفيش فيه حوائط ولا أعمدة. الطبقات اللي شافها مكتوبة تحت: قول لي أنهي طبقة فيها الشغل.",
        "read_failed" => "الـDXF مقروءش. السبب تحت.",
        // An unknown code is not a reason to flatten every refusal into one sentence: the engine
        // named the reason, and that sentence is what he needs. The generic line is the last
        // resort, for a refusal that arrived with no words at all.
        _ if !message.trim().is_empty() => message,
        // The engine refused with a code this table does not know and no words of its own.
        // The code itself is still a fact, and a DWG has one answer worth saying: it is read
        // through a converter, and without that converter there is no reading.
        _ => return (
            format!("المحرّك رفض الرسمة (الكود: {code}). لو الملف DWG: لازم يتحوّل بـdwg2dxf على الجهاز قبل القراءة، ولو الأداة مش مسطّبة مفيش قراءة — احفظه DXF وافتحه. ولو الملف DXF: افتحه تاني، ولو رجع نفس الرفض ابعتلي اسم الملف."),
            String::new(),
        ),
    };
    (line.to_string(), message.trim().to_string())
}

/// The page's state, locked.
///
/// A poisoned lock is recovered rather than propagated. A panic inside one action poisons the
/// mutex, and `.lock().unwrap()` everywhere after it would panic too: the window would stay up
/// and answer nothing, which reads as a broken app rather than as one action that failed. So the
/// guard is taken out of the poison and the action that follows works normally.
fn lock_core(st: &std::sync::Mutex<core::Core>) -> std::sync::MutexGuard<'_, core::Core> {
    st.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// Open one drawing through the engine's own route, off the UI thread, and put the
/// answer on the page: a model through load_file, or a refusal with its reason. The
/// journal is written only when a real model really opened, so the clock tab is a
/// record of reads that happened rather than a tab over nothing.
/// The gate's counter line, on stdout, from the numbers the page's own header is drawn from.
///
/// The gate used to pass a run on the numbers the engine's route reported, and the frame of a
/// real drawing came back with one rectangle on it and zeros in the header while the route said
/// ten walls. A picture and a count that disagree cannot both be the truth, so the page prints
/// its own numbers in one line a machine reads: the same fields `core_apply` puts on screen,
/// never a second count and never a re-read of the engine. `points` is the drawn plan's own
/// vertices - what the pixels are made of - because that is the number one rectangle gives away.
///
/// Off unless PROTO_GATE_COUNTERS is set, and behind the frames feature like the other test
/// entry points: an app a person installs prints nothing, and a run that does not ask for the
/// line gets no line at all rather than a line of zeros.
#[cfg(feature = "frames")]
fn gate_counters(c: &core::Core) {
    if std::env::var("PROTO_GATE_COUNTERS").is_err() {
        return;
    }
    // The same seven the status line reads out, in the same order, plus the point count: a
    // gate that takes its number from this line has to find every kind there, or it is
    // counting a different model from the one on the page.
    let (walls, openings, columns, beams, stairs, foundations, rooms, points) = match c.model.as_ref() {
        Some(m) => (m.walls.len(), m.openings.len(), m.columns.len(), m.beams.len(),
                    m.stairs.len(), m.foundations.len(), m.rooms.len(),
                    c.plan.iter().map(|s| s.points.len()).sum::<usize>()),
        None => (0, 0, 0, 0, 0, 0, 0, 0),
    };
    println!("gate counters: walls={walls} openings={openings} columns={columns} beams={beams} \
stairs={stairs} foundations={foundations} rooms={rooms} points={points}");
}

/// The plan is fitted to the plan.
///
/// The flat drawing used to take its centre and span from the whole 3D scene, so one known
/// element far from the rest - a wall 200 m out - made the span 204,800 mm and the walls he
/// actually wanted to see came out as hairlines. The numbers are taken from the geometry the
/// plan draws, with a margin so the drawing is not edge to edge, and nothing about the model
/// changes: this decides how much of the page the drawing fills, not what the drawing is.
/// The box a drawing with no recognised element still has: every primitive of the sheet,
/// folded into one frame. Without this the page fits nothing and the file draws off-screen.
fn fit_plan_to_sheet(c: &mut core::Core, paper: Option<(f32, f32)>) -> (usize, usize) {
    // A file that states a sheet is framed by the sheet, not by what is drawn on it: the paper
    // is 0..paper_width_mm by 0..paper_height_mm, and the sheet's own content never decides how
    // much of the page the paper takes. Fitting to the content instead measured the border and
    // the title block against the windows, and the paper came out at half the page.
    // The sheet's size is stated by the file and its paper sits somewhere in paper space, so
    // the size comes from the layout and only the middle comes from what is drawn.
    let paper_size = paper.filter(|&(w, h)| w > 1.0 && h > 1.0);
    // The frame is the drawing's body, not the reach of its stray parts. A file can hold a
    // handful of elements parked far outside the drawing - a block reference dropped at a
    // wrong scale, an axis carried over from another sheet - and one of them in the box
    // shrinks the whole drawing to a stamp. Each element is judged by where it sits, and an
    // element far outside the middle of the file is left out of the box and counted.
    let mut centres: Vec<(f32, f32)> = Vec::with_capacity(c.sheet.len());
    for shape in &c.sheet {
        let n = shape.pts.len().max(1) as f32;
        let (mut sx, mut sy) = (0.0f32, 0.0f32);
        for p in &shape.pts {
            sx += p[0];
            sy += p[1];
        }
        centres.push((sx / n, sy / n));
    }
    let median = |v: &mut Vec<f32>| -> f32 {
        if v.is_empty() {
            return 0.0;
        }
        v.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        v[v.len() / 2]
    };
    let mx = median(&mut centres.iter().map(|p| p.0).collect());
    let my = median(&mut centres.iter().map(|p| p.1).collect());
    let madx = median(&mut centres.iter().map(|p| (p.0 - mx).abs()).collect());
    let mady = median(&mut centres.iter().map(|p| (p.1 - my).abs()).collect());
    let (mut x0, mut y0) = (f32::INFINITY, f32::INFINITY);
    let (mut x1, mut y1) = (f32::NEG_INFINITY, f32::NEG_INFINITY);
    let mut kept = 0usize;
    let mut total = 0usize;
    for (shape, ctr) in c.sheet.iter().zip(centres.iter()) {
        total += 1;
        // Six deviations from the middle of the file: wide enough for a drawing that runs to
        // its own corners, narrow enough that a part parked at ten times the size is not it.
        let inside = if madx > 1.0 && mady > 1.0 {
            (ctr.0 - mx).abs() <= madx * 6.0 + 1.0 && (ctr.1 - my).abs() <= mady * 6.0 + 1.0
        } else {
            true
        };
        if !inside {
            continue;
        }
        kept += 1;
        for p in &shape.pts {
            x0 = x0.min(p[0]);
            y0 = y0.min(p[1]);
            x1 = x1.max(p[0]);
            y1 = y1.max(p[1]);
        }
    }
    if !(x0.is_finite() && y0.is_finite() && x1.is_finite() && y1.is_finite()) {
        return (0, total);
    }
    // A handful of points can still reach far past the drawing - a dimension line carried over
    // from another sheet, a leader drawn to a point off the plan - and one such endpoint in the
    // box shrinks everything else to a stamp. When the box is far bigger than the box that holds
    // the bulk of the points, the bulk is the drawing and the far points are what is trimmed.
    {
        let mut xs: Vec<f32> = Vec::new();
        let mut ys: Vec<f32> = Vec::new();
        for shape in &c.sheet {
            for p in &shape.pts {
                xs.push(p[0]);
                ys.push(p[1]);
            }
        }
        if xs.len() > 32 {
            let pick = |v: &mut Vec<f32>, q: f32| -> f32 {
                v.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
                v[((v.len() - 1) as f32 * q) as usize]
            };
            let (px0, px1) = (pick(&mut xs, 0.002), pick(&mut xs, 0.998));
            let (py0, py1) = (pick(&mut ys, 0.002), pick(&mut ys, 0.998));
            let raw = (x1 - x0).max(y1 - y0);
            let bulk = (px1 - px0).max(py1 - py0);
            if paper_size.is_some() {
                // A sheet is what the file drew on it: the outermost half per cent of the
                // points is a stray line carried over from another sheet, not the paper.
                x0 = px0;
                y0 = py0;
                x1 = px1;
                y1 = py1;
            } else if bulk > 1.0 && raw > bulk * 1.6 {
                x0 = x0.max(px0);
                y0 = y0.max(py0);
                x1 = x1.min(px1);
                y1 = y1.min(py1);
            }
        }
    }
    let (w, h) = ((x1 - x0).max(1.0), (y1 - y0).max(1.0));
    // Two per cent past the edge when the sheet is known: the paper is the page.
    let margin = if paper_size.is_some() { 1.02 } else { 1.08 };
    c.plan_center = [(x0 + x1) / 2.0, (y0 + y1) / 2.0];
    c.plan_extents = [w * margin, h * margin];
    c.plan_span = w.max(h) * margin;
    c.plan_zoom = 1.0;
    c.pan = [0.0, 0.0];
    (kept, total)
}

fn fit_plan_to_plan(c: &mut core::Core) {
    if c.plan.is_empty() {
        // No element to fit to - but the drawing still has a box, and the sheet's own
        // primitives are what decides it. A file of lines is framed by its lines.
        let _ = fit_plan_to_sheet(c, None);
        return;
    }
    // Boxes and sizes, one per shape: the unit the clustering works in is a shape, not a vertex,
    // because a drawing has a handful of shapes and a percentile over a handful of numbers is
    // just the largest number wearing a statistic's clothes.
    // A room's outline and the slab are derived shapes: they are drawn, but they span whatever
    // the level spans, so one of them sitting in the list bridges every cluster on the page and
    // the far element is never separated. The clusters are built from elements - walls, columns,
    // openings, beams, stairs, foundations - and the derived outlines are left out of the fit.
    let mut boxes: Vec<([f32; 2], [f32; 2], f32, String)> = Vec::with_capacity(c.plan.len());
    let mut derived = 0usize;
    for shape in &c.plan {
        if matches!(shape.kind, core::geom::PlanKind::Room | core::geom::PlanKind::Slab) {
            derived += 1;
            continue;
        }
        let (mut x0, mut y0, mut x1, mut y1) = (f32::INFINITY, f32::INFINITY, f32::NEG_INFINITY, f32::NEG_INFINITY);
        for p in &shape.points {
            x0 = x0.min(p[0]);
            y0 = y0.min(p[1]);
            x1 = x1.max(p[0]);
            y1 = y1.max(p[1]);
        }
        if !(x0.is_finite() && x1.is_finite()) {
            continue;
        }
        let size = (x1 - x0).max(y1 - y0);
        boxes.push(([x0, y0], [x1, y1], size, shape.id.clone()));
    }
    if boxes.is_empty() {
        // Nothing but derived outlines: there is no element to fit to, so the page keeps the
        // box it already has rather than inventing a smaller one.
        return;
    }
    let _ = derived;
    let mut sizes: Vec<f32> = boxes.iter().map(|b| b.2).collect();
    sizes.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let median = sizes[sizes.len() / 2].max(1.0);
    let reach = median * 10.0;
    // A shape joins a cluster when its box is within `reach` of another shape's box in that
    // cluster: ten times the median shape is a street's width on a plan, not a building's.
    let n = boxes.len();
    let mut parent: Vec<usize> = (0..n).collect();
    fn find(parent: &mut Vec<usize>, i: usize) -> usize {
        let mut r = i;
        while parent[r] != r {
            r = parent[r];
        }
        let mut c = i;
        while parent[c] != r {
            let next = parent[c];
            parent[c] = r;
            c = next;
        }
        r
    }
    for i in 0..n {
        for j in (i + 1)..n {
            let (a0, a1) = (boxes[i].0, boxes[i].1);
            let (b0, b1) = (boxes[j].0, boxes[j].1);
            let dx = (b0[0] - a1[0]).max(a0[0] - b1[0]).max(0.0);
            let dy = (b0[1] - a1[1]).max(a0[1] - b1[1]).max(0.0);
            if (dx * dx + dy * dy).sqrt() <= reach {
                let (ri, rj) = (find(&mut parent, i), find(&mut parent, j));
                if ri != rj {
                    parent[ri] = rj;
                }
            }
        }
    }
    let mut counts: std::collections::HashMap<usize, usize> = std::collections::HashMap::new();
    for i in 0..n {
        let r = find(&mut parent, i);
        *counts.entry(r).or_insert(0) += 1;
    }
    let biggest = counts.iter().max_by_key(|(_, c)| **c).map(|(r, _)| *r).unwrap_or(0);
    let (mut x0, mut y0, mut x1, mut y1) = (f32::INFINITY, f32::INFINITY, f32::NEG_INFINITY, f32::NEG_INFINITY);
    let mut left_out: Vec<String> = Vec::new();
    for i in 0..n {
        if find(&mut parent, i) == biggest {
            x0 = x0.min(boxes[i].0[0]);
            y0 = y0.min(boxes[i].0[1]);
            x1 = x1.max(boxes[i].1[0]);
            y1 = y1.max(boxes[i].1[1]);
        }
    }
    if !(x0.is_finite() && x1.is_finite()) {
        return;
    }
    for i in 0..n {
        if find(&mut parent, i) == biggest {
            continue;
        }
        // Named, with how far it sits from the drawing that was fitted: nothing is dropped
        // silently, and a person reading the log can see what the page decided not to frame.
        let dx = (boxes[i].0[0] - x1).max(x0 - boxes[i].1[0]).max(0.0);
        let dy = (boxes[i].0[1] - y1).max(y0 - boxes[i].1[1]).max(0.0);
        left_out.push(format!("{}@{:.0}", boxes[i].3, (dx * dx + dy * dy).sqrt()));
    }
    let w = (x1 - x0).max(1.0);
    let h = (y1 - y0).max(1.0);
    let cluster_center = [(x0 + x1) / 2.0, (y0 + y1) / 2.0];
    // 1.12: a little air on every side, so a wall that is the whole drawing does not touch the
    // page's own border and read as clipped.
    let cluster_span = w.max(h) * 1.12;
    // The centre has to be the centre of the box the scale comes from.
    //
    // The 2D scale is taken from `plan_extents` (`raster.rs`, `View2::new`), and `plan_extents`
    // is the scene's box. A centre read from the biggest cluster of element shapes therefore
    // draws one box at another box's scale: measured on 26-3, the building is a 93 m square
    // centred on (0,0) and the biggest cluster is 38 m in its corner at (-29.4, 29.4) m, so the
    // page put the drawing 29 m right and 29 m down and the bottom of the building fell outside
    // the canvas - a whole building, half off the page, on a fit that had the room for it.
    //
    // The cluster is still measured, and still what the excluded-shapes line names. It is not
    // what the page is centred on: the page is centred on the box it is scaled to.
    let (center, span, extents) = match c.scene.as_ref() {
        Some(sc) => (
            [(sc.bbox_min[0] + sc.bbox_max[0]) / 2.0, (sc.bbox_min[1] + sc.bbox_max[1]) / 2.0],
            (sc.bbox_max[0] - sc.bbox_min[0]).max(sc.bbox_max[1] - sc.bbox_min[1]).max(1.0) * 1.12,
            [
                (sc.bbox_max[0] - sc.bbox_min[0]).max(1.0),
                (sc.bbox_max[1] - sc.bbox_min[1]).max(1.0),
            ],
        ),
        // No scene to take a box from: the cluster is the only box there is, and its span is
        // what the scale falls back to when the extents are empty.
        None => (cluster_center, cluster_span, c.plan_extents),
    };
    c.plan_center = center;
    c.plan_span = span;
    c.plan_extents = extents;

    // The buildings, as their own boxes: the walls grouped by where they sit. A site plan
    // holds several separate structures, so one box over every wall is a box over a plot, not
    // over a building - museum-1 has four structures 20 m to 200 m apart, and a page fitted to
    // all of them at once shows four specks. A building is a cluster of walls, and the reach
    // that decides a cluster is ten times the median wall: a street's width, not a site's.
    let mut wall_boxes: Vec<([f32; 2], [f32; 2], f32)> = Vec::new();
    let mut wall_lens: Vec<f32> = Vec::new();
    for shape in &c.plan {
        if !matches!(shape.kind, core::geom::PlanKind::Wall) {
            continue;
        }
        let (mut x0, mut y0, mut x1, mut y1) =
            (f32::INFINITY, f32::INFINITY, f32::NEG_INFINITY, f32::NEG_INFINITY);
        for p in &shape.points {
            x0 = x0.min(p[0]); y0 = y0.min(p[1]);
            x1 = x1.max(p[0]); y1 = y1.max(p[1]);
        }
        if !x0.is_finite() {
            continue;
        }
        wall_lens.push((x1 - x0).max(y1 - y0).max(1.0));
        wall_boxes.push(([x0, y0], [x1, y1], 0.0));
    }
    let mut buildings: Vec<(f32, [f32; 2])> = Vec::new();
    let mut largest_share = 0.0f32;
    if !wall_boxes.is_empty() {
        let mut lens = wall_lens.clone();
        lens.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        let median_wall = lens[lens.len() / 2].max(1.0);
        // A reach in absolute millimetres breaks with the drawing's scale: 26-3's median wall
        // is 0.29 m, so ten of them is 2.9 m on a building whose walls span 93 m, and the
        // building fell into 82 pieces. The reach is therefore the larger of ten median walls
        // and a tenth of the walls' own extent - a share of the drawing, not only a length.
        // Measured: a tenth gives 26-3 one group of all 384 walls and museum-1 four groups
        // (20, 20, 10, 10), which is the four structures it actually holds.
        let (mut ex0, mut ey0, mut ex1, mut ey1) =
            (f32::INFINITY, f32::INFINITY, f32::NEG_INFINITY, f32::NEG_INFINITY);
        for (lo, hi, _) in &wall_boxes {
            ex0 = ex0.min(lo[0]); ey0 = ey0.min(lo[1]);
            ex1 = ex1.max(hi[0]); ey1 = ey1.max(hi[1]);
        }
        let wall_extent = (ex1 - ex0).max(ey1 - ey0).max(1.0);
        let reach = (median_wall * 10.0).max(wall_extent * 0.10);
        let n = wall_boxes.len();
        let mut parent: Vec<usize> = (0..n).collect();
        fn root(parent: &mut Vec<usize>, i: usize) -> usize {
            let mut r = i;
            while parent[r] != r { r = parent[r]; }
            let mut c = i;
            while parent[c] != r { let next = parent[c]; parent[c] = r; c = next; }
            r
        }
        for i in 0..n {
            for j in (i + 1)..n {
                let (a0, a1) = (wall_boxes[i].0, wall_boxes[i].1);
                let (b0, b1) = (wall_boxes[j].0, wall_boxes[j].1);
                let dx = (b0[0] - a1[0]).max(a0[0] - b1[0]).max(0.0);
                let dy = (b0[1] - a1[1]).max(a0[1] - b1[1]).max(0.0);
                if (dx * dx + dy * dy).sqrt() <= reach {
                    let (ri, rj) = (root(&mut parent, i), root(&mut parent, j));
                    if ri != rj { parent[ri] = rj; }
                }
            }
        }
        let mut groups: std::collections::HashMap<usize, ([f32; 2], [f32; 2], usize)> = std::collections::HashMap::new();
        for i in 0..n {
            let r = root(&mut parent, i);
            let entry = groups.entry(r).or_insert(([f32::INFINITY; 2], [f32::NEG_INFINITY; 2], 0));
            entry.2 += 1;
            entry.0[0] = entry.0[0].min(wall_boxes[i].0[0]);
            entry.0[1] = entry.0[1].min(wall_boxes[i].0[1]);
            entry.1[0] = entry.1[0].max(wall_boxes[i].1[0]);
            entry.1[1] = entry.1[1].max(wall_boxes[i].1[1]);
        }
        let mut with_counts: Vec<(usize, f32, [f32; 2])> = groups
            .into_values()
            .map(|(lo, hi, count)| {
                let span = (hi[0] - lo[0]).max(hi[1] - lo[1]).max(1.0) * 1.12;
                (count, span, [(lo[0] + hi[0]) / 2.0, (lo[1] + hi[1]) / 2.0])
            })
            .collect();
        // The group holding the most walls comes first: that is the drawing's own subject,
        // and a stray wall of its own is not a second building.
        with_counts.sort_by(|a, b| b.0.cmp(&a.0).then(b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal)));
        largest_share = with_counts.first().map(|(c, _, _)| *c as f32 / n as f32).unwrap_or(0.0);
        // One group holding nearly every wall is the drawing's building, and a stray wall is
        // not a second one: it is dropped from the list so the page can say "the building"
        // rather than "group 1 of 2".
        if largest_share >= 0.9 {
            with_counts.truncate(1);
        }
        for (_, span, center) in with_counts {
            buildings.push((span, center));
        }
        buildings.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));
    }
    // The whole file, in the same terms: the scene's own box, which is what the drawing holds
    // whether or not any of it was recognised as an element.
    let file_fit = c.scene.as_ref().map(|sc| {
        let span = (sc.bbox_max[0] - sc.bbox_min[0])
            .max(sc.bbox_max[1] - sc.bbox_min[1])
            .max(1.0) * 1.12;
        (span, [(sc.bbox_min[0] + sc.bbox_max[0]) / 2.0, (sc.bbox_min[1] + sc.bbox_max[1]) / 2.0])
    });
    c.fit_file = file_fit;
    c.fit_buildings = buildings.clone();
    c.fit_file_extents = c.plan_extents;
    // The rule is measured, not guessed: the page opens on a building only when that building
    // is at least ten times smaller than the file. A drawing whose building is most of the
    // file keeps the file's own box, and a drawing with no wall keeps the cluster.
    // PROTO_FIT=file keeps the old page from the same binary, for a before picture.
    let force_file = std::env::var("PROTO_FIT").map(|v| v == "file").unwrap_or(false);
    // A drawing has a building when one group holds nearly every wall and is ten times
    // smaller than the file. 26-3's walls split into two groups of 385 and 1: the stray wall
    // is not a second building, and the page belongs on the 385. museum-1's largest group is
    // a fifth of its walls, so that drawing is a site and the page says so.
    let first_building = match (buildings.first().copied(), file_fit) {
        (Some((bs, _)), Some((fs, _))) if largest_share >= 0.9 && bs * 10.0 <= fs => Some(0i32),
        _ => None,
    };
    if !force_file {
        if let Some(index) = first_building {
            apply_fit_index(c, index);
        }
    }
    if !left_out.is_empty() {
        eprintln!(
            "plan_fit_excluded: {} shape(s) outside the fitted cluster of {}: {}",
            left_out.len(), biggest_count(&counts, biggest), left_out.join(" ")
        );
    }
}

/// Put the page - and the solid view - on one of the boxes the drawing has: -1 the whole file,
/// 0..n a building. Both views take the same box, so a picture cannot say two stories.
fn apply_fit_index(c: &mut core::Core, index: i32) {
    let (span, center, extents) = if index < 0 {
        let Some((span, center)) = c.fit_file else { return };
        (span, center, c.fit_file_extents)
    } else {
        let Some((span, center)) = c.fit_buildings.get(index as usize).copied() else { return };
        let side = span / 1.12;
        (span, center, [side, side])
    };
    c.plan_center = center;
    c.plan_span = span;
    // What the 2D view actually scales by.
    c.plan_extents = extents;
    c.fit_index = index;
    c.plan_zoom = 1.0;
    c.pan = [0.0, 0.0];
    // The solid view reads its own camera: the same box goes there, or the page says one thing
    // in 2D and another in 3D.
    c.fit_camera();
    c.note = fit_note(c);
}

/// The line that says how wide the building is, how wide the file is, and which one is on the
/// page - and is itself the way to the other one. Both numbers are always said, so nobody can
/// mistake the building for everything the drawing carries.
fn fit_note(c: &core::Core) -> String {
    let Some((file_span, _)) = c.fit_file else {
        return String::new();
    };
    // The 1.12 air is the page's, not the drawing's, so it comes off the number that is said.
    // The number is the model's own box, not the drawing's: the file's entities can span
    // kilometres around the building (26-3 has one block parked 9.4 km away), and a line that
    // said "the whole drawing 94 m" about a 9473 m drawing is a number that lies.
    let metres = |v: f32| (v / 1.12 / 1000.0).round();
    let file = metres(file_span);
    let count = c.fit_buildings.len();
    let building = |i: usize| c.fit_buildings.get(i).map(|(s, _)| metres(*s)).unwrap_or(0.0);
    if c.fit_index < 0 {
        if count == 0 {
            trf(
                format!("الموديل عرضه {file} م — اضغط السطر ده تعرض حدود المبنى."),
                format!("the model is {file} m across - press this line to fit the building."),
            )
            .to_string()
        } else if count == 1 {
            trf(
                format!("المبنى عرضه {} م والموديل {file} م — الصفحة على حدود الملف. اضغط السطر ده تعرض المبنى.", building(0)),
                format!("the building is {} m across and the model {file} m - the page is fitted to the file. Press this line to fit the building.", building(0)),
            )
            .to_string()
        } else {
            // Several groups of walls are not several buildings: on a sheet they can be
            // details of one small view, and calling a 5 m group of 40 fragments a building
            // would be a number that says nothing true. They are named for what they are.
            trf(
                format!("الموديل عرضه {file} م وفيها {count} مجموعات عناصر — اضغط السطر ده تعرض المجموعة ١ من {count}."),
                format!("the model is {file} m across and holds {count} groups of elements - press this line to look at group 1 of {count}."),
            )
            .to_string()
        }
    } else {
        let i = c.fit_index as usize;
        if count > 1 {
            trf(
                format!("المجموعة {} من {count} — عرضها {} م والموديل {file} م. اضغط السطر ده لللي بعده.", i + 1, building(i)),
                format!("group {} of {count} - {} m across, in a model {file} m across. Press this line for the next one.", i + 1, building(i)),
            )
            .to_string()
        } else {
            trf(
                format!("المبنى عرضه {} م والموديل {file} م. اضغط السطر ده لحدود الرسمة.", building(i)),
                format!("the building is {} m across in a model {file} m across. Press this line for the whole drawing.", building(i)),
            )
            .to_string()
        }
    }
}

/// How many shapes the fitted cluster holds, for the excluded-shapes line.
fn biggest_count(counts: &std::collections::HashMap<usize, usize>, root: usize) -> usize {
    *counts.get(&root).unwrap_or(&0)
}

/// A load that did not land leaves nothing of the page's own sample behind.
///
/// The demo is what a page opened with nothing loaded shows, and it stayed on screen when a file
/// failed to open - so a refused file drew a sample room under a line saying the file did not
/// load, and a gate that measured the picture against an empty canvas was measuring the sample
/// room disappearing. A failed load clears the page and the reason line is the only thing on it.
fn clear_core_page(c: &mut core::Core) {
    c.loaded = false;
    c.model = None;
    c.scene = None;
    c.plan.clear();
    c.levels.clear();
    c.hidden.clear();
    c.history.clear();
    c.picked = None;
    c.name.clear();
    c.status.clear();
    // The page's own "demonstration data" line goes with the sample it describes: a cleared page
    // that still says it is showing demo data is the same contradiction one layer up.
    c.demo = false;
    c.synced.clear();
    c.verify_errors = 0;
    c.verify_warnings = 0;
}

/// The numbers behind a plan that draws as a small mark: where the page thinks the plan is, how
/// big it thinks it is, how big the plan's own shapes really are, and how long the walls are.
///
/// The page takes its span and centre from the whole 3D scene, so one element far from the rest
/// shrinks everything drawn in the plan view. Whether that is what happened on a real file is a
/// question about that file, and this line answers it in the run that photographs it.
///
/// Off unless PROTO_GATE_COUNTERS is set, like the counters, and behind the frames feature.
#[cfg(feature = "frames")]
fn gate_plan(c: &core::Core) {
    if std::env::var("PROTO_GATE_COUNTERS").is_err() {
        return;
    }
    let mut min = [f32::INFINITY, f32::INFINITY];
    let mut max = [f32::NEG_INFINITY, f32::NEG_INFINITY];
    for shape in &c.plan {
        for p in &shape.points {
            min[0] = min[0].min(p[0]);
            min[1] = min[1].min(p[1]);
            max[0] = max[0].max(p[0]);
            max[1] = max[1].max(p[1]);
        }
    }
    let (box_min, box_max, box_size) = if min[0].is_finite() && max[0].is_finite() {
        (format!("({:.0},{:.0})", min[0], min[1]),
         format!("({:.0},{:.0})", max[0], max[1]),
         format!("{:.0}x{:.0}", max[0] - min[0], max[1] - min[1]))
    } else {
        ("(none)".to_string(), "(none)".to_string(), "none".to_string())
    };
    let walls: Vec<String> = c
        .model
        .as_ref()
        .map(|m| {
            m.walls
                .iter()
                .take(4)
                .map(|w| {
                    let dx = w.end[0] - w.start[0];
                    let dy = w.end[1] - w.start[1];
                    format!("{:.0}", (dx * dx + dy * dy).sqrt())
                })
                .collect()
        })
        .unwrap_or_default();
    println!(
        "gate plan: plan_span={:.0} plan_center=({:.0},{:.0}) plan_box={}..{} plan_box_size={} walls=[{}] shapes={}",
        c.plan_span,
        c.plan_center[0],
        c.plan_center[1],
        box_min,
        box_max,
        box_size,
        walls.join(","),
        c.plan.len()
    );
}

fn core_open(ui: slint::Weak<AppWindow>, st: std::sync::Arc<std::sync::Mutex<core::Core>>, path: String) {
    // The clock starts when the person's press lands, not when the answer arrives: what he
    // waits for is the whole way from "open" to a drawing on the page.
    let started = std::time::Instant::now();
    {
        let Some(ui) = ui.upgrade() else { return };
        let mut c = lock_core(&st);
        c.note = tr("بفتح الرسمة…", "Opening the drawing…").to_string();
        c.note_detail = String::new();
        core_apply(&ui, &mut c);
    }
    // A drawing this machine has already read opens from that answer at once, and the route
    // is asked again behind it: the second visit is a picture, not a wait. A file that changed
    // has a different key, so an edited drawing never opens from the old one.
    if let Some(cached) = draw_cache_read(&path) {
        let ui_now = ui.clone();
        let st_now = st.clone();
        let _ = slint::invoke_from_event_loop(move || {
            core_show_answer(ui_now, st_now, Ok((200, Some(cached))), std::time::Instant::now());
        });
    }
    std::thread::spawn(move || {
        let route = format!("/v1/geometry?path={}", query_escape(&path));
        let answer = http_with_timeout("GET", &route, None, 120);
        if let Ok((200, Some(v))) = &answer {
            draw_cache_write(&path, v);
        }
        let _ = slint::invoke_from_event_loop(move || {
            core_show_answer(ui, st, answer, started);
        });
    });
}


/// One answer from the geometry route, put on the page: the model, its plan, the sheet it was
/// drawn from, and the header the numbers are written on. Lifted out of `core_open` unchanged
/// so the same code can also show an answer this machine already has - the page then draws a
/// drawing it has seen before without waiting for the route to say it again.
/// Where this machine keeps the answer it already has for a drawing: the path, its size and
/// its modification time decide the name, so a file that changed is a different drawing and
/// never opens from the old answer.
fn draw_cache_path(path: &str) -> Option<std::path::PathBuf> {
    use std::hash::{Hash, Hasher};
    let meta = std::fs::metadata(path).ok()?;
    let mut h = std::collections::hash_map::DefaultHasher::new();
    path.hash(&mut h);
    meta.len().hash(&mut h);
    meta.modified().ok()?.duration_since(std::time::UNIX_EPOCH).ok()?.as_secs().hash(&mut h);
    let dir = std::env::temp_dir().join("continuum-draw-cache");
    std::fs::create_dir_all(&dir).ok()?;
    Some(dir.join(format!("{:016x}.json", h.finish())))
}

fn draw_cache_read(path: &str) -> Option<serde_json::Value> {
    let file = draw_cache_path(path)?;
    let text = std::fs::read_to_string(file).ok()?;
    serde_json::from_str(&text).ok()
}

fn draw_cache_write(path: &str, value: &serde_json::Value) {
    if let Some(file) = draw_cache_path(path) {
        let _ = std::fs::write(file, value.to_string());
    }
}

/// The reader's own three files, drawn together: every line it measured, every word it read,
/// and the solids it built. This is the sheet and the building in one place, from what the
/// reader wrote down rather than from a second reading of the file.
fn core_open_set(
    ui: slint::Weak<AppWindow>,
    st: std::sync::Arc<std::sync::Mutex<core::Core>>,
    lines_path: String,
    texts_path: String,
    obj_path: String,
) {
    let started = std::time::Instant::now();
    let lines = std::fs::read_to_string(&lines_path).unwrap_or_default();
    let texts = std::fs::read_to_string(&texts_path).unwrap_or_default();
    let obj = std::fs::read_to_string(&obj_path).unwrap_or_default();
    let Some(ui) = ui.upgrade() else { return };
    let mut c = lock_core(&st);
    c.sheet.clear();
    let rank_of = |role: &str| -> u8 {
        match role {
            "floor_covering" => 0,
            "hatch" => 1,
            "facade" => 2,
            "axis" => 4,
            "wall_face" => 5,
            "opening_symbol" => 6,
            "dimension" => 7,
            "text" => 8,
            _ => 3,
        }
    };
    let ink = [0.86f32, 0.90, 0.95];
    let mut drawn = 0usize;
    let mut points: Vec<[f32; 2]> = Vec::new();
    if let Ok(list) = serde_json::from_str::<serde_json::Value>(&lines) {
        if let Some(items) = list.as_array() {
            for item in items {
                let role = item.get("role").and_then(|x| x.as_str()).unwrap_or("other");
                let mut pts: Vec<[f32; 2]> = Vec::new();
                if let Some(list) = item.get("pts").and_then(|x| x.as_array()) {
                    for p in list {
                        if let Some(pair) = p.as_array() {
                            let f = |i: usize| pair.get(i).and_then(|x| x.as_f64()).unwrap_or(0.0) as f32;
                            pts.push([f(0), f(1)]);
                        }
                    }
                }
                if pts.len() < 2 {
                    // A point is a place, not a line: a block reference, a dimension's dot.
                    // It is kept and drawn as a mark, so the count on the header and the
                    // number of marks on the page are the same number.
                    if let Some(p) = pts.first() {
                        points.push(*p);
                    }
                    continue;
                }
                drawn += 1;
                c.sheet.push(core::geom::SheetShape {
                    pts,
                    color: ink,
                    weight: 0.25,
                    closed: item.get("closed").and_then(|x| x.as_bool()).unwrap_or(false),
                    rank: rank_of(role),
                    label: String::new(),
                    height: 0.0,
                });
            }
        }
    }
    let mut words = 0usize;
    if let Ok(list) = serde_json::from_str::<serde_json::Value>(&texts) {
        if let Some(items) = list.as_array() {
            for item in items {
                let said = item.get("text").and_then(|x| x.as_str()).unwrap_or("");
                let at = item.get("at").and_then(|x| x.as_array());
                let (Some(at), false) = (at, said.trim().is_empty()) else { continue };
                let f = |i: usize| at.get(i).and_then(|x| x.as_f64()).unwrap_or(0.0) as f32;
                words += 1;
                c.sheet.push(core::geom::SheetShape {
                    pts: vec![[f(0), f(1)]],
                    color: ink,
                    weight: 0.0,
                    closed: false,
                    rank: 8,
                    label: said.to_string(),
                    height: item.get("height").and_then(|x| x.as_f64()).unwrap_or(200.0) as f32,
                });
            }
        }
    }
    // The solids arrive as one file of groups, one group per element, and each group's name
    // says what it is: a wall is red, a column and a stair yellow, a slab grey. One colour for
    // the lot would be a box, not a building.
    let mut verts: Vec<[f32; 3]> = Vec::new();
    let mut groups: Vec<(String, Vec<Vec<usize>>)> = Vec::new();
    for line in obj.lines() {
        if let Some(rest) = line.strip_prefix("v ") {
            let n: Vec<f32> = rest.split_whitespace().filter_map(|t| t.parse::<f32>().ok()).collect();
            if n.len() >= 3 {
                verts.push([n[0], n[1], n[2]]);
            }
        } else if let Some(rest) = line.strip_prefix("o ") {
            groups.push((rest.trim().to_string(), Vec::new()));
        } else if let Some(rest) = line.strip_prefix("f ") {
            let idx: Vec<usize> = rest
                .split_whitespace()
                .filter_map(|t| t.split('/').next().and_then(|x| x.parse::<i64>().ok()))
                .map(|i| if i > 0 { (i - 1) as usize } else { (verts.len() as i64 + i) as usize })
                .collect();
            if idx.len() >= 3 {
                if let Some(last) = groups.last_mut() {
                    last.1.push(idx);
                }
            }
        }
    }
    let mut scene = core::geom::Scene::new();
    for (name, faces_of) in &groups {
        let low = name.to_lowercase();
        let color = if low.starts_with("wall") {
            core::geom::C_WALL
        } else if low.starts_with("column") || low.starts_with("stair") {
            core::geom::C_COLUMN
        } else if low.starts_with("slab") || low.starts_with("floor") {
            core::geom::C_SLAB
        } else if low.starts_with("opening") || low.starts_with("door") || low.starts_with("window") {
            core::geom::C_DOOR
        } else {
            core::geom::C_BEAM
        };
        let part = core::geom::scene_from_faces(&verts, faces_of, color);
        let offset = scene.vertices.len() as u32;
        scene.vertices.extend_from_slice(&part.vertices);
        scene.indices.extend(part.indices.iter().map(|i| i + offset));
    }
    // The frame is the drawing's own body, decided before the marks go in: a mark is two
    // pixels wide and has no say in how big the drawing is.
    let (kept, total) = fit_plan_to_sheet(&mut c, None);
    let outside = total.saturating_sub(kept);
    // A mark for every point element, at the size the frame gives two pixels, so nothing the
    // file lists is silently missing from the page.
    let unit = (c.plan_span / 700.0).max(0.0001);
    for p in &points {
        c.sheet.push(core::geom::SheetShape {
            pts: vec![
                [p[0] - unit, p[1] - unit],
                [p[0] + unit, p[1] - unit],
                [p[0] + unit, p[1] + unit],
                [p[0] - unit, p[1] + unit],
            ],
            color: ink,
            weight: 0.25,
            closed: true,
            rank: 3,
            label: String::new(),
            height: 0.0,
        });
    }
    // Six indices are one quad, which is the unit the solids are written in.
    let faces = scene.indices.len() / 6;
    let (mut bbox_in, mut verts_in) = (0.0f32, 0.0f32);
    if faces > 0 {
        c.scene = Some(scene);
        c.loaded = true;
        c.demo = false;
        c.fit_camera();
        let (b, v) = c.solid_coverage();
        bbox_in = b;
        verts_in = v;
    }
    c.status = trf(
        format!("{drawn} خط · {words} نص · {points_n} نقطة · {faces} وش", points_n = points.len()),
        format!("{drawn} lines · {words} texts · {points_n} points · {faces} faces", points_n = points.len()),
    )
    .to_string();
    if outside > 0 {
        c.note = trf(
            format!("{outside} عنصر بره إطار الرسم"),
            format!("{outside} elements outside the drawing frame"),
        )
        .to_string();
    }
    c.note.clear();
    c.note_detail.clear();
    // Which of the two views the page opens on, the same way the ordinary open is told.
    let want_3d = {
        #[cfg(feature = "frames")]
        {
            std::env::var("PROTO_CORE_VIEW")
                .map(|v| matches!(v.trim(), "3d" | "solid"))
                .unwrap_or(false)
        }
        #[cfg(not(feature = "frames"))]
        {
            false
        }
    };
    if want_3d {
        c.mode_3d = true;
    }
    core_apply(&ui, &mut c);
    if want_3d {
        // The page's own switch, the one the button calls, so the frame is the view a person
        // gets and not a flag set behind it. The state lock is released first: the switch takes
        // it again, and holding it here would wait on itself for ever.
        drop(c);
        ui.invoke_core_mode(true);
        ui.invoke_core_fit();
        return;
    }
    println!(
        "core set: lines={drawn} texts={words} points={} faces={faces} out={outside} kept={kept} bbox_in={:.0}% verts_in={:.1}% mode3d={want_3d} in {} ms",
        points.len(),
        bbox_in * 100.0,
        verts_in * 100.0,
        started.elapsed().as_millis()
    );
    #[cfg(feature = "frames")]
    gate_counters(&c);
}

fn core_show_answer(
    ui: slint::Weak<AppWindow>,
    st: std::sync::Arc<std::sync::Mutex<core::Core>>,
    answer: Result<(u16, Option<serde_json::Value>), String>,
    started: std::time::Instant,
) {
            let Some(ui) = ui.upgrade() else { return };
            let mut c = lock_core(&st);
            match answer {
                Ok((200, Some(v))) => match c.load_file(&v) {
                    Ok(()) => {
                        // Every sheet the file states, and the reading itself, kept so a tab
                        // switch draws the same answer again without asking the engine.
                        c.answer = Some(v.clone());
                        // The reader's own sheet index: one row per sheet with what it carries,
                        // and a last row for the paper the file names no sheet for.
                        c.sheet_keys = v
                            .get("sheet_index")
                            .and_then(|x| x.as_array())
                            .map(|list| {
                                list.iter()
                                    .map(|l| l.get("name").and_then(|n| n.as_str()).unwrap_or("").to_string())
                                    .collect::<Vec<String>>()
                            })
                            .unwrap_or_default();
                        c.sheets = v
                            .get("sheet_index")
                            .and_then(|x| x.as_array())
                            .map(|list| {
                                list.iter()
                                    .map(|l| match l.get("name").and_then(|n| n.as_str()) {
                                        Some(n) if !n.is_empty() => n.to_string(),
                                        _ => tr("(ورقة بلا اسم)", "(no sheet)").to_string(),
                                    })
                                    .collect::<Vec<String>>()
                            })
                            .filter(|v: &Vec<String>| !v.is_empty())
                            .or_else(|| {
                                v.get("layouts").and_then(|x| x.as_array()).map(|list| {
                                    list.iter()
                                        .filter_map(|l| l.get("name").and_then(|n| n.as_str()).map(|s| s.to_string()))
                                        .collect::<Vec<String>>()
                                })
                            })
                            .unwrap_or_default();
                        // How much of the page the drawing fills is decided here, from the
                        // drawing itself, on every load.
                        // The drawing itself, primitive by primitive: every line, polyline and
                        // circle the reader measured, with the colour and the weight the file
                        // gave it. The plan draws these under the elements, so the page is the
                        // sheet he drew and not a diagram of what we recognised in it.
                        c.sheet.clear();
                        // A file that states sheets is drawn as a sheet: the paper at its own
                        // size, and the model inside the window each viewport cuts in it at the
                        // viewport's own scale. Drawn any other way a 1:100 sheet becomes a
                        // tiny model standing beside a big piece of paper.
                        let sheet_layout = v
                            .get("layouts")
                            .and_then(|x| x.as_array())
                            .and_then(|list| {
                                list.iter().find_map(|l| {
                                    let w = l.get("paper_width_mm")?.as_f64()? as f32;
                                    let h = l.get("paper_height_mm")?.as_f64()? as f32;
                                    if w <= 1.0 || h <= 1.0 {
                                        return None;
                                    }
                                    let to_mm = l.get("coordinate_scale_to_mm").and_then(|x| x.as_f64()).unwrap_or(1.0) as f32;
                                    let vps = l.get("viewports")?.as_array()?;
                                    let window = vps.iter().find_map(|vp| {
                                        let c = vp.get("paper_center_mm")?.as_array()?;
                                        let m = vp.get("model_view_center_mm")?.as_array()?;
                                        let pw = vp.get("paper_width_mm")?.as_f64()? as f32;
                                        let ph = vp.get("paper_height_mm")?.as_f64()? as f32;
                                        let mh = vp.get("model_view_height_mm")?.as_f64()? as f32;
                                        if mh <= 0.0 || ph <= 0.0 || pw <= 0.0 {
                                            return None;
                                        }
                                        // A window bigger than the paper is the sheet's own
                                        // frame, not a view of the building.
                                        if ph > h * 1.5 || pw > w * 1.5 {
                                            return None;
                                        }
                                        Some((
                                            c[0].as_f64()? as f32,
                                            c[1].as_f64()? as f32,
                                            pw,
                                            ph,
                                            m[0].as_f64()? as f32,
                                            m[1].as_f64()? as f32,
                                            ph / (mh * to_mm),
                                            if to_mm > 0.0 { to_mm } else { 1.0 },
                                        ))
                                    })?;
                                    Some((w, h, window))
                                })
                            });
                        let sheet_default = v
                            .get("layouts")
                            .and_then(|x| x.as_array())
                            .and_then(|list| {
                                list.iter()
                                    .find(|l| (l.get("viewports").and_then(|x| x.as_array()).map(|v| !v.is_empty()).unwrap_or(false)))
                                    .and_then(|l| l.get("name").and_then(|x| x.as_str()).map(|s| s.to_string()))
                            })
                            .unwrap_or_default();
                        // The page opens on the layout that states a window; after that the
                        // tab a person pressed decides, and a sheet the file lacks is not one.
                        if !c.sheet_i_set {
                            if let Some(i) = c.sheets.iter().position(|s| *s == sheet_default) {
                                c.sheet_i = i;
                            }
                        }
                        #[cfg(feature = "frames")]
                        if let Ok(sel) = std::env::var("PROTO_CORE_SHEET") {
                            if let Ok(n) = sel.trim().parse::<usize>() {
                                if n < c.sheets.len() {
                                    c.sheet_i = n;
                                }
                            }
                        }
                        // The key the elements are filed under, which is the file's own name
                        // and empty for the paper it names no sheet for.
                        let sheet_name = c
                            .sheet_keys
                            .get(c.sheet_i)
                            .cloned()
                            .unwrap_or(sheet_default);
                        let mut model_shapes: Vec<core::geom::SheetShape> = Vec::new();
                        // The frame is the sheet's own border where the file draws one: the
                        // paper edge, not the plan inside it. A file that states its border
                        // says where the sheet ends, and that is the frame.
                        let mut border: Option<(f32, f32, f32, f32)> = None;
                        if let Some(list) = v.get("draw").and_then(|x| x.as_array()) {
                            for item in list {
                                let layer = item.get("l").and_then(|x| x.as_str()).unwrap_or("").to_lowercase();
                                if layer != "a-border" && layer != "m-thin" {
                                    continue;
                                }
                                if let Some(points) = item.get("p").and_then(|x| x.as_array()) {
                                    for q in points {
                                        let Some(pair) = q.as_array() else { continue };
                                        let x = pair.first().and_then(|x| x.as_f64()).unwrap_or(0.0) as f32;
                                        let y = pair.get(1).and_then(|x| x.as_f64()).unwrap_or(0.0) as f32;
                                        border = Some(match border {
                                            None => (x, y, x, y),
                                            Some((x0, y0, x1, y1)) => (x0.min(x), y0.min(y), x1.max(x), y1.max(y)),
                                        });
                                    }
                                }
                            }
                        }
                        let mut model_items: Vec<serde_json::Value> = Vec::new();
                        let mut paper_drawn = 0usize;
                        if let Some(list) = v.get("draw").and_then(|x| x.as_array()) {
                            let color_of = |s: &str| -> [f32; 3] {
                                let h = s.trim_start_matches('#');
                                if h.len() >= 6 {
                                    let n = |i: usize| {
                                        u8::from_str_radix(&h[i..i + 2], 16).unwrap_or(200) as f32 / 255.0
                                    };
                                    let c = [n(0), n(2), n(4)];
                                    // A drawing made for white paper is black ink, and black ink
                                    // on a dark page is no drawing at all. Dark ink is lifted to
                                    // the page's own light grey; every colour the file states is
                                    // kept exactly as it states it.
                                    // A drawing made for white paper is dark ink, and a mid
                                    // grey line is as good as missing on a dark page. Everything
                                    // that is not already light is lifted to the page's own ink;
                                    // a colour the file states brightly is kept as it states it.
                                    if c[0].max(c[1]).max(c[2]) < 0.62 {
                                        [0.86, 0.90, 0.95]
                                    } else {
                                        c
                                    }
                                } else {
                                    [0.72, 0.76, 0.82]
                                }
                            };
                            for item in list {
                                // Paper space is millimetres in the file and the reader scales
                                // every coordinate by the drawing's own unit, so the sheet
                                // arrives a thousand times too big and every viewport falls
                                // outside it. The paper is divided back; the model is left as
                                // it is read.
                                // The reader states the paper's own scale now, so the sheet
                                // arrives in millimetres already and is not divided again.
                                let paper_div = 1.0f32;
                                let _ = &mut paper_drawn;
                                // Every paper element carries the sheet it lives on. Drawing
                                // them all puts five sheets in one space: five borders and five
                                // title blocks on top of each other.
                                if sheet_layout.is_some()
                                    && item.get("sp").and_then(|x| x.as_str()) == Some("paper")
                                {
                                    // The sheet an element lives on is `layout`; `lay` was the
                                    // name before the reader renamed it, and `l` is the layer.
                                    // `layout` is the sheet, `lay` is the layer, `l` the layer
                                    // again: a sheet with no name is a sheet too, and it is the
                                    // sixth tab rather than a guess at the nearest window.
                                    let lay = item.get("layout").and_then(|x| x.as_str()).unwrap_or("");
                                    // An element with no layout at all is not this sheet's
                                    // either: it belongs to a sheet the reader could not name,
                                    // and drawing it here puts another border on this page.
                                    if !sheet_name.is_empty() && lay != sheet_name {
                                        continue;
                                    }
                                    paper_drawn += 1;
                                }
                                if sheet_layout.is_some()
                                    && item.get("sp").and_then(|x| x.as_str()) == Some("model")
                                {
                                    // Held back until the paper is down: the model is drawn
                                    // inside a viewport, at that viewport's scale, not at its
                                    // own coordinates on top of the sheet.
                                    model_items.push(item.clone());
                                    continue;
                                }
                                let kind = item.get("k").and_then(|x| x.as_str()).unwrap_or("other");
                                let t = item.get("t").and_then(|x| x.as_str()).unwrap_or("line");
                                let mut color = color_of(item.get("c").and_then(|x| x.as_str()).unwrap_or(""));
                                // A word is the thing a person reads first on a sheet: it is
                                // drawn at the page's brightest ink, never at a layer's grey.
                                if kind == "text" {
                                    color = [0.97, 0.98, 1.0];
                                }
                                // The file's own lineweight decides the stroke, and where the
                                // file states none the role does: a wall face is heavier than a
                                // dimension, and a hatch is lighter than both. One weight for
                                // every line draws a diagram, not a drawing.
                                let weight = {
                                    let stated = item.get("w").and_then(|x| x.as_f64()).unwrap_or(0.0) as f32;
                                    if stated > 0.0 {
                                        stated.max(0.35)
                                    } else {
                                        match kind {
                                            "wall_face" => 2.4,
                                            "opening_symbol" => 1.6,
                                            "facade" => 1.4,
                                            "axis" => 0.9,
                                            "dimension" => 0.7,
                                            "hatch" => 0.55,
                                            "floor_covering" => 0.5,
                                            _ => 1.0,
                                        }
                                    }
                                };
                                let label = item.get("s").and_then(|x| x.as_str()).unwrap_or("").to_string();
                                let mut pts: Vec<[f32; 2]> = Vec::new();
                                let mut third = 0.0f32;
                                if let Some(points) = item.get("p").and_then(|x| x.as_array()) {
                                    for p in points {
                                        let Some(pair) = p.as_array() else { continue };
                                        let f = |i: usize| {
                                            pair.get(i).and_then(|x| x.as_f64()).unwrap_or(0.0) as f32
                                        };
                                        if pair.len() >= 3 {
                                            third = third.max(f(2));
                                        }
                                        pts.push([f(0), f(1)]);
                                    }
                                }
                                // A circle arrives as its centre and its radius, so the ring the
                                // file states is the ring the page draws.
                                if t == "circle" && pts.len() == 1 && third > 0.0 {
                                    let (cx, cy, r) = (pts[0][0], pts[0][1], third);
                                    let mut ring = Vec::with_capacity(33);
                                    for k in 0..33 {
                                        let a = k as f32 / 32.0 * std::f32::consts::TAU;
                                        ring.push([cx + r * a.cos(), cy + r * a.sin()]);
                                    }
                                    pts = ring;
                                }
                                // A word keeps its anchor: the sheet's own numbers, notes and
                                // titles are drawn where the file puts them, at its height.
                                if pts.is_empty() {
                                    continue;
                                }
                                c.sheet.push(core::geom::SheetShape {
                                    pts,
                                    color,
                                    weight,
                                    closed: t == "poly"
                                        && matches!(kind, "hatch" | "floor_covering" | "facade"),
                                    rank: match kind {
                                        "floor_covering" => 0,
                                        "hatch" => 1,
                                        "facade" => 2,
                                        "other" => 3,
                                        "axis" => 4,
                                        "wall_face" => 5,
                                        "opening_symbol" => 6,
                                        "dimension" => 7,
                                        "text" => 8,
                                        _ => 3,
                                    },
                                    label,
                                    height: third,
                                });
                            }
                        }
                        // Everything up to here is this sheet's paper. What comes after is the
                        // model inside its windows, in model millimetres, and it must not
                        // decide how much of the page the paper takes.
                        let paper_end = c.sheet.len();
                        #[cfg(feature = "frames")]
                        {
                            let mut per: std::collections::BTreeMap<String, usize> = std::collections::BTreeMap::new();
                            if let Some(list) = v.get("draw").and_then(|x| x.as_array()) {
                                for item in list {
                                    if item.get("sp").and_then(|x| x.as_str()) == Some("paper") {
                                        let k = item.get("layout").and_then(|x| x.as_str()).unwrap_or("").to_string();
                                        *per.entry(k).or_insert(0) += 1;
                                    }
                                }
                            }
                            println!("gate paper: selected={:?} drawn={} per_layout={:?}", sheet_name, paper_drawn, per);
                        }
                        // The paper is down; the model goes into its window.
                        if let Some((paper_w, paper_h, (cx, cy, pw, ph, mx, my, scale_stated, paper_div))) = sheet_layout {
                            // The window's own scale is the file's number; what the page needs
                            // is the model placed in the window it was cut for. The model's box
                            // goes into the window's box, so the sheet shows the building and
                            // not a corner of it.
                            let (mut bx0, mut by0) = (f32::INFINITY, f32::INFINITY);
                            let (mut bx1, mut by1) = (f32::NEG_INFINITY, f32::NEG_INFINITY);
                            for item in &model_items {
                                if let Some(points) = item.get("p").and_then(|x| x.as_array()) {
                                    for q in points {
                                        let Some(pair) = q.as_array() else { continue };
                                        let f = |i: usize| pair.get(i).and_then(|x| x.as_f64()).unwrap_or(0.0) as f32;
                                        bx0 = bx0.min(f(0));
                                        by0 = by0.min(f(1));
                                        bx1 = bx1.max(f(0));
                                        by1 = by1.max(f(1));
                                    }
                                }
                            }
                            let (mw, mh_box) = if bx0.is_finite() {
                                ((bx1 - bx0).max(1.0), (by1 - by0).max(1.0))
                            } else {
                                (1.0, 1.0)
                            };
                            let scale = if bx0.is_finite() {
                                (pw / mw).min(ph / mh_box) * 0.98
                            } else {
                                scale_stated
                            };
                            let (mx, my) = if bx0.is_finite() {
                                ((bx0 + bx1) / 2.0, (by0 + by1) / 2.0)
                            } else {
                                (mx, my)
                            };
                            for item in &model_items {
                                let kind = item.get("k").and_then(|x| x.as_str()).unwrap_or("other");
                                let t = item.get("t").and_then(|x| x.as_str()).unwrap_or("line");
                                let mut pts: Vec<[f32; 2]> = Vec::new();
                                let mut third = 0.0f32;
                                if let Some(points) = item.get("p").and_then(|x| x.as_array()) {
                                    for q in points {
                                        let Some(pair) = q.as_array() else { continue };
                                        let f = |i: usize| pair.get(i).and_then(|x| x.as_f64()).unwrap_or(0.0) as f32;
                                        let (mut px, mut py) = (f(0), f(1));
                                        if item.get("sp").and_then(|x| x.as_str()) == Some("paper") && paper_div > 1.0 {
                                            px /= paper_div;
                                            py /= paper_div;
                                        }
                                        if t == "text" && pts.is_empty() {
                                            third = f(2) * scale;
                                        }
                                        pts.push([cx + (px - mx) * scale, cy + (py - my) * scale]);
                                    }
                                }
                                if pts.is_empty() {
                                    continue;
                                }
                                // Anything outside the window is not on the sheet: a viewport is
                                // a cut, and drawing past its edge would put model on the paper
                                // where the sheet says there is none.
                                let (x0, x1) = (cx - pw / 2.0, cx + pw / 2.0);
                                let (y0, y1) = (cy - ph / 2.0, cy + ph / 2.0);
                                if pts.iter().all(|p| p[0] < x0 || p[0] > x1 || p[1] < y0 || p[1] > y1) {
                                    continue;
                                }
                                for p in pts.iter_mut() {
                                    p[0] = p[0].clamp(x0, x1);
                                    p[1] = p[1].clamp(y0, y1);
                                }
                                let color = item.get("c").and_then(|x| x.as_str()).unwrap_or("");
                                let mut rgb = [0.86f32, 0.90, 0.95];
                                let hh = color.trim_start_matches('#');
                                if hh.len() >= 6 {
                                    let n = |i: usize| u8::from_str_radix(&hh[i..i + 2], 16).unwrap_or(200) as f32 / 255.0;
                                    let c = [n(0), n(2), n(4)];
                                    rgb = if c[0].max(c[1]).max(c[2]) < 0.62 { [0.86, 0.90, 0.95] } else { c };
                                }
                                if kind == "text" {
                                    rgb = [0.97, 0.98, 1.0];
                                }
                                c.sheet.push(core::geom::SheetShape {
                                    pts,
                                    color: rgb,
                                    weight: 1.0,
                                    closed: t == "poly",
                                    rank: match kind {
                                        "floor_covering" => 0, "hatch" => 1, "facade" => 2, "other" => 3,
                                        "axis" => 4, "wall_face" => 5, "opening_symbol" => 6,
                                        "dimension" => 7, "text" => 8, _ => 3,
                                    },
                                    label: item.get("s").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                                    height: third,
                                });
                            }
                            // The frame is the sheet's paper, not the windows drawn on it: the
                            // outermost fifth of a per cent of the paper's points is a stray
                            // line carried over from another sheet, and the rest is the sheet.
                            let mut xs: Vec<f32> = Vec::new();
                            let mut ys: Vec<f32> = Vec::new();
                            let mut skipped_dims = 0usize;
                            for shape in &c.sheet[..paper_end] {
                                // A dimension states its points in model millimetres while it
                                // sits on paper: in the sheet's box it is a line forty metres
                                // long on an A1 page. It is drawn where it says; it does not
                                // decide the page.
                                if shape.rank == 7 {
                                    skipped_dims += 1;
                                    continue;
                                }
                                for p in &shape.pts {
                                    xs.push(p[0]);
                                    ys.push(p[1]);
                                }
                            }
                            let _ = skipped_dims;
                            let (fx0, fy0, fx1, fy1) = if xs.len() > 64 {
                                let pick = |v: &mut Vec<f32>, q: f32| -> f32 {
                                    v.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
                                    v[((v.len() - 1) as f32 * q) as usize]
                                };
                                (pick(&mut xs, 0.002), pick(&mut ys, 0.002), pick(&mut xs, 0.998), pick(&mut ys, 0.998))
                            } else {
                                (cx - pw / 2.0, cy - ph / 2.0, cx + pw / 2.0, cy + ph / 2.0)
                            };
                            #[cfg(feature = "frames")]
                            println!("gate frame: paper={} dims_skipped={} pts={} box=({:.1},{:.1})..({:.1},{:.1})", paper_end, skipped_dims, xs.len(), fx0, fy0, fx1, fy1);
                            c.plan_center = [(fx0 + fx1) / 2.0, (fy0 + fy1) / 2.0];
                            // Two per cent past the paper's edge: the paper is the page.
                            c.plan_extents = [(fx1 - fx0) * 1.02, (fy1 - fy0) * 1.02];
                            c.plan_span = (fx1 - fx0).max(fy1 - fy0) * 1.02;
                            c.plan_zoom = 1.0;
                            c.pan = [0.0, 0.0];
                        }
                        #[cfg(feature = "frames")]
                        println!(
                            "gate sheet: drawn={} of {} primitives, {} in the plan",
                            c.sheet.len(),
                            v.get("draw_count").and_then(|x| x.as_u64()).unwrap_or(0),
                            c.plan.len()
                        );
                        // Four counts, four names, one line: what the file holds, what its
                        // blocks expand to, what the reader cut into primitives, and what the
                        // page actually drew. A drawn count beside a record count is how a
                        // number that is right reads as a number that is missing.
                        // Four units, four names: what the file holds, what its blocks expand
                        // to, what the reader cut into primitives, and what the page drew.
                        // Comparing a drawn count with a record count is how a number that is
                        // right reads as a number that is missing.
                        if let Some(ledger) = v.get("ledger") {
                            let mut records = 0i64;
                            let mut expanded = 0i64;
                            if let Some(rt) = ledger.get("record_types").and_then(|x| x.as_object()) {
                                for (_, row) in rt {
                                    let in_file = row.get("in_file").and_then(|x| x.as_i64()).unwrap_or(0);
                                    let read = row.get("read").and_then(|x| x.as_i64()).unwrap_or(0);
                                    let grew = row.get("expanded").and_then(|x| x.as_bool()).unwrap_or(false);
                                    records += in_file;
                                    expanded += if grew { read } else { in_file };
                                }
                            }
                            let primitives = v.get("draw_count").and_then(|x| x.as_i64()).unwrap_or(0);
                            let drawn = c.sheet.len() as i64;
                            if records > 0 {
                                c.status = trf(
                                    format!("الملف {records} سجل · بعد فك البلوكات {expanded} · بدائيات {primitives} · مرسوم {drawn}"),
                                    format!("file {records} records · expanded {expanded} · primitives {primitives} · drawn {drawn}"),
                                )
                                .to_string();
                            }
                        }
                        if let Some(rc) = v.get("read_counts") {
                            let n = |k: &str| rc.get(k).and_then(|x| x.as_i64()).unwrap_or(0);
                            let mut missing: Vec<(String, i64)> = rc
                                .get("not_drawn_by_type")
                                .and_then(|x| x.as_object())
                                .map(|o| o.iter().map(|(k, x)| (k.clone(), x.as_i64().unwrap_or(0))).collect())
                                .unwrap_or_default();
                            missing.sort_by(|a, b| b.1.cmp(&a.1).then(a.0.cmp(&b.0)));
                            let said = missing
                                .iter()
                                .filter(|(_, c)| *c > 0)
                                .map(|(k, c)| format!("{k} x{c}"))
                                .collect::<Vec<_>>()
                                .join(" ");
                            // A block reference is drawn by the contents it expanded into, so
                            // it is drawn: counting it as missing would say the page dropped
                            // what the page is showing.
                            let drawn_now = c.sheet.len() as i64 + n("inserts");
                            c.status = trf(
                                format!("الملف {} سجل · بعد فك البلوكات {} · بدائيات {} · مرسوم {} · مش مرسوم {}{}",
                                        n("records"), n("expanded"), n("primitives"), drawn_now, n("not_drawn"),
                                        if said.is_empty() { String::new() } else { format!(" ({said})") }),
                                format!("file {} records · expanded {} · primitives {} · drawn {} · not drawn {}{}",
                                        n("records"), n("expanded"), n("primitives"), drawn_now, n("not_drawn"),
                                        if said.is_empty() { String::new() } else { format!(" ({said})") }),
                            )
                            .to_string();
                        }
                        // The frame wraps the whole sheet - its border, its title block, its
                        // north arrow - not only the plan drawn on it. A page that fits the
                        // plan crops the paper, and the paper is half of what a sheet is.
                        // The frame is the sheet's border unioned with the drawing itself: a
                        // drawing that runs past its own border is not clipped to the border,
                        // and a border with a margin is not thrown away. What is on the page is
                        // inside the frame, always.
                        let mut content: Option<(f32, f32, f32, f32)> = None;
                        for shape in c.sheet.iter().filter(|s| s.pts.len() > 1) {
                            for p in &shape.pts {
                                content = Some(match content {
                                    None => (p[0], p[1], p[0], p[1]),
                                    Some((a, b, cc, d)) => (a.min(p[0]), b.min(p[1]), cc.max(p[0]), d.max(p[1])),
                                });
                            }
                        }
                        let frame = match (border, content) {
                            (Some(b), Some(k)) => Some((b.0.min(k.0), b.1.min(k.1), b.2.max(k.2), b.3.max(k.3))),
                            (b, k) => b.or(k),
                        };
                        if let Some((x0, y0, x1, y1)) = frame.filter(|_| sheet_layout.is_none()) {
                            let (w, h) = ((x1 - x0).max(1.0), (y1 - y0).max(1.0));
                            c.plan_center = [(x0 + x1) / 2.0, (y0 + y1) / 2.0];
                            c.plan_extents = [w * 1.05, h * 1.05];
                            c.plan_span = w.max(h) * 1.05;
                            c.plan_zoom = 1.0;
                            c.pan = [0.0, 0.0];
                        } else if sheet_layout.is_some() {
                            // The sheet's box was taken from its paper above. Fitting it again
                            // from what is drawn on it is what put a dimension forty metres
                            // long into the page's box and shrank the paper to a stamp.
                        } else if c.sheet.iter().any(|s| s.pts.len() > 1) {
                            let _ = fit_plan_to_sheet(&mut c, sheet_layout.map(|(w, h, _)| (w, h)));
                        } else {
                            fit_plan_to_plan(&mut c);
                        }
                        // What the sheet is, and which trade it belongs to, beside the numbers:
                        // a detail and a plan are not the same drawing, and a reader that knows
                        // which one it read says so where he looks first. A kind the reader did
                        // not name stays silent rather than claiming one.
                        let kind = v.get("kind").and_then(|x| x.as_str()).unwrap_or("");
                        let disc = v
                            .get("discipline")
                            .and_then(|d| d.get("name"))
                            .and_then(|x| x.as_str())
                            .unwrap_or("");
                        let kind_ar = match kind {
                            "plan" => "مخطط",
                            "slab" => "مسقط أفقي",
                            "section" => "قطاع",
                            "detail" => "تفاصيل",
                            "elevation" => "واجهة",
                            "projection" => "مسقط",
                            _ => "",
                        };
                        let disc_ar = match disc {
                            "architectural" => "معماري",
                            "structural" => "إنشائي",
                            "electrical" => "كهرباء",
                            "mechanical" => "ميكانيكا",
                            "plumbing" => "صحي",
                            _ => "",
                        };
                        let named: Vec<&str> =
                            [kind_ar, disc_ar].into_iter().filter(|x| !x.is_empty()).collect();
                        if !named.is_empty() {
                            c.status = format!("{} · {}", c.status, named.join(" · "));
                        }
                        // The drawing's annotation, as shapes on the plan: a dimension is the
                        // line between its own extension-line origins with the number the file
                        // states beside it, a hatch and a solid are their closed outline, a
                        // leader is its chain. Read from the drawing's records and drawn where
                        // annotation belongs - the plan. The solid view is left alone.
                        if let Some(list) = v.get("annotation").and_then(|x| x.as_array()) {
                            for (n, item) in list.iter().enumerate() {
                                let kind = item.get("kind").and_then(|x| x.as_str()).unwrap_or("");
                                let mut points: Vec<[f32; 2]> = Vec::new();
                                if let Some(pts) = item.get("pts").and_then(|x| x.as_array()) {
                                    for p in pts {
                                        if let Some(pair) = p.as_array() {
                                            if pair.len() >= 2 {
                                                if let (Some(x), Some(y)) =
                                                    (pair[0].as_f64(), pair[1].as_f64()) {
                                                    points.push([x as f32, y as f32]);
                                                }
                                            }
                                        }
                                    }
                                }
                                if points.len() < 2 {
                                    continue;
                                }
                                let (shape_points, label) = match kind {
                                    "dimension" => {
                                        let line = if points.len() >= 3 {
                                            vec![points[1], points[2]]
                                        } else {
                                            vec![points[0], points[1]]
                                        };
                                        // The number the drawing writes, not a rounded copy of
                                        // it: 1234.5 is 1234.5, and a dimension whose own text
                                        // says something other than its measurement shows that
                                        // text. "<>" is the file's own way of saying "the
                                        // measurement goes here".
                                        let text = dim_number(
                                            item.get("measurement").and_then(|x| x.as_f64()),
                                            item.get("text").and_then(|x| x.as_str()).unwrap_or(""),
                                        );
                                        (line, text)
                                    }
                                    "hatch" | "solid" => {
                                        let mut outline = points.clone();
                                        if let (Some(first), Some(last)) =
                                            (outline.first().copied(), outline.last().copied())
                                        {
                                            if first != last {
                                                outline.push(first);
                                            }
                                        }
                                        (outline, String::new())
                                    }
                                    _ => (points.clone(), String::new()),
                                };
                                c.plan.push(core::geom::PlanShape {
                                    kind: core::geom::PlanKind::Annotation,
                                    points: shape_points,
                                    id: format!("ann-{n}"),
                                    label,
                                    step: 0.0,
                                });
                            }
                        }
                        // What the reader decided about this file's units, and whether the file
                        // said. A number that looks measured and is a rule is the worst kind of
                        // wrong, so the page says which it is.
                        let units = v.get("unit_rule").cloned().unwrap_or(serde_json::Value::Null);
                        let declared = units.get("declared").and_then(|x| x.as_bool()).unwrap_or(true);
                        let rule = units.get("rule").and_then(|x| x.as_str()).unwrap_or("").to_string();
                        let scale = units.get("scale_to_mm").and_then(|x| x.as_f64()).unwrap_or(1.0);
                        let extent = units.get("extent_units").and_then(|x| x.as_f64()).unwrap_or(0.0);
                        let as_mm = units.get("size_as_millimetres_m").and_then(|x| x.as_f64()).unwrap_or(0.0);
                        let as_m = units.get("size_as_metres_m").and_then(|x| x.as_f64()).unwrap_or(0.0);
                        if !declared {
                            // The rule and the numbers it used, on the header: a size that came
                            // from a rule must never read as if the file had said it.
                            let num = |v: f64| {
                                let t = format!("{v:.4}");
                                let t = t.trim_end_matches('0').trim_end_matches('.').to_string();
                                if t.is_empty() { "0".to_string() } else { t }
                            };
                            c.status = format!(
                                "{} · {}",
                                c.status,
                                if extent > 0.0 {
                                    trf(format!("الرسمة مابلّغتش عن وحدتها، وهي {} وحدة عبر بعض: {} م لو قريت مليمتر و{} م لو قريت متر، فاتقريت {} — الوحدة مش من الملف",
                                                num(extent), num(as_mm), num(as_m), if scale > 1.5 { "متر" } else { "مليمتر" }),
                                        format!("the drawing did not declare its units; it measures {} units across, {} m read as millimetres and {} m read as metres, so it was read as {} - the unit is not from the file",
                                                num(extent), num(as_mm), num(as_m), if scale > 1.5 { "metres" } else { "millimetres" }))
                                } else {
                                    tr("الرسمة مابلّغتش عن وحدتها، فاتقريت مليمتر — مش قياس منها",
                                       "the drawing did not declare its units, so it was read as millimetres - not a measurement from the file").to_string()
                                }
                            );
                        }
                        #[cfg(feature = "frames")]
                        println!("gate units: declared={declared} scale_to_mm={scale} extent={extent} as_mm_m={as_mm} as_m_m={as_m} rule=\"{rule}\"");
                        // The walls are plan lines: the height they were given is a rule, not
                        // something the drawing said. Said on the header, in the same place the
                        // unit rule is said, because a height nobody declared must not read as
                        // measured. The number and the fact that it is assumed travel together.
                        if let Some(h) = v.get("wall_height") {
                            let value = h.get("value").and_then(|x| x.as_f64()).unwrap_or(0.0);
                            let assumed = h.get("assumed").and_then(|x| x.as_bool()).unwrap_or(false);
                            if value > 0.0 {
                                let num = format!("{:.1}", value / 1000.0);
                                c.status = if assumed {
                                    format!("{} · {}", c.status,
                                        trf(format!("الارتفاع {num} م — مفترض، الرسمة مالهاش ارتفاع"),
                                            format!("height {num} m - assumed, the drawing carries none")))
                                } else {
                                    format!("{} · {}", c.status,
                                        trf(format!("الارتفاع {num} م — من الرسمة"),
                                            format!("height {num} m - from the drawing")))
                                };
                            }
                        }
                        // The annotation the drawing carries that is not a wall: dimensions,
                        // hatches, leaders, solids. A number in a tool's reply and not on this
                        // strip does not exist for the person reading the screen, so the counts
                        // are written here, and whatever the reader still could not read is
                        // named beside them by its own count.
                        if let Some(a) = v.get("annotations") {
                            let n = |k: &str| a.get(k).and_then(|x| x.as_i64()).unwrap_or(0);
                            let (dims, hatch, leader, solid) =
                                (n("dimension"), n("hatch"), n("leader"), n("solid"));
                            if dims + hatch + leader + solid > 0 {
                                // The hatch count is what is drawn: a hatch inside a block that
                                // is inserted three times is drawn three times. Where that is
                                // more than the file's own records, both numbers are said, so
                                // nobody compares 186 with their CAD program's 96 and thinks
                                // one of the two is wrong.
                                let records = a.get("hatch_records").and_then(|x| x.as_i64()).unwrap_or(0);
                                let hatch_said = if records > 0 && records != hatch {
                                    trf(format!("{hatch} هاتش ({records} سجل)"),
                                        format!("{hatch} hatch ({records} records)"))
                                } else {
                                    trf(format!("{hatch} هاتش"), format!("{hatch} hatch"))
                                };
                                c.status = format!("{} · {}", c.status,
                                    trf(format!("{dims} بعد · {hatch_said} · {leader} ليدر · {solid} سوليد"),
                                        format!("{dims} dim · {hatch_said} · {leader} leader · {solid} solid")));
                            }
                        }
                        if let Some(u) = v.get("unread").and_then(|x| x.as_object()) {
                            let mut names: Vec<(String, i64)> = u.iter()
                                .map(|(k, x)| (k.clone(), x.as_i64().unwrap_or(0)))
                                .filter(|(_, c)| *c > 0)
                                .collect();
                            names.sort_by(|a, b| b.1.cmp(&a.1).then(a.0.cmp(&b.0)));
                            let total: i64 = names.iter().map(|(_, c)| *c).sum();
                            if total > 0 {
                                let said = names.iter().take(3)
                                    .map(|(k, c)| format!("{k}x{c}"))
                                    .collect::<Vec<_>>().join(" ");
                                c.status = format!("{} · {}", c.status,
                                    trf(format!("{total} لسه متقراش ({said})"),
                                        format!("{total} still unread ({said})")));
                            }
                        }
                        #[cfg(feature = "frames")]
                        println!("gate wall height: {}", v.get("wall_height").cloned().unwrap_or(serde_json::Value::Null));
                        // Where the walls came from, layer by layer. The reader falls back to
                        // every layer when nothing on the file is named like a wall, so without
                        // this a wall traced out of a centre line is indistinguishable from one
                        // traced out of the drawing's wall layer. Printed, not acted on: the
                        // fallback stays as it is until the drawing says otherwise.
                        #[cfg(feature = "frames")]
                        match v.get("wall_layers").and_then(|x| x.as_object()) {
                            Some(map) if !map.is_empty() => {
                                let mut parts: Vec<String> = map.iter().map(|(k, n)| {
                                    let name = if k.is_empty() { "<no layer>".to_string() } else { k.clone() };
                                    format!("{name}={n}")
                                }).collect();
                                parts.sort();
                                println!("gate walls by layer: {}", parts.join(" "));
                            }
                            Some(_) => println!("gate walls by layer: <the engine found no walls>"),
                            // The line is how a wall on layer 1 is told from a wall on an axis
                            // layer, so its absence has to be said, not skipped: an engine older
                            // than 781b2dd does not carry the field, and a silent skip is how that
                            // reads as "nothing to report" in a gate log.
                            None => println!(
                                "gate walls by layer: <absent from the engine's answer - this engine \
                                 does not report which layer a wall came from>"),
                        }
                        if c.no_solid {
                            // Inside the page, quietly: the file opened, and this is what it
                            // holds. Not an error line over the drawing.
                            c.note = tr("الملف اتقرا ومفيهوش حوائط ولا أعمدة — اللي فيه مرسوم على المسقط.",
                                        "The file was read and holds no walls or columns; whatever it holds is on the plan.").to_string();
                            c.note_detail.clear();
                        } else {
                            c.note.clear();
                            c.note_detail.clear();
                        }
                        // A site a kilometre wide whose walls are centimetres long draws as a
                        // speck, and that is the drawing's own scale, not a fault in the fit.
                        // Saying it is better than leaving the person to wonder why the page
                        // looks empty: the number on the line is the drawing's, read here.
                        {
                            let mut lo = [f32::INFINITY; 2];
                            let mut hi = [f32::NEG_INFINITY; 2];
                            let mut lens: Vec<f32> = Vec::new();
                            for s in &c.plan {
                                for p in &s.points {
                                    lo[0] = lo[0].min(p[0]); hi[0] = hi[0].max(p[0]);
                                    lo[1] = lo[1].min(p[1]); hi[1] = hi[1].max(p[1]);
                                }
                                if matches!(s.kind, core::geom::PlanKind::Wall) && s.points.len() >= 2 {
                                    let a = s.points[0];
                                    let b = s.points[1];
                                    lens.push(((b[0] - a[0]).powi(2) + (b[1] - a[1]).powi(2)).sqrt());
                                }
                            }
                            lens.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
                            let span = (hi[0] - lo[0]).max(hi[1] - lo[1]);
                            let median = lens.get(lens.len() / 2).copied().unwrap_or(0.0);
                            if span.is_finite() && median > 0.0 && span > median * 200.0 {
                                c.note = trf(
                                    format!("الرسمة دي واسعة جدًا بالنسبة لتفاصيلها: عرضها {} م ومتوسط طول حيطانها {} سم — التفاصيل مش هتبان على التكبير ده، كبّر على الجزء اللي عايزه.",
                                            (span / 1000.0).round(), (median / 10.0).round()),
                                    format!("this drawing is far wider than its detail: {} m across, walls averaging {} cm, so the detail cannot show at this zoom. Zoom into the part you want.",
                                            (span / 1000.0).round(), (median / 10.0).round())).to_string();
                            }
                        }
                        if c.fit_file.is_some() {
                            c.note = fit_note(&c);
                        }
                        if let Some(file) = core::journal_path() {
                            c.journal_note_to(&file);
                        }
                    }
                    Err(e) => {
                        c.note = trf(format!("الرسمة اتقرأت والمحرّك بعتها، بس الصفحة مش قادرة ترسمها: {e}"),
                                     format!("the drawing was read and the engine sent it, but the page cannot draw it: {e}"));
                        c.note_detail.clear();
                    }
                },
                Ok((_, Some(v))) => {
                    clear_core_page(&mut c);
                    let code = v.get("code").and_then(|x| x.as_str()).unwrap_or("");
                    let message = v.get("message").and_then(|x| x.as_str()).unwrap_or("");
                    let (line, detail) = core_refusal(code, message);
                    c.note = line;
                    c.note_detail = detail;
                }
                Ok((code, None)) => {
                    clear_core_page(&mut c);
                    // A refusal that names only a number is not a refusal: it says nothing he
                    // can do. What the page knows for certain is the status and what a file
                    // like this one needs, and it says both.
                    c.note = trf(
                        format!("المحرّك رفض الرسمة ({code}). لو الملف DWG: لازم يتحوّل بـdwg2dxf على الجهاز قبل القراءة، ولو الأداة مش مسطّبة مفيش قراءة — احفظه DXF وافتحه. ولو الملف DXF: افتحه تاني، ولو الرفض رجع ابعتلي اسم الملف."),
                        format!("the engine refused the drawing ({code}). If the file is a DWG it has to be converted with dwg2dxf on this machine before it can be read, and with the tool missing there is no reading - save it as DXF and open that. If it is a DXF, open it again and send me the file name if the refusal comes back."),
                    )
                    .to_string();
                    c.note_detail.clear();
                }
                Err(e) => {
                    clear_core_page(&mut c);
                    // An engine that is not running is something he fixes; an engine that took
                    // too long is something he waits out. One sentence for both hid which it was.
                    let low = e.to_lowercase();
                    let slow = low.contains("timed out") || low.contains("timeout") || low.contains("deadline");
                    c.note = if slow {
                        tr("المحرّك شغال بس بطيء: مردّش في الوقت. جرّب تاني بعد شوية، والملف زي ما هو.",
                           "The engine is running but slow: it did not answer in time. Try again in a moment; the file is untouched.").to_string()
                    } else {
                        tr("مش قادر أوصل للمحرّك — مش شغال.", "Cannot reach the engine - it is not running.").to_string()
                    };
                    c.note_detail = e;
                }
            }
            core_apply(&ui, &mut c);
            println!("core open: {} ms", started.elapsed().as_millis());
            // After the page has been given the drawing, not before: the line describes what
            // the header now says, and the last line a run prints is the one the gate reads.
            #[cfg(feature = "frames")]
            gate_counters(&c);
            #[cfg(feature = "frames")]
            gate_plan(&c);
}


/// The palette's rows: the eleven sections in Amr's order, every tool with the shortcut
/// it answers to. A row that has no real execution today is marked, and the page dims it
/// rather than letting it look like work.
fn pal_rows() -> slint::ModelRc<PalRow> {
    use slint::Model;
    let mut rows: Vec<PalRow> = Vec::new();
    let mut last: Option<core::tools::Sec> = None;
    for t in core::tools::TOOLS {
        if last != Some(t.sec) {
            last = Some(t.sec);
            rows.push(PalRow {
                head: true,
                ar: t.sec.ar().into(),
                key: "".into(),
                act: "".into(),
                ready: false,
            });
        }
        rows.push(PalRow {
            head: false,
            ar: t.ar.into(),
            key: t.key.into(),
            act: format!("{:?}", t.act).into(),
            ready: core::tools::Keys::is_ready(t),
        });
    }
    // The scale list, its own section: one row per scale, the current one marked by the
    // status bar. A scale is a fact about the sheet, so the row that sets it is a row.
    rows.push(PalRow {
        head: true,
        ar: core::tools::Sec::Scale.ar().into(),
        key: "".into(),
        act: "".into(),
        ready: false,
    });
    for (i, s) in core::tools::SCALES.iter().enumerate() {
        rows.push(PalRow {
            head: false,
            ar: (*s).into(),
            key: "".into(),
            act: format!("SCALE{i}").into(),
            ready: true,
        });
    }
    slint::ModelRc::new(slint::VecModel::from(rows))
}

fn aid_name(a: core::tools::Aid, ar: bool) -> &'static str {
    match (a, ar) {
        (core::tools::Aid::Osnap, true) => "التقاط",
        (core::tools::Aid::Osnap, false) => "Osnap",
        (core::tools::Aid::Ortho, true) => "تعامد",
        (core::tools::Aid::Ortho, false) => "Ortho",
        (core::tools::Aid::GridSnap, true) => "شبكة",
        (core::tools::Aid::GridSnap, false) => "Grid",
        (core::tools::Aid::Polar, true) => "قطبي",
        (core::tools::Aid::Polar, false) => "Polar",
    }
}

/// The prefs file as it is on disk now, so a setting is added to what is there rather
/// than written over it.
fn prefs_json() -> serde_json::Value {
    let raw = std::fs::read_to_string(prefs_path()).unwrap_or_default();
    serde_json::from_str(&raw).unwrap_or_else(|_| serde_json::json!({}))
}

/// Set one key in the prefs and keep everything else: the page's own settings and the
/// voice's are in the same file.
fn prefs_set(key: &str, value: serde_json::Value) {
    let mut v = prefs_json();
    if !v.is_object() {
        v = serde_json::json!({});
    }
    if let Some(o) = v.as_object_mut() {
        o.insert(key.to_string(), value);
    }
    let path = prefs_path();
    if path.as_os_str().is_empty() {
        return;
    }
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let _ = std::fs::write(path, serde_json::to_string_pretty(&v).unwrap_or_default());
}

fn core_wire(ui: &AppWindow, state: std::sync::Arc<std::sync::Mutex<core::Core>>) {
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_enter(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut c = lock_core(&st);
            if !c.loaded {
                // The demo opens by itself: something to look at before a real file.
                if c.load_demo().is_ok() {
                    c.synced = "—".to_string();
                    fit_plan_to_plan(&mut c);
                }
            }
            core_apply(&ui, &mut c);
            // The demo says its own numbers. Without this the page drew a sample room while the
            // last counters line a gate read was the startup zeros, so the picture and the count
            // described two different states - and a gate that trusts the count passes a picture
            // of the sample room as if it were a drawing.
            #[cfg(feature = "frames")]
            gate_counters(&c);
            #[cfg(feature = "frames")]
            gate_plan(&c);
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_open(move |path: slint::SharedString| {
            core_open(ui_weak.clone(), st.clone(), path.to_string());
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_open_pick(move || {
            let ui_weak = ui_weak.clone();
            let st = st.clone();
            // The native dialog blocks, so it runs on its own thread; the answer comes
            // back through core_open, which is safe from any thread.
            std::thread::spawn(move || {
                // Every format the reader knows, in one list, and "all files" under it. The
                // filter named one extension, so a folder of four DWGs opened with a single
                // file in it and the other three were invisible: a picker that hides a file
                // because the reader may refuse it has decided the answer before the reader
                // was asked. A refused file is shown, chosen, and told why.
                let picked = rfd::FileDialog::new()
                    .set_title(tr("اختار رسمة", "Choose a drawing"))
                    .add_filter(tr("الرسومات والصور", "Drawings and images"),
                                &["dxf", "dwg", "rvt", "ifc", "png", "jpg", "jpeg", "bmp", "gif", "webp"])
                    .add_filter(tr("كل الملفات", "All files"), &["*"])
                    .pick_file()
                    .map(|p| p.to_string_lossy().to_string());
                if let Some(path) = picked {
                    // The picker answers on this thread, and a Weak upgraded from a
                    // thread that is not the window's own upgrades to None: core_open
                    // was entered and returned having done nothing at all, so a drawing
                    // chosen in the dialog never reached the page. The answer goes back
                    // to the event loop first, and core_open runs where the window lives.
                    let _ = slint::invoke_from_event_loop(move || {
                        core_open(ui_weak, st, path);
                    });
                }
            });
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_sheet(move |i: i32| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let answer = {
                let mut c = lock_core(&st);
                if c.sheets.is_empty() {
                    return;
                }
                // A negative index is the strip's own press: walk to the next sheet.
                let i = if i < 0 { (c.sheet_i + 1) % c.sheets.len() } else { i as usize };
                if i >= c.sheets.len() {
                    return;
                }
                c.sheet_i = i;
                c.sheet_i_set = true;
                c.answer.clone()
            };
            // The same reading, drawn again on another sheet: no second read of the file.
            if let Some(v) = answer {
                core_show_answer(ui.as_weak(), st.clone(), Ok((200, Some(v))), std::time::Instant::now());
            }
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_drop(move |data: slint::DataTransfer| {
            if let Ok(paths) = data.file_paths() {
                if let Some(first) = paths.into_iter().next() {
                    core_open(ui_weak.clone(), st.clone(), first.to_string_lossy().to_string());
                }
            }
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_mode(move |three: bool| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut c = lock_core(&st);
            c.mode_3d = three;
            c.profile = false;
            c.clock = false;
            c.pan = [0.0, 0.0];
            core_apply(&ui, &mut c);
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_flag(move |flag: slint::SharedString| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut c = lock_core(&st);
            match flag.as_str() {
                "solid" => c.solid = !c.solid,
                "details" => c.details = !c.details,
                "profile" => {
                    c.profile = !c.profile;
                    if c.profile {
                        c.clock = false;
                    }
                }
                "clock" => {
                    c.clock = !c.clock;
                    if c.clock {
                        c.profile = false;
                        if let Some(file) = core::journal_path() {
                            c.journal_load_from(&file);
                        }
                    }
                }
                "clear" => c.picked = None,
                _ => {}
            }
            core_apply(&ui, &mut c);
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_level(move |i: i32| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut c = lock_core(&st);
            if i >= 0 {
                c.set_level(i as usize);
            }
            core_apply(&ui, &mut c);
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_eye(move |i: i32| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut c = lock_core(&st);
            if i >= 0 {
                c.toggle_eye(i as usize);
            }
            core_apply(&ui, &mut c);
        });

    // ---- القايمة الهندسية وسطر الأوامر: one machine for the palette and the keyboard.
    // The rules are core::tools'; this is the only place the page and the machine meet.
    let keys = std::sync::Arc::new(std::sync::Mutex::new(core::tools::Keys::default()));
    {
        let look = core::tools::Look::from_json(&prefs_json());
        ui.set_pal_docked(look.docked);
        ui.set_bar_fixed(look.bar_fixed);
        let mut k = keys.lock().unwrap();
        k.look = look;
        ui.set_pal_rows(pal_rows());
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        let ks = keys.clone();
        ui.on_core_key(move |text: slint::SharedString, shift: bool, ctrl: bool| -> bool {
            let Some(ui) = ui_weak.upgrade() else { return false };
            let mut k = ks.lock().unwrap();
            let did = k.press(text.as_str(), shift, ctrl);
            match did {
                core::tools::Did::Ignored => false,
                core::tools::Did::Typing => {
                    ui.set_cmd_buf(k.buf.clone().into());
                    true
                }
                core::tools::Did::Cancelled => {
                    ui.set_cmd_buf("".into());
                    ui.set_cmd_note("".into());
                    true
                }
                core::tools::Did::Ran(said) | core::tools::Did::Waiting(said) => {
                    ui.set_cmd_buf(k.buf.clone().into());
                    ui.set_cmd_note(said.into());
                    if let Some(act) = k.last.take() {
                        let mut c = lock_core(&st);
                        let said = core::tools::Keys::apply(&mut c, &mut k, act);
                        ui.set_cmd_note(said.into());
                        core_apply(&ui, &mut c);
                    }
                    true
                }
            }
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        let ks = keys.clone();
        ui.on_core_tool(move |act: slint::SharedString| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let name = act.to_string();
            let Some(t) = core::tools::TOOLS.iter().find(|t| format!("{:?}", t.act) == name) else {
                return;
            };
            let mut k = ks.lock().unwrap();
            let said = match k.press_tool(t) {
                core::tools::Did::Ran(s) | core::tools::Did::Waiting(s) => s,
                _ => return,
            };
            ui.set_cmd_note(said.into());
            if let Some(a) = k.last.take() {
                if core::tools::Keys::is_ready(t) {
                    let mut c = lock_core(&st);
                    let said = core::tools::Keys::apply(&mut c, &mut k, a);
                    ui.set_cmd_note(said.into());
                    core_apply(&ui, &mut c);
                }
            }
        });
    }
    {
        let ui_weak = ui.as_weak();
        let ks = keys.clone();
        ui.on_core_aid(move |which: i32| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut k = ks.lock().unwrap();
            let aid = match which {
                0 => core::tools::Aid::Osnap,
                1 => core::tools::Aid::Ortho,
                2 => core::tools::Aid::GridSnap,
                _ => core::tools::Aid::Polar,
            };
            let on = k.toggle_aid(aid);
            ui.set_aid_osnap(k.aid(core::tools::Aid::Osnap));
            ui.set_aid_ortho(k.aid(core::tools::Aid::Ortho));
            ui.set_aid_grid(k.aid(core::tools::Aid::GridSnap));
            ui.set_aid_polar(k.aid(core::tools::Aid::Polar));
            ui.set_cmd_note(format!("{}: {}", aid_name(aid, true), if on { "شغال" } else { "مقفول" }).into());
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        let ks = keys.clone();
        ui.on_core_look(move |docked: bool, bar_fixed: bool| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let look = core::tools::Look { docked, bar_fixed };
            {
                let mut k = ks.lock().unwrap();
                k.look = look;
            }
            ui.set_pal_docked(docked);
            ui.set_bar_fixed(bar_fixed);
            prefs_set("core_look", look.to_json());
            // The column moved, so the page has to draw itself at its new width.
            let mut c = lock_core(&st);
            core_apply(&ui, &mut c);
        });
    }
    }
    {
        // The opening block reads the same function that writes the line into a new
        // conversation, so the block and the log cannot say two different things.
        let (line, offers) = opening_parts(&opening_text(ui.get_lang().as_str() == "en"));
        ui.set_open_line(line.into());
        ui.set_open_options(
            std::rc::Rc::new(slint::VecModel::from(
                offers
                    .iter()
                    .map(|o| slint::SharedString::from(o.as_str()))
                    .collect::<Vec<_>>(),
            ))
            .into(),
        );
        let ui_weak = ui.as_weak();
        ui.on_opening_choose(move |i: i32| {
            let Some(ui) = ui_weak.upgrade() else { return };
            // Each offer is the press the tab itself would be: the picker for a drawing, the
            // arena, the workspace. An offer that does nothing is worse than no offer.
            match i {
                0 => ui.invoke_core_open_pick(),
                1 => ui.set_screen(5),
                2 => {
                    ui.set_screen(1);
                    ui.invoke_workspace_load();
                }
                _ => {}
            }
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_size(move |w: f32, h: f32| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut c = lock_core(&st);
            let w = w.max(8.0) as u32;
            let h = h.max(8.0) as u32;
            if (w, h) == c.view {
                return;
            }
            c.view = (w, h);
            core_apply(&ui, &mut c);
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_row_pick(move |i: i32| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut c = lock_core(&st);
            if let Some(Some(id)) = c.row_ids.get(i.max(0) as usize).cloned() {
                if let Some(rest) = id.strip_prefix("unknown#") {
                    // The form opens on the group's own key, and the name starts empty.
                    if let Ok(k) = rest.parse::<usize>() {
                        c.def_key = c
                            .unknown
                            .get(k)
                            .and_then(|u| u.get("key"))
                            .and_then(|v| v.as_str())
                            .unwrap_or("")
                            .to_string();
                        c.def_term = c
                            .unknown
                            .get(k)
                            .and_then(|u| u.get("term"))
                            .and_then(|v| v.as_str())
                            .unwrap_or("")
                            .to_string();
                        c.def_kind = c
                            .unknown
                            .get(k)
                            .and_then(|u| u.get("kind"))
                            .and_then(|v| v.as_str())
                            .filter(|k| !k.is_empty())
                            .unwrap_or("other")
                            .to_string();
                    }
                } else {
                    c.picked = Some(id);
                }
            }
            core_apply(&ui, &mut c);
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_pointer(move |x: f32, y: f32, kind: i32, button: i32| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut c = lock_core(&st);
            match kind {
                1 => {
                    c.press = Some([x, y]);
                    c.moved = false;
                    c.panning = button == 2;
                    c.dragging = true;
                }
                2 => {
                    if let Some(last) = c.press {
                        let (dx, dy) = (x - last[0], y - last[1]);
                        if dx.abs() + dy.abs() > 1.5 {
                            c.moved = true;
                        }
                        if c.panning {
                            c.pan_by(dx, dy);
                        } else if c.mode_3d {
                            c.orbit(dx, dy);
                        } else {
                            c.pan_by(dx, dy);
                        }
                        c.press = Some([x, y]);
                        core_apply(&ui, &mut c);
                    }
                }
                _ => {
                    let was_click = !c.moved;
                    c.press = None;
                    c.dragging = false;
                    c.panning = false;
                    if was_click {
                        c.pick(x, y);
                    }
                    core_apply(&ui, &mut c);
                }
            }
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_wheel(move |dy: f32, ctrl: bool, x: f32, y: f32| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut c = lock_core(&st);
            if c.mode_3d {
                // The solid view zooms on the wheel, with or without ctrl, at the point
                // under the pointer. A trackpad's two-finger scroll arrives here as the
                // same wheel event, and a pinch arrives as ctrl with the wheel on the
                // platforms that send it that way, so all three take this one road.
                // Scrolling down moves the eye back, scrolling up moves it in.
                c.zoom_3d(-dy / 40.0, Some([x, y]));
            } else {
                // In the plan the rule is his: zoom is ctrl with the wheel, and the bare
                // wheel is left alone.
                if !ctrl {
                    return;
                }
                c.zoom_by(dy / 40.0);
            }
            core_apply(&ui, &mut c);
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_double(move |x: f32, y: f32| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut c = lock_core(&st);
            c.pick(x, y);
            if c.picked.is_some() {
                c.profile = true;
                c.clock = false;
            }
            core_apply(&ui, &mut c);
        });
    }

    {
        // The zoom slider: the same zoom the wheel takes, applied from the slider's own value.
        // The plan keeps its multiplicative range; the solid view is moved by the difference
        // between the last value and this one, because its zoom is a distance from the model
        // and not a factor.
        {
            let ui_weak = ui.as_weak();
            let st = state.clone();
            let last = std::rc::Rc::new(std::cell::Cell::new(0.5f32));
            ui.on_core_zoom_set(move |v: f32| {
                let Some(ui) = ui_weak.upgrade() else { return };
                let v = v.clamp(0.0, 1.0);
                let prev = last.replace(v);
                let mut c = lock_core(&st);
                if c.mode_3d {
                    c.zoom_3d((prev - v) * 20.0, None);
                } else {
                    c.plan_zoom = (0.2f32 * 200.0f32.powf(v)).clamp(0.2, 40.0);
                }
                core_apply(&ui, &mut c);
            });
        }

        // A press that asks the geometry kernel for the level's solid. The call is on a
        // worker, never on the UI thread: a kernel that hangs must not freeze the window.
        let ui_weak = ui.as_weak();
        let st_inner = state.clone();
        ui.on_core_solid_make(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            let st = st_inner.clone();
            // The press says it is working before the kernel is asked, because the kernel is a
            // separate program and the answer can take seconds. A press that changes nothing on
            // screen reads as a press that did not land, and this one used to say nothing at
            // all until the answer arrived.
            {
                let mut c = lock_core(&st);
                c.status = tr("بظبط السوليد…", "making the solid…").to_string();
                core_apply(&ui, &mut c);
            }
            // The solid is the drawing, not one level's ring. A ring is the outline of a floor
            // and extruding it gives a slab; the kernel reads the file itself now and answers
            // with walls, columns, stairs and a roof band - the building, in the Core tab.
            let path = {
                let c = lock_core(&st);
                c.path.clone()
            };
            if path.is_empty() {
                let mut c = lock_core(&st);
                c.status = tr("مفيش رسمة مفتوحة", "no drawing is open").to_string();
                core_apply(&ui, &mut c);
                return;
            }
            let body = serde_json::json!({
                "path": path,
                "roof": "band",
            });
            let ui_weak2 = ui.as_weak();
            let st2 = st.clone();
            std::thread::spawn(move || {
                let answer = http_with_timeout("POST", "/v1/solid", Some(&body), 60);
                let _ = slint::invoke_from_event_loop(move || {
                    let Some(ui) = ui_weak2.upgrade() else { return };
                    let mut c = lock_core(&st2);
                    match answer {
                        Ok((200, Some(v))) => {
                            if let Err(e) = c.load_mesh_json(&v) {
                                c.status = e;
                            }
                        }
                        Ok((code, v)) => {
                            let said = v
                                .as_ref()
                                .and_then(|x| x.get("error"))
                                .and_then(|e| e.get("message"))
                                .and_then(|m| m.as_str())
                                .map(|m| m.to_string())
                                .unwrap_or_else(|| trf(format!("المحرّك رد ({code})"), format!("the engine answered ({code})")));
                            c.status = said;
                        }
                        Err(e) => c.status = e,
                    }
                    core_apply(&ui, &mut c);
                });
            });
        });
    }

    {
        // The kinds a name can take, in the words an engineer uses. Four of them are
        // the ones a drawing gives up most often; anything else is "أخرى".
        ui.set_core_kind_chips(slint::ModelRc::new(slint::VecModel::from(vec![
            CoreChip { code: "wall".into(), label: "حيطة".into() },
            CoreChip { code: "column".into(), label: "عمود".into() },
            CoreChip { code: "beam".into(), label: "كمرة".into() },
            CoreChip { code: "dimension".into(), label: "بُعد".into() },
        ])));
    }
    {
        let st = state.clone();
        ui.on_core_term_set(move |t: slint::SharedString| {
            lock_core(&st).def_term = t.to_string();
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_kind_set(move |k: slint::SharedString| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut c = lock_core(&st);
            c.def_kind = k.to_string();
            core_apply(&ui, &mut c);
        });
    }
    {
        // The name goes to the engine, which keeps it: a definition given once applies
        // to every later drawing with the same key, so it must outlive this session.
        let ui_weak = ui.as_weak();
        let st_inner = state.clone();
        ui.on_core_def_save(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            let st = st_inner.clone();
            let (key, term, kind) = {
                let c = lock_core(&st);
                (c.def_key.clone(), c.def_term.clone(), c.def_kind.clone())
            };
            if key.is_empty() || term.trim().is_empty() {
                let mut c = lock_core(&st);
                c.status = tr("اكتب الاسم الأول", "type the name first").to_string();
                core_apply(&ui, &mut c);
                return;
            }
            let body = serde_json::json!({ "key": key, "term": term, "kind": kind });
            let ui_weak2 = ui.as_weak();
            let st2 = st.clone();
            std::thread::spawn(move || {
                let answer = http_with_timeout("POST", "/v1/definitions", Some(&body), 30);
                let _ = slint::invoke_from_event_loop(move || {
                    let Some(ui) = ui_weak2.upgrade() else { return };
                    let mut c = lock_core(&st2);
                    match answer {
                        Ok((200, _)) => {
                            for u in c.unknown.iter_mut() {
                                if u.get("key").and_then(|v| v.as_str()) == Some(body["key"].as_str().unwrap_or("")) {
                                    u["defined"] = serde_json::json!(true);
                                    u["term"] = serde_json::json!(body["term"].as_str().unwrap_or(""));
                                    u["kind"] = serde_json::json!(body["kind"].as_str().unwrap_or("other"));
                                    let ar = match body["kind"].as_str().unwrap_or("other") {
                                        "wall" => "حيطة",
                                        "column" => "عمود",
                                        "beam" => "كمرة",
                                        "dimension" => "بُعد",
                                        "stair" => "سلم",
                                        "foundation" => "أساس",
                                        "slab" => "بلاطة",
                                        "room" => "غرفة",
                                        "opening" => "فتحة",
                                        "text" => "نص",
                                        "hatch" => "تهشير",
                                        _ => "أخرى",
                                    };
                                    u["kind_ar"] = serde_json::json!(ar);
                                }
                            }
                            c.def_key.clear();
                            c.def_term.clear();
                            c.status = tr("التعريف اتحفظ", "the definition is saved").to_string();
                        }
                        Ok((code, v)) => {
                            c.status = v
                                .as_ref()
                                .and_then(|x| x.get("error"))
                                .and_then(|e| e.get("message"))
                                .and_then(|m| m.as_str())
                                .map(|m| m.to_string())
                                .unwrap_or_else(|| trf(format!("المحرّك رد ({code})"), format!("the engine answered ({code})")));
                        }
                        Err(e) => c.status = e,
                    }
                    core_apply(&ui, &mut c);
                });
            });
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_fit_toggle(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut c = lock_core(&st);
            // The line walks the boxes the drawing has: the whole file, then each building,
            // then back to the file. Nothing the drawing carries is out of reach, and no box
            // is hidden behind another.
            let count = c.fit_buildings.len() as i32;
            let next = if c.fit_index + 1 < count { c.fit_index + 1 } else { -1 };
            apply_fit_index(&mut c, next);
            core_apply(&ui, &mut c);
        });
    }
    {
        let ui_weak = ui.as_weak();
        let st = state.clone();
        ui.on_core_fit(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut c = lock_core(&st);
            c.zoom = 1.0;
            c.yaw = 0.0;
            c.pitch = 0.0;
            c.pan = [0.0, 0.0];
            c.plan_zoom = 1.0;
            core_apply(&ui, &mut c);
        });
    }
}

/// The package carries its own fonts, and registers them from inside the binary before the
/// window exists: a machine with no Arabic font at all must still draw Arabic words.
///
/// The Latin face is registered first and the Arabic face after it, and both become the
/// generic sans-serif in that order, because a family that is only the last one named turns
/// every Latin word into an empty box. The system's fonts stay visible behind these two: a
/// machine that has more is not made worse by the two it now always has.
///
/// PROTO_NO_BUNDLED_FONT skips this, so the same build can be photographed without the
/// bundled faces and the difference between the two frames is the fonts and nothing else.
fn register_bundled_fonts() {
    use slint::fontique_012::fontique;
    if std::env::var("PROTO_NO_BUNDLED_FONT").is_ok() {
        eprintln!("font: bundled fonts skipped by PROTO_NO_BUNDLED_FONT");
        return;
    }
    let mut collection = fontique::Collection::new(fontique::CollectionOptions {
        system_fonts: true,
        ..Default::default()
    });
    // The package's fonts are the floor, not the ceiling. If the machine has a font of its
    // own, that font is what the design was drawn with and these two must not take its
    // place: they are registered, so a missing letter is found in them, and the generic
    // family is left exactly as the system had it. Only a machine with no fonts at all gets
    // the bundled ones as its default - the machine that would otherwise draw nothing.
    let had_system_fonts = collection.family_names().next().is_some();
    let mut families: Vec<fontique::FamilyId> = Vec::new();
    let faces: [(&str, &[u8]); 2] = [
        ("Geist-Regular.ttf", include_bytes!("../assets/fonts/Geist-Regular.ttf")),
        ("NotoSansArabic-Medium.ttf", include_bytes!("../assets/fonts/NotoSansArabic-Medium.ttf")),
    ];
    for (name, bytes) in faces {
        let fonts = collection.register_fonts(
            fontique::Blob::new(std::sync::Arc::new(bytes.to_vec())), None);
        if fonts.is_empty() {
            eprintln!("font: {name} carried no face");
            continue;
        }
        println!("font: registered {} face(s) from {name} (in the package)", fonts.len());
        for (family, _) in fonts.iter() {
            if !families.contains(family) {
                families.push(*family);
            }
        }
    }
    if families.is_empty() {
        eprintln!("font: the package carries no usable face");
        return;
    }
    if had_system_fonts {
        println!("font: the system has its own fonts; the package's two are fallbacks only");
    } else {
        println!("font: the system has no fonts; the package's two become the default");
        collection.set_generic_families(
            fontique::GenericFamily::SansSerif,
            families.iter().copied());
    }
    if let Err(e) = slint::fontique_012::set_shared_collection(collection) {
        eprintln!("font: the collection was refused: {e}");
    }
}

/// A frame on a machine with no system fonts needs one it can find. Slint discovers fonts
/// through the platform, and on a bare runner there are none, so every glyph comes back
/// empty and a frame proves nothing about the words. PROTO_FONT names a font file - or a
/// list of them separated by `;` - and they are registered before the window exists, with
/// the last one as the generic sans-serif so text without a family uses it.
///
/// Behind the frames feature, like the fixtures: a release build carries none of this and
/// still uses the fonts the system has.
#[cfg(feature = "frames")]
fn register_fonts_from_env() {
    use slint::fontique_012::fontique;
    let list = std::env::var("PROTO_FONT").unwrap_or_default();
    if list.is_empty() {
        return;
    }
    let mut collection = fontique::Collection::new(fontique::CollectionOptions {
        system_fonts: true,
        ..Default::default()
    });
    // Every family named, in the order it was named, and all of them become the generic
    // sans-serif in that order: the Latin face first so its letterforms are the ones used,
    // the Arabic face after it so the letters Geist has no shape for are found rather than
    // drawn as an empty box. Keeping only the last family made every Latin word a box and
    // left the Arabic looking correct, which is the failure this order fixes.
    let mut families: Vec<fontique::FamilyId> = Vec::new();
    for path in list.split(';').filter(|p| !p.trim().is_empty()) {
        match std::fs::read(path) {
            Ok(bytes) => {
                let fonts = collection.register_fonts(
                    fontique::Blob::new(std::sync::Arc::new(bytes)), None);
                if !fonts.is_empty() {
                    println!("font: registered {} face(s) from {path}", fonts.len());
                    for (family, _) in fonts.iter() {
                        if !families.contains(family) {
                            families.push(*family);
                        }
                    }
                }
            }
            Err(e) => eprintln!("font: cannot read {path}: {e}"),
        }
    }
    if families.is_empty() {
        eprintln!("font: PROTO_FONT named no readable font; text will not render");
        return;
    }
    collection.set_generic_families(
        fontique::GenericFamily::SansSerif,
        families.iter().copied());
    if let Err(e) = slint::fontique_012::set_shared_collection(collection) {
        eprintln!("font: the collection was refused: {e}");
    }
}

#[cfg(not(feature = "frames"))]
fn register_fonts_from_env() {}

/// Whether the tick log runs. Off unless a measurement asks for it by name.
///
/// The shipped shell writes no event log of its own: this is the only line it writes, and
/// only with CONTINUUM_FPS_LOG=1 set, so a machine that did not ask pays nothing for it.
fn tick_log_forced() -> bool {
    match std::env::var("CONTINUUM_FPS_LOG") {
        Ok(v) => v.trim() == "1" || v.trim().eq_ignore_ascii_case("true"),
        Err(_) => false,
    }
}

fn tick_log_path() -> std::path::PathBuf {
    let base = std::env::var("LOCALAPPDATA").unwrap_or_default();
    std::path::Path::new(&base).join("Continuum").join("events.jsonl")
}

/// One line about the event loop: how often the timer fired and the worst gap between two
/// fires. A window that stops answering stops ticking, so a freeze shows up as a large gap
/// in the next line - or as a line that never comes. Slint gives no callback for a presented
/// frame, so there is no frame count in this line and none is invented.
fn write_tick_event(ticks: u32, worst_gap: f32, last_gap: f32, screen: i32) {
    let path = tick_log_path();
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    if let Ok(meta) = std::fs::metadata(&path) {
        if meta.len() > 8 * 1024 * 1024 {
            let _ = std::fs::rename(&path, path.with_extension("jsonl.1"));
        }
    }
    let row = serde_json::json!({
        "kind": "ticks",
        // Who wrote this line. The gate that reads this file had to tell a line the window it
        // started wrote from a line a window that was still closing wrote, and without this
        // the two are the same line.
        "pid": std::process::id(),
        "ticks": ticks,
        "worst_gap_ms": (worst_gap * 10.0).round() / 10.0,
        "since_last_tick_ms": (last_gap * 10.0).round() / 10.0,
        "screen": screen,
        "target_ms": 16.0,
    });
    use std::io::Write;
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&path) {
        let _ = writeln!(f, "{}", row);
        let _ = f.flush();
    }
}

pub fn run() -> Result<(), slint::PlatformError> {
    register_bundled_fonts();
    register_fonts_from_env();
    // The two pages that read the person's own disk are proved on a real folder before
    // anyone sees them: PROTO_SELFTEST prints exactly what the page would show, using the
    // same functions the page calls, and opens no window.
    #[cfg(feature = "frames")]
    if std::env::var("PROTO_SELFTEST").is_ok() {
        let (wrows, wstatus) = workspace_rows();
        println!("WORKSPACE dir: {}", projects_dir().display());
        println!("WORKSPACE status: {wstatus}");
        for (name, size, note) in &wrows {
            println!("  {name} | {size} | {note}");
        }
        let (rrows, rstatus) = reports_rows();
        println!("REPORTS dir: {}", reports_dir().display());
        println!("REPORTS status: {rstatus}");
        for (title, when, question, answer) in &rrows {
            println!("  {when} | {title}");
            println!("     Q: {}", question.chars().take(70).collect::<String>());
            println!("     A: {}", answer.chars().take(70).collect::<String>());
        }
        println!("ABOUT version: {}", about_version());
        // The storage operation, printed as the page would report it: the pid the engine wrote
        // about itself, whether it is alive, and - when a destination is named - the move
        // itself with its verification.
        println!("STORAGE voice lang: effective={} from typing={:?}",
                 voice_lang_effective(), voice_lang_from_typing());
        // The voice line, branch by branch, through the one function the press and the
        // file-driven test both call: a failure to reach the engine is one sentence and not
        // that sentence twice, and a refusal with a real cause still reads as the cause plus
        // the engine's own words.
        println!("VOICE reach: {}", voice_refusal(0, &tr("مش قادر أوصل للمحرّك.", "Cannot reach the engine.")));
        println!("VOICE reach other: {}", voice_refusal(0, "connection reset by peer"));
        println!("VOICE cause: {}", voice_refusal(503, "voice model is not installed"));
        // The microphone's own facts: which devices Windows reports, and what the screen says
        // when the one it opened delivers nothing. On this machine the recorder is the
        // non-Windows stub, so the list is empty here by construction and the sentence is
        // proven as text; a real device and a real clip are his machine's to confirm.
        let devs = rec::devices();
        println!("VOICE devices: {}", if devs.is_empty() {
            "(none on this platform)".to_string()
        } else {
            devs.join(" | ")
        });
        println!("VOICE no audio: {}", no_audio_line(""));
        // Reported, not gated: what a person has in the engine is theirs to know, and a clear
        // must not depend on it. This used to be the gate in front of the delete, which meant a
        // machine with no key could not clear its own data and a machine that had just cleared
        // one could never do it again.
        match keys_import_proof() {
            Ok(said) => println!("STORAGE keys: {said}"),
            Err(why) => println!("STORAGE keys: none - {why}"),
        }
        match engine_data_dir() {
            Some(dir) => {
                let (bytes, files, entries) = storage_scan(&dir);
                println!("STORAGE dir: {}", dir.display());
                println!("STORAGE entries: {files} file(s), {bytes} byte(s)");
                println!("STORAGE top: {}", entries.replace('\n', " | "));
            }
            None => println!("STORAGE dir: none (this machine does not say where the data is)"),
        }
        println!("STORAGE session pid: {:?}", engine_pid());
        if let Some(pid) = engine_pid() {
            println!("STORAGE alive before: {}", pid_alive(pid));
        }
        // A storage operation this run was asked to perform, and refused, has to reach the
        // caller and not only the text: this block printed the failure and then exited 0, which
        // made every exit-code assertion around it unable to fire in one direction and wrong in
        // the other. Only an operation that was asked for counts here - the rest of this block
        // is printed information, not an assertion.
        let mut storage_failed: Option<String> = None;
        // The list the card offers before a press, printed the way the page shows it, so the
        // plan is proved against the files that then go rather than asserted in a comment.
        if std::env::var("PROTO_WIPE_LIST").is_ok() {
            for line in wipe_plan() {
                println!("WIPE plan: {line}");
            }
        }
        if std::env::var("PROTO_WIPE").is_ok() {
            match storage_wipe(true) {
                Ok(said) => println!("STORAGE wipe ok: {said}"),
                Err(why) => {
                    println!("STORAGE wipe refused: {why}");
                    storage_failed = Some(format!("wipe: {why}"));
                }
            }
        }
        if std::env::var("PROTO_CLEAR").is_ok() {
            match storage_clear(true) {
                Ok(said) => println!("STORAGE clear ok: {said}"),
                Err(why) => {
                    println!("STORAGE clear refused: {why}");
                    storage_failed = Some(format!("clear: {why}"));
                }
            }
        }
        if let Ok(dest) = std::env::var("PROTO_MOVE_TO") {
            match storage_move(std::path::Path::new(&dest)) {
                Ok(said) => println!("STORAGE move ok: {said}"),
                Err(why) => {
                    println!("STORAGE move failed: {why}");
                    storage_failed = Some(format!("move: {why}"));
                }
            }
            if let Some(pid) = engine_pid() {
                println!("STORAGE alive after: {}", pid_alive(pid));
            }
            println!("STORAGE pointer: {}", std::fs::read_to_string(pointer_path()).unwrap_or_default());
        }
        // The autostart row, in the state the engine is actually in. Printed as three
        // parts so an empty label cannot hide: the time part has to be empty when there is
        // no time, and the card does not draw it then.
        {
            let (state, words, when, _note, on) = load_automation();
            println!("AUTO on={on} state={state:?} words={words:?} when={when:?}");
        }
        // The stored pick, and whether it still resolves against the list the engine gave.
        match stored_pick() {
            None => println!("PICKSTORE none: automatic (no pick was ever written down)"),
            Some((provider, model, base, kind)) => {
                let rows: Vec<ModelRow> = fixed_model_rows().into_iter().chain(provider_models()).collect();
                match resolve_pick(&kind, &model, &rows) {
                    Some(label) => println!("PICKSTORE restored: kind={kind} provider={provider} model={model} base={base} label={label}"),
                    None => println!("PICKSTORE fallback: kind={kind} provider={provider} model={model} base={base} is not in the list -> automatic"),
                }
            }
        }
        // What each kind of pick sends, printed rather than asserted: automatic and
        // default must carry nothing, so nothing stale can ride behind them.
        for (k, p, m, b) in [("auto", "", "", ""), ("default", "", "", ""), ("keyless", "", "", ""),
                             ("local", "continuum-local", "qwen3-0.6b", ""),
                             ("named", "openai", "gpt-x", "https://api.example")] {
            match send_choice(k, p, m, b) {
                Some(v) => println!("CHOICE {k}: {v}"),
                None => println!("CHOICE {k}: (nothing - the engine decides)"),
            }
        }
        // The picker's rows, in the order the capsule shows them: automatic first,
        // then default, then the agreed models, the keyless chain, the provider models.
        for row in fixed_model_rows().into_iter().chain(provider_models()) {
            println!("PICK {} | {} | kind={} provider={}", row.label, row.sub, row.kind, row.provider);
        }
        // The card's line, for every state the engine can report, built from the engine's
        // own numbers rather than from its English note.
        for (name, v) in [
            ("preparing", serde_json::json!({"state":"preparing","display":"Qwen3 1.7B","progress":{"received":220200960,"total":1107296256}})),
            ("absent", serde_json::json!({"state":"absent","display":"Qwen3 1.7B","weights_bytes":1107296256,"weights_present":false})),
            ("stopped", serde_json::json!({"state":"stopped","display":"Qwen3 1.7B","weights_bytes":396361728,"weights_present":true})),
            ("ready", serde_json::json!({"state":"ready","display":"Qwen3 0.6B"})),
            ("failed", serde_json::json!({"state":"failed","display":"Qwen3 1.7B","error":"HTTP 404 from the mirror"})),
        ] {
            println!("LOCAL [{name}] {}", local_said(Some(&v)));
        }
        if let Some(why) = storage_failed {
            eprintln!("STORAGE FAILED: {why}");
            std::process::exit(1);
        }
        return Ok(());
    }
    // The voice path, driven from a file instead of the microphone: the same POST to the
    // same route, the same branches, asserted in the output. Everything except the
    // driver call is proven here, and the driver call is proven by a real press.
    #[cfg(feature = "frames")]
    if let Ok(path) = std::env::var("PROTO_VOICE_TEST") {
        let bytes = match std::fs::read(&path) {
            Ok(b) => b,
            Err(e) => {
                println!("VOICE error: cannot read {path}: {e}");
                std::process::exit(2);
            }
        };
        println!("VOICE wav: {} bytes from {}", bytes.len(), path);
        match transcribe_clip(&bytes, &voice_lang_effective()) {
            Ok(text) if text.is_empty() => println!("VOICE refuse: {}", voice_refusal(200, "")),
            Ok(text) => println!("VOICE text: {text}"),
            // Not a refusal, a failure to ask: the engine was not there. It is printed
            // differently so a check can tell "the voice path answered" from "nothing
            // was listening" - the second one passed a check for months.
            Err((0, e)) => println!("VOICE error: cannot reach the engine: {e}"),
            Err((code, msg)) => println!("VOICE refuse: {}", voice_refusal(code, &msg)),
        }
        return Ok(());
    }
    let ui = AppWindow::new()?;
    apply_prefs(&ui);
    // The picture he chose last time, if there is one. Nothing is drawn when there is not.
    if let Some(avatar) = saved_avatar() {
        ui.set_avatar(avatar);
    }
    // A background picture from a developer's own machine, kept for layout work. The path is
    // outside the product, and every build on another machine printed an error into the window's
    // log for a file that was never meant to ship - so it is only read when it is there.
    if std::path::Path::new("/tmp/bg-ref.png").exists() {
        if let Ok(img) = slint::Image::load_from_path(std::path::Path::new("/tmp/bg-ref.png")) {
            ui.set_bg(img);
        }
    }
    let rows: std::rc::Rc<slint::VecModel<Msg>> = std::rc::Rc::new(slint::VecModel::default());
    ui.set_messages(rows.clone().into());
    // The conversation as it was left. A chat that vanishes when the window closes is broken,
    // and every application he compares us against keeps its history. The file is read, never
    // rewritten: a line that will not parse is skipped and reported in the log, not the chat.
    let msg_id = std::sync::Arc::new(std::sync::atomic::AtomicU64::new(0));
    {
        let (saved, bad) = load_chat();
        for v in &saved {
            rows.push(msg_from_saved(v));
        }
        if !saved.is_empty() {
            println!("chat: {} message(s) restored from {}", saved.len(), chat_log_path().display());
        }
        if bad > 0 {
            eprintln!("chat: {bad} line(s) in {} could not be read and were skipped; the file is untouched",
                      chat_log_path().display());
        }
        let next = saved.iter().filter_map(|m| m.get("id").and_then(|x| x.as_u64())).max().unwrap_or(0) + 1;
        msg_id.store(next, std::sync::atomic::Ordering::Relaxed);
        // The opening: one line in his own words and three things this build can do now. The
        // program writes it, not a model - the same shape every time, no tokens spent on a
        // greeting, and no model introducing itself in its own words. It goes into the
        // conversation file, so the model that answers the first real message reads it and
        // knows which three offers are on the table.
        if saved.is_empty() {
            let id = msg_id.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
            let opening = opening_text(ui.get_lang().as_str() == "en");
            append_chat(&serde_json::json!({ "id": id, "mine": false, "text": opening, "opening": true }));
            rows.push(msg_from_saved(&serde_json::json!({ "id": id, "mine": false, "text": opening, "opening": true })));
        }
    }

    // The refusal note, driven from the environment. A press cannot reach the engine on a
    // platform with no recorder, so the one line that must never carry the engine's English
    // sentence is photographed through the same two functions the press calls - voice_refusal
    // and put_note - instead of a copy of them. Behind the frames feature like the other
    // hooks, so the release binary does not carry the name.
    #[cfg(feature = "frames")]
    if let Ok(which) = std::env::var("PROTO_VOICE_NOTE") {
        // The value picks the branch: "transport" is the code-0 failure, anything else the
        // engine's own refusal. Both go through voice_refusal and put_note, the same two
        // functions the press calls.
        let (code, msg) = if which == "transport" {
            (0, "connection reset by peer")
        } else {
            (503, "The whisper binary is not in this build: expected /opt/continuum/whisper/whisper-cli")
        };
        put_note(&ui, 0, voice_refusal(code, msg));
    }

    // ---- the history column ------------------------------------------------------------
    // Every conversation on disk, newest first, and the four things a person does to the
    // list: open one, start one, remove one (asked first), and search it. The column reads
    // the same files the chat writes, so what is on the list is what is on the disk.
    conv_ensure();
    {
        let files = std::rc::Rc::new(std::cell::RefCell::new(conv_scan()));
        let sel = std::rc::Rc::new(std::cell::RefCell::new(conv_current().unwrap_or_default()));
        let ask = std::rc::Rc::new(std::cell::RefCell::new(String::new()));
        let query = std::rc::Rc::new(std::cell::RefCell::new(String::new()));
        // One place that draws the list, so no handler can leave the column half updated.
        let draw: std::rc::Rc<dyn Fn(&AppWindow)> = {
            let files = files.clone();
            let sel = sel.clone();
            let ask = ask.clone();
            let query = query.clone();
            std::rc::Rc::new(move |ui: &AppWindow| {
                let en = ui.get_lang().as_str() == "en";
                let rows_ = conv_rows(&files.borrow(), &sel.borrow(), &ask.borrow(), &query.borrow(), en);
                // The number is what the list is showing, not how many files exist: a
                // filter that leaves one row under a header that says eight is the header
                // arguing with the list.
                let shown = rows_.iter().filter(|r| !r.head).count();
                ui.set_conv_count(format!("{shown}").into());
                ui.set_conv_sel(sel.borrow().clone().into());
                ui.set_convs(slint::ModelRc::new(slint::VecModel::from(rows_)));
            })
        };
        let ui_weak = ui.as_weak();
        draw(&ui);

        // Opening one: the transcript becomes that conversation's own messages, read from
        // its file through the same reader the single log used. The message numbers carry on
        // from the highest one in the file, so a new line cannot collide with a restored one.
        {
            let draw = draw.clone();
            let sel = sel.clone();
            let ask = ask.clone();
            let rows = rows.clone();
            let msg_id = msg_id.clone();
            let ui_weak = ui_weak.clone();
            ui.on_conv_pick(move |id: slint::SharedString| {
                let id = id.to_string();
                if id.is_empty() {
                    return;
                }
                conv_set_current(&id);
                *sel.borrow_mut() = id.clone();
                ask.borrow_mut().clear();
                let path = conversations_dir().join(format!("{id}.jsonl"));
                let (saved, bad) = load_chat_at(&path);
                if bad > 0 {
                    eprintln!("chat: {bad} line(s) in {} could not be read and were skipped; the file is untouched", path.display());
                }
                let next = saved.iter().filter_map(|m| m.get("id").and_then(|x| x.as_u64())).max().unwrap_or(0) + 1;
                msg_id.store(next, std::sync::atomic::Ordering::Relaxed);
                rows.set_vec(saved.iter().map(msg_from_saved).collect::<Vec<Msg>>());
                if let Some(ui) = ui_weak.upgrade() {
                    // A conversation opens where a person starts reading it: at the newest
                    // row. The offset is the transcript's own property now, so it is reset
                    // here rather than left where the last conversation was scrolled to.
                    ui.set_chat_follow(true);
                    ui.set_chat_scroll(0.0);
                    draw(&ui);
                }
            });
        }
        // A new conversation: a file with nothing in it but its name, which is what makes it
        // appear in the list before the first word is typed.
        {
            let draw = draw.clone();
            let sel = sel.clone();
            let files = files.clone();
            let rows = rows.clone();
            let msg_id = msg_id.clone();
            let ui_weak = ui_weak.clone();
            ui.on_conv_new(move || {
                let id = conv_new_id();
                let dir = conversations_dir();
                let _ = std::fs::create_dir_all(&dir);
                let line = serde_json::json!({"t": "title", "text": "محادثة جديدة"});
                let _ = std::fs::write(dir.join(format!("{id}.jsonl")), format!("{line}\n"));
                conv_set_current(&id);
                *sel.borrow_mut() = id;
                msg_id.store(1, std::sync::atomic::Ordering::Relaxed);
                rows.set_vec(Vec::new());
                *files.borrow_mut() = conv_scan();
                if let Some(ui) = ui_weak.upgrade() {
                    draw(&ui);
                }
            });
        }
        // Asking, and only asking: the row turns into the question and nothing is touched.
        {
            let draw = draw.clone();
            let ask = ask.clone();
            let ui_weak = ui_weak.clone();
            ui.on_conv_ask(move |id: slint::SharedString| {
                eprintln!("CONV ask pressed: {:?}", id.as_str());
                *ask.borrow_mut() = id.to_string();
                if let Some(ui) = ui_weak.upgrade() {
                    draw(&ui);
                }
            });
        }
        {
            let draw = draw.clone();
            let ask = ask.clone();
            let ui_weak = ui_weak.clone();
            ui.on_conv_cancel(move || {
                ask.borrow_mut().clear();
                if let Some(ui) = ui_weak.upgrade() {
                    draw(&ui);
                }
            });
        }
        // The answer to that question. Removing a conversation removes its file; the window
        // then opens the newest one left, or an empty page when there is none.
        {
            let draw = draw.clone();
            let sel = sel.clone();
            let ask = ask.clone();
            let files = files.clone();
            let rows = rows.clone();
            let msg_id = msg_id.clone();
            let ui_weak = ui_weak.clone();
            ui.on_conv_delete(move |id: slint::SharedString| {
                let id = id.to_string();
                if id.is_empty() {
                    return;
                }
                let path = conversations_dir().join(format!("{id}.jsonl"));
                if let Err(e) = std::fs::remove_file(&path) {
                    eprintln!("chat: could not remove {}: {e}", path.display());
                }
                ask.borrow_mut().clear();
                *files.borrow_mut() = conv_scan();
                let was = sel.borrow().clone() == id;
                if was {
                    match files.borrow().first() {
                        Some(first) => {
                            let next_id = first.id.clone();
                            conv_set_current(&next_id);
                            *sel.borrow_mut() = next_id.clone();
                            let (saved, _bad) =
                                load_chat_at(&conversations_dir().join(format!("{next_id}.jsonl")));
                            let next = saved.iter().filter_map(|m| m.get("id").and_then(|x| x.as_u64())).max().unwrap_or(0) + 1;
                            msg_id.store(next, std::sync::atomic::Ordering::Relaxed);
                            rows.set_vec(saved.iter().map(msg_from_saved).collect::<Vec<Msg>>());
                        }
                        None => {
                            sel.borrow_mut().clear();
                            rows.set_vec(Vec::new());
                        }
                    }
                }
                if let Some(ui) = ui_weak.upgrade() {
                    draw(&ui);
                }
            });
        }
        {
            let draw = draw.clone();
            let query = query.clone();
            let ui_weak = ui_weak.clone();
            ui.on_conv_filter(move |q: slint::SharedString| {
                *query.borrow_mut() = q.to_string();
                if let Some(ui) = ui_weak.upgrade() {
                    draw(&ui);
                }
            });
        }
        {
            let draw = draw.clone();
            let ui_weak = ui_weak.clone();
            ui.on_conv_toggle(move || {
                if let Some(ui) = ui_weak.upgrade() {
                    ui.set_conv_open(!ui.get_conv_open());
                    draw(&ui);
                }
            });
        }
        // Renaming: the row becomes a field, and what is typed is appended to the
        // conversation's file as a title line. The messages above it are untouched, and the
        // last title line wins, so a rename never rewrites a byte of the conversation.
        {
            let files = files.clone();
            let sel = sel.clone();
            let ui_weak = ui_weak.clone();
            ui.on_conv_rename_begin(move |id: slint::SharedString| {
                let id = id.to_string();
                let title = files
                    .borrow()
                    .iter()
                    .find(|f| f.id == id)
                    .map(|f| f.title.clone())
                    .unwrap_or_default();
                if let Some(ui) = ui_weak.upgrade() {
                    ui.set_conv_renaming(id.into());
                    ui.set_conv_rename_draft(title.into());
                }
            });
        }
        {
            let draw = draw.clone();
            let files = files.clone();
            let sel = sel.clone();
            let ui_weak = ui_weak.clone();
            ui.on_conv_rename_done(move |draft: slint::SharedString| {
                let name = draft.trim().to_string();
                let Some(ui) = ui_weak.upgrade() else { return };
                let id = ui.get_conv_renaming().to_string();
                if !id.is_empty() && !name.is_empty() {
                    let path = conversations_dir().join(format!("{id}.jsonl"));
                    let line = serde_json::json!({"t": "title", "text": name});
                    let mut add = String::new();
                    // A file that does not end in a newline would have its last message
                    // glued to this line, so the separator is checked rather than assumed.
                    if let Ok(raw) = std::fs::read_to_string(&path) {
                        if !raw.is_empty() && !raw.ends_with('\n') {
                            add.push('\n');
                        }
                    }
                    add.push_str(&line.to_string());
                    add.push('\n');
                    if let Err(e) = std::fs::OpenOptions::new().append(true).create(true).open(&path)
                        .and_then(|mut f| std::io::Write::write_all(&mut f, add.as_bytes()))
                    {
                        eprintln!("chat: could not rename {}: {e}", path.display());
                    }
                    *files.borrow_mut() = conv_scan();
                }
                ui.set_conv_renaming("".into());
                ui.set_conv_rename_draft("".into());
                draw(&ui);
            });
        }
        {
            let ui_weak = ui_weak.clone();
            ui.on_conv_rename_cancel(move || {
                if let Some(ui) = ui_weak.upgrade() {
                    ui.set_conv_renaming("".into());
                    ui.set_conv_rename_draft("".into());
                }
            });
        }
    }
    // The screenshot step can put a few real messages in the transcript, through the same
    // fill the send path uses, so a frame of an attachment is a frame of the row the app
    // really draws and not of a shape drawn for the picture. One line to stdout says the
    // fixture was used and what it carried.
    //
    // Behind the `frames` feature, which is off by default: the code below is not compiled
    // into a release build at all, so the shipped app cannot be made to inject messages by
    // setting a variable, whatever its value. The frame build asks for it by name.
    #[cfg(feature = "frames")]
    {
        if let Some((path, loaded)) = chat_fixture() {
            match loaded {
                Ok(v) => {
                    let n = seed_chat(&rows, &v);
                    println!("chat fixture: {n} message(s) from {path}");
                }
                Err(why) => println!("chat fixture: {path} could not be used: {why}"),
            }
        }
    }

    // The local model's controls, driven by name instead of by a mouse: a frame harness has
    // no reliable way to hit a 24px button, and a click that misses looks exactly like a
    // control that does nothing. One step every three seconds, in the order given.
    #[cfg(feature = "frames")]
    if let Ok(script) = std::env::var("PROTO_LOCAL_ACTION") {
        let ui_weak = ui.as_weak();
        std::thread::spawn(move || {
            for step in script.split(',') {
                let step = step.trim().to_string();
                if step.is_empty() {
                    continue;
                }
                std::thread::sleep(std::time::Duration::from_secs(3));
                let ui_weak = ui_weak.clone();
                let step_for_loop = step.clone();
                let _ = slint::invoke_from_event_loop(move || {
                    let Some(ui) = ui_weak.upgrade() else { return };
                    match step_for_loop.as_str() {
                        "select" => ui.invoke_local_pick("qwen3-1.7b-q4_k_m".into()),
                        "cancel" => ui.invoke_local_cancel(),
                        "delete" => ui.invoke_local_delete(),
                        other => eprintln!("PROTO_LOCAL_ACTION: unknown step {other}"),
                    }
                });
            }
        });
    }

    // The transcript's own order, printed rather than read off a frame: every row's index,
    // who it belongs to, and the first words of it. A frame can show a list out of order and
    // cannot say whether the data or the label is wrong; this can.
    #[cfg(feature = "frames")]
    if std::env::var("PROTO_ROWS_DUMP").is_ok() {
        let dump = {
            let rows = rows.clone();
            move |tag: &'static str| {
                println!("ROWS {tag} count={}", rows.row_count());
                for i in 0..rows.row_count() {
                    if let Some(m) = rows.row_data(i) {
                        let t: String = m.text.chars().take(28).collect();
                        println!("ROWS {tag} [{i}] mine={} {t}", m.mine);
                    }
                }
            }
        };
        let before = dump.clone();
        slint::Timer::single_shot(std::time::Duration::from_millis(2500), move || before("before"));
        let after = dump.clone();
        slint::Timer::single_shot(std::time::Duration::from_millis(9000), move || after("after"));
        // A row arriving on its own, with no press in front of it: the case an answer makes
        // when the person has scrolled up to read something and it lands anyway.
        if let Ok(text) = std::env::var("PROTO_APPEND_TEXT") {
            let at = std::env::var("PROTO_APPEND_MS").ok()
                .and_then(|v| v.trim().parse::<u64>().ok()).unwrap_or(4500);
            let rows_append = rows.clone();
            slint::Timer::single_shot(std::time::Duration::from_millis(at), move || {
                let pics: Vec<Pic> = Vec::new();
                rows_append.push(Msg {
                    opening: false,
                    mine: false, text: text.clone().into(), model: "stub/model".into(),
                    tokens: 0, note: "".into(), image: "".into(),
                    picture: slint::Image::default(), blocks: rows_of(&text),
                    pics: std::rc::Rc::new(slint::VecModel::from(pics)).into(),
                });
                println!("APPENDED a row at {at}ms: {text}");
            });
        }

        // The bar's numbers, printed on the same schedule as the rows: whether its condition
        // holds is a fact about two heights, not about two pixels.
        {
            let ui_bar = ui.as_weak();
            let say = move |tag: &'static str| {
                if let Some(ui) = ui_bar.upgrade() {
                    let content = ui.get_bar_content_h();
                    let boxh = ui.get_bar_box_h();
                    println!("BAR {tag} content={content:.1} box={boxh:.1} should_draw={}", content > boxh);
                }
            };
            let a = say.clone();
            slint::Timer::single_shot(std::time::Duration::from_millis(2600), move || a("before"));
            let b = say.clone();
            slint::Timer::single_shot(std::time::Duration::from_millis(4200), move || b("after"));
        }
        // A send without a mouse, so the insertion point is proved by the same call the
        // send button makes.
        if let Ok(text) = std::env::var("PROTO_SEND_TEXT") {
            let ui_send = ui.as_weak();
            let at = std::env::var("PROTO_SEND_MS").ok()
                .and_then(|v| v.trim().parse::<u64>().ok()).unwrap_or(3000);
            slint::Timer::single_shot(std::time::Duration::from_millis(at), move || {
                if let Some(ui) = ui_send.upgrade() { ui.invoke_send(text.clone().into()); }
            });
        }
    }

    // The menu: the two fixed entries, then every model the person's own providers
    // list. Nothing here is invented; an empty provider list leaves the two entries.
    {
        let rows_model: std::rc::Rc<slint::VecModel<ModelRow>> = std::rc::Rc::new(slint::VecModel::default());
        ui.set_model_rows(rows_model.clone().into());
        let rows = fixed_model_rows();
        // The provider list is an engine call: it loads on a thread of its own while
        // the two fixed entries are already on screen.
        rows_model.set_vec(rows);
        let ui_weak = ui.as_weak();
        off(ui_weak, provider_models, |ui, more| {
            // The chat and the arena offer what is ticked on the keys page. The keys page
            // itself never hides an unticked model, or there would be no way to tick it back.
            let more: Vec<ModelRow> = more.into_iter().filter(|r| r.ticked).collect();
            if let Some(vm) = ui.get_model_rows().as_any().downcast_ref::<slint::VecModel<ModelRow>>() {
                for row in more {
                    vm.push(row);
                }
                // A stored pick can outlive the thing it pointed at: a provider removed, a
                // tier renamed. Showing a row that is not in the list is the one outcome
                // worse than forgetting, so the pick falls back to automatic and says so
                // once, here, rather than silently.
                let kind = ui.get_chosen_kind().to_string();
                if kind != "auto" {
                    let model = ui.get_chosen_model().to_string();
                    let mut rows: Vec<ModelRow> = Vec::new();
                    for i in 0..vm.row_count() {
                        if let Some(row) = vm.row_data(i) {
                            rows.push(row);
                        }
                    }
                    match resolve_pick(&kind, &model, &rows) {
                        Some(label) => ui.set_chosen_label(label.into()),
                        None => {
                            eprintln!(
                                "PICK fallback: the stored pick ({kind}, model {model:?}) is not in the list; opening on automatic"
                            );
                            ui.set_chosen_label(tr("تلقائي", "Automatic").into());
                            ui.set_chosen_provider("".into());
                            ui.set_chosen_model("".into());
                            ui.set_chosen_base("".into());
                            ui.set_chosen_kind("auto".into());
                            save_pick("", "", "", "auto");
                        }
                    }
                }
            }
        });
    }
    {
        let ui_weak = ui.as_weak();
        ui.on_pick_model(move |label: slint::SharedString, provider: slint::SharedString,
                         model: slint::SharedString, base: slint::SharedString, kind: slint::SharedString| {
            if let Some(ui) = ui_weak.upgrade() {
                ui.set_chosen_label(label);
                // Written down before the values are handed to the window, so the row
                // identity is saved whole.
                save_pick(&provider, &model, &base, &kind);
                ui.set_chosen_provider(provider);
                ui.set_chosen_model(model);
                ui.set_chosen_base(base);
                ui.set_chosen_kind(kind);
            }
        });
    }

    // ---- the controls under a message, and the one under the whole conversation ----
    //
    // Copy takes the words as they are. Retry and edit work on the row's own position: the
    // question is the nearest of the person's messages at or above that row, and everything
    // from the question onward is removed before it is asked again. That is what makes the
    // answer replace the old one instead of piling a second one under it.
    let note_timer = std::rc::Rc::new(slint::Timer::default());
    // The last thing the note line said, so pressing it for the path can give it back.
    let last_note: std::rc::Rc<std::cell::RefCell<String>> =
        std::rc::Rc::new(std::cell::RefCell::new(String::new()));

    // Pressing the line that names the exported file puts its whole path on the clipboard,
    // then gives the sentence back: the path is what a person pastes into a mail or a file
    // dialog, and the sentence is what tells them what happened.
    {
        let ui_weak = ui.as_weak();
        let note_timer = note_timer.clone();
        let last_note = last_note.clone();
        ui.on_copy_path(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            let path = ui.get_export_path().to_string();
            if path.is_empty() {
                return;
            }
            let said = if clip::copy(&path) {
                trf("اتنسخ المسار الكامل".to_string(), "copied the full path".to_string())
            } else {
                trf("مش قادر أوصل للـ clipboard".to_string(), "could not reach the clipboard".to_string())
            };
            ui.set_copy_note(said.into());
            let ui_next = ui.as_weak();
            let last_note = last_note.clone();
            note_timer.start(slint::TimerMode::SingleShot, std::time::Duration::from_millis(1500), move || {
                if let Some(ui) = ui_next.upgrade() {
                    let back = last_note.borrow().clone();
                    ui.set_copy_note(back.into());
                }
            });
        });
    }

    {
        let ui_weak = ui.as_weak();
        let note_timer = note_timer.clone();
        ui.on_msg_copy(move |text: slint::SharedString| {
            // What was copied and how much of it, on the log: on a machine with no clipboard
            // the press has to leave a trace that it reached this handler with the right words.
            eprintln!("copy: {} char(s): {}", text.chars().count(),
                      text.chars().take(24).collect::<String>());
            let said = if clip::copy(&text.to_string()) {
                trf("اتنسخ".to_string(), "copied".to_string())
            } else {
                trf("مش قادر أوصل للـ clipboard".to_string(), "could not reach the clipboard".to_string())
            };
            if let Some(ui) = ui_weak.upgrade() {
                ui.set_copy_note(said.into());
            }
            let ui_next = ui_weak.clone();
            note_timer.start(slint::TimerMode::SingleShot, std::time::Duration::from_millis(1400), move || {
                if let Some(ui) = ui_next.upgrade() {
                    ui.set_copy_note("".into());
                }
            });
        });
    }
    {
        let ui_weak = ui.as_weak();
        let note_timer = note_timer.clone();
        // ---- the export: the conversation as one file, for when it has to leave the app ----
        //
        // One HTML file, opened by any browser with no Continuum on the machine: the words in
        // order, the pictures inline as base64 so nothing depends on a folder staying where it
        // was, then the line that counts them. A picture that cannot be read is named inside
        // the file, because a file that silently loses three images is worse than one that
        // says which three.
        {
            let ui_weak = ui.as_weak();
            let note_timer = note_timer.clone();
            ui.on_share_all(move || {
                let Some(ui) = ui_weak.upgrade() else { return };
                let rows = ui.get_messages();
                let Some(vm) = rows.as_any().downcast_ref::<slint::VecModel<Msg>>() else { return };
                let said = match export_conversation(&vm) {
                    Ok((path, n, miss)) => {
                        // The folder as a word, the file in full. U+2068/U+2069 isolate the
                        // Latin file name so it cannot reorder against the Arabic around it -
                        // without them the colon and the name swap places when the line is read.
                        let folder = if path.parent().map(|d| d.ends_with("Documents")).unwrap_or(false) {
                            trf("المستندات".to_string(), "Documents".to_string())
                        } else {
                            trf("مجلد الملفات المؤقتة".to_string(), "the temporary folder".to_string())
                        };
                        let name = path.file_name().map(|f| f.to_string_lossy().to_string()).unwrap_or_default();
                        ui.set_export_path(path.to_string_lossy().to_string().into());
                        if miss == 0 && n == 0 {
                            trf(format!("اتحفظت في {folder}: \u{2068}{name}\u{2069}"),
                                format!("saved in {folder}: \u{2068}{name}\u{2069}"))
                        } else if miss == 0 {
                            trf(format!("اتحفظت في {folder} ({n} صورة): \u{2068}{name}\u{2069}"),
                                format!("saved in {folder} ({n} images): \u{2068}{name}\u{2069}"))
                        } else {
                            trf(format!("اتحفظت في {folder} · {miss} من {n} صورة ناقصة: \u{2068}{name}\u{2069}"),
                                format!("saved in {folder} · {miss} of {n} images missing: \u{2068}{name}\u{2069}"))
                        }
                    }
                    Err(_) => trf("مش قادر أكتب الملف.".to_string(), "could not write the file.".to_string()),
                };
                *last_note.borrow_mut() = said.clone();
                ui.set_copy_note(said.into());
                let ui_next = ui.as_weak();
                note_timer.start(slint::TimerMode::SingleShot, std::time::Duration::from_millis(2600), move || {
                    if let Some(ui) = ui_next.upgrade() {
                        ui.set_copy_note("".into());
                    }
                });
            });
        }

        ui.on_copy_all(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            let rows = ui.get_messages();
            let Some(vm) = rows.as_any().downcast_ref::<slint::VecModel<Msg>>() else { return };
            let mut out = String::new();
            for i in 0..vm.row_count() {
                let Some(r) = vm.row_data(i) else { continue };
                if !out.is_empty() {
                    out.push_str("\n\n");
                }
                out.push_str(&r.text);
            }
            let said = if out.is_empty() {
                trf("مفيش كلام في المحادثة.".to_string(), "the conversation is empty.".to_string())
            } else if clip::copy(&out) {
                trf(format!("اتنسخت المحادثة ({} رسالة)", vm.row_count()),
                    format!("copied the conversation ({} messages)", vm.row_count()))
            } else {
                trf("مش قادر أوصل للـ clipboard".to_string(), "could not reach the clipboard".to_string())
            };
            ui.set_copy_note(said.into());
            let ui_next = ui.as_weak();
            note_timer.start(slint::TimerMode::SingleShot, std::time::Duration::from_millis(1800), move || {
                if let Some(ui) = ui_next.upgrade() {
                    ui.set_copy_note("".into());
                }
            });
        });
    }
    // The question a row belongs to: the nearest of the person's messages at or above it.
    fn question_at(vm: &slint::VecModel<Msg>, seq: i32) -> Option<(i32, String)> {
        let n = vm.row_count() as i32;
        let start = seq.min(n - 1);
        for i in (0..=start).rev() {
            if let Some(r) = vm.row_data(i as usize) {
                if r.mine {
                    return Some((i, r.text.to_string()));
                }
            }
        }
        None
    }
    {
        let ui_weak = ui.as_weak();
        ui.on_msg_retry(move |seq: i32| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let rows = ui.get_messages();
            let Some(vm) = rows.as_any().downcast_ref::<slint::VecModel<Msg>>() else { return };
            let Some((at, question)) = question_at(vm, seq) else {
                ui.set_copy_note(trf("مفيش سؤال تحت الرسالة دي.".to_string(),
                                     "there is no question above this reply.".to_string()).into());
                return;
            };
            // Everything from the question onward goes: the question is asked again, so the
            // answer that follows it is the new one and not a second one under the old.
            while vm.row_count() as i32 > at {
                vm.remove((vm.row_count() - 1) as usize);
            }
            eprintln!("retry: asking again for row {}: {}", seq,
                      question.chars().take(24).collect::<String>());
            ui.set_copy_note(trf("بسأل تاني…".to_string(), "asking again…".to_string()).into());
            ui.invoke_send(question.into());
        });
    }
    {
        let ui_weak = ui.as_weak();
        ui.on_msg_edit(move |seq: i32| {
            let Some(ui) = ui_weak.upgrade() else { return };
            let rows = ui.get_messages();
            let Some(vm) = rows.as_any().downcast_ref::<slint::VecModel<Msg>>() else { return };
            let Some((at, question)) = question_at(vm, seq) else { return };
            while vm.row_count() as i32 > at {
                vm.remove((vm.row_count() - 1) as usize);
            }
            // The words go back into the field with the cursor's place, and the question is
            // gone from the transcript: pressing send writes it again, edited. Nothing is
            // sent until the person presses send.
            eprintln!("edit: {} char(s) back into the box: {}", question.chars().count(),
                      question.chars().take(24).collect::<String>());
            ui.set_draft(question.into());
            ui.set_copy_note(trf("عدّل كلامك واضغط إرسال.".to_string(),
                                 "edit the words, then press send.".to_string()).into());
        });
    }

    let (tx, rx) = mpsc::channel::<(String, String, u32, String, String, bool)>();
    let ui_weak = ui.as_weak();
    // The files waiting for the next message. They live on the UI thread; the dialog
    // and the network run off it, and come back through invoke_from_event_loop.
    let files: std::rc::Rc<std::cell::RefCell<Vec<Att>>> =
        std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
    let files_for_send = files.clone();
    let rows_for_send = rows.clone();
    let msg_id_send = msg_id.clone();
    let last_sent = std::sync::Arc::new(std::sync::atomic::AtomicU64::new(0));
    let last_sent_for_reply = last_sent.clone();
    ui.on_scrolled(move |d: f32| { eprintln!("scroll event: {d}"); });
    // The frames hook: the same scroll function the wheel calls, driven from Rust, so a
    // frame that moves proves the arithmetic without an input device in the way.
    #[cfg(feature = "frames")]
    if let Ok(v) = std::env::var("PROTO_SCROLL_DELTA") {
        if let Ok(d) = v.trim().parse::<f32>() {
            ui.invoke_scroll_by(d);
            eprintln!("scroll hook: delta {d} applied");
        }
    }
    ui.on_send(move |text: slint::SharedString| {
        let t = text.to_string();
        if t.trim().is_empty() {
            return;
        }
        let going: Vec<Att> = files_for_send.borrow_mut().drain(..).collect();
        // The files go into the message as well as to the engine. Before this, they were
        // sent and then forgotten: the model received the picture and the transcript drew
        // the words alone, which is why an attached photo looked like it never arrived.
        let pics = pics_of(&going);
        let id = msg_id_send.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        last_sent.store(id, std::sync::atomic::Ordering::Relaxed);
        append_chat(&serde_json::json!({
            "id": id, "mine": true, "text": redact(&t),
            "files": going.iter().map(|a| serde_json::json!({
                "name": redact(&a.name), "kind": a.kind, "path": redact(&a.path),
            })).collect::<Vec<_>>(),
        }));
        rows_for_send.push(Msg { mine: true, opening: false, text: t.clone().into(), model: "".into(), tokens: 0, note: "".into(),
                                 image: "".into(), picture: slint::Image::default(),
                                 blocks: rows_of(&t),
                                 pics: std::rc::Rc::new(slint::VecModel::from(pics)).into() });
        if let Some(ui) = ui_weak.upgrade() {
            // One line, in the answer's own place: the bottom of the screen keeps
            // its room for the other screens' notes.
            ui.set_pending(tr("ببعت للمحرّك…", "Sending to the engine…").into());
            // Sending is a request to see the newest row: a person who had scrolled up to
            // read something gets brought back to their own message, and the transcript's
            // follow rule does the moving when the row lands.
            ui.set_chat_follow(true);
        }
        if let Some(ui) = ui_weak.upgrade() {
            ui.set_chips(std::rc::Rc::new(slint::VecModel::from(Vec::<Chip>::new())).into());
            ui.set_attach_note("".into());
        }
        // Read on the UI thread, at the moment of the press.
        let chosen_for_send: Option<serde_json::Value> = {
            let (kind, provider, model, base) = match ui_weak.upgrade() {
                Some(ui) => (ui.get_chosen_kind().to_string(), ui.get_chosen_provider().to_string(),
                             ui.get_chosen_model().to_string(), ui.get_chosen_base().to_string()),
                None => (String::new(), String::new(), String::new(), String::new()),
            };
            send_choice(&kind, &provider, &model, &base)
        };
        let tx = tx.clone();
        let ui_for_status = ui_weak.clone();
        std::thread::spawn(move || {
            // No silent waiting: every provider the chain tries is named on the
            // status line while it is being tried, in the person's own language.
            let ui_for_cmd = ui_for_status.clone();
            let say = move |line: &str| {
                let line = line.to_string();
                let ui_weak = ui_for_status.clone();
                let _ = slint::invoke_from_event_loop(move || {
                    if let Some(ui) = ui_weak.upgrade() {
                        ui.set_pending(line.clone().into());
                    }
                });
            };
            // The picker's choice is the person's, and it goes with the message. It used
            // to be read into properties and then dropped: every message went out on the
            // engine's automatic choice no matter what the capsule said.
            // The window's half of the command channel. The frame carries an action name and
            // its arguments; `apply_ui_command` decides what each name may do, and every value
            // it acts on comes from a list written there rather than from the frame.
            let on_ui = move |frame: &serde_json::Value| {
                let action = frame.get("action").and_then(|x| x.as_str()).unwrap_or("").to_string();
                if action.is_empty() {
                    return;
                }
                let args = frame.get("args").cloned().unwrap_or(serde_json::Value::Null);
                let ui_weak = ui_for_cmd.clone();
                let _ = slint::invoke_from_event_loop(move || {
                    let Some(ui) = ui_weak.upgrade() else { return };
                    apply_ui_command(&ui, &action, &args);
                });
            };
            let chosen = chosen_for_send.clone();
            let out = ask_engine_with(&t, chosen.as_ref(), &going, Some(&say), Some(&on_ui));
            let _ = tx.send(out);
        });
    });

    // One place a file is taken in, whatever brought it: the dialog or a drop. The rules
    // are the engine's, and a file that breaks one is refused here with the reason on
    // the line above the input, before anything is sent.
    let take_file = {
        let files = files.clone();
        move |ui_weak: slint::Weak<AppWindow>, path: String| {
            let mut note = String::new();
            {
                let mut held = files.borrow_mut();
                match att_of(&path) {
                    None => note = trf(format!("مش قادر أقرأ الملف: {path}"),
                                       format!("cannot read the file: {path}")),
                    Some(a) if held.iter().any(|x| x.path == a.path) =>
                        note = trf(format!("{} مرفق بالفعل", a.name), format!("{} is already attached", a.name)),
                    Some(_) if held.len() >= MAX_ATT =>
                        note = trf(format!("الحد {} ملف — شيل واحد الأول", MAX_ATT),
                                   format!("{} files is the limit — remove one first", MAX_ATT)),
                    Some(a) => {
                        let total: u64 = held.iter().map(|x| x.size).sum::<u64>() + a.size;
                        if total > MAX_ATT_BYTES {
                            note = trf(format!("المرفقات {} — الحد ٨ ميجا", human_size(total)),
                                       format!("attachments are {} — the limit is 8 MB", human_size(total)));
                        } else {
                            held.push(a);
                        }
                    }
                }
            }
            if let Some(ui) = ui_weak.upgrade() {
                let chips: Vec<Chip> = files.borrow_mut().iter().map(|a| Chip {
                    name: a.name.clone().into(),
                    size: human_size(a.size).into(),
                }).collect();
                ui.set_chips(std::rc::Rc::new(slint::VecModel::from(chips)).into());
                ui.set_attach_note(note.into());
            }
        }
    };

    // The dialog runs on its own thread - a blocking native dialog on the UI thread
    // would freeze the window it belongs to - and sends back only the path. The file is
    // taken here, on the thread that owns the list: the list is not Send, and it should
    // not be. A timer drains what arrived without blocking anything.
    let pick_timer = slint::Timer::default();
    {
        let ui_weak = ui.as_weak();
        let take_file = take_file.clone();
        let (path_tx, path_rx) = std::sync::mpsc::channel::<String>();
        ui.on_attach_pick(move || {
            let tx = path_tx.clone();
            std::thread::spawn(move || {
                let picked = rfd::FileDialog::new()
                    .set_title(tr("اختار ملف", "Choose a file"))
                    .pick_file()
                    .map(|p| p.to_string_lossy().to_string());
                if let Some(path) = picked {
                    let _ = tx.send(path);
                }
            });
        });
        // Slint 1.19's Timer::start takes the mode first: this one repeats until the
        // window closes, which is what a drain of arrived paths wants.
        pick_timer.start(slint::TimerMode::Repeated, std::time::Duration::from_millis(120), move || {
            while let Ok(path) = path_rx.try_recv() {
                take_file(ui_weak.clone(), path);
            }
        });
    }
    {
        // A file dropped on the window takes the same road. The payload is opaque in
        // Slint code, so it is read here, in Rust, where the paths are.
        let ui_weak = ui.as_weak();
        let take_file = take_file.clone();
        ui.on_drop_files(move |data: slint::DataTransfer| {
            if let Ok(paths) = data.file_paths() {
                for p in paths {
                    take_file(ui_weak.clone(), p.to_string_lossy().to_string());
                }
            }
        });
    }
    {
        let ui_weak = ui.as_weak();
        let files = files.clone();
        ui.on_chip_remove(move |index: i32| {
            {
                let mut held = files.borrow_mut();
                if index >= 0 && (index as usize) < held.len() {
                    held.remove(index as usize);
                }
            }
            if let Some(ui) = ui_weak.upgrade() {
                let chips: Vec<Chip> = files.borrow_mut().iter().map(|a| Chip {
                    name: a.name.clone().into(),
                    size: human_size(a.size).into(),
                }).collect();
                ui.set_chips(std::rc::Rc::new(slint::VecModel::from(chips)).into());
                ui.set_attach_note("".into());
            }
        });
    }

    // the worker's answer lands on the UI thread; nothing touches the model off it
    let ui_weak = ui.as_weak();
    let msg_id_reply = msg_id.clone();
    let last_sent_reply = last_sent_for_reply.clone();
    std::thread::spawn(move || {
        while let Ok((text, model, tokens, image, aside, failed)) = rx.recv() {
            let ui_weak = ui_weak.clone();
            let msg_id_reply = msg_id_reply.clone();
            let last_sent_reply = last_sent_reply.clone();
            let _ = slint::invoke_from_event_loop(move || {
                if let Some(ui) = ui_weak.upgrade() {
                    // A send that never reached the engine is not an answer. It goes on the
                    // note line above the input, where a failure belongs, and the transcript
                    // keeps what he typed and nothing dressed up as a reply.
                    if failed {
                        ui.set_attach_note(text.into());
                        ui.set_status("".into());
                        ui.set_pending("".into());
                        return;
                    }
                    let rows = ui.get_messages();
                    // A row with no words, no file and no note is not a message: it draws as
                    // an empty bubble, which is the grey bar with a dot in it that he sent
                    // photographs of. The engine should not emit one; until the source is
                    // traced, the transcript does not draw one either.
                    let blank = text.trim().is_empty() && image.is_empty() && aside.trim().is_empty();
                    if let Some(vm) = rows.as_any().downcast_ref::<slint::VecModel<Msg>>() {
                        if blank {
                            return;
                        }
                        let reply_id = msg_id_reply.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                        append_chat(&serde_json::json!({
                            "id": reply_id, "mine": false, "text": redact(&text),
                            "model": model, "tokens": tokens,
                        }));
                        vm.push(Msg {
                            opening: false,
                            mine: false,
                            text: text.clone().into(),
                            model: model.clone().into(),
                            tokens: tokens as i32,
                            image: image.clone().into(),
                            picture: if image.is_empty() {
                                slint::Image::default()
                            } else {
                                slint::Image::load_from_path(std::path::Path::new(&image))
                                    .unwrap_or_default()
                            },
                            blocks: rows_of(&text),
                            note: "".into(),
                            pics: std::rc::Rc::new(slint::VecModel::from(Vec::<Pic>::new())).into(),
                        });
                        // The turn as a file the Reports page can open: what was asked, what
                        // came back, which model and how many tokens. The page draws these four
                        // fields and nothing else, so nothing else is written.
                        let asked = question_of_message(
                            last_sent_reply.load(std::sync::atomic::Ordering::Relaxed));
                        report_write_turn(&asked, &text, &model, tokens);
                        // The line belongs under the person's own message: it is their
                        // file that was left out, and it has to stay with the words it
                        // came with rather than with the answer.
                        if !aside.is_empty() {
                            // The set-aside line rides on the message it belongs to, in the
                            // file as it does in memory, so scrolling back tomorrow still
                            // shows which file was refused and why.
                            append_chat(&serde_json::json!({
                                "id": last_sent_reply.load(std::sync::atomic::Ordering::Relaxed),
                                "note": redact(&aside),
                            }));
                            let count = vm.row_count();
                            for i in (0..count).rev() {
                                if let Some(mut row) = vm.row_data(i) {
                                    if row.mine {
                                        row.note = aside.clone().into();
                                        vm.set_row_data(i, row);
                                        break;
                                    }
                                }
                            }
                        }
                    }
                    ui.set_status("".into());
                    ui.set_pending("".into());
                }
            });
        }
    });

    // ---- the arena: every number on it comes from the engine ----
    let cards: std::rc::Rc<slint::VecModel<Card>> = std::rc::Rc::new(slint::VecModel::default());
    ui.set_cards(cards.clone().into());

    // The run id is shared with the threads that read and write it, so it is a mutex
    // rather than a cell.
    let run_id: std::sync::Arc<std::sync::Mutex<String>> =
        std::sync::Arc::new(std::sync::Mutex::new(String::new()));
    // Every card the last round produced, in the order the engine ran them, so the swap is
    // a view over a run that exists and not a second run: an answer already given is never
    // thrown away by looking at the other four.
    let all_cards: std::sync::Arc<std::sync::Mutex<Vec<Card>>> =
        std::sync::Arc::new(std::sync::Mutex::new(Vec::new()));
    let page: std::sync::Arc<std::sync::atomic::AtomicBool> =
        std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    // Which round this is. The next one starts from a different order, so a position in
    // the arena carries no signal about which model it is.
    let round: std::sync::Arc<std::sync::atomic::AtomicUsize> =
        std::sync::Arc::new(std::sync::atomic::AtomicUsize::new(0));
    // The engine has no permission recorded yet. The next press on the same control is the
    // permission, and it runs the question it was holding: no press on this page is inert.
    let need_permission: std::sync::Arc<std::sync::atomic::AtomicBool> =
        std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));

    {
        let ui_weak = ui.as_weak();
        let run_id = run_id.clone();
        let ui_weak_run = ui_weak.clone();
        let run_id_run = run_id.clone();
        let all_run = all_cards.clone();
        let page_run = page.clone();
        let round_run = round.clone();
        let need_run = need_permission.clone();
        // The judge's own field: the question goes to the judge alone and its answer comes
        // back in the judge's column, where it was asked.
        {
            let ui_weak = ui.as_weak();
            ui.on_judge_ask(move |q: slint::SharedString| {
                let question = q.to_string();
                if question.trim().is_empty() {
                    return;
                }
                if let Some(ui) = ui_weak.upgrade() {
                    ui.set_judge_answer(tr("بسأل الحكم…", "asking the judge…").into());
                }
                off(ui_weak.clone(), move || ask_judge(&question), move |ui, res| {
                    match res {
                        Ok(answer) if !answer.is_empty() => ui.set_judge_answer(answer.into()),
                        Ok(_) => ui.set_judge_answer(tr("الحكم مردّش بكلام.", "the judge answered with nothing").into()),
                        Err(why) => ui.set_judge_answer(trf(format!("مش قادر أسأل الحكم: {why}"),
                                                           format!("cannot ask the judge: {why}")).into()),
                    }
                });
            });
        }
        ui.on_arena_run(move |q: slint::SharedString| {
            let question = q.to_string();
            if question.trim().is_empty() {
                return;
            }
            start_round(ui_weak_run.clone(), run_id_run.clone(), all_run.clone(), page_run.clone(),
                        round_run.clone(), need_run.clone(), question);
        });
        // The picture beside his name: the system's own picker, the choice copied beside the
        // prefs so it persists, and the pill keeps what it drew before until he chooses.
        {
            let ui_weak = ui.as_weak();
            let waiting = std::rc::Rc::new(std::cell::Cell::new(false));
            let beat = std::rc::Rc::new(slint::Timer::default());
            let waiting_in = waiting.clone();
            let beat_in = beat.clone();
            let ui_in = ui_weak.clone();
            ui.on_head_pressed(move || {
            eprintln!("head: menu pressed");
        });
        ui.on_head_hit(move |x: i32| {
            eprintln!("head: click x={x}");
        });
        ui.on_head_bounds(move |x: i32, y: i32, w: i32, h: i32| {
            eprintln!("head: bounds x={x} y={y} w={w} h={h}");
        });
        ui.on_head_x(move |x: f32| {
            eprintln!("head: click x={:.0}", x);
        });
        eprintln!("head: callbacks registered");
        // A press that reaches the row is only half of it: each one says what it did, after it
        // did it, and says nothing when the state it set is not the state it wanted.
        {
            let ui_item = ui.as_weak();
            ui.on_head_item(move |i: i32| {
                eprintln!("head: click item={i}");
                let Some(ui) = ui_item.upgrade() else { return };
                // Before and after, both printed: a line that only reads back what this code
                // just wrote proves the setter, not the screen.
                match i {
                    0 => {
                        let before = ui.get_screen();
                        ui.set_screen(7);
                        let after = ui.get_screen();
                        eprintln!("head: item=control -> screen {before} -> {after}");
                    }
                    1 => {
                        let before = ui.get_chat_log_open();
                        ui.set_chat_log_open(true);
                        ui.invoke_logs_load();
                        let after = ui.get_chat_log_open();
                        eprintln!("head: item=engine -> chat-log-open {before} -> {after}");
                    }
                    2 => {
                        ui.invoke_attach_pick();
                        eprintln!("head: item=file -> file picker invoked");
                    }
                    3 => {
                        let before = ui.get_conv_open();
                        ui.set_conv_open(true);
                        let after = ui.get_conv_open();
                        eprintln!("head: item=chatlog -> conv-open {before} -> {after}");
                    }
                    _ => {}
                }
            });
            let ui_pill = ui.as_weak();
            ui.on_head_picked(move || {
                eprintln!("head: click pill");
                let Some(ui) = ui_pill.upgrade() else { return };
                let before = ui.get_pick_open();
                ui.set_pick_open(true);
                let after = ui.get_pick_open();
                eprintln!("head: pill -> pick-open {before} -> {after}");
            });
        }
        ui.on_avatar_tap(move || {
                // A second press inside 300 ms is a double press, and a double press is the
                // chooser. One press opens the picture. The timer is the whole state machine:
                // no dialog, no second window, and a press that always does something.
                if waiting_in.replace(true) {
                    beat_in.stop();
                    waiting_in.set(false);
                    // Through the weak handle: the strong one belongs to the window, and a
                    // closure that captured it would keep the window alive from inside it.
                    if let Some(ui) = ui_in.upgrade() {
                        ui.invoke_avatar_pick();
                    }
                    return;
                }
                let ui_weak = ui_in.clone();
                let waiting_out = waiting_in.clone();
                beat_in.start(slint::TimerMode::SingleShot, std::time::Duration::from_millis(300), move || {
                    waiting_out.set(false);
                    if let Some(ui) = ui_weak.upgrade() {
                        ui.set_avatar_open(true);
                    }
                });
            });
        }
        {
            let ui_weak = ui.as_weak();
            ui.on_avatar_pick(move || {
                let picked = rfd::FileDialog::new()
                    .set_title(tr("اختار صورة", "Choose a picture"))
                    .add_filter(tr("صور", "Pictures"), &["png", "jpg", "jpeg", "bmp", "gif", "webp"])
                    .pick_file()
                    .map(|p| p.to_string_lossy().to_string());
                let Some(chosen) = picked else { return };
                let Some(kept) = keep_avatar(&chosen) else { return };
                if let Ok(image) = slint::Image::load_from_path(std::path::Path::new(&kept)) {
                    if let Some(ui) = ui_weak.upgrade() {
                        ui.set_avatar(image);
                    }
                }
            });
        }
        // One model, one question: the card that was pressed answers it.
        {
            let ui_weak = ui.as_weak();
            let all = all_cards.clone();
            let page = page.clone();
            ui.on_arena_ask_one(move |index: i32, q: slint::SharedString| {
                let question = q.to_string();
                if question.trim().is_empty() {
                    if let Some(ui) = ui_weak.upgrade() {
                        ui.set_arena_status(trf("اكتب السؤال في الكبسولة الأول، وبعدها اضغط الكارت.".to_string(),
                                                "Write the question in the capsule first, then press the card.".to_string()).into());
                    }
                    return;
                }
                let second = page.load(std::sync::atomic::Ordering::Relaxed);
                let slot = card_slot(index, second);
                let name = match all.lock() {
                    Ok(held) => held.get(slot).map(|c| c.name.to_string()).unwrap_or_default(),
                    Err(_) => String::new(),
                };
                if name.is_empty() {
                    return;
                }
                let all = all.clone();
                let page = page.clone();
                off(ui_weak.clone(), move || ask_one(&question, &name), move |ui, res| {
                    match res {
                        Ok((output, error)) => {
                            if let Ok(mut held) = all.lock() {
                                if let Some(card) = held.get_mut(slot) {
                                    card.output = output.into();
                                    card.error = error.into();
                                    card.meta = tr("سؤال للموديل ده لوحده", "asked on its own").into();
                                }
                                let cards = held.clone();
                                push_page(ui, &cards, page.load(std::sync::atomic::Ordering::Relaxed));
                            }
                        }
                        Err(why) => {
                            ui.set_arena_status(trf(format!("مش قادر أسأل الموديل ده: {why}"),
                                                    format!("cannot ask that model: {why}")).into());
                        }
                    }
                });
            });
        }
        // The round's size, chosen on the page: the number on the pill is the number he picked,
        // two to eight, and it is the number the next round asks.
        {
            let ui_weak = ui.as_weak();
            ui.on_arena_pick_set(move |n: i32| {
                let n = n.clamp(2, 8);
                ARENA_PICK.store(n, std::sync::atomic::Ordering::Relaxed);
                if let Some(ui) = ui_weak.upgrade() {
                    ui.set_arena_pick(n);
                    ui.set_arena_count_text(digits(&format!("{n}")).into());
                }
            });
        }

        // The swap: a view over the run that already exists, so nothing given is lost.
        {
            let ui_weak = ui.as_weak();
            let all = all_cards.clone();
            let page = page.clone();
            ui.on_arena_swap(move || {
                let second = !page.load(std::sync::atomic::Ordering::Relaxed);
                page.store(second, std::sync::atomic::Ordering::Relaxed);
                let cards = all.lock().map(|g| g.clone()).unwrap_or_default();
                if let Some(ui) = ui_weak.upgrade() {
                    ui.set_arena_page_two(second);
                    push_page(&ui, &cards, second);
                }
            });
        }

    }

    {
        let ui_weak = ui.as_weak();
        ui.on_arena_grant(move |words: slint::SharedString| {
            let words = words.to_string();
            off(ui_weak.clone(), move || {
                let msg = match http("POST", "/v1/permissions/grant", Some(&serde_json::json!({ "words": words }))) {
                    Ok((200, _)) => tr("المحرّك سجّل الإذن بكلامك. اضغط شغّل الساحة.", "The engine recorded your permission. Press Run arena.").to_string(),
                    Ok((code, v)) => {
                        let why = v.as_ref().and_then(|x| x.get("error")).and_then(|e| e.get("message"))
                            .and_then(|x| x.as_str()).unwrap_or("");
                        if code == 403 {
                            tr("المحرّك محتاج الأول كلمة التشغيل التلقائي في المحادثة، وبعدها الجملة دي.", "The engine needs the auto-approval phrase in the chat first, then this sentence.").to_string()
                        } else if why.is_empty() {
                            trf(format!("المحرّك رفض ({code})"), format!("the engine refused ({code})"))
                        } else {
                            tr("المحرّك رفض الجملة دي، والسبب في التفاصيل", "The engine refused that sentence. The reason is in the details.").to_string()
                        }
                    }
                    Err(e) => { eprintln!("no connection: {e}"); trf("مفيش اتصال بالمحرّك.".to_string(), "No connection to the engine.".to_string()) },
                };
                let granted = msg.starts_with("المحرّك سجّل") || msg.starts_with("The engine recorded");
                (msg, granted)
            }, |ui, (msg, granted)| {
                ui.set_arena_status(page_digits(&msg).into());
                if granted {
                    ui.set_arena_granted(true);
                }
            });
        });
    }
    {
        let ui_weak = ui.as_weak();
        let run_id = run_id.clone();
        ui.on_arena_approve(move || {
            let id = run_id.lock().map(|g| g.clone()).unwrap_or_default();
            if id.is_empty() {
                return;
            }
            off(ui_weak.clone(), move || approve_run(&id), |ui, (_code, msg)| {
                ui.set_arena_status(page_digits(&msg).into());
            });
        });
    }

    // ---- the keys: states read from the engine, never guessed here ----
    let key_rows: std::rc::Rc<slint::VecModel<KeyRow>> = std::rc::Rc::new(slint::VecModel::default());
    ui.set_keys(key_rows.clone().into());
    let key_rows: std::rc::Rc<slint::VecModel<KeyRow>> = std::rc::Rc::new(slint::VecModel::default());
    ui.set_keys(key_rows.clone().into());
    // A test entry point, behind the `frames` feature: open the keys page on the saved tab, so
    // the view a person reaches with one click can be photographed without a mouse. Set before
    // the first load, because that load is what the tab filters.
    #[cfg(feature = "frames")]
    if std::env::var("PROTO_KEYS_SAVED").is_ok() {
        ui.set_keys_saved_only(true);
    }
    reload_keys(ui.as_weak());
    // A list to photograph without an engine: enough providers to overflow the page, so the
    // scroll can be driven and measured rather than assumed.
    #[cfg(feature = "frames")]
    // A frame of the log strip needs rows to draw and the engine is not running in the harness,
    // so the rows are planted here the way the keys rows are. Three, because three is what the
    // strip shows; a fourth is planted on purpose so "the last three" is a thing that can fail.
    if let Ok(n) = std::env::var("PROTO_LOG_ROWS") {
        let ui_weak = ui.as_weak();
        let count: usize = n.trim().parse().unwrap_or(4);
        let rows: Vec<LogRow> = (1..=count)
            .map(|i| LogRow {
                event: format!("step-{i}").into(),
                detail: match i % 4 {
                    1 => "read the drawing".into(),
                    2 => "recognise: 5 walls, 4 columns".into(),
                    3 => "verify: ok".into(),
                    _ => "journal written".into(),
                },
            })
            .collect();
        // Repeating rather than one shot: opening the strip asks the engine for the log, and
        // with no engine running the harness would draw the empty answer instead of its own
        // fixture. A frames-only timer that keeps the rows planted is what makes the frame a
        // frame of the strip rather than a frame of an empty panel.
        let planted = std::rc::Rc::new(slint::VecModel::from(rows));
        let keep = slint::Timer::default();
        keep.start(slint::TimerMode::Repeated, std::time::Duration::from_millis(700), move || {
            if let Some(ui) = ui_weak.upgrade() {
                ui.set_logs(planted.clone().into());
            }
        });
        std::mem::forget(keep);
    }
    // Real providers by their real ids, for a frame of the marks: the numbered fixture above
    // has no mark files behind it, so a frame of it says nothing about whether a provider's own
    // icon loads.
    if let Ok(list) = std::env::var("PROTO_KEYS_IDS") {
        let ui_weak = ui.as_weak();
        let ids: Vec<String> = list.split(',').map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect();
        let rows: Vec<KeyRow> = ids.iter().map(|id| {
            let image = provider_mark(id);
            KeyRow {
                id: id.clone().into(),
                label: id.clone().into(),
                state: "verified".into(),
                callable: true,
                detail: "".into(),
                light: 1,
                has_mark: image.is_some(),
                mark_image: image.unwrap_or_default(),
                site: format!("https://{id}.example/keys").into(),
                site_label: format!("{id}.example").into(),
                mark: id.chars().next().unwrap_or('P').to_uppercase().to_string().into(),
                tint: slint::Color::from_rgb_u8(120, 140, 170),
                fingerprint: "".into(),
                has_key: false,
                models_count: 3,
                models_listed: true,
            }
        }).collect();
        slint::Timer::single_shot(std::time::Duration::from_millis(1200), move || {
            if let Some(ui) = ui_weak.upgrade() {
                ui.set_keys(std::rc::Rc::new(slint::VecModel::from(rows)).into());
            }
        });
    }
    // Open one provider's popup from the environment, so the card can be photographed without
    // a press. This calls the same keys_pop callback the card's TouchArea calls, with the same
    // argument - it is a proof that the callback fills the popup, not a proof that the press
    // lands; the press is what a person's finger does and what the harness cannot fake.
    if let Ok(id) = std::env::var("PROTO_KEYS_POP") {
        // On a timer, not here: the callbacks are wired further down this function, and a call
        // made before its own handler exists reaches nothing - the first attempt printed
        // "pop false" for exactly that reason.
        let id = id.trim().to_string();
        if !id.is_empty() {
            let ui_weak = ui.as_weak();
            slint::Timer::single_shot(std::time::Duration::from_millis(2000), move || {
                // Seeded here, not at start-up: the engine's own load lands in between and
                // replaces the store with an empty list when no engine is listening, which is
                // why the first seeded run still opened on a row with no letter and no site.
                seed_key_store();
                if let Some(ui) = ui_weak.upgrade() {
                    ui.invoke_keys_pop(id.clone().into());
                    println!("PROTO_KEYS_POP {} -> pop {}, mark {}, letter {}, site {}",
                             id, ui.get_key_pop(),
                             ui.get_key_pop_mark().size().width,
                             ui.get_key_pop_mark_letter(), ui.get_key_pop_site());
                }
            });
        }
    }
    // A store with rows in it, for the harness: the six providers the picture shows are a
    // fixture in the list model, and the popup reads the store, so without this the popup of a
    // fixture provider opens on an empty row. PROTO_KEY_STORE=1 fills the store with the same
    // six ids, each with a site and a letter, which is what a real provider row carries.
    if let Ok(n) = std::env::var("PROTO_KEYS_ROWS") {
        // After the engine's own reload lands, or the empty answer replaces the fixture.
        let ui_seed = ui.as_weak();
        let _ = &ui_seed;
        if let Ok(n) = n.trim().parse::<usize>() {
            let rows: Vec<KeyRow> = (1..=n).map(|i| KeyRow {
                id: format!("provider-{i}").into(),
                label: format!("Provider {i}").into(),
                state: "verified".into(),
                callable: true,
                // The age words are the point of this fixture: the same two functions the real
                // rows use, against whatever key_checks.json the harness planted.
                detail: match last_check(&format!("provider-{i}")) {
                    Some(ts) => age_words(ts).into(),
                    None => "".into(),
                },
                light: 1,
                has_mark: false,
                mark_image: slint::Image::default(),
                site: "https://example.com/keys".into(),
                site_label: "example.com".into(),
                mark: "P".into(),
                tint: slint::Color::from_rgb_u8(120, 140, 170),
                fingerprint: "".into(),
                has_key: true,
                models_count: 3,
                models_listed: true,
            }).collect();
            let ui_weak = ui.as_weak();
            slint::Timer::single_shot(std::time::Duration::from_millis(2500), move || {
                if let Some(ui) = ui_weak.upgrade() {
                    ui.set_keys(std::rc::Rc::new(slint::VecModel::from(rows)).into());
                    println!("KEYS ROWS seeded");
                }
            });
        }
    }
    // A frame of the popup, which is where a key actually goes. The harness names a provider
    // and, optionally, a key to store first so the fingerprint and the delete control have
    // something to draw. The store it writes to is the harness's own: the workflow points
    // CONTINUUM_KEY_STORE_DIR at a temporary folder, so nothing of the build machine ships and
    // the fixture key is obviously not a real one.
    #[cfg(feature = "frames")]
    if let Ok(named) = std::env::var("PROTO_KEYS_POPUP") {
        let named = named.trim().to_string();
        if !named.is_empty() {
            if let Ok(key) = std::env::var("PROTO_KEYS_KEY") {
                let key = key.trim().to_string();
                if !key.is_empty() {
                    match http("POST", &format!("/v1/providers/{named}/key"),
                               Some(&serde_json::json!({ "key": key }))) {
                        Ok((200, _)) => println!("KEYS FIXTURE a key was stored for {named}"),
                        Ok((code, _)) => println!("KEYS FIXTURE the engine refused the fixture key ({code})"),
                        Err(e) => println!("KEYS FIXTURE no engine: {e}"),
                    }
                }
            }
            // A list to photograph without an engine: six models across every band, two of
            // them stating no size at all, so the unknown bucket and its count are on the frame
            // rather than in a promise.
            let seeded = std::env::var("PROTO_KEY_MODELS").is_ok();
            if seeded {
                let ui_seed = ui.as_weak();
                let pid = named.clone();
                slint::Timer::single_shot(std::time::Duration::from_millis(2700), move || {
                    if let Some(ui) = ui_seed.upgrade() {
                        let row = |label: &str, band: i32| ModelRow {
                            label: label.into(), sub: pid.clone().into(), provider: pid.clone().into(),
                            model: label.into(), base: "".into(), kind: "provider".into(),
                            axis: "param".into(), band, ticked: is_ticked(&pid, label),
                        };
                        // Six by default; PROTO_KEY_MODELS_FILL makes the list long enough to
                        // have to scroll, which is how the popup's own scrolling is measured.
                        let fill = std::env::var("PROTO_KEY_MODELS_FILL").ok()
                            .and_then(|v| v.trim().parse::<usize>().ok()).unwrap_or(0);
                        let mut seed = vec![row("gpt-4o", 4), row("gpt-4o-mini", 4),
                                        row("llama-3.1-70b", 2), row("mistral-7b-instruct", 0),
                                        row("gemma-2-27b", 1), row("claude-3-5-sonnet", 4)];
                        for k in 0..fill {
                            seed.push(row(&format!("filler-{k}-7b"), 0));
                        }
                        if let Ok(mut held) = model_store().lock() {
                            *held = seed;
                        }
                        // A tick written by the harness, so the file, the count and the list can
                        // be photographed without a mouse: the press itself is a separate proof
                        // and this does not stand in for it.
                        if let Ok(target) = std::env::var("PROTO_KEY_TICK") {
                            if let Some((prov, modl)) = target.split_once('|') {
                                set_ticked(prov, modl, false);
                                println!("KEYS TICK unticked {prov}|{modl}");
                                println!("KEYS TICK file: {}", std::fs::read_to_string(ticks_path()).unwrap_or_default());
                            }
                        }
                        refresh_key_models(&ui);
                        ui.set_key_models_status(
                            trf(format!("{} موديل من المزوّد", digits("6")), "6 models from the provider".to_string()).into());
                        println!("KEYS MODELS seeded");
                    }
                });
            }
            let ui_weak = ui.as_weak();
            // After the reload lands: the popup reads the store, so it has to open second.
            slint::Timer::single_shot(std::time::Duration::from_millis(2500), move || {
                if let Some(ui) = ui_weak.upgrade() {
                    ui.invoke_keys_pop(named.clone().into());
                    if !seeded {
                        ui.invoke_keys_models_load(named.clone().into());
                    }
                    println!("KEYS POPUP {named}");
                }
            });
        }
    }
    // The arena's permission row follows the engine's record, not the shell's memory:
    // an approval the engine already holds must not be asked for again on a page that
    // has it, and one it does not hold must not be assumed.
    {
        let ui_weak = ui.as_weak();
        off(ui_weak.clone(), || load_automation().4, |ui, on| { ui.set_arena_granted(on); });
    }
    // How many models this install has, beside the word الساحة, read from the engine's own
    // list on a thread of its own. An empty list leaves the count empty rather than a zero.
    {
        let ui_weak = ui.as_weak();
        off(ui_weak, || contestants(8).len(), |ui, n| {
            ui.set_arena_count_text(if n == 0 { String::new() } else { digits(&format!("{n}")) }.into());
        });
    }
    // The screenshot step can point the arena page at a recorded run. Off unless the
    // variable is set, so a real build cannot be affected, and the run it carries goes
    // through the same fill the live path uses, so the fixture cannot draw a shape the
    // engine never produces. One line to stdout says the fixture was used and what it
    // drew, because a frame of a page that silently failed to load would otherwise look
    // exactly like a frame of a page with nothing in it.
    #[cfg(feature = "frames")]
    if let Some((path, loaded)) = arena_fixture() {
        match loaded {
            Ok(run) => {
                let line = apply_arena(&ui, &run);
                // The count and the swap come from the same run the page was filled from,
                // so a frame of the fixture shows what a live round shows: the whole set,
                // the four in front, and the count beside the word.
                if let Some(vm) = ui.get_cards().as_any().downcast_ref::<slint::VecModel<Card>>() {
                    let drawn: Vec<Card> = (0..vm.row_count()).filter_map(|i| vm.row_data(i)).collect();
                    if let Ok(mut held) = all_cards.lock() {
                        *held = drawn.clone();
                    }
                    ui.set_arena_count_text(digits(&format!("{}", drawn.len())).into());
                    ui.set_arena_has_more(drawn.len() > 4);
                    push_page(&ui, &drawn, false);
                }
                let cards = ui.get_cards().row_count();
                let verdict = if ui.get_arena_can_approve() { "on" } else { "off" };
                println!("ARENA FIXTURE {path} cards={cards} verdict={verdict} count={}",
                         ui.get_arena_count_text());
                ui.set_arena_status(page_digits(&line).into());
                // A frame of the round after the swap, which is otherwise a press. Same
                // fixture, same fill, one step further on.
                if std::env::var("PROTO_ARENA_VIEW").map(|v| v.trim() == "swap").unwrap_or(false) {
                    ui.invoke_arena_swap();
                    println!("ARENA VIEW swap");
                }
            }
            Err(why) => {
                // A fixture that cannot be read is not a page with nothing on it: it is a
                // step about to photograph an empty page. The process says so on stderr and
                // exits non-zero, so the step fails at the load rather than at the frame.
                eprintln!("{why}");
                std::process::exit(2);
            }
        }
    }
    {
        let ui_weak = ui.as_weak();
        ui.on_keys_filter(move |needle: slint::SharedString| {
            if let Some(ui) = ui_weak.upgrade() {
                let shown = filter_keys(&needle.to_lowercase(), ui.get_keys_saved_only());
                ui.set_keys(std::rc::Rc::new(slint::VecModel::from(shown)).into());
            }
        });
    }
    {
        // The models a provider lists, read through the engine with the stored key. The
        // engine answers a failure as a failure: an empty list plus the reason, and the page
        // prints the reason rather than "there are no models".
        let ui_weak = ui.as_weak();
        ui.on_keys_models_load(move |id: slint::SharedString| {
            let id = id.to_string();
            if id.is_empty() {
                return;
            }
            off(ui_weak.clone(), move || {
                match http("GET", &format!("/v1/providers/{id}/models"), None) {
                    Ok((200, v)) => {
                        // Two rows whose rendered label is identical are one row to the person
                        // reading them, whatever the provider's bytes say. The engine dedupes
                        // too; this is the guard at the edge where the text is drawn.
                        let mut seen_labels: std::collections::HashSet<String> = std::collections::HashSet::new();
                        let models: Vec<ModelRow> = v.as_ref()
                            .and_then(|x| x.get("models")).and_then(|m| m.as_array())
                            .map(|rows| rows.iter().filter(|m| {
                                let label = m.get("id").and_then(|x| x.as_str()).unwrap_or("").trim().to_lowercase();
                                label.is_empty() || seen_labels.insert(label)
                            }).filter_map(|m| {
                                let name = m.get("id").and_then(|x| x.as_str()).unwrap_or("").to_string();
                                if name.is_empty() { return None; }
                                Some(ModelRow { label: name.clone().into(), sub: "".into(),
                                                provider: id.clone().into(), model: name.clone().into(),
                                                base: "".into(), kind: "provider".into(),
                                                axis: "param".into(), band: param_band(&name),
                                                ticked: is_ticked(&id, &name) })
                            }).collect())
                            .unwrap_or_default();
                        let error = v.as_ref().and_then(|x| x.get("error"))
                            .and_then(|x| x.as_str()).unwrap_or("").to_string();
                        let status = if !models.is_empty() {
                            trf(format!("{} موديل من المزوّد", digits(&format!("{}", models.len()))),
                                format!("{} models from the provider", models.len()))
                        } else if error == "no_key" {
                            trf("محتاج مفتاح للمزوّد ده الأول، وبعدها القايمة تتحمّل".to_string(),
                                "this provider needs a key first, and then its list loads".to_string())
                        } else if error == "no_api_base" {
                            trf("المزوّد مالوش عنوان نداء في الكتالوج".to_string(),
                                "this provider has no call address in the catalogue".to_string())
                        } else if error.is_empty() {
                            trf("المزوّد رد بقايمة فاضية".to_string(),
                                "the provider answered with an empty list".to_string())
                        } else {
                            trf(format!("المزوّد مردّش: {error}"), format!("the provider did not answer: {error}"))
                        };
                        (models, status)
                    }
                    Ok((code, _)) => (Vec::new(),
                        trf(format!("قايمة الموديلات مردّتش ({code})"), format!("the model list did not answer ({code})"))),
                    Err(e) => (Vec::new(), no_connection(&e)),
                }
            }, |ui, (models, status)| {
                if let Ok(mut held) = model_store().lock() {
                    *held = models;
                }
                refresh_key_models(&ui);
                ui.set_key_models_status(status.into());
            });
        });
    }
    {
        // Pressing a model row is what makes the app ask for that model: the same stored pick
        // the chat capsule writes, so the two places cannot disagree about what is chosen.
        let ui_weak = ui.as_weak();
        let ui_weak = ui.as_weak();
        ui.on_keys_band(move |band: i32| {
            if let Some(ui) = ui_weak.upgrade() {
                ui.set_key_band(band);
                refresh_key_models(&ui);
            }
        });
    }
    {
        ui.on_card_press(move |x: f32, y: f32| {
            // Only when the harness asks for it: a shipped build writes nothing.
            if std::env::var("PROTO_CARD_PRESS").is_ok() {
                let _ = std::fs::write("/tmp/card-press.txt", format!("{x},{y}\n"));
                println!("CARD PRESS at {x},{y}");
            }
        });
    }
    {
        // One model's tick. The store keeps what the provider said; the tick file keeps what
        // the person said, and the list is rebuilt from both so the row and the counts move
        // together.
        let ui_weak = ui.as_weak();
        ui.on_key_tick_model(move |provider: slint::SharedString, model: slint::SharedString, on: bool| {
            set_ticked(&provider, &model, on);
            if let Some(ui) = ui_weak.upgrade() {
                refresh_key_models(&ui);
            }
        });
    }
    {
        // The master control acts on the list that is on screen, not on every model the
        // provider ever listed: a filter is a way of working on a subset, and a master that
        // reached behind it would untick things the person cannot see.
        let ui_weak = ui.as_weak();
        ui.on_key_tick_all(move |on: bool| {
            let (needle, band) = match ui_weak.upgrade() {
                Some(ui) => (ui.get_key_model_filter().to_lowercase(), ui.get_key_band()),
                None => return,
            };
            for r in filter_models(&needle, band) {
                set_ticked(&r.provider, &r.model, on);
            }
            if let Some(ui) = ui_weak.upgrade() {
                refresh_key_models(&ui);
            }
        });
    }
    {
        let ui_weak = ui.as_weak();
        ui.on_key_pick_model(move |label: slint::SharedString, provider: slint::SharedString,
                             model: slint::SharedString, base: slint::SharedString| {
            if let Some(ui) = ui_weak.upgrade() {
                ui.set_chosen_label(label);
                save_pick(&provider, &model, &base, "provider");
                ui.set_chosen_provider(provider);
                ui.set_chosen_model(model);
                ui.set_chosen_base(base);
                ui.set_chosen_kind(slint::SharedString::from("provider"));
            }
        });
    }
    {
        let ui_weak = ui.as_weak();
        ui.on_keys_save(move |id: slint::SharedString, key: slint::SharedString| {
            let (id, key) = (id.to_string(), key.to_string());
            // A press that does nothing is worse than a refusal: he pressed Save on his install
            // and nothing happened, and there was no way to tell whether the key went anywhere.
            // Each of these says what is missing instead of returning in silence.
            if id.is_empty() {
                if let Some(ui) = ui_weak.upgrade() {
                    ui.set_key_status(trf(
                        "اختار مزوّد من القايمة الأول، وبعدها احفظ المفتاح.".to_string(),
                        "Choose a provider from the list first, then save the key.".to_string()).into());
                }
                return;
            }
            if key.trim().is_empty() {
                if let Some(ui) = ui_weak.upgrade() {
                    ui.set_key_status(trf(
                        "المفتاح فاضي. الصقه في الخانة وبعدها احفظ.".to_string(),
                        "The key is empty. Paste it into the field, then save.".to_string()).into());
                }
                return;
            }
            let ui_for_reload = ui_weak.clone();
            off(ui_weak.clone(), move || {
                match http("POST", &format!("/v1/providers/{id}/key"), Some(&serde_json::json!({ "key": key }))) {
                    Ok((200, v)) => {
                        let fp = v.as_ref().and_then(|x| x.get("fingerprint")).and_then(|x| x.as_str()).unwrap_or("");
                        trf(format!("اتخزن المفتاح · بصمة {fp}"), format!("key stored · fingerprint {fp}"))
                    }
                    Ok((code, _)) => trf(format!("المحرّك رفض تخزين المفتاح ({code})"), format!("the engine refused to store the key ({code})")),
                    Err(e) => {
                        eprintln!("key check, no connection: {e}");
                        trf("مفيش اتصال بالمحرّك.".to_string(), "No connection to the engine.".to_string())
                    }
                }
            }, move |ui, msg| {
                ui.set_key_status(msg.into());
                ui.set_key_draft("".into());
                reload_keys(ui_for_reload);
            });
        });
    }
    {
        let ui_weak = ui.as_weak();
        ui.on_keys_models_filter({
            let ui_weak = ui.as_weak();
            move |needle: slint::SharedString| {
                if let Some(ui) = ui_weak.upgrade() {
                    let _ = needle;
                    refresh_key_models(&ui);
                }
            }
        });
        // Pressing a row opens its popup. Everything the popup shows comes from the store the
        // engine filled, so the page never invents a provider's state or a fingerprint.
        ui.on_keys_pop({
            let ui_weak = ui.as_weak();
            move |id: slint::SharedString| {
                let id = id.to_string();
                let (name, site, fingerprint, has_key, state, detail) = match key_store().lock() {
                    Ok(store) => match store.iter().find(|r| r.id == id) {
                        Some(row) => (row.label.clone(), row.site.clone(), row.fingerprint.clone(),
                                      row.has_key, row.state.clone(), row.detail.clone()),
                        None => (id.clone(), String::new(), String::new(), false, String::new(), String::new()),
                    },
                    Err(_) => (id.clone(), String::new(), String::new(), false, String::new(), String::new()),
                };
                // The list card's own letter and tint, so the popup's tile is the same tile and
                // not a second design of it.
                let (letter, tint) = match key_store().lock() {
                    Ok(store) => match store.iter().find(|r| r.id == id) {
                        Some(row) => (row.mark.clone(), row.tint),
                        None => (String::new(), slint::Color::from_rgb_u8(0x8a, 0x93, 0xa3)),
                    },
                    Err(_) => (String::new(), slint::Color::from_rgb_u8(0x8a, 0x93, 0xa3)),
                };
                if let Some(ui) = ui_weak.upgrade() {
                    ui.set_key_sel(id.into());
                    ui.set_key_draft("".into());
                    ui.set_key_pop_mark_letter(letter.into());
                    ui.set_key_pop_tint(tint);
                    ui.set_key_pop_name(name.into());
                    ui.set_key_pop_site(site.into());
                    ui.set_key_pop_fingerprint(fingerprint.into());
                    ui.set_key_pop_has_key(has_key);
                    // The provider's own mark, for the head of the popup: the same file the
                    // row draws, attached here on the event loop because a Slint image is not
                    // Send and this closure runs there.
                    let mark = provider_mark(&ui.get_key_sel());
                    ui.set_key_pop_mark(mark.unwrap_or_default());
                    ui.set_key_model_filter("".into());
                    ui.set_key_pop_verified(matches!(state.as_str(), "verified" | "key_authenticated"));
                    ui.set_key_pop_state(state.into());
                    ui.set_key_pop_detail(detail.into());
                    ui.set_key_pop_confirm_del(false);
                    ui.set_key_status("".into());
                    ui.set_key_pop(true);
                }
            }
        });
        // Replace: select the row, clear the draft, and say what saving will do. The old key
        // stays in the store until the new one is saved, so a person who changes their mind
        // has changed nothing.
        ui.on_keys_replace({
            let ui_weak = ui.as_weak();
            move |id: slint::SharedString| {
                if let Some(ui) = ui_weak.upgrade() {
                    ui.set_key_sel(id);
                    ui.set_key_draft("".into());
                    ui.set_key_status(trf(
                        "الصق المفتاح الجديد تحت واحفظه. القديم بيفضل مكانه لحد ما تحفظ.".to_string(),
                        "Paste the new key below and save it. The stored one stays until you save.".to_string()).into());
                }
            }
        });
        // Delete: the store's own delete, through the engine, and the row says what happened.
        // It is not a soft hide - a key that is deleted is gone from the store, and the row
        // then offers to add one instead of pretending a key is still there.
        ui.on_keys_delete({
            let ui_weak = ui.as_weak();
            let ui_for_reload = ui_weak.clone();
            move |id: slint::SharedString| {
                let id = id.to_string();
                if id.is_empty() {
                    return;
                }
                // Cloned inside the closure, not captured by the outer move: this closure is
                // FnMut, so moving the Weak out of it on the first press is E0507, and a
                // second press would have had nothing left to move.
                let reload = ui_for_reload.clone();
                off(ui_weak.clone(), move || {
                    let line = match http("POST", &format!("/v1/providers/{id}/delete"), Some(&serde_json::json!({}))) {
                        Ok((200, v)) => {
                            let removed = v.as_ref().and_then(|x| x.get("deleted")).and_then(|x| x.as_bool()).unwrap_or(false);
                            if removed {
                                trf("اتحذف المفتاح من المخزن".to_string(), "the key was deleted from the store".to_string())
                            } else {
                                trf("المخزن مردّش بحذف: مفيش مفتاح متخزن للمزوّد ده".to_string(),
                                    "the store deleted nothing: there was no stored key for this provider".to_string())
                            }
                        }
                        Ok((code, _)) => trf(format!("المحرّك رفض الحذف ({code})"), format!("the engine refused the delete ({code})")),
                        Err(e) => trf(format!("مفيش اتصال بالمحرّك: {e}"), format!("no connection to the engine: {e}")),
                    };
                    line
                }, move |ui, line| {
                    ui.set_key_status(line.into());
                    if let Some(ui2) = reload.upgrade() {
                        ui2.invoke_keys_filter(ui2.get_key_filter());
                    }
                });
            }
        });
        ui.on_keys_check(move |id: slint::SharedString| {
            let id = id.to_string();
            let ui_for_reload = ui_weak.clone();
            off(ui_weak.clone(), move || {
                match http("POST", &format!("/v1/providers/{id}/check"), None) {
                    Ok((200, v)) => {
                        note_check(&id);
                        let ks = v.as_ref().and_then(|x| x.get("key_state"));
                        let st = ks.and_then(|x| x.get("state")).and_then(|x| x.as_str()).unwrap_or("");
                        // The provider's own words, when it wrote any, after the engine's state:
                        // "the provider said: Incorrect API key provided" is the line that
                        // tells a person what to fix, and it is not this window's sentence.
                        let words = ks.and_then(|x| x.get("last_message")).and_then(|x| x.as_str()).unwrap_or("");
                        if words.is_empty() {
                            trf(format!("نتيجة التحقق من المحرّك: {}", arabic_state(st)),
                                format!("the engine's check result: {}", arabic_state(st)))
                        } else {
                            trf(format!("{} — المزوّد قال: {}", arabic_state(st), words),
                                format!("{} — the provider said: {}", arabic_state(st), words))
                        }
                    }
                    Ok((code, _)) => trf(format!("التحقق مردّش ({code})"), format!("the check did not answer ({code})")),
                    Err(e) => no_connection(&e),
                }
            }, move |ui, msg| {
                ui.set_key_status(msg.into());
                reload_keys(ui_for_reload);
            });
        });
    }

    {
        let ui_weak = ui.as_weak();
        let log_rows: std::rc::Rc<slint::VecModel<LogRow>> = std::rc::Rc::new(slint::VecModel::default());
        ui.set_logs(log_rows.clone().into());
        // The old shell's keys, moved before anything else touches the store: a worker, because
        // it is a file read and three engine calls, and the page must open without waiting.
        {
            let ui_weak = ui.as_weak();
            std::thread::spawn(move || {
                if let Some(sentence) = migrate_legacy_keys() {
                    println!("LEGACY KEYS: {sentence}");
                    let ui_weak = ui_weak.clone();
                    let _ = slint::invoke_from_event_loop(move || {
                        if let Some(ui) = ui_weak.upgrade() {
                            ui.set_migrate_note(sentence.into());
                        }
                    });
                }
            });
        }
        // The log is read from the engine on a thread of its own: opening the page never
        // waits on the engine, and a slow engine shows an empty page for a moment instead
        // of a window that has stopped answering.
        ui.on_logs_load(move || {
            off(ui_weak.clone(), || load_log(300), |ui, (rows, status)| {
                if let Some(vm) = ui.get_logs().as_any().downcast_ref::<slint::VecModel<LogRow>>() {
                    // An engine that answers nothing does not empty the strip. The rows already
                    // read are the last thing that happened, and replacing them with nothing is
                    // what made the open panel a blank capsule with no explanation in it.
                    if !rows.is_empty() || vm.row_count() == 0 {
                        vm.set_vec(rows);
                    }
                }
                ui.set_log_status(status.into());
            });
        });
    }

    {
        // One control for the whole log: the text the page is holding, in one go.
        let ui_weak = ui.as_weak();
        ui.on_logs_copy(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            let mut out = String::new();
            if let Some(vm) = ui.get_logs().as_any().downcast_ref::<slint::VecModel<LogRow>>() {
                for i in 0..vm.row_count() {
                    if let Some(r) = vm.row_data(i) {
                        out.push_str(&format!("{}  {}\n", r.event, r.detail));
                    }
                }
            }
            let n = out.lines().count();
            let said = if out.is_empty() {
                trf("مفيش سطور تنسخ.".to_string(), "there is nothing to copy.".to_string())
            } else if clip::copy(&out) {
                trf(format!("اتنسخ {n} سطر"), format!("copied {n} lines"))
            } else {
                trf("مش قادر أوصل للـ clipboard".to_string(), "could not reach the clipboard".to_string())
            };
            ui.set_log_copied(said.into());
        });
    }

    {
        // Add to project: the file he picks is COPIED into the projects folder, not opened
        // there. The project has to keep working if the original is moved or deleted, so it
        // holds its own copy. An existing file of the same name is never replaced: this is a
        // copy, not an overwrite, and nothing here deletes anything without his word.
        let ui_weak = ui.as_weak();
        ui.on_project_add(move || {
            // The picker, or - behind the frames feature only - a path from the environment, so
            // the copy itself can be photographed and checked without a hand on the dialog.
            // The same function does the copying either way.
            let src = match std::env::var("PROTO_PROJECT_ADD") {
                Ok(p) if !p.trim().is_empty() => std::path::PathBuf::from(p),
                _ => match rfd::FileDialog::new().pick_file() {
                    Some(p) => p,
                    None => return,
                },
            };
            let dir = projects_dir();
            let _ = std::fs::create_dir_all(&dir);
            let name = src.file_name().map(|x| x.to_string_lossy().to_string()).unwrap_or_default();
            let dest = dir.join(&name);
            let said = if name.is_empty() {
                trf("مقدرتش أقرا اسم الملف.".to_string(), "the file has no name".to_string())
            } else if dest.exists() {
                // A copy, never an overwrite: nothing in this shell deletes his file, and a
                // second file of the same name would otherwise replace the first in silence.
                trf(format!("«{name}» موجود في المشروع بالفعل، ومحصلش استبدال. غيّر اسم الملف أو امسح القديم بنفسك."),
                    format!("{name} is already in the project. Nothing was replaced."))
            } else {
                match std::fs::copy(&src, &dest) {
                    Ok(_) => trf(format!("اتضاف «{name}» للمشروع."),
                                 format!("{name} was added to the project.")),
                    Err(e) => trf(format!("مقدرتش أضيف «{name}»: {e}"),
                                  format!("could not add {name}: {e}")),
                }
            };
            if let Some(ui) = ui_weak.upgrade() {
                ui.set_status(said.into());
                ui.invoke_workspace_load();
            }
        });
    }

    {
        // The workspace reads the projects folder. It is the local disk, not the engine,
        // so it is read here and shows exactly what the folder holds - including the
        // files that will not parse, which are rows with the reason.
        let ui_weak = ui.as_weak();
        ui.on_workspace_load(move || {
            let (rows, status) = workspace_rows();
            if let Some(ui) = ui_weak.upgrade() {
                let model: Vec<WRow> = rows.into_iter().map(|(name, size, note)| WRow {
                    name: name.into(),
                    size: size.into(),
                    note: note.into(),
                }).collect();
                ui.set_workspace_rows(std::rc::Rc::new(slint::VecModel::from(model)).into());
                ui.set_workspace_status(status.into());
            }
        });
    }

    {
        // The reports are the files this shell has already written, one per turn. The
        // list is the files; opening one shows what that file says.
        let ui_weak = ui.as_weak();
        let held: std::rc::Rc<std::cell::RefCell<Vec<(String, String, String, String)>>> =
            std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
        let held_for_load = held.clone();
        ui.on_reports_load(move || {
            let (rows, status) = reports_rows();
            *held_for_load.borrow_mut() = rows.clone();
            if let Some(ui) = ui_weak.upgrade() {
                let model: Vec<RRow> = rows.into_iter()
                    .map(|(title, when, _, _)| RRow { title: title.into(), when: when.into() })
                    .collect();
                ui.set_report_rows(std::rc::Rc::new(slint::VecModel::from(model)).into());
                ui.set_report_status(status.into());
                ui.set_report_title("".into());
                ui.set_report_question("".into());
                ui.set_report_answer("".into());
            }
        });
        let held_for_pick = held.clone();
        let ui_weak = ui.as_weak();
        ui.on_report_pick(move |i: i32| {
            if i < 0 {
                return;
            }
            let picked = held_for_pick.borrow_mut().get(i as usize).cloned();
            if let (Some((title, _when, question, answer)), Some(ui)) = (picked, ui_weak.upgrade()) {
                ui.set_report_title(title.into());
                ui.set_report_question(question.into());
                ui.set_report_answer(answer.into());
            }
        });
    }

    // The developer block's entrance. A Timer is stopped by its own drop, so it lives out
    // here and the handler below starts it; the clone is what the closure holds.
    let entrance = std::rc::Rc::new(slint::Timer::default());
    {
        // About: the version the payload carries, the updater's own answer, the links.
        let ui_weak = ui.as_weak();
        ui.on_about_load(move || {
            let v = about_version();
            // The publication date is the build's own, not the timestamp of the file that was
            // copied here: after an install those two are different days, and the row says
            // "تاريخ النشر". No stamp in the payload means no row.
            let built = about_published();
            let kernel = about_kernel();
            // Windows is a name, so it is capitalised where the stack is named.
            let os_name = match std::env::consts::OS {
                "windows" => "Windows",
                "linux" => "Linux",
                "macos" => "macOS",
                other => other,
            };
            let env_line = format!("{} {} · Slint · Python engine",
                                   os_name, std::env::consts::ARCH);
            if let Some(ui) = ui_weak.upgrade() {
                ui.set_about_has_built(!built.is_empty());
                ui.set_about_built(built.into());
                ui.set_about_has_kernel(!kernel.is_empty());
                ui.set_about_kernel(kernel.into());
                ui.set_about_env(env_line.into());
            }
            if let Some(ui) = ui_weak.upgrade() {
                ui.set_about_version(v.into());
                ui.set_about_note("".into());
                // The developer block arrives again on every visit: it is put back to its
                // starting state, then released one frame later so the animation has a change
                // to run. Without the gap Slint sees no transition and the card is simply
                // there, which is what the page did before.
                ui.set_about_in(false);
                let ui_next = ui.as_weak();
                entrance.start(
                    slint::TimerMode::SingleShot,
                    std::time::Duration::from_millis(60),
                    move || {
                        if let Some(ui) = ui_next.upgrade() {
                            ui.set_about_in(true);
                        }
                    },
                );
            }
        });
    }
    {
        let ui_weak = ui.as_weak();
        ui.on_about_update(move || {
            if let Some(ui) = ui_weak.upgrade() {
                ui.set_about_note(tr("بسأل المحدّث…", "Asking the updater…").into());
            }
            off(ui_weak.clone(), about_update, |ui, (_code, said)| {
                ui.set_about_note(said.into());
            });
        });
    }
    {
        ui.on_open_link(move |url: slint::SharedString| {
            open_link(&url.to_string());
        });
    }
    // The pill's meter. A Timer is stopped by its own drop, so it is declared here and
    // started in the block below: while a recording runs it reads the peak the capture
    // thread measured, and the pill draws it.
    let mic_meter = slint::Timer::default();
    // A press that is opening the device. Opening can take seconds on a Bluetooth headset or a
    // device another program is holding, and while it runs there is nothing to measure yet -
    // so the meter must not read "not recording" and turn the press's own state back off.
    let mic_opening = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    {
        let ui_weak = ui.as_weak();
        let opening = mic_opening.clone();
        mic_meter.start(slint::TimerMode::Repeated, std::time::Duration::from_millis(60), move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            if rec::recording() {
                ui.set_mic_on(true);
                ui.set_mic_level(rec::level());
            } else if ui.get_mic_on() && !opening.load(std::sync::atomic::Ordering::SeqCst) {
                ui.set_mic_on(false);
                ui.set_mic_level(0.0);
            }
        });
    }
    {
        // Pressing what was attached opens the file itself, with whatever the system
        // uses for it. The path is the one the file was read from, so a picture opens
        // at its real size rather than at the size of its thumbnail.
        ui.on_open_media(move |path: slint::SharedString| {
            open_link(&path.to_string());
        });
    }
    {
        // Voice. A press always answers with something: it starts recording, it stops and
        // transcribes, or it says in Arabic why it cannot. An inert control is the defect
        // this replaces, and a press that shows nothing while it records is the same defect
        // one step later: the pill takes the accent, its text says it is listening, and the
        // meter moves with his voice.
        //
        // Both halves run off the UI thread. The capture thread hands the clip back on a
        // channel, so a driver that never answers cannot freeze the window while he waits.
        let ui_weak = ui.as_weak();
        let ui_weak = ui.as_weak();
        // The chat's pill, the arena's capsule and the judge's field each press into their
        // own box and their own note line: one voice path, three places it can land.
        let chat_press = ui_weak.clone();
        let chat_opening = mic_opening.clone();
        ui.on_mic(move || voice_press(chat_press.clone(), chat_opening.clone(), 0));
        let arena_press = ui_weak.clone();
        let arena_opening = mic_opening.clone();
        ui.on_arena_mic(move || voice_press(arena_press.clone(), arena_opening.clone(), 1));
        let judge_press = ui_weak.clone();
        let judge_opening = mic_opening.clone();
        ui.on_judge_mic(move || voice_press(judge_press.clone(), judge_opening.clone(), 2));
    }
    {
        // The rail's search filters the nine rows as you type, in both languages; an empty
        // field shows all nine again. It hides nothing for good.
        let ui_weak = ui.as_weak();
        ui.on_rail_filter(move |q: slint::SharedString| {
            let q = q.to_string().trim().to_lowercase();
            let Some(ui) = ui_weak.upgrade() else { return };
            let all = ui.get_tabs();
            let mut out: Vec<Tab> = Vec::new();
            for i in 0..all.row_count() {
                if let Some(t) = all.row_data(i) {
                    let ar = t.ar.to_lowercase();
                    let en = t.en.to_lowercase();
                    if q.is_empty() || ar.contains(&q) || en.contains(&q) {
                        out.push(t);
                    }
                }
            }
            ui.set_shown_tabs(std::rc::Rc::new(slint::VecModel::from(out)).into());
        });
    }

    {
        let ui_weak = ui.as_weak();
        ui.on_settings_load(move || {
            off(ui_weak.clone(), load_automation, |ui, (state, words, when, note, on)| {
                ui.set_auto_on(on);
                ui.set_auto_state(state.into());
                ui.set_auto_words(words.into());
                ui.set_auto_when(when.into());
                ui.set_auto_note(note.into());
            });
        });
    }

    // A Start is in flight: the launcher has been spawned and the engine has not answered yet.
    // While this is true no second Start can fire, and a "not answering yet" probe must not turn
    // the line back to «المحرّك واقف», because that line invites the second press that would
    // spawn a second launcher.
    let starting: std::sync::Arc<std::sync::atomic::AtomicBool> =
        std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    {
        // The engine's state, asked of the engine rather than read off a process list - and asked
        // off the UI thread, because it is a network call and the window must not wait for it.
        // Has the engine ever answered a probe? A first failure and a later failure mean
        // different things: before the first answer the app knows nothing, and after it the
        // last answer is still the best fact there is.
        let known = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
        let ui_weak = ui.as_weak();
        let starting = starting.clone();
        let known = known.clone();
        ui.on_engine_refresh(move || {
            let starting = starting.clone();
            let known = known.clone();
            off(ui_weak.clone(),
                || http_with_timeout("GET", "/v1/health", None, 5),
                move |ui, answer| {
                    match answer {
                        Ok((200, _)) => {
                            known.store(true, std::sync::atomic::Ordering::Relaxed);
                            starting.store(false, std::sync::atomic::Ordering::Relaxed);
                            ui.set_engine_starting(false);
                            ui.set_engine_up(true);
                            ui.set_engine_state_line(tr("المحرّك شغّال", "the engine is running").into());
                        }
                        // Something answered and it was not the health route: that is a fact
                        // about the engine, not a failure to ask.
                        Ok((_code, _)) => {
                            known.store(true, std::sync::atomic::Ordering::Relaxed);
                            if starting.load(std::sync::atomic::Ordering::Relaxed) {
                                return;
                            }
                            ui.set_engine_starting(false);
                            ui.set_engine_up(false);
                            ui.set_engine_state_line(tr("المحرّك واقف", "the engine is stopped").into());
                        }
                        // No answer at all. That is the app failing to ask, and it is not
                        // evidence about the engine: a slow machine, a busy engine or a
                        // two-second ceiling all look exactly like this. Keeping the last
                        // known state is the only honest thing to draw; before there is one,
                        // the line says it could not ask instead of inventing "stopped".
                        Err(_) => {
                            if known.load(std::sync::atomic::Ordering::Relaxed) {
                                return;
                            }
                            if starting.load(std::sync::atomic::Ordering::Relaxed) {
                                return;
                            }
                            ui.set_engine_state_line(
                                tr("مش قادر أسأل المحرّك", "cannot ask the engine").into());
                        }
                    }
                });
        });
    }
    // The first look is taken as the window opens, before the first beat: a repeated timer fires
    // one interval in, and four seconds of «واقف» beside a running engine is a press that spawns
    // a second launcher.
    ui.invoke_engine_refresh();
    {
        // Nothing pressed is what tells the pill the truth. The launcher starts the engine a
        // second or two after the press, and an engine can die with nobody touching the app, so
        // the state is asked again on a light beat while the page that shows it is open, and not
        // at all while it is not. Four seconds, one probe per beat, on a thread of its own.
        let ui_weak = ui.as_weak();
        let beat = std::rc::Rc::new(slint::Timer::default());
        let beat_in = beat.clone();
        beat_in.start(slint::TimerMode::Repeated, std::time::Duration::from_secs(4), move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            // The page that shows the engine's state is the chat and Settings: the control
            // lives in Settings now, so the beat has to follow it there.
            let screen = ui.get_screen();
            if screen != 0 && screen != 7 {
                return;
            }
            ui.invoke_engine_refresh();
        });
        // The timer holds its own clone through this closure, so it lives as long as the window
        // does; forgetting the handle here is what keeps it from being dropped with the block.
        std::mem::forget(beat);
    }
    {
        // One press: stop a running engine, or start a stopped one through the launcher,
        // which is what owns the engine's start line.
        let ui_weak = ui.as_weak();
        let starting = starting.clone();
        ui.on_engine_toggle(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            // A second press while the launcher is starting is a second launcher. It does nothing.
            if starting.load(std::sync::atomic::Ordering::Relaxed) {
                return;
            }
            if ui.get_engine_up() {
                match engine_stop() {
                    Ok(pid) => {
                        ui.set_engine_starting(false);
                        ui.set_engine_up(false);
                        ui.set_engine_state_line(trf(format!("المحرّك وقف (العملية {pid})"),
                                                     format!("the engine stopped (process {pid})")).into());
                        // The pill says what the engine says, not what the press said: ask again.
                        ui.invoke_engine_refresh();
                    }
                    Err(why) => ui.set_engine_state_line(why.into()),
                }
                return;
            }
            // Continuum.bat, not Continuum.exe: the installer has never shipped a Continuum.exe,
            // so the pill's Start looked for a file that does not exist in any install and drew
            // «مفيش مشغّل جنب البرنامج» every time. Continuum.bat is what the shortcut runs and
            // what launcher.ps1 sits behind, so it is the same path a person's double-click takes.
            let launcher = std::env::current_exe().ok()
                .and_then(|e| e.parent().map(|p| p.to_path_buf()))
                .and_then(|p| p.parent().map(|p| p.to_path_buf()))
                .map(|p| p.join("Continuum.bat"));
            match launcher {
                Some(path) if path.exists() => {
                    // The pending state is set before the launcher exists, so nothing can spawn a
                    // second one - not a re-entrant press, not anything that runs between the two.
                    starting.store(true, std::sync::atomic::Ordering::Relaxed);
                    ui.set_engine_starting(true);
                    // A .bat is not an executable: CreateProcess cannot start one, so it goes
                    // through cmd. Everything else is spawned directly.
                    let mut command = if path.extension()
                        .map(|e| e.eq_ignore_ascii_case("bat") || e.eq_ignore_ascii_case("cmd"))
                        .unwrap_or(false)
                    {
                        let mut c = std::process::Command::new("cmd");
                        c.arg("/C").arg(&path);
                        c
                    } else {
                        std::process::Command::new(&path)
                    };
                    match command.spawn() {
                        Ok(_) => {
                            ui.set_engine_state_line(tr("بيبدأ المحرّك…", "starting the engine…").into());
                            // The wait is bounded: a launcher that never brings an engine up must
                            // not leave the button dead for the life of the window.
                            let starting_wait = starting.clone();
                            let ui_weak = ui.as_weak();
                            slint::Timer::single_shot(std::time::Duration::from_secs(20), move || {
                                if starting_wait.load(std::sync::atomic::Ordering::Relaxed) {
                                    starting_wait.store(false, std::sync::atomic::Ordering::Relaxed);
                                    if let Some(ui) = ui_weak.upgrade() {
                                        ui.set_engine_starting(false);
                                    }
                                    if let Some(ui) = ui_weak.upgrade() {
                                        ui.invoke_engine_refresh();
                                    }
                                }
                            });
                            // The launcher needs a moment before the engine answers health, so the
                            // first look is taken just after it, and the beat keeps looking.
                            let ui_weak = ui.as_weak();
                            slint::Timer::single_shot(std::time::Duration::from_millis(1800), move || {
                                if let Some(ui) = ui_weak.upgrade() {
                                    ui.invoke_engine_refresh();
                                }
                            });
                        }
                        Err(e) => {
                            // Nothing was spawned, so nothing is pending: the button is a Start again.
                            starting.store(false, std::sync::atomic::Ordering::Relaxed);
                            ui.set_engine_starting(false);
                            ui.set_engine_state_line(trf(
                                format!("مقدرتش أبدأ المحرّك: {e}"),
                                format!("could not start the engine: {e}")).into());
                        }
                    }
                }
                _ => ui.set_engine_state_line(tr(
                    "مفيش مشغّل جنب البرنامج، فمقدرش أبدأ المحرّك من هنا.",
                    "there is no launcher beside the app, so the engine cannot be started from here.").into()),
            }
        });
    }

    // A press of the pill, through the callback the button calls, and the line the pill draws
    // afterwards. This is the proof that the launcher path works without the shortcut: the same
    // spawn, the same refresh, the same state line, and it exits non-zero if the engine never
    // reaches running.
    #[cfg(feature = "frames")]
    if std::env::var("PROTO_ENGINE_PRESS").is_ok() {
        ui.invoke_engine_toggle();
        let ui_weak = ui.as_weak();
        let ticks = std::rc::Rc::new(std::cell::Cell::new(0i32));
        // An Rc, because slint::Timer is not Clone - the same shape the beat above uses.
        let timer = std::rc::Rc::new(slint::Timer::default());
        let timer_in = timer.clone();
        timer_in.start(slint::TimerMode::Repeated, std::time::Duration::from_millis(500), move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            ticks.set(ticks.get() + 1);
            let line = ui.get_engine_state_line().to_string();
            println!("ENGINE PRESS {}: up={} starting={} line={line}",
                     ticks.get(), ui.get_engine_up(), ui.get_engine_starting());
            if ui.get_engine_up() {
                println!("ENGINE PRESS DONE: up=true line={line}");
                std::process::exit(0);
            }
            if ticks.get() >= 60 {
                println!("ENGINE PRESS DONE: up=false line={line}");
                std::process::exit(1);
            }
        });
        std::mem::forget(timer);
    }
    {
        // One stored value, written where the mic path reads it. The card shows what the file
        // says rather than what was pressed, so the two cannot disagree after a restart.
        let ui_weak = ui.as_weak();
        ui.on_voice_lang_pick(move |lang: slint::SharedString| {
            let lang = if lang.as_str() == "en" { "en" } else { "ar" };
            save_ui_key("voice_lang", lang);
            if let Some(ui) = ui_weak.upgrade() {
                ui.set_voice_lang(lang.into());
            }
        });
    }

    {
        // The list in full, on one press: what a wipe would remove before it runs, and what it
        // removed after. His words are "names exactly what it deletes", and a count is not a
        // name; this is where the names live without turning the status line into a wall.
        let ui_weak = ui.as_weak();
        ui.on_storage_wipe_list(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            let last = LAST_WIPE_RESULT.lock().ok().and_then(|g| g.clone());
            let text = match last {
                Some((removed, kept)) => {
                    let mut lines: Vec<String> = Vec::new();
                    lines.push(trf(format!("اللي آخر مسح كامل شاله ({}):", removed.len()),
                                    format!("what the last full wipe removed ({}):", removed.len())).to_string());
                    lines.extend(removed);
                    if !kept.is_empty() {
                        lines.push(trf(format!("وفضل ({}):", kept.len()),
                                       format!("left behind ({}):", kept.len())).to_string());
                        lines.extend(kept);
                    }
                    lines.join("\n")
                }
                None => {
                    let plan = wipe_plan();
                    let mut lines: Vec<String> = vec![
                        trf(format!("اللي المسح الكامل هيشيله دلوقتي ({}):", plan.len()),
                            format!("what a full wipe would remove now ({}):", plan.len())).to_string()];
                    lines.extend(plan);
                    lines.join("\n")
                }
            };
            ui.set_storage_status(text.into());
        });
    }

    {
        // The full wipe, in two presses: the first names every target and says plainly what
        // they are, the second removes them. It is the one control that takes the program, so
        // the list is spoken before anything is touched.
        let ui_weak = ui.as_weak();
        ui.on_storage_wipe(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            if !ui.get_wipe_armed() {
                let names: Vec<String> = wipe_targets().iter()
                    .map(|p| p.to_string_lossy().to_string()).collect();
                let model_note = engine_data_dir()
                    .and_then(|dir| local_model_note(&dir))
                    .unwrap_or_else(|| (String::new(), String::new()));
                ui.set_wipe_armed(true);
                ui.set_storage_status(trf(
                    format!("المسح الكامل بيشيل: {}. يعني ملفات البرنامج نفسه ومجلد البيانات معاهم. {}. الملف اللي شغّال دلوقتي مش هيتشال، لأن البرنامج مش بيقدر يمسح نفسه. مفيش رجوع. اضغط «أكّد المسح الكامل» لو ده اللي عايزه.",
                            if names.is_empty() { "—".to_string() } else { names.join(" و ") },
                            model_note.0),
                    format!("the full wipe removes: {}. That is the program's own files, and the data folder with them. {}. The file that is running now is not removed - a program cannot delete itself. There is no undo. Press \"Confirm full wipe\" if that is what you want.",
                            if names.is_empty() { "-".to_string() } else { names.join(" and ") },
                            model_note.1)).into());
                return;
            }
            ui.set_wipe_armed(false);
            ui.set_storage_status(tr("بيوقف المحرّك ويمسح ملفات البرنامج…",
                                     "stopping the engine and removing the program's files…").into());
            off(ui_weak.clone(), move || storage_wipe(true), |ui, res| {
                match res {
                    Ok(said) => ui.set_storage_status(said.into()),
                    Err(why) => ui.set_storage_status(why.into()),
                }
                ui.invoke_storage_load();
            });
        });
    }

    {
        // The folder, measured. Nothing here asks the engine anything: the path is the one
        // the shell already resolves for the Logs page, and the size and the inventory are
        // this process reading the disk.
        let ui_weak = ui.as_weak();
        ui.on_storage_load(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            match engine_data_dir() {
                Some(dir) => {
                    let (bytes, files, entries) = storage_scan(&dir);
                    ui.set_storage_path(dir.to_string_lossy().to_string().into());
                    ui.set_storage_size(trf(
                        format!("{} ملف · {}", files, human_bytes_ar(bytes)),
                        format!("{files} file(s) · {}", human_bytes(bytes))).into());
                    ui.set_storage_facts(entries.into());
                    ui.set_storage_status("".into());
                }
                None => {
                    ui.set_storage_path(tr("—", "—").into());
                    ui.set_storage_size(tr("المحرّك مش شغّال، ومش عارف مكان ملفاته على الجهاز ده.",
                                           "The engine is not running, and this machine does not say where its files are.").into());
                    ui.set_storage_facts("".into());
                    ui.set_storage_status("".into());
                }
            }
        });
    }
    {
        // Opening the folder is the shell's own file operation, and it is the one part of
        // this section that acts on the disk. A failure says so with the path, rather than
        // leaving a press that did nothing.
        let ui_weak = ui.as_weak();
        ui.on_storage_open(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            let Some(dir) = engine_data_dir() else { return };
            let opened = if cfg!(target_os = "windows") {
                std::process::Command::new("explorer").arg(&dir).spawn()
            } else if cfg!(target_os = "macos") {
                std::process::Command::new("open").arg(&dir).spawn()
            } else {
                std::process::Command::new("xdg-open").arg(&dir).spawn()
            };
            match opened {
                Ok(_) => ui.set_storage_status(trf(
                    format!("اتفتح المجلد: {}", dir.to_string_lossy()),
                    format!("opened the folder: {}", dir.to_string_lossy())).into()),
                Err(e) => ui.set_storage_status(trf(
                    format!("مقدرتش أفتح المجلد: {e}"),
                    format!("could not open the folder: {e}")).into()),
            }
        });
    }

    {
        // The move: pick a folder, then do the work off the UI thread, because stopping an
        // engine and verifying a folder takes seconds and a frozen window reads as a crash.
        // The section says what it is doing before it starts and what happened when it ends.
        let ui_weak = ui.as_weak();
        ui.on_storage_move(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            let Some(dir) = rfd::FileDialog::new()
                .set_title(tr("اختار مكان البيانات الجديد", "Choose the new data folder"))
                .pick_folder() else {
                ui.set_storage_status(tr("مفيش مجلد اتختار، فمفيش حاجة اتنقلت.",
                                         "no folder was chosen, so nothing was moved.").into());
                return;
            };
            ui.set_storage_status(tr("بيوقف المحرّك وينقل ويتأكد…", "stopping the engine, moving and verifying…").into());
            let dest = dir.clone();
            off(ui_weak.clone(), move || storage_move(&dest), |ui, res| {
                match res {
                    Ok(said) => ui.set_storage_status(said.into()),
                    Err(why) => ui.set_storage_status(why.into()),
                }
                // The section is re-read from the disk either way: after a move it must show
                // the folder the pointer now names, and after a failure it must still show the
                // one the app is really using.
                ui.invoke_storage_load();
            });
        });
    }
    {
        // The clear, in two presses. The first names exactly what will go - the settings, the
        // session, the key store, the logs, the update state and the cache - and changes the
        // label; the second stops the engine and removes those, and nothing else. A third state
        // is not needed: pressing anywhere else disarms it, because the arm is one intent.
        let ui_weak = ui.as_weak();
        ui.on_storage_clear(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            if !ui.get_clear_armed() {
                let dir = engine_data_dir().map(|d| d.to_string_lossy().to_string()).unwrap_or_default();
                ui.set_clear_armed(true);
                ui.set_storage_status(trf(
                    format!("هيمسح من {dir}: الإعدادات، والجلسة، ومخزن المفاتيح، والسجلات، وحالة التحديث، والكاش. وبيسيب: الموديلات، والمعرفة، وسجلات التشغيل، وسجل التتبع. مفيش رجوع بعد كده. اضغط «أكّد المسح» لو ده اللي عايزه."),
                    format!("this removes, from {dir}: the settings, the session, the key store, the logs, the update state and the cache. It keeps: the models, the knowledge store, the run journals and the audit trail. There is no undo. Press \"Confirm clear\" if that is what you want.")).into());
                return;
            }
            ui.set_clear_armed(false);
            ui.set_storage_status(tr("بيوقف المحرّك لو شغّال، وبعدها بيمسح بيانات الجلسة…",
                                     "stopping the engine if it is running, then clearing the session data…").into());
            off(ui_weak.clone(), move || storage_clear(true), |ui, res| {
                match res {
                    Ok(said) => ui.set_storage_status(said.into()),
                    Err(why) => ui.set_storage_status(why.into()),
                }
                ui.invoke_storage_load();
            });
        });
    }

    {
        let ui_weak = ui.as_weak();
        ui.on_terms_add(move |term: slint::SharedString| {
            let term = term.to_string();
            off(ui_weak.clone(), move || {
                let mut msg = String::new();
                let mut count = 0usize;
                if !term.trim().is_empty() {
                    match http("POST", "/v1/terms", Some(&serde_json::json!({ "term": term }))) {
                        Ok((200, v)) => {
                            count = v.as_ref().and_then(|x| x.get("terms")).and_then(|x| x.as_array()).map(|a| a.len()).unwrap_or(0);
                            msg = trf(format!("اتضاف «{term}» — بيمشي على كل الموديلات من الطلب الجاي"), format!("«{term}» added — it applies to every model from the next request"));
                        }
                        Ok((code, _)) => msg = trf(format!("المحرّك رفض الإضافة ({code})"), format!("the engine refused the addition ({code})")),
                        Err(e) => { eprintln!("no connection: {e}"); msg = trf("مفيش اتصال بالمحرّك.".to_string(), "No connection to the engine.".to_string()) },
                    }
                } else if let Ok((200, v)) = http("GET", "/v1/terms", None) {
                    count = v.as_ref().and_then(|x| x.get("terms")).and_then(|x| x.as_array()).map(|a| a.len()).unwrap_or(0);
                }
                (msg, count)
            }, |ui, (msg, count)| {
                if count > 0 {
                    ui.set_terms_count(trf(format!("{count} مصطلح · بيتطبق على كل موديل وعلى التفريغ الصوتي"), format!("{count} terms · applied to every model and to voice transcription")).into());
                }
                if !msg.is_empty() {
                    ui.set_term_status(msg.into());
                    ui.set_term_draft("".into());
                }
            });
        });
    }
    {
        let ui_weak = ui.as_weak();
        ui.on_local_load(move || {
            off(ui_weak.clone(), || (local_tiers(), local_model()), |ui, ((rows, note), (state, url))| {
                ui.set_tiers(std::rc::Rc::new(slint::VecModel::from(rows)).into());
                ui.set_local_busy(state == "preparing");
                ui.set_local_state(if note.is_empty() { state } else { note }.into());
                ui.set_local_url(url.into());
                ui.set_local_delete_armed(false);
                ui.set_local_on_disk(local_footprint().2);
            });
        });
    }
    {
        // Choosing a tier is the person's decision and the engine's record: this only
        // sends the id and shows what the engine says afterwards.
        let ui_weak = ui.as_weak();
        ui.on_local_pick(move |id: slint::SharedString| {
            // One start at a time. A second press while a download is in flight used to ask the
            // engine to prepare again; now it says so and touches nothing.
            if let Some(ui) = ui_weak.upgrade() {
                if ui.get_local_busy() {
                    ui.set_local_state(tr("في تحميل شغّال بالفعل — استنى يخلص أو اضغط «أوقف».",
                                          "a download is already running - let it finish, or press Stop").to_string().into());
                    return;
                }
            }
            let id = id.to_string();
            let ui_for_poll = ui_weak.clone();
            off(ui_weak.clone(), move || {
                let body = serde_json::json!({ "model": id });
                let mut chosen = String::new();
                let said = match http("POST", "/v1/local/select", Some(&body)) {
                    Ok((200, v)) => {
                        chosen = v.as_ref().and_then(|x| x.get("local"))
                            .and_then(|l| l.get("state")).and_then(|x| x.as_str())
                            .unwrap_or("").to_string();
                        tr("المستوى اتختار.", "Tier chosen.").to_string()
                    }
                    Ok((code, _)) => trf(format!("المحرّك رد ({code})"), format!("the engine answered ({code})")),
                    Err(error) => error,
                };
                let (rows, note) = local_tiers();
                let (state, line) = local_line();
                (chosen, said, rows, note, state, line)
            }, move |ui, (chosen, said, rows, note, state, line)| {
                ui.set_tiers(std::rc::Rc::new(slint::VecModel::from(rows)).into());
                ui.set_local_busy(state == "preparing");
                let shown = if !line.is_empty() { line } else if !note.is_empty() { note } else { said };
                ui.set_local_state(shown.into());
                // The weights are not on this machine: fetch them now, on his press, and
                // follow the job until the engine says it is over. The ten-minute cap this
                // used to carry went silent in the middle of a 1.05 GB download on a slow
                // line: the row looked dead while the file was still arriving. What ends the
                // wait now is the engine's own terminal state, or five minutes in which not
                // one byte moved - and it never stops while the counter is still climbing.
                if chosen == "absent" || chosen == "failed" || state == "absent" || state == "failed" {
                    ui.set_local_busy(true);
                    std::thread::spawn(move || {
                        let _ = http("POST", "/v1/local/prepare", None);
                        let mut last = 0u64;
                        let mut quiet = 0u32;
                        loop {
                            std::thread::sleep(std::time::Duration::from_secs(2));
                            let (state, received, _total, said) = local_now();
                            // No answer is not the same as "not downloading". One failed poll
                            // used to read as a finished job and end the follow while the file
                            // was still arriving; it now counts as a quiet tick instead, so a
                            // dead engine still ends the watch - after five minutes, not one.
                            let answered = !state.is_empty();
                            let (rows, note) = local_tiers();
                            let shown = if !said.is_empty() { said } else { note };
                            let busy = state == "preparing";
                            let keep_rows = !rows.is_empty();
                            let ui_weak = ui_for_poll.clone();
                            let posted = slint::invoke_from_event_loop(move || {
                                if let Some(ui) = ui_weak.upgrade() {
                                    // A poll that got no answer brings no rows back; blanking
                                    // the card for one tick is the same lie as ending the follow.
                                    if keep_rows {
                                        ui.set_tiers(std::rc::Rc::new(slint::VecModel::from(rows)).into());
                                    }
                                    ui.set_local_state(shown.into());
                                    // While a download is under way the row is busy whether or
                                    // not this poll was answered, or the stop control vanishes.
                                    ui.set_local_busy(if answered { busy } else { true });
                                }
                            });
                            if posted.is_err() {
                                break;   // the window is gone: nothing left to show it on
                            }
                            if answered && !busy {
                                break;   // stopped, ready, absent or failed: the job is over
                            }
                            if received > last {
                                last = received;
                                quiet = 0;
                            } else {
                                quiet += 1;
                                if quiet >= 150 {
                                    // Five minutes with no byte moved. Say it plainly and stop
                                    // pretending the row knows more than it does.
                                    let ui_weak = ui_for_poll.clone();
                                    let _ = slint::invoke_from_event_loop(move || {
                                        if let Some(ui) = ui_weak.upgrade() {
                                            // Five minutes of silence is the download stalling
                                            // only if the engine was answering. If it was not,
                                            // the row says that instead of blaming the line.
                                            let why = if answered {
                                                tr("التحميل واقف: مفيش بايت نزل من ٥ دقايق",
                                                   "the download has stalled: no bytes for 5 minutes")
                                            } else {
                                                tr("مفيش اتصال بالمحرّك من ٥ دقايق",
                                                   "no answer from the engine for 5 minutes")
                                            };
                                            ui.set_local_state(why.into());
                                            ui.set_local_busy(true);
                                        }
                                    });
                                    break;
                                }
                            }
                        }
                    });
                }
            });
        });
    }
    {
        // Stopping a download is the person's own act: one call, and the row shows what the
        // engine says afterwards - the partial file is gone and the tier is back to "not on
        // this machine", which is where it was before the press.
        let ui_weak = ui.as_weak();
        ui.on_local_cancel(move || {
            off(ui_weak.clone(), || {
                let said = match http("POST", "/v1/local/cancel", None) {
                    Ok((200, _)) => tr("اتلغى التحميل، والملف الناقص اتشال.", "Download stopped, and the partial file was removed."),
                    Ok((code, _)) => trf(format!("المحرّك رد ({code})"), format!("the engine answered ({code})")),
                    Err(error) => error,
                };
                let (rows, note) = local_tiers();
                let (state, _received, _total, line) = local_now();
                (said, rows, note, state, line)
            }, move |ui, (said, rows, note, state, line)| {
                ui.set_tiers(std::rc::Rc::new(slint::VecModel::from(rows)).into());
                let shown = if !said.is_empty() { said } else if !line.is_empty() { line } else { note };
                ui.set_local_state(shown.into());
                ui.set_local_busy(state == "preparing");
                // A cancel is the opposite of a delete: the engine is still there, minus the
                // partial file. The armed delete, if any, is no longer what the person meant.
                ui.set_local_delete_armed(false);
                ui.set_local_on_disk(local_footprint().2);
            });
        });
    }
    {
        // A downloaded update, read at launch and again after an apply returns. «بعدين» is
        // remembered for this session only, so the next start asks once more and a person is
        // never nagged twice in one sitting.
        let dismissed = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
        let ui_weak = ui.as_weak();
        let d1 = dismissed.clone();
        ui.on_update_load(move || {
            let d = d1.clone();
            off(ui_weak.clone(), move || update_waiting(), move |ui, waiting| {
                match waiting {
                    Some((version, size, failed)) => {
                        // The card's title already says an update is ready; this line names
                        // the version and nothing else, or the two lines say it twice.
                        ui.set_update_version(version.clone().into());
                        ui.set_update_line(update_sentence(&version, size, &failed).into());
                        ui.set_update_ready(true);
                        ui.set_update_open(!d.load(std::sync::atomic::Ordering::Relaxed));
                    }
                    None => {
                        ui.set_update_ready(false);
                        ui.set_update_open(false);
                    }
                }
            });
        });
        let ui_weak = ui.as_weak();
        let d2 = dismissed.clone();
        ui.on_update_later(move || {
            d2.store(true, std::sync::atomic::Ordering::Relaxed);
            if let Some(ui) = ui_weak.upgrade() {
                let before = ui.get_update_open();
                ui.set_update_open(false);
                eprintln!("update: later pressed - update-open {before} -> {}", ui.get_update_open());
            }
        });
        let ui_weak = ui.as_weak();
        ui.on_update_apply(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            eprintln!("update: now pressed -> update.ps1");
            ui.set_update_applying(true);
            let ui_weak = ui_weak.clone();
            off(ui_weak, || {
                let (code, said) = update_apply_now();
                (code, said, update_waiting())
            }, move |ui, (code, said, waiting)| {
                ui.set_update_applying(false);
                match waiting {
                    // Still waiting after an apply: the updater said why, and the file is
                    // still on disk. The line carries its own words rather than mine.
                    Some((version, size, failed)) => {
                        let why = if failed.is_empty() { said } else { failed };
                        ui.set_update_line(update_sentence(&version, size, &why).into());
                        ui.set_update_ready(true);
                        ui.set_update_open(true);
                    }
                    None => {
                        // ready is null now: the file was applied or there is nothing left to
                        // offer, and the prompt must not come back on the next launch either.
                        ui.set_update_ready(false);
                        ui.set_update_open(false);
                        ui.set_update_line(String::new().into());
                        ui.set_update_version(String::new().into());
                        if code != 0 {
                            println!("update apply: exit {code} {said}");
                        }
                    }
                }
            });
        });
    }
    ui.invoke_update_load();
    {
        // Deleting the local engine. The first press says what goes and how much disk comes
        // back, and touches nothing; the second is the confirmation, and the sentence after
        // it carries the bytes the engine says it actually unlinked.
        let ui_weak = ui.as_weak();
        ui.on_local_delete(move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            if !ui.get_local_delete_armed() {
                let (display, bytes, present) = local_footprint();
                let mib = bytes / (1 << 20);
                let line = if present || bytes > 0 {
                    trf(format!("هيتشال المحرّك المحلي ({display}): {} ميجا أوزان، ومعاها ملفات التشغيل. اضغط «أكّد المسح» تأكيد.",
                                digits(&mib.to_string())),
                        format!("this removes the local engine ({display}): {mib} MiB of weights, and the runtime files with them. Press \"Confirm delete\" to confirm."))
                } else {
                    trf("المحرّك المحلي مش على الجهاز، فمفيش حاجة تتمسح.".to_string(),
                        "the local engine is not on this machine, so there is nothing to delete.".to_string())
                };
                ui.set_local_delete_armed(true);
                ui.set_local_state(line.into());
                return;
            }
            ui.set_local_delete_armed(false);
            let ui_weak = ui_weak.clone();
            off(ui_weak, || {
                match http("POST", "/v1/local/delete", None) {
                    Ok((200, v)) => {
                        let bytes = v.as_ref().and_then(|x| x.get("local"))
                            .and_then(|l| l.get("deleted_bytes")).and_then(|x| x.as_u64()).unwrap_or(0);
                        let mib = bytes / (1 << 20);
                        let said = if bytes > 0 {
                            trf(format!("اتمسح المحرّك المحلي، ورجع {} ميجا على القرص.",
                                        digits(&mib.to_string())),
                                format!("the local engine is gone; {} MiB came back to the disk.", mib))
                        } else {
                            trf("مفيش حاجة تتمسح، المحرّك مش على الجهاز.".to_string(),
                                "nothing to delete; the local engine is not on this machine.".to_string())
                        };
                        (said, local_tiers().0, local_footprint().2)
                    }
                    Ok((code, _)) => (
                        trf(format!("المحرّك رد ({code})"), format!("the engine answered ({code})")),
                        local_tiers().0, local_footprint().2),
                    Err(error) => (error, local_tiers().0, local_footprint().2),
                }
            }, move |ui, (said, rows, present)| {
                ui.set_tiers(std::rc::Rc::new(slint::VecModel::from(rows)).into());
                ui.set_local_state(said.into());
                ui.set_local_on_disk(present);
                ui.set_local_busy(false);
            });
        });
    }
    {
        let ui_weak = ui.as_weak();
        ui.on_settings_revoke(move |words: slint::SharedString| {
            // The revoke sentence is the person's, not the grant sentence read backwards:
            // the engine refuses anything it does not recognise, so the screen says which
            // sentence it is about to send and sends exactly that.
            let mut w = words.to_string();
            if let Some(rest) = w.split_once(':') {
                w = rest.1.trim().to_string();
            }
            let sentence = if w.is_empty() { "اقفل الموافقة تلقائي".to_string() } else { "اقفل الموافقة تلقائي".to_string() };
            // Two closes, one control. Each one reports itself: the scope by the engine's
            // own sentence route, the automation setting by the settings surface, which is
            // the other surface the engine names as allowed to change it. Nothing here
            // puts a sentence in his mouth that he did not see.
            off(ui_weak.clone(), move || {
                let scope_line = match http("POST", "/v1/permissions/revoke", Some(&serde_json::json!({ "words": sentence }))) {
                    Ok((200, v)) => {
                        let removed = v.as_ref().and_then(|x| x.get("removed")).and_then(|x| x.as_bool()).unwrap_or(false);
                        if removed { trf(format!("اتسحب تصريح تشغيل الموديل · «{sentence}»"), format!("the model's run permission was withdrawn · «{sentence}»")) } else { tr("تصريح تشغيل الموديل كان مسحوب أصلًا", "the model's run permission was already withdrawn").to_string() }
                    }
                    Ok((code, _)) => trf(format!("المحرّك رفض سحب التصريح ({code})"), format!("the engine refused to withdraw the permission ({code})")),
                    Err(e) => no_connection(&e),
                };
                let auto_line = match http("POST", "/v1/settings/automation", Some(&serde_json::json!({ "automatic": false }))) {
                    Ok((200, _)) => tr("والتشغيل التلقائي اتقفل", "and auto-run is off").to_string(),
                    Ok((code, _)) => trf(format!("والتشغيل التلقائي المحرّك رفض يقفله ({code})"), format!("and the engine refused to turn auto-run off ({code})")),
                    Err(e) => { eprintln!("auto-run, no connection: {e}"); trf("التشغيل التلقائي: مفيش اتصال بالمحرّك.".to_string(), "Auto-run: no connection to the engine.".to_string()) },
                };
                (format!("{scope_line} · {auto_line}"), load_automation())
            }, |ui, (msg, (state, words, when, note, on))| {
                ui.set_auto_revoke_status(msg.into());
                ui.set_auto_on(on);
                ui.set_auto_state(state.into());
                ui.set_auto_words(words.into());
                ui.set_auto_when(when.into());
                ui.set_auto_note(note.into());
            });
        });
    }

    {
        // The direction takes effect at once, like the language, and is remembered in its
        // own key so the two can disagree on purpose.
        let ui_weak = ui.as_weak();
        ui.on_dir_pick(move |v: slint::SharedString| {
            let v = v.to_string();
            let dir = match v.as_str() {
                "rtl" => "rtl",
                "ltr" => "ltr",
                _ => "",
            };
            save_ui_key("ui_dir", dir);
            if let Some(ui) = ui_weak.upgrade() {
                ui.set_dir(dir.into());
            }
        });
    }
    {
        // The language takes effect at once and is remembered in this shell's own key.
        let ui_weak = ui.as_weak();
        ui.on_lang_pick(move |v: slint::SharedString| {
            let v = v.to_string();
            let lang = if v == "en" { "en" } else { "ar" };
            save_ui_lang(lang);
            LANG_EN.store(lang == "en", std::sync::atomic::Ordering::Relaxed);
            if let Some(ui) = ui_weak.upgrade() {
                ui.set_lang(lang.into());
            }
        });
    }
    // The light theme, for the picture and for any harness: one flag, and every role below
    // resolves to its light value. Only the pages that read roles follow it - that is the
    // point of the switch being one property rather than a second stylesheet.
    #[cfg(feature = "frames")]
    // A draft in the composer, for a frame: the send control only exists while there is
    // something to send, and a control nobody can photograph is a control nobody has checked.
    #[cfg(feature = "frames")]
    // Which About hero, for a frame: 0 restrained, 1 bolder.
    #[cfg(feature = "frames")]
    if let Ok(variant) = std::env::var("PROTO_ABOUT_VARIANT") {
        if let Ok(n) = variant.trim().parse::<i32>() {
            ui.set_about_variant(n);
        }
    }
    if let Ok(draft) = std::env::var("PROTO_DRAFT") {
        ui.set_draft(slint::SharedString::from(draft));
    }
    // The head's menu, open for a picture. It separates "the panel does not draw" from "the
    // press does not reach the button", which look identical in a frame taken after a click.
    if std::env::var("PROTO_HEAD").is_ok() {
        ui.set_head_menu(true);
    }
    if std::env::var("PROTO_LIGHT").is_ok() {
        ui.set_light(true);
        if std::env::var("PROTO_LIGHT_VEIL").is_ok() {
            ui.set_light_veil(true);
        }
    }
    // The update strip, open for a picture: the prompt only appears when the updater has a
    // real payload to offer, which a test box does not have. This puts the strip on screen
    // with a version and a sentence so its own drawing can be looked at. It is not in the
    // video and it does not fake a percentage: the shell has no progress number to show.
    if std::env::var("PROTO_UPDATE").is_ok() {
        // After the launch's own check, not before it: the check reads the payload, finds
        // nothing on a test box, and closes the prompt again. A timer puts the strip on
        // screen after that has happened, so the picture is of the strip and not of a race.
        let ui_shot = ui.as_weak();
        let shot = slint::Timer::default();
        shot.start(slint::TimerMode::Repeated, std::time::Duration::from_millis(2500), move || {
            if let Some(ui) = ui_shot.upgrade() {
                ui.set_update_version(slint::SharedString::from("v0.9.4 · 18.4 MB"));
                ui.set_update_line(slint::SharedString::from(
                    "جاهز للتنزيل. التنزيل بيبدأ لما تدوس تحدّث دلوقتي.".to_string()));
                ui.set_update_ready(true);
                ui.set_update_open(true);
            }
        });
        std::mem::forget(shot);
    }
    if std::env::var("PROTO_OPAQUE").is_ok() {
        ui.set_solid(true);
    }
    if std::env::var("PROTO_NO_OVERLAY").is_ok() {
        ui.set_overlay(false);
    }
    // The screen to open on, for the picture and for any harness: PROTO_SCREEN=7 opens the
    // Settings page, which is otherwise a page you can only reach with a mouse. The three
    // loads are exactly the ones the rail's own click runs, so the page is not photographed
    // empty and the picture shows the row as a person would find it.
    // A question put in the arena's field by the harness, because this environment takes no
    // keyboard at all: the text is preparation, and the press on the send arrow is still a
    // real press on the screen. Nothing here presses anything.
    #[cfg(feature = "frames")]
    if let Ok(draft) = std::env::var("PROTO_ARENA_DRAFT") {
        if !draft.is_empty() {
            ui.set_arena_draft(draft.into());
        }
    }
    // The round's size, chosen the way the popup chooses it - the same callback, so the pill
    // and the counter agree - because the harness cannot press a menu item and then the arrow
    // in one frame. Preparation only; the press that starts the round is still a real press.
    #[cfg(feature = "frames")]
    if let Ok(pick) = std::env::var("PROTO_ARENA_PICK") {
        if let Ok(n) = pick.trim().parse::<i32>() {
            ui.invoke_arena_pick_set(n.clamp(2, 8));
        }
    }
    // The command path, driven from outside: the same `apply_ui_command` the model's
    // `app.command` runs. Without it a frame can only photograph the tab press, so "the command
    // opens the same page as the press" would be a claim nobody looked at. Behind the frames
    // feature, like every other hook, so the released binary does not carry it.
    #[cfg(feature = "frames")]
    if let Ok(cmd) = std::env::var("PROTO_UI_COMMAND") {
        // A frame that needs two things done - open a drawing and then zoom it - says both,
        // in order, separated by a semicolon. Opening runs off the UI thread, so the command
        // after it waits for the page to have the drawing instead of acting on the last one.
        for piece in cmd.split(';') {
            let piece = piece.trim();
            if piece.is_empty() {
                continue;
            }
            let mut parts = piece.split_whitespace();
            let action = parts.next().unwrap_or("");
            let arg = parts.next().unwrap_or("");
            let args = match action {
                "screen" => serde_json::json!({ "screen": arg }),
                "core.open" => serde_json::json!({ "path": arg }),
                "core.zoom" => serde_json::json!({ "value": arg.parse::<f64>().unwrap_or(1.0) }),
                "core.mode" => serde_json::json!({ "solid": arg == "solid" }),
                _ => serde_json::json!({}),
            };
            if !action.is_empty() {
                apply_ui_command(&ui, action, &args);
                if action == "core.open" {
                    std::thread::sleep(std::time::Duration::from_secs(4));
                }
            }
        }
    }
    #[cfg(feature = "frames")]
    if let Ok(screen) = std::env::var("PROTO_SCREEN") {
        if let Ok(n) = screen.trim().parse::<i32>() {
            ui.set_screen(n);
            if n == 2 {
                ui.invoke_core_enter();
            }
            if n == 7 {
                ui.invoke_settings_load();
                ui.invoke_storage_load();
                ui.invoke_local_load();
                ui.invoke_terms_add(slint::SharedString::from(""));
            }
            if n == 8 {
                // About carries its own load, and the developer block only exists once that
                // load has run: a frame of this page taken without it would photograph an
                // empty page and look like a page with nothing on it.
                ui.invoke_about_load();
            }
        }
    }
    // The storage card, for the picture and for a harness: the wipe armed as if the first press
    // had happened, and the list it offers shown in full. PROTO_STORAGE_LIST builds the list
    // from what is on disk now; PROTO_STORAGE_LIST_FILE shows a list a run already produced,
    // which is the only way to photograph the result of a wipe without performing another one.
    #[cfg(feature = "frames")]
    if std::env::var("PROTO_WIPE_ARMED").is_ok() {
        ui.set_wipe_armed(true);
    }
    #[cfg(feature = "frames")]
    if let Ok(path) = std::env::var("PROTO_STORAGE_LIST_FILE") {
        if let Ok(text) = std::fs::read_to_string(&path) {
            ui.set_storage_status(text.into());
        }
    }
    #[cfg(feature = "frames")]
    if std::env::var("PROTO_STORAGE_LIST").is_ok() {
        let plan = wipe_plan();
        let mut lines: Vec<String> = vec![
            trf(format!("اللي المسح الكامل هيشيله دلوقتي ({}):", plan.len()),
                format!("what a full wipe would remove now ({}):", plan.len())).to_string()];
        lines.extend(plan);
        ui.set_storage_status(lines.join("\n").into());
    }
    // ---- النواة: the model page's own state, and everything it draws ----
    let core_state = std::sync::Arc::new(std::sync::Mutex::new(core::Core::default()));
    core_wire(&ui, core_state.clone());
    // The empty canvas says its own zeros, so a gate that opened nothing still gets a line and
    // an empty picture is never read as a missing one. A load that follows prints its own line
    // after it, and the last line is the one the gate reads.
    #[cfg(feature = "frames")]
    gate_counters(&lock_core(&core_state));
    // Both of these are test entry points: one loads a model from nowhere, the other chooses a
    // view. Behind the `frames` feature, which is off by default, so the app a person installs
    // carries neither and no environment variable can put a demo on their page.
    #[cfg(feature = "frames")]
    {
        if std::env::var("PROTO_CORE_DEMO").is_ok() {
            lock_core(&core_state).load_demo().ok();
        }
        // Which of the page's two views the picture is of. Both are otherwise reachable only with
        // a mouse, and the model has to be loaded before the view is set, so this sits after the
        // demo. Anything that is not a view this page has says so and leaves the plan in place.
        if let Ok(view) = std::env::var("PROTO_CORE_VIEW") {
            match view.trim() {
                "3d" | "solid" => ui.invoke_core_mode(true),
                "plan" | "2d" => ui.invoke_core_mode(false),
                other => eprintln!("core view: '{other}' is neither plan nor 3d; the page stays on the plan"),
            }
        }
        // Which of the page's two icon tabs the picture is of: the clock's history or the
        // profile's record. Both are otherwise reachable only with a mouse, and both are
        // inside the page rather than beside it.
        if let Ok(tab) = std::env::var("PROTO_CORE_TAB") {
            match tab.trim() {
                "clock" => ui.invoke_core_flag(slint::SharedString::from("clock")),
                "profile" => ui.invoke_core_flag(slint::SharedString::from("profile")),
                other => eprintln!("core tab: '{other}' is neither clock nor profile; the page stays as it is"),
            }
        }
        // The details layer is off by default, because detail is hidden until it is
        // asked for: stairs, beams, the raft, the dimensions table. A frame that has to
        // show the layer opens with it on.
        // The details layer is not set here: every load resets it (Core::load_value sets
        // details = false), so a flag set before the open is cleared by the open itself. The
        // PROTO_CORE_PATH branch below sets it after the drawing is in.
    }
    // A frame that has to photograph a reader's own answer, without an engine running: the
    // file the engine would have sent, read from a path and handed to the same loader. Behind
    // the frames feature, like the other test entry points, so the shipped app carries none
    // of it and no variable can put a file on a person's page.
    #[cfg(feature = "frames")]
    if let Ok(path) = std::env::var("PROTO_CORE_JSON") {
        let ui_weak = ui.as_weak();
        let st = core_state.clone();
        slint::Timer::single_shot(std::time::Duration::from_millis(300), move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            let text = std::fs::read_to_string(&path).unwrap_or_default();
            let v: serde_json::Value =
                serde_json::from_str(&text).unwrap_or(serde_json::Value::Null);
            let mut c = lock_core(&st);
            match c.load_file(&v) {
                Ok(()) => {
                    if std::env::var("PROTO_CORE_COUNT").is_ok() {
                        let r7 = c.sheet.iter().filter(|s| s.rank == 7).count();
                        let r8 = c.sheet.iter().filter(|s| s.rank == 8).count();
                        let two = c.sheet.iter().filter(|s| s.rank == 7 && s.pts.len() >= 2).count();
                        eprintln!("sheet: {} shapes, rank7 {r7} (of which {two} with two points), rank8 {r8}", c.sheet.len());
                    }
                    // A frame of a sheet needs a zoom a person would use: a number 8 m long
                    // on a 90 m site is not readable at the fitted view, and a picture of
                    // lines with no numbers proves nothing about dimensions.
                    // `zoom` or `zoom,pan-x,pan-y`: the fitted view of a 90 m site cannot
                    // show a number 8 m long, and a frame of dimensions has to be taken at a
                    // zoom and a place where a person would read one.
                    if let Ok(z) = std::env::var("PROTO_CORE_ZOOM") {
                        let parts: Vec<f32> = z
                            .split(',')
                            .filter_map(|t| t.trim().parse::<f32>().ok())
                            .collect();
                        if let Some(zoom) = parts.first() {
                            c.plan_zoom = zoom.clamp(0.2, 40.0);
                        }
                        if parts.len() >= 3 {
                            c.pan = [parts[1], parts[2]];
                        }
                    }
                    core_apply(&ui, &mut c)
                }
                Err(e) => {
                    c.note = format!("json: {e}");
                    core_apply(&ui, &mut c);
                }
            }
        });
    }
    // A frame that has to photograph a real drawing opens one, through the same road a
    // person's click takes: the engine's route, the page's loader, and nothing faked.
    // Declared for every build, not only a frame build: the block below that uses it is not
    // gated, so gating the declaration reds the ordinary build with a name that does not
    // exist. The timer costs nothing until it is started, and only a frame starts it.
    let details_timer = std::rc::Rc::new(slint::Timer::default());
    #[cfg(feature = "frames")]
    if let (Ok(l), Ok(t), Ok(o)) = (
        std::env::var("PROTO_CORE_SET_LINES"),
        std::env::var("PROTO_CORE_SET_TEXTS"),
        std::env::var("PROTO_CORE_SET_OBJ"),
    ) {
        let ui_weak = ui.as_weak();
        let st = core_state.clone();
        slint::Timer::single_shot(std::time::Duration::from_millis(400), move || {
            core_open_set(ui_weak.clone(), st.clone(), l.clone(), t.clone(), o.clone());
        });
    }
    if let Ok(path) = std::env::var("PROTO_CORE_PATH") {
        let ui_weak = ui.as_weak();
        let st = core_state.clone();
        let first = path.clone();
        slint::Timer::single_shot(std::time::Duration::from_millis(400), move || {
            core_open(ui_weak.clone(), st.clone(), first.clone());
        });
        // The same file a second time, for the number a person actually meets: the first
        // read pays the engine, the second is the same file already known.
        #[cfg(feature = "frames")]
        if let Ok(again) = std::env::var("PROTO_CORE_REOPEN") {
            let after: u64 = again.parse().unwrap_or(9);
            let ui_weak2 = ui.as_weak();
            let st2 = core_state.clone();
            let path2 = path.clone();
            slint::Timer::single_shot(std::time::Duration::from_secs(after), move || {
                core_open(ui_weak2.clone(), st2.clone(), path2.clone());
            });
        }
        // The details layer, turned on when the load has actually landed rather than after a
        // guessed delay. Core::load_value sets details = false on every load, so a flag set
        // before the read is cleared by it, and a fixed delay fails whenever the engine is
        // slower than the guess. This waits for the page to say it is loaded, then sets the
        // flag once, through the same apply a person's click goes through.
        // Behind the frames feature like the other five hooks. This one was not, and the
        // release binary carried the name: the search of the shipped exe found it where
        // PROTO_CORE_VIEW, PROTO_CORE_TAB, PROTO_CHAT_FIXTURE, PROTO_SCREEN and
        // PROTO_VOICE_TEST were all absent. A test entry point in the product is a feature a
        // person can find and mistake for one.
        // A frame that has to show the sheet's own words needs the page closer in than the
        // whole drawing: the same wait-for-loaded rule as the details layer, then the zoom the
        // page's own control sets.
        #[cfg(feature = "frames")]
        if let Ok(z) = std::env::var("PROTO_CORE_ZOOM") {
            let want: f32 = z.parse().unwrap_or(1.0);
            let ui_weak = ui.as_weak();
            let st = core_state.clone();
            // Leaked on purpose: a Timer is stopped by its own drop, and this one has to
            // outlive the block that starts it.
            let timer: &'static slint::Timer = Box::leak(Box::new(slint::Timer::default()));
            timer.start(slint::TimerMode::Repeated, std::time::Duration::from_millis(250), move || {
                let loaded = { lock_core(&st).loaded };
                if !loaded {
                    return;
                }
                timer.stop();
                if let Some(ui) = ui_weak.upgrade() {
                    ui.invoke_core_zoom_set(want);
                }
            });
        }
        #[cfg(feature = "frames")]
        if std::env::var("PROTO_CORE_DETAILS").is_ok() {
            let ui_weak = ui.as_weak();
            let st = core_state.clone();
            // Held outside the closure that starts it: a Timer is stopped by its own drop, and
            // this one was created inside the single-shot closure, so it died when that
            // closure returned and the details layer never came on. The picture from the
            // green run is what showed it - the plan drawn, no dimensions table, no counter.
            let details_timer_in = details_timer.clone();
            details_timer.start(slint::TimerMode::Repeated, std::time::Duration::from_millis(250), move || {
                let loaded = { lock_core(&st).loaded };
                if !loaded {
                    return;
                }
                details_timer_in.stop();
                if let Some(ui) = ui_weak.upgrade() {
                    let mut c = lock_core(&st);
                    c.details = true;
                    core_apply(&ui, &mut c);
                }
            });
        }
    }
    ui.show()?;
    // The acrylic backdrop: Windows only, best effort, and the window is unchanged if it
    // is refused. Retried for a few seconds because the window's handle does not exist
    // until the window is really on screen.
    #[cfg(windows)]
    std::thread::spawn(|| {
        for _ in 0..20 {
            if acrylic::apply() {
                eprintln!("acrylic: the compositor took the acrylic backdrop");
                return;
            }
            std::thread::sleep(std::time::Duration::from_millis(300));
        }
        eprintln!("acrylic: the compositor refused it; the window keeps its own panels");
    });
    // The window is the person's to resize: the size it is left at is saved for the next
    // start, and a size too small to hold the layout is pushed back to the smallest one
    // that works. Two steady ticks before saving, so a drag is not written 40 times.
    let watch = slint::Timer::default();
    let last_size = std::cell::Cell::new(ui.window().size());
    let steady = std::cell::Cell::new(0u32);
    {
        let ui_weak = ui.as_weak();
        watch.start(slint::TimerMode::Repeated, std::time::Duration::from_millis(600), move || {
            let Some(ui) = ui_weak.upgrade() else { return };
            let size = ui.window().size();
            if size.width < MIN_W || size.height < MIN_H {
                let _ = ui.window().set_size(slint::PhysicalSize::new(
                    size.width.max(MIN_W),
                    size.height.max(MIN_H),
                ));
                return;
            }
            if size.width != last_size.get().width || size.height != last_size.get().height {
                last_size.set(size);
                steady.set(0);
                return;
            }
            if steady.get() >= 2 {
                return;
            }
            steady.set(steady.get() + 1);
            if steady.get() == 2 {
                let pos = ui.window().position();
                save_window_size(size.width, size.height, pos.x, pos.y);
            }
        });
    }
    // apply_prefs ran once, before the window existed. Running it again here asked
    // for the size a second time, after the window was on screen and through a
    // different path; the second request is what the desktop actually honoured.
    #[cfg(feature = "frames")]
    if std::env::var("PROTO_DUMP_SIZE").is_ok() {
        let size = ui.window().size();
        eprintln!(
            "window after show: {}x{} physical, scale {}",
            size.width,
            size.height,
            ui.window().scale_factor()
        );
    }
    // The tick log, when a measurement asks for it. Slint's timer fires on the thread that
    // runs the event loop, so a window that stops answering stops ticking - which is the
    // thing worth knowing. Kept alive for as long as the window is.
    let _tick_log = if tick_log_forced() {
        let ui_weak = ui.as_weak();
        let state = std::rc::Rc::new(std::cell::RefCell::new((
            0u32,
            0f32,
            std::time::Instant::now(),
        )));
        let timer = slint::Timer::default();
        timer.start(
            slint::TimerMode::Repeated,
            std::time::Duration::from_millis(16),
            move || {
                let (ticks, worst, last_gap) = {
                    let mut s = state.borrow_mut();
                    let now = std::time::Instant::now();
                    let gap = now.duration_since(s.2).as_secs_f32() * 1000.0;
                    s.2 = now;
                    s.0 += 1;
                    if gap > s.1 {
                        s.1 = gap;
                    }
                    if s.0 < 60 {
                        return;
                    }
                    let out = (s.0, s.1, gap);
                    s.0 = 0;
                    s.1 = 0.0;
                    out
                };
                let screen = ui_weak.upgrade().map(|u| u.get_screen()).unwrap_or(-1);
                write_tick_event(ticks, worst, last_gap, screen);
            },
        );
        Some(timer)
    } else {
        None
    };
    slint::run_event_loop()?;
    Ok(())
}

/// One call to the engine, read as the frames it sends. The model and the token
/// count are the engine's own words from the `done` frame.
/// The image chain, read the same way as the chat: the engine streams which
/// provider it is trying and hands back the picture when one answers. The file
/// lands in /tmp and the bubble shows it from there.
fn ask_image(prompt: &str, status: Option<&dyn Fn(&str)>) -> (String, String) {
    let (endpoint, token) = match session() {
        Ok(pair) => pair,
        Err(e) => return (e, String::new()),
    };
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(std::time::Duration::from_secs(10))
        .build();
    let body = serde_json::json!({ "prompt": prompt });
    let resp = match agent
        .post(&format!("{endpoint}/v1/images"))
        .set("Authorization", &format!("Bearer {token}"))
        .set("Content-Type", "application/json")
        .send_string(&body.to_string())
    {
        Ok(r) => r,
        Err(e) => { eprintln!("engine did not answer: {e}"); return (trf("مش قادر أوصل للمحرّك. اتأكد إنه شغال وجرّب تاني.".to_string(), "Cannot reach the engine. Check that it is running and try again.".to_string()), String::new()) },
    };
    let mut tried: Vec<String> = Vec::new();
    for line in BufReader::new(resp.into_reader()).lines().map_while(Result::ok) {
        let Some(payload) = line.strip_prefix("data: ") else { continue };
        let Ok(frame) = serde_json::from_str::<serde_json::Value>(payload) else { continue };
        let step = frame.get("event").and_then(|x| x.as_str()).unwrap_or("");
        if step != "image_step" && step != "done" {
            continue;
        }
        let provider = frame.get("provider").and_then(|x| x.as_str()).unwrap_or("");
        let state = frame.get("state").and_then(|x| x.as_str()).unwrap_or("");
        match state {
            "failed" => {
                let name = provider_name(provider);
                if !name.is_empty() {
                    tried.push(name.to_string());
                    if let Some(say) = status {
                        say(&format!("{}", tr(&format!("{name} مردّش، بجرّب اللي بعده…"), &format!("{name} did not answer, trying the next one…"))));
                    }
                }
            }
            "exhausted" => {
                let why = frame.get("why").and_then(|x| x.as_str()).unwrap_or("");
                // The engine's English sentence goes to the log, not onto an Arabic screen:
                // the sentence above it already says what happened, and this app carries
                // minimal copy. Same rule the voice line follows.
                eprintln!("image: every provider refused; the engine said: {why}");
                // What the screen says is built from the chain's facts, because "every
                // provider refused" was a verdict the chain could not support: an Arabic
                // prompt that nothing translated is our gap, not the providers' refusal.
                let arabic = frame.get("arabic").and_then(|x| x.as_bool()).unwrap_or(false);
                let translated = frame.get("translated").and_then(|x| x.as_bool()).unwrap_or(false);
                let reasons: Vec<String> = frame.get("reasons").and_then(|x| x.as_array())
                    .map(|rows| rows.iter()
                        .filter_map(|r| {
                            let p = r.get("provider").and_then(|x| x.as_str())?;
                            let w = r.get("why").and_then(|x| x.as_str()).unwrap_or("");
                            Some(format!("{p}: {w}"))
                        })
                        .collect())
                    .unwrap_or_default();
                if !reasons.is_empty() {
                    eprintln!("image: the chain's reasons: {}", reasons.join(" | "));
                }
                if arabic && !translated {
                    return (
                        tr("مفيش صورة: مزوّدين الصور بيقروا إنجليزي بس، ومفيش موديل نص شغّال يترجم طلبك. اكتب الطلب بالإنجليزي، أو شغّل موديل نص.",
                           "No picture: the image providers read English only, and no text model is running to translate your request. Write the request in English, or start a text model.").to_string(),
                        String::new(),
                    );
                }
                return (
                    tr("مفيش صورة دلوقتي: المزوّدين رفضوا الطلب، والسبب اتسجل في السجل.",
                       "No picture right now: the providers refused the request; the reason is in the log.").to_string(),
                    String::new(),
                );
            }
            "trying" => {
                let name = provider_name(provider);
                if !name.is_empty() {
                    if let Some(say) = status {
                        say(&format!("{}", tr(&format!("بجرّب {name}…"), &format!("Trying {name}…"))));
                    }
                }
            }
            "done" => {
                let Some(b64) = frame.get("b64").and_then(|x| x.as_str()) else { continue };
                let Some(bytes) = base64_decode(b64) else {
                    return (tr("وصلت صورة مش مقروءة", "a picture arrived that could not be read").to_string(), String::new());
                };
                let ext = if frame.get("mime").and_then(|x| x.as_str()).unwrap_or("").contains("jpeg") {
                    "jpg"
                } else {
                    "webp"
                };
                let path = format!(
                    "/tmp/continuum-image-{}.{ext}",
                    std::time::SystemTime::now()
                        .duration_since(std::time::UNIX_EPOCH)
                        .map(|d| d.as_millis())
                        .unwrap_or(0)
                );
                if let Err(e) = std::fs::write(&path, &bytes) {
                    { eprintln!("could not write the picture: {e}"); return (trf("الصورة وصلت ومقدرتش أحفظها.".to_string(), "The picture arrived and I could not save it.".to_string()), String::new()) }
                }
                let watermark = frame.get("watermark").and_then(|x| x.as_bool()).unwrap_or(false);
                let mut line = format!("{} {}", tr("صورة من", "Picture from"), provider_name(provider));
                if watermark {
                    line.push_str(&tr(" · عليها علامة مائية", " · watermarked"));
                }
                return (line, path);
            }
            _ => {}
        }
    }
    let why = if tried.is_empty() {
        tr("مفيش مزوّد رد", "no provider answered").to_string()
    } else {
        trf(format!("جربت {} ومحدش رد", tried.join(if en() { " and " } else { " و" })), format!("tried {} and none answered", tried.join(" و")))
    };
    {
        eprintln!("image: the request failed; the engine said: {why}");
        (tr("مفيش صورة دلوقتي.", "No picture right now.").to_string(), String::new())
    }
}

fn provider_name(id: &str) -> &'static str {
    match id {
        "flux-schnell" => "FLUX.1-schnell",
        "flux-dev" => "FLUX.1-dev",
        "pollinations" => "Pollinations",
        _ => "",
    }
}

fn base64_decode(input: &str) -> Option<Vec<u8>> {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = Vec::with_capacity(input.len() / 4 * 3);
    let mut acc = 0u32;
    let mut bits = 0u32;
    for ch in input.bytes() {
        let value = match ch {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'+' | b'/' => {
                TABLE.iter().position(|&c| c == ch)? as u32
            }
            b'=' => break,
            b'\n' | b'\r' | b' ' => continue,
            _ => return None,
        };
        acc = (acc << 6) | value;
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push((acc >> bits) as u8);
        }
    }
    Some(out)
}


/// One sentence in the person's own language, and the raw error in the log.
///
/// A network library's text ("Connection Failed ... os error 10061") is what a
/// diagnosis needs and is not what a person should have to read in an Arabic
/// interface. Every place that used to append `{e}` to an Arabic sentence goes
/// through here instead.
fn no_connection(e: &dyn std::fmt::Display) -> String {
    eprintln!("no connection to the engine: {e}");
    tr("مفيش اتصال بالمحرّك.", "No connection to the engine.").to_string()
}

/// The engine's `attachments` array, built from the files themselves, with the engine's
/// own limits checked first so a refusal is said here instead of after a long wait.
fn build_attachments(files: &[Att]) -> Result<Vec<serde_json::Value>, String> {
    if files.len() > MAX_ATT {
        return Err(trf(format!("الحد {} ملف — شيل واحد الأول", MAX_ATT),
                       format!("{} files is the limit — remove one first", MAX_ATT)));
    }
    let total: u64 = files.iter().map(|a| a.size).sum();
    if total > MAX_ATT_BYTES {
        return Err(trf(format!("المرفقات {} — الحد ٨ ميجا. شيل واحد أو صغّره", human_size(total)),
                       format!("attachments are {} — the limit is 8 MB. Remove one or shrink it", human_size(total))));
    }
    let mut out = Vec::new();
    for a in files {
        match a.kind.as_str() {
            "image" => {
                let data = std::fs::read(&a.path)
                    .map_err(|e| trf(format!("مش قادر أقرأ الملف: {} ({e})", a.name),
                                     format!("cannot read the file: {} ({e})", a.name)))?;
                out.push(serde_json::json!({
                    "kind": "image", "name": a.name, "mime": a.mime, "data_b64": b64(&data)
                }));
            }
            "text" => {
                let data = std::fs::read(&a.path)
                    .map_err(|e| trf(format!("مش قادر أقرأ الملف: {} ({e})", a.name),
                                     format!("cannot read the file: {} ({e})", a.name)))?;
                out.push(serde_json::json!({
                    "kind": "text", "name": a.name, "text": String::from_utf8_lossy(&data)
                }));
            }
            other => {
                // Its own kind, by its own extension: the engine decides whether it can
                // read it, and its refusal names the file. Guessing here would hide it.
                out.push(serde_json::json!({ "kind": other, "name": a.name }));
            }
        }
    }
    Ok(out)
}

/// A message's rows for the bubble: the markdown the model wrote, with its syntax gone.
/// A line of prose becomes a row of one cell and a table row a row of its own cells, so
/// the bubble draws one shape and the person reads words instead of pipes.
/// The arena's cards live in the window's own model; a worker thread hands the list
/// back and this fills it on the thread that owns it.
fn set_cards(ui: &AppWindow, cards: Vec<Card>) {
    if let Some(vm) = ui.get_cards().as_any().downcast_ref::<slint::VecModel<Card>>() {
        vm.set_vec(cards);
    }
}

/// The files a message carried, as the transcript draws them. An image is loaded once, here,
/// so the row is not decoded on every repaint; anything else keeps its name and its kind and
/// is drawn as a chip. A file that cannot be read still produces its chip: a message whose
/// picture went missing must not look like a message that had no picture.
fn pics_of(files: &[Att]) -> Vec<Pic> {
    files.iter().map(|a| {
        let is_image = a.kind == "image";
        let thumb = if is_image {
            slint::Image::load_from_path(std::path::Path::new(&a.path)).unwrap_or_default()
        } else {
            slint::Image::default()
        };
        let kind = if a.mime.starts_with("audio/") || matches!(a.kind.as_str(), "mp3" | "wav" | "m4a" | "ogg") {
            "audio"
        } else if is_image {
            "image"
        } else {
            "document"
        };
        Pic { name: a.name.clone().into(), kind: kind.into(), path: a.path.clone().into(), thumb }
    }).collect()
}

/// What one run draws, worked out away from the window so it can be tested on its own:
/// the cards, the judge's lines, the table, and whether the verdict may act. Nothing here
/// invents a value: a field the run does not carry draws nothing.
struct ArenaView {
    cards: Vec<Card>,
    scores: Vec<ScoreRow>,
    head: String,
    judge_state: String,
    judge_head: String,
    judge_reasons: String,
    judge_winner: String,
    can_approve: bool,
    verdict_real: bool,
    verdict_line: String,
    engine: String,
    status_line: String,
}

fn arena_view(run: &serde_json::Value) -> ArenaView {
    let table = run.get("table").and_then(|x| x.as_array()).cloned().unwrap_or_default();
    let row_for = |name: &str| table.iter().find(|r| {
        r.get("model").and_then(|x| x.as_str()) == Some(name)
    });
    let mut cards = Vec::new();
    if let Some(models) = run.get("models").and_then(|x| x.as_array()) {
        let total = models.len();
        for (i, m) in models.iter().enumerate() {
            let name = m.get("name").and_then(|x| x.as_str()).unwrap_or("").to_string();
            let output = m.get("output").and_then(|x| x.as_str()).unwrap_or("").to_string();
            let error = m.get("error").and_then(|x| x.as_str()).unwrap_or("").to_string();
            let row = row_for(&name);
            let avg = row.and_then(|r| r.get("review_average")).and_then(|x| x.as_f64());
            let chars = output.chars().count().max(error.chars().count());
            let lines = (chars / 70) + 1;
            let letter = name.chars().next()
                .map(|c| c.to_uppercase().to_string())
                .unwrap_or_else(|| "—".to_string());
            // A card with no row in the table has no measured facts, and it says so by
            // saying nothing. A zero nobody measured is the same defect as a sentence
            // naming a cause the shell cannot know.
            let meta = match row {
                Some(r) => {
                    let ms = r.get("latency_ms").and_then(|x| x.as_i64()).unwrap_or(0);
                    let tok = tokens_of(r);
                    format!("{} {} · {} {}",
                            digits(&format!("{}", ms / 1000)), if en() { "s" } else { "ث" },
                            digits(&format!("{tok}")), if en() { "tokens" } else { "توكن" })
                }
                None => String::new(),
            };
            cards.push(Card {
                name: name.into(),
                output: output.into(),
                error: error.into(),
                badge: letter.into(),
                tone: i as i32,
                order: digits(&format!("{}", i + 1)).into(),
                meta: meta.into(),
                verdict: match avg {
                    Some(v) => format!("{} {:.1}", tr("الحكم:", "verdict:"), v),
                    None => tr("لسه مفيش تقييم", "no review yet").to_string(),
                }.into(),
                h: 56 + (lines.min(4) as i32 * 17),
                full_h: 56 + (lines as i32 * 17),
            });
        }
    }
    let arena = run.get("arena");
    let rounds = arena.and_then(|a| a.get("calls")).and_then(|x| x.as_i64()).unwrap_or(0);
    let reasons = arena.and_then(|a| a.pointer("/judge/reasons")).and_then(|x| x.as_str()).unwrap_or("");
    let winner = arena.and_then(|a| a.pointer("/judge/winner")).and_then(|x| x.as_str()).unwrap_or("");
    // A judge that replied with prose instead of the JSON it was asked for leaves the
    // ranking to the reviews, and the engine says so in its own sentence. The page must
    // not present that as a decision: the two are different answers and he reads this.
    let fell_back = reasons.contains("not parseable") || reasons.trim().is_empty() || winner.trim().is_empty();
    let n = cards.len();
    let status = run.get("status").and_then(|x| x.as_str()).unwrap_or("");
    let id = run.get("run_id").and_then(|x| x.as_str()).unwrap_or("");
    let counts = format!("{} {} · {} {}",
                         digits(&format!("{n}")), tr("إجابات", "answers"),
                         digits(&format!("{rounds}")), tr("جولات", "rounds"));
    // Where each model sits in this run, as a number the judge and the page both use.
    let order: Vec<String> = run.get("models").and_then(|x| x.as_array()).cloned().unwrap_or_default()
        .iter().map(|m| m.get("name").and_then(|x| x.as_str()).unwrap_or("").to_string()).collect();
    let number_of = |name: &str| -> String {
        match order.iter().position(|m| m == name) {
            Some(i) => digits(&format!("{}", i + 1)),
            None => "—".to_string(),
        }
    };
    ArenaView {
        scores: score_rows(&table, &number_of),
        head: counts.clone(),
        judge_state: if reasons.trim().is_empty() { tr("لسه", "nothing yet") } else { tr("موجود", "present") }.to_string(),
        judge_head: format!("{counts}:"),
        judge_reasons: if reasons.trim().is_empty() {
            tr("الحكم بيقارن الإجابات ويقول السبب. لو مفيش سبب واضح، بيقول كده وميدّيش فايز.",
               "The judge compares the answers and gives its reasons. With no clear reason, it says so and names no winner.").to_string()
        } else { reasons.to_string() },
        judge_winner: if winner.trim().is_empty() { String::new() }
            else { format!("{}: {}", tr("الأقرب للفوز", "closest to winning"), number_of(winner)) },
        // The verdict is offered only while a run is waiting for it.
        can_approve: n > 0 && status == "awaiting_approval",
        verdict_real: !fell_back,
        verdict_line: if n == 0 { String::new() }
            else if fell_back {
                tr("الحكم مردّش قرار، والترتيب ده جه من المراجعات مش منه.",
                   "The judge gave no decision; this ranking came from the reviews, not from it.").to_string()
            } else {
                tr("الحكم قرر بنفسه، والقرار فوق.", "The judge decided itself; the decision is above.").to_string()
            },
        engine: format!("{id} · status={status} · {n}"),
        status_line: {
            let (ar, en) = state_words(&status);
            trf(format!("{n} إجابات من المحرّك · {ar}"),
                format!("{n} answers from the engine · {en}"))
        },
        cards,
    }
}

/// The engine's own state name, in words a person reads.
///
/// `awaiting_approval` is a field name, and a field name inside an Arabic sentence is the
/// same defect as a tool name inside one: it tells the person the program is talking to
/// itself. Anything not in this list keeps the engine's word rather than being guessed at.
fn state_words(status: &str) -> (String, String) {
    // Every status a run can carry, not only the ones the arena happens to show: panel.run writes
    // complete / partial / empty, the arena writes awaiting_approval, and approve writes executed.
    match status {
        "awaiting_approval" => ("مستنية موافقتك".to_string(), "waiting for your approval".to_string()),
        "complete" | "completed" => ("خلصت".to_string(), "finished".to_string()),
        "partial" => ("خلصت جزئيًا".to_string(), "partly finished".to_string()),
        "empty" => ("مفيش إجابة".to_string(), "no answer".to_string()),
        "executed" => ("اتنفّذت".to_string(), "executed".to_string()),
        "running" => ("شغالة".to_string(), "running".to_string()),
        "failed" => ("وقفت".to_string(), "failed".to_string()),
        "cancelled" | "canceled" => ("اتلغت".to_string(), "cancelled".to_string()),
        other => (other.to_string(), other.to_string()),
    }
}

/// Draw one run on the page and hand back the sentence that goes under it.
fn apply_arena(ui: &AppWindow, run: &serde_json::Value) -> String {
    let v = arena_view(run);
    set_cards(ui, v.cards);
    set_scores(ui, v.scores);
    // The count the page prints is read back from the model it draws, not from the run it
    // was built from. Two counts of the same thing on one screen that can disagree is worse
    // than either being wrong alone: it teaches the reader to trust neither.
    let drawn = ui.get_cards().row_count();
    let rounds = run.get("arena").and_then(|a| a.get("calls")).and_then(|x| x.as_i64()).unwrap_or(0);
    let counts = format!("{} {} · {} {}",
                         digits(&format!("{drawn}")), tr("إجابات", "answers"),
                         digits(&format!("{rounds}")), tr("جولات", "rounds"));
    ui.set_arena_head(counts.clone().into());
    ui.set_judge_head(format!("{}: {}", tr("عدد الجولات", "rounds"), digits(&format!("{rounds}"))).into());
    ui.set_judge_counts(counts.clone().into());
    ui.set_judge_state(v.judge_state.into());
    // The panel's head is the round count, set above; `v.judge_head` carried the same counts
    // that now live under the table, and writing it here overwrote the round count with them.
    ui.set_judge_reasons(v.judge_reasons.into());
    ui.set_judge_winner(v.judge_winner.into());
    ui.set_arena_engine(v.engine.into());
    ui.set_arena_can_approve(v.can_approve && drawn > 0);
    ui.set_arena_verdict_real(v.verdict_real);
    ui.set_arena_verdict_line(v.verdict_line.into());
    let status = run.get("status").and_then(|x| x.as_str()).unwrap_or("");
    // The engine's state name is a field name: `awaiting_approval` inside an Arabic sentence is
    // the program talking to itself. The words come from the one table that translates them.
    let (state_ar, state_en) = state_words(status);
    trf(format!("{drawn} إجابات من المحرّك · الحالة: {state_ar}"),
        format!("{drawn} answers from the engine · state: {state_en}"))
}

/// The transcript the screenshot step points at, when it points at one. Read from the
/// same kind of file the arena page takes: a JSON object with a `messages` array, each
/// message a person's own (`mine`) or the app's, with the paths of the files it carried.
#[cfg(feature = "frames")]
fn chat_fixture() -> Option<(String, Result<serde_json::Value, String>)> {
    let path = std::env::var("PROTO_CHAT_FIXTURE").ok()?;
    let read = std::fs::read_to_string(&path)
        .map_err(|e| format!("cannot read it: {e}"))
        .and_then(|raw| serde_json::from_str(&raw).map_err(|e| format!("it is not JSON: {e}")));
    Some((path, read))
}

/// Puts the fixture's messages into the transcript and answers how many went in. Every
/// message is filled the way `on_send` fills one, files and all, so a frame of this shows
/// the row the app really draws.
#[cfg(feature = "frames")]
fn seed_chat(rows: &std::rc::Rc<slint::VecModel<Msg>>, v: &serde_json::Value) -> usize {
    let list = v.get("messages").and_then(|x| x.as_array()).cloned().unwrap_or_default();
    let mut n = 0;
    for m in list {
        let text = m.get("text").and_then(|x| x.as_str()).unwrap_or("");
        let mine = m.get("mine").and_then(|x| x.as_bool()).unwrap_or(false);
        let files: Vec<Att> = m.get("files").and_then(|x| x.as_array()).cloned().unwrap_or_default()
            .iter()
            .filter_map(|f| f.as_str())
            .filter_map(att_of)
            .collect();
        let pics = pics_of(&files);
        for p in &pics {
            println!("chat fixture pic: {} kind={} path={} thumb={}x{}",
                     p.name, p.kind, p.path, p.thumb.size().width, p.thumb.size().height);
        }
        rows.push(Msg {
            opening: false,
            mine,
            text: text.into(),
            model: m.get("model").and_then(|x| x.as_str()).unwrap_or("").into(),
            tokens: 0,
            note: m.get("note").and_then(|x| x.as_str()).unwrap_or("").into(),
            image: "".into(),
            picture: slint::Image::default(),
            blocks: rows_of(text),
            pics: std::rc::Rc::new(slint::VecModel::from(pics)).into(),
        });
        n += 1;
    }
    n
}

/// The fixture the screenshot step points at, when it points at one. None means the
/// variable is not set and the page behaves exactly as it does in a real build; Some(Err)
/// means it was set and could not be read, and the reason is the page's only content.
fn load_fixture(path: &str) -> Result<serde_json::Value, String> {
    let text = match std::fs::read_to_string(path) {
        Ok(t) => t,
        Err(e) => return Err(format!("ARENA FIXTURE {path}: cannot read it ({e})")),
    };
    let value: serde_json::Value = match serde_json::from_str(&text) {
        Ok(v) => v,
        Err(e) => return Err(format!("ARENA FIXTURE {path}: not JSON ({e})")),
    };
    run_of(&value)
}

/// The run object inside a fixture file, or the reason there is none.
fn run_of(value: &serde_json::Value) -> Result<serde_json::Value, String> {
    match value.get("run") {
        Some(run) if run.is_object() => Ok(run.clone()),
        _ => Err("ARENA FIXTURE: no run object".to_string()),
    }
}

#[cfg(feature = "frames")]
fn arena_fixture() -> Option<(String, Result<serde_json::Value, String>)> {
    let path = std::env::var("PROTO_ARENA_FIXTURE").unwrap_or_default();
    if path.trim().is_empty() {
        return None;
    }
    Some((path.clone(), load_fixture(&path)))
}

/// The judge's table, in the engine's own ranking order: the review average decides,
/// and a row with no average yet sits after the ones that have one.
fn score_rows(table: &[serde_json::Value], number_of: &dyn Fn(&str) -> String) -> Vec<ScoreRow> {
    let mut rows: Vec<(f64, ScoreRow)> = table.iter().map(|r| {
        let name = r.get("model").and_then(|x| x.as_str()).unwrap_or("");
        let avg = r.get("review_average").and_then(|x| x.as_f64());
        let got = r.get("reviews_received").and_then(|x| x.as_i64()).unwrap_or(0);
        (avg.unwrap_or(-1.0), ScoreRow {
            // The number of the answer, not the name of the model: this is the judge's own
            // view of the run, and the judge never learns which model wrote an answer.
            name: number_of(name).into(),
            avg: match avg { Some(v) => format!("{v:.1}"), None => tr("—", "—").to_string() }.into(),
            got: digits(&format!("{got}")).into(),
        })
    }).collect();
    rows.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));
    rows.into_iter().map(|(_, row)| row).collect()
}

fn set_scores(ui: &AppWindow, rows: Vec<ScoreRow>) {
    // The property is set, not edited in place: `scores` is a plain `in property` that nothing
    // ever filled with a VecModel, so the downcast to a model to push into failed and returned
    // silently. The judge's table was therefore empty in every run - the numbers it decides by
    // were computed, carried to the page, and dropped one line before they were drawn.
    ui.set_scores(std::rc::Rc::new(slint::VecModel::from(rows)).into());
}

/// The tokens a row reports. The engine hands back the provider's own usage object, so
/// the total is read where it exists and summed where it does not; a row with no usage
/// reports zero rather than a number invented here.
fn tokens_of(row: &serde_json::Value) -> i64 {
    let Some(usage) = row.get("tokens") else { return 0 };
    if let Some(total) = usage.get("total_tokens").and_then(|x| x.as_i64()) {
        return total;
    }
    if let Some(n) = usage.as_i64() {
        return n;
    }
    ["prompt_tokens", "completion_tokens"]
        .iter()
        .filter_map(|k| usage.get(*k).and_then(|x| x.as_i64()))
        .sum()
}

/// A line the engine wrote, with a leading count in the page's own digits.
///
/// The engine writes its numbers in Latin; the page writes them in Arabic-Indic everywhere
/// else, and a chip reading "8 إجابات" beside a line reading "٨ إجابات" looks like two
/// different apps. Only a number at the very start is rewritten - the rest of the sentence
/// is the engine's own and is left exactly as it came. A sentence that does not start with a
/// number is returned unchanged rather than mangled.
fn page_digits(line: &str) -> String {
    let head: String = line.chars().take_while(|c| c.is_ascii_digit()).collect();
    if head.is_empty() {
        return line.to_string();
    }
    let rest: String = line.chars().skip(head.chars().count()).collect();
    format!("{}{}", digits(&head), rest)
}

/// A number as the interface's own digits: Arabic-Indic in Arabic, Latin in English.
/// The engine's counts are Latin in the record and Arabic on the page, the same way the
/// rest of the app writes them.
fn digits(s: &str) -> String {
    if en() {
        return s.to_string();
    }
    s.chars().map(|c| match c {
        '0'..='9' => char::from_u32(c as u32 - '0' as u32 + 0x0660).unwrap_or(c),
        _ => c,
    }).collect()
}

/// The width the bubble gives a reply, in the same number the markup uses (`width: 720px`
/// on the reply's layout). A table is laid out inside it, so this is what its columns have
/// to share - the one place the two numbers are tied together.
const TABLE_BUBBLE_W: f32 = 720.0;

/// A reply as the bubble draws it: prose blocks and, for each table, one grid of cells.
///
/// Right to left: the grid counts columns from the left, and an Arabic table starts at the
/// right edge, so a cell's column is mirrored - the first column written is the rightmost
/// drawn. A cell carries its own row and column because a table is one grid, not a row of
/// layouts: only then does a column take the width of its widest cell and the rows share
/// their edges.
fn rows_of(text: &str) -> slint::ModelRc<Block> {
    let mut blocks: Vec<Block> = Vec::new();
    for block in md::blocks(text) {
        match block {
            md::Block::Prose(line) => blocks.push(Block {
                kind: 0, text: line.into(), cols: 1, cells: Default::default(),
            }),
            md::Block::Table(rows) => {
                let cols = rows.first().map(|r| r.len()).unwrap_or(0);
                // Column widths come from the content, with a ceiling. The ceiling is the
                // half that was missing: a column as wide as its widest line never wraps, so a
                // long note grew the column instead of folding inside it. Capped, the cell
                // wraps, the row takes the height of its tallest wrapped cell, and the table's
                // height is the sum of its rows.
                let mut widths = vec![70.0f32; cols];
                for row in rows.iter() {
                    for (c, text) in row.iter().enumerate() {
                        let at = cols - 1 - c;
                        let est = 12.0 + text.chars().count() as f32 * 6.6;
                        if est > widths[at] {
                            widths[at] = est.min(260.0);
                        }
                    }
                }
                // The row has to fit the bubble. In a right-to-left table the columns are
                // laid out from the right, so a row wider than its container is not pushed
                // aside - it is cut at the left edge, which is how the first column lost the
                // start of every line. The cap above bounds one column; this bounds the row:
                // if the content wants more than fits, the columns shrink proportionally and
                // every cell wraps a little more rather than being cut.
                let gap = 8.0f32;
                let available = TABLE_BUBBLE_W - gap * (cols.saturating_sub(1)) as f32;
                // The floor a column may shrink to. It was a flat 60px, which is fine up to
                // ten columns and impossible past that: eleven columns need 660 against 640
                // of room and twelve need 720 against 632, so the row could not fit and the
                // transcript box clipped it. An equal share of the row is the widest floor
                // that still lets any table fit, so the floor is whichever is smaller.
                let floor = 60.0f32.min(available / cols.max(1) as f32);
                let total: f32 = widths.iter().sum();
                if total > available && total > 0.0 {
                    let scale = available / total;
                    for w in widths.iter_mut() {
                        *w = (*w * scale).max(floor);
                    }
                    let mut sum: f32 = widths.iter().sum();
                    while sum > available + 0.5 {
                        let widest = widths
                            .iter()
                            .enumerate()
                            .filter(|(_, w)| **w > floor)
                            .max_by(|a, b| a.1.partial_cmp(b.1).unwrap_or(std::cmp::Ordering::Equal))
                            .map(|(i, _)| i);
                        let Some(i) = widest else { break };
                        let take = (sum - available).min(widths[i] - floor);
                        widths[i] -= take;
                        sum -= take;
                    }
                }
                let mut cells: Vec<Cell> = Vec::new();
                for (r, row) in rows.iter().enumerate() {
                    for (c, text) in row.iter().enumerate() {
                        let at = cols - 1 - c;
                        cells.push(Cell {
                            text: text.clone().into(),
                            row: r as i32,
                            col: at as i32,
                            w: widths[at],
                        });
                    }
                }
                blocks.push(Block {
                    kind: 1, text: "".into(), cols: cols as i32,
                    cells: std::rc::Rc::new(slint::VecModel::from(cells)).into(),
                });
            }
        }
    }
    std::rc::Rc::new(slint::VecModel::from(blocks)).into()
}

/// One command from the engine, applied on the event loop.
///
/// The names here are the ones `engine/continuum_mcp/agent/actions.py` writes in its table, and
/// the calls are the window's own callbacks - the same ones the rail's click runs, so a page
/// reached by a sentence is the page it would have been by hand. An action this build does not
/// know is dropped without a sound, which is what an allow-list is for: the engine already
/// answered "not connected yet" in words, and there is nothing here to guess at.
fn apply_ui_command(ui: &AppWindow, action: &str, args: &serde_json::Value) {
    let text = |key: &str| -> String {
        args.get(key).and_then(|x| x.as_str()).unwrap_or("").to_string()
    };
    let number = |key: &str| -> f64 { args.get(key).and_then(|x| x.as_f64()).unwrap_or(0.0) };
    // The rail's own order, and the number the window switches on.
    let screen_of = |name: &str| -> i32 {
        match name {
            "chat" => 0,
            "workspace" => 1,
            "core" => 2,
            "reports" => 3,
            "keys" => 4,
            "arena" => 5,
            "log" => 6,
            "settings" => 7,
            "about" => 8,
            _ => -1,
        }
    };
    match action {
        "screen" => {
            let n = screen_of(&text("screen"));
            if n >= 0 {
                ui.set_screen(n);
                open_screen(ui, n);
            }
        }
        "load:logs" => { ui.set_screen(6); ui.invoke_logs_load(); }
        "load:reports" => { ui.set_screen(3); ui.invoke_reports_load(); }
        "load:workspace" => { ui.set_screen(1); ui.invoke_workspace_load(); }
        "load:about" => { ui.set_screen(8); ui.invoke_about_load(); }
        "load:settings" => { ui.set_screen(7); open_screen(ui, 7); }
        "load:storage" => { ui.set_screen(7); ui.invoke_settings_load(); ui.invoke_storage_load(); }
        "load:local" => { ui.set_screen(7); ui.invoke_local_load(); }
        "lang" => {
            let lang = match text("lang").as_str() { "en" => "en", "ar" => "ar", _ => return };
            save_ui_lang(lang);
            LANG_EN.store(lang == "en", std::sync::atomic::Ordering::Relaxed);
            ui.set_lang(lang.into());
        }
        "core.enter" => { ui.set_screen(2); ui.invoke_core_enter(); }
        "core.open" => {
            let path = text("path");
            if drawing_path_ok(&path) {
                ui.set_screen(2);
                ui.invoke_core_enter();
                ui.invoke_core_open(path.into());
            }
        }
        "core.fit" => { ui.set_screen(2); ui.invoke_core_fit(); }
        "core.zoom" => { ui.set_screen(2); ui.invoke_core_zoom_set(number("value") as f32); }
        "core.level" => { ui.set_screen(2); ui.invoke_core_level(number("value") as i32); }
        "core.eye" => { ui.set_screen(2); ui.invoke_core_eye(number("index") as i32); }
        "core.mode" => { ui.set_screen(2); ui.invoke_core_mode(args.get("solid").and_then(|x| x.as_bool()).unwrap_or(false)); }
        "core.flag" => { ui.set_screen(2); ui.invoke_core_flag(text("name").into()); }
        // A command the engine sent and this build cannot perform is said out loud, in the
        // person's language, on the status line. A press that moves nothing and says nothing
        // is indistinguishable from a broken window - and the engine's own answer already
        // named the command, so the sentence can name it too.
        _ => {
            ui.set_status(slint::SharedString::from(format!(
                "الأمر «{action}» متسجل في المحرك ولسه مش موصول بالشاشة."
            )));
        }
    }
}

/// The loads a screen needs when it opens, exactly as the rail runs them on a click.
/// Every screen, and what opening it has to load.
///
/// `screen.show` used to move the window and load six of the nine screens: the chat, the keys
/// and the arena were switched to and left empty, so a command that said "opened the arena"
/// put a blank page on screen. The list is every screen the window draws - `actions.py`,
/// SCREENS - so a screen added without deciding what it loads fails the test below instead of
/// opening blank.
///
/// The chat loads nothing because its transcript is already in memory; the keys and the arena
/// have no load entry point at all today (there is no callback that fills them - the keys fill
/// from a provider row the person presses, and the arena from a round they start), so their arm
/// is a decision written down rather than a call that does not exist. Giving them one is new
/// page work, not wiring.
const SCREEN_LOADS: [(i32, &str); 9] = [
    (0, "chat: nothing to load, the transcript is already in memory"),
    (1, "workspace_load"),
    (2, "core_enter"),
    (3, "reports_load"),
    (4, "keys: no loader exists yet"),
    (5, "arena: no loader exists yet"),
    (6, "logs_load"),
    (7, "settings_load + storage_load + local_load + terms_add + engine_refresh"),
    (8, "about_load"),
];

fn open_screen(ui: &AppWindow, n: i32) {
    match n {
        1 => ui.invoke_workspace_load(),
        2 => ui.invoke_core_enter(),
        3 => ui.invoke_reports_load(),
        6 => ui.invoke_logs_load(),
        7 => {
            ui.invoke_settings_load();
            ui.invoke_storage_load();
            ui.invoke_local_load();
            ui.invoke_terms_add(slint::SharedString::from(""));
            ui.invoke_engine_refresh();
        }
        8 => ui.invoke_about_load(),
        // 0, 4 and 5: nothing to call, and the reason is in SCREEN_LOADS.
        _ => {}
    }
}

/// Whether a drawing the engine named may be opened here: a real file, a drawing extension,
/// and inside the folders this application works in. The engine wrote this file itself, so
/// this is not the first check - it is the window refusing to be the only one. A name that
/// fails it is dropped without a word to the engine, which is what an allow-list is for.
fn drawing_path_ok(path: &str) -> bool {
    let p = std::path::Path::new(path);
    let ext = p.extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase();
    if ext != "dxf" && ext != "dwg" {
        return false;
    }
    if path.contains("..") {
        return false;
    }
    let Ok(real) = std::fs::canonicalize(p) else { return false };
    if !real.is_file() {
        return false;
    }
    let under = |root: &str| -> bool {
        if root.is_empty() {
            return false;
        }
        std::fs::canonicalize(root).map(|r| real.starts_with(&r)).unwrap_or(false)
    };
    let home = std::env::var("HOME").ok()
        .or_else(|| std::env::var("USERPROFILE").ok())
        .unwrap_or_default();
    under(&home) || under(&std::env::temp_dir().to_string_lossy())
}

fn ask_engine_with(message: &str, chosen: Option<&serde_json::Value>, files: &[Att],
                   status: Option<&dyn Fn(&str)>,
                   on_ui: Option<&dyn Fn(&serde_json::Value)>)
    -> (String, String, u32, String, String, bool) {
    let path = std::env::var("PROTO_SESSION").unwrap_or_default();
    // The person reads one sentence in their own language. The technical detail - the
    // path, the URL, the library's error code - goes to the log, because it is what a
    // diagnosis needs and it is not what a person should have to read.
    let raw = match std::fs::read_to_string(&path) {
        Ok(r) => r,
        Err(e) => {
            eprintln!("engine session at {path:?} is unreadable: {e}");
            return (
                trf("مفيش جلسة للمحرّك. شغّله وجرّب تاني.".to_string(),
                    "There is no engine session. Start the engine and try again.".to_string()),
                String::new(), 0, String::new(), String::new(), true,
            );
        }
    };
    let v: serde_json::Value = match serde_json::from_str(&raw) {
        Ok(v) => v,
        Err(e) => {
            eprintln!("engine session at {path:?} is not JSON: {e}");
            return (
                trf("ملف جلسة المحرّك مش مقروء. شغّله من جديد.".to_string(),
                    "The engine's session file cannot be read. Start it again.".to_string()),
                String::new(), 0, String::new(), String::new(), true,
            );
        }
    };
    let endpoint = v.get("endpoint").and_then(|x| x.as_str()).unwrap_or("");
    let token = v.get("token").and_then(|x| x.as_str()).unwrap_or("");
    let url = format!("{endpoint}/v1/chat");
    let mut body = serde_json::json!({ "message": message });
    // The conversation this answer belongs to, and its turns before this one. Without them
    // the engine saw one message at a time: the model was handed a question with no history
    // and no id to remember it under, so it could not know what the turn before it had done
    // and started the same work again. The file on disk is the record; this is that record,
    // read back and sent. `message` stays, because the engine's routing, the knowledge hub
    // and the image intent all read it.
    if let Some(id) = conv_current() {
        body["session_id"] = serde_json::json!(id);
    }
    let (saved, _) = load_chat();
    let mut history: Vec<serde_json::Value> = Vec::new();
    for row in &saved {
        let text = row.get("text").and_then(|x| x.as_str()).unwrap_or("").trim();
        if text.is_empty() {
            continue;
        }
        let mine = row.get("mine").and_then(|x| x.as_bool()).unwrap_or(false);
        let role = if mine { "user" } else { "assistant" };
        history.push(serde_json::json!({ "role": role, "content": text }));
    }
    // A bounded window: the last forty turns. A conversation that runs for hours must not
    // grow the request without a limit, and the engine keeps its own record of every turn.
    if history.len() > 40 {
        history.drain(..history.len() - 40);
    }
    if !history.is_empty() {
        body["messages"] = serde_json::Value::Array(history);
    }
    if !files.is_empty() {
        // The engine's own contract: an image is bytes as base64 with its mime, a text
        // file is its text, and anything else is refused there by name. The limits are
        // the engine's (ten files, eight megabytes) and are enforced before this point.
        match build_attachments(files) {
            Ok(list) => body["attachments"] = serde_json::Value::Array(list),
            Err(said) => return (said, String::new(), 0, String::new(), String::new(), true),
        }
    }
    if let Some(model) = chosen {
        // A named model is the person's choice, and it goes as the engine's own model
        // object: the engine decides whether it can spend it, the screen does not.
        body["model"] = model.clone();
    }
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(std::time::Duration::from_secs(10))
        .build();
    // What the app sends, so it can be compared with what the engine sends on: the roles,
    // the model it named, and whether the question travels as `message` or `messages`.
    // No token is in this line.
    eprintln!("app chat body: {body}");
    let resp = match agent
        .post(&url)
        .set("Authorization", &format!("Bearer {token}"))
        .set("Content-Type", "application/json")
        .send_string(&body.to_string())
    {
        Ok(r) => r,
        // An answer with an error status is not the same as no answer at all. The
        // engine was reachable and said 503 (no provider could answer), and a screen
        // that says "cannot reach the engine" then is telling the person something
        // false about their own machine.
        Err(ureq::Error::Status(code, response)) => {
            // The body says why: no_verified_key, local_model_preparing with real progress,
            // local_model_unavailable with the reason. The whole body goes to the log; the
            // person reads one sentence in their own language, in the place the answer
            // would have been - no new element, the same line with the right words.
            let body = response.into_string().unwrap_or_default();
            eprintln!("engine answered POST {url} with HTTP {code}: {}",
                      body.chars().take(400).collect::<String>());
            let parsed: serde_json::Value =
                serde_json::from_str(&body).unwrap_or(serde_json::Value::Null);
            let code_name = parsed
                .pointer("/error/code")
                .and_then(|x| x.as_str())
                .unwrap_or("");
            let (ar, en) = match code_name {
                "local_model_preparing" => {
                    // The numbers are the engine's own: received and total bytes of the
                    // download it is running. Nothing is invented when they are absent.
                    let mib = |key: &str| {
                        parsed
                            .pointer(&format!("/local/progress/{key}"))
                            .and_then(|x| x.as_u64())
                            .map(|bytes| bytes / (1 << 20))
                    };
                    match (mib("received"), mib("total")) {
                        (Some(done), Some(all)) if all > 0 => (
                            format!("بننزّل الموديل المحلي مرة واحدة ({all} ميجا) — {done} من {all}. جرّب تاني بعد شوية."),
                            format!("Downloading the local model once ({all} MiB) - {done} of {all}. Try again shortly."),
                        ),
                        _ => (
                            "بننزّل الموديل المحلي مرة واحدة. جرّب تاني بعد شوية.".to_string(),
                            "Downloading the local model once. Try again shortly.".to_string(),
                        ),
                    }
                }
                "local_model_unavailable" => (
                    "الموديل المحلي مش قادر يشتغل على الجهاز ده. افتح الإعدادات وشوف السبب.".to_string(),
                    "The local model cannot run on this machine. Open settings for the reason.".to_string(),
                ),
                "no_verified_key" => (
                    "مفيش مفتاح متحقق لسه. اضبط مفتاح من شاشة المفاتيح وجرّب تاني.".to_string(),
                    "No key has been verified yet. Set one on the keys screen and try again.".to_string(),
                ),
                _ if code == 503 => (
                    "المحرّك شغال بس مش قادر يرد دلوقتي. جرّب تاني.".to_string(),
                    "The engine is running but cannot answer right now. Try again.".to_string(),
                ),
                // A refusal that names its cause is not a retry: the engine's own
                // sentence is the one that says which file and why, so it goes to the
                // person and no retry is offered for something a retry cannot change.
                "bad_request" | "empty_message" => {
                    let said = parsed.pointer("/error/message").and_then(|x| x.as_str()).unwrap_or("");
                    if said.trim().is_empty() {
                        ("المحرّك رفض الطلب.".to_string(), "The engine refused the request.".to_string())
                    } else {
                        (said.to_string(), said.to_string())
                    }
                }
                _ => (
                    "المحرّك ردّ بخطأ. جرّب تاني.".to_string(),
                    "The engine answered with an error. Try again.".to_string(),
                ),
            };
            return (trf(ar, en), String::new(), 0, String::new(), String::new(), false);
        }
        Err(e) => {
            eprintln!("engine did not answer POST {url}: {e}");
            return (
                trf("مش قادر أوصل للمحرّك. اتأكد إنه شغال وجرّب تاني.".to_string(),
                    "Cannot reach the engine. Check that it is running and try again.".to_string()),
                String::new(), 0, String::new(), String::new(), true,
            );
        }
    };
    let mut text = String::new();
    let mut model = String::new();
    let mut tokens = 0u32;
    let mut aside = String::new();
    for line in BufReader::new(resp.into_reader()).lines().map_while(Result::ok) {
        let Some(payload) = line.strip_prefix("data: ") else { continue };
        let Ok(frame) = serde_json::from_str::<serde_json::Value>(payload) else { continue };
        match frame.get("event").and_then(|x| x.as_str()).unwrap_or("") {
            "delta" => {
                if let Some(d) = frame.get("text").and_then(|x| x.as_str()) {
                    text.push_str(d);
                }
            }
            // The engine can move the window itself: a screen, the language, a drawing. It
            // says which before the answer, so the person reads the sentence on the page it
            // is about. The frame carries a name, and the window checks it against its own
            // short list below - a model's sentence reaches the engine, not this match.
            "ui" => {
                if let Some(f) = on_ui {
                    f(&frame);
                }
            }
            "done" => {
                if let Some(t) = frame.get("text").and_then(|x| x.as_str()) {
                    if !t.is_empty() {
                        text = t.to_string();
                    }
                }
                model = frame.get("model").and_then(|x| x.as_str()).unwrap_or("").to_string();
                // The engine says which model it took and why; the screen repeats its
                // words rather than inventing a reason of its own.
                // The engine owns the decision and sends a code for it; the Arabic is
                // this screen's job, so nothing is translated from free prose.
                let code = frame.get("why_code").and_then(|x| x.as_str()).unwrap_or("");
                let arabic = arabic_reason(code);
                if !arabic.is_empty() {
                    model = format!("{model} · {arabic}");
                }
                tokens = frame
                    .get("usage")
                    .and_then(|u| u.get("total_tokens"))
                    .and_then(|x| x.as_u64())
                    .unwrap_or(0) as u32;
                // What the engine could not use came back with the answer rather than
                // taking the question down with it. The screen says which file and why,
                // in Arabic, from the reason code - the engine's own sentence is the
                // fallback, never the first thing a person reads.
                if let Some(items) = frame.get("set_aside").and_then(|x| x.as_array()) {
                    let line = aside_line(items);
                    if !line.is_empty() {
                        aside = line;
                    }
                }
            }
            "notice" => {
                // The engine says when it moved to another model, and until now the screen
                // dropped every one of those frames: four fallbacks in a row in the log read
                // as four ordinary answers. One line, under the reply, naming what took over.
                let from = frame.get("fell_back_from").and_then(|x| x.as_str()).unwrap_or("");
                let to = frame.get("fell_back_to").and_then(|x| x.as_str()).unwrap_or("");
                if !from.is_empty() && !to.is_empty() {
                    let line = trf(format!("الموديل {from} مردّش، فاتحوّل لـ {to}."),
                                   format!("{from} did not answer, so it switched to {to}."));
                    aside = if aside.is_empty() { line } else { format!("{aside} · {line}") };
                }
            }
            "image_intent" => {
                let prompt = frame.get("prompt").and_then(|x| x.as_str()).unwrap_or("").to_string();
                if let Some(say) = status {
                    say(&tr("بجهّز الصورة…", "Preparing the picture…"));
                }
                let (line, path) = ask_image(&prompt, status);
                return (line, String::new(), 0, path, String::new(), false);
            }
            "status" => {
                // A turn that answers by running a tool has no words in it yet. The engine
                // says so in the stream - which tool, and that this is work rather than an
                // answer - and the screen repeats it while the wait lasts. An empty bubble
                // that fills seconds later reads as a hang, which is the one thing this
                // program cannot afford to look like.
                if frame.get("tool_turn").and_then(|x| x.as_bool()).unwrap_or(false) {
                    let names: Vec<String> = frame
                        .get("tools")
                        .and_then(|x| x.as_array())
                        .map(|a| a.iter().filter_map(|t| t.as_str()).map(str::to_string).collect())
                        .unwrap_or_default();
                    let joined = names.join(", ");
                    let line = if joined.is_empty() {
                        tr("الموديل بيستخدم أداة بدل ما يجاوب لسه…",
                           "The model is using a tool rather than answering yet…").to_string()
                    } else {
                        trf(format!("الموديل بيستخدم {joined} بدل ما يجاوب لسه…"),
                            format!("The model is using {joined} rather than answering yet…"))
                    };
                    if let Some(say) = status {
                        say(&line);
                    }
                }
            }
            "error" => {
                let m = frame.get("message").and_then(|x| x.as_str()).unwrap_or("خطأ");
                // A provider that answers 401 to a request with no key is not a broken
                // app: it is a provider asking for an account. The screen says that,
                // with the two things the person can actually do, and keeps the
                // engine's own sentence underneath.
                if m.contains("401") {
                    return (
                        format!("المزوّد المجاني طلب مفتاح، فمفيش رد. عندك اختيارين: ضيف مفتاحك من شاشة المفاتيح، أو نزّل الموديل المحلي من الإعدادات.\n(كلام المحرّك: {m})"),
                        String::new(),
                        0,
                        String::new(),
                        String::new(),
                        false,
                    );
                }
                return (m.to_string(), String::new(), 0, String::new(), String::new(), false);
            }
            _ => {}
        }
    }
    if text.is_empty() {
        return (String::from(tr("المحرّك مارجعش نص", "the engine returned no text")), model, tokens, String::new(), aside, false);
    }
    (text, model, tokens, String::new(), aside, false)
}


// ---------------- the engine, over its own HTTP ----------------

fn session() -> Result<(String, String), String> {
    let path = std::env::var("PROTO_SESSION").unwrap_or_default();
    let raw = std::fs::read_to_string(&path).map_err(|e| { eprintln!("no session at {path:?}: {e}"); trf("مفيش جلسة للمحرّك.".to_string(), "There is no engine session.".to_string()) })?;
    let v: serde_json::Value = serde_json::from_str(&raw).map_err(|e| { eprintln!("session not readable: {e}"); tr("ملف الجلسة مش مقروء.", "The session file cannot be read.").to_string() })?;
    let end = v.get("endpoint").and_then(|x| x.as_str()).unwrap_or("").to_string();
    let tok = v.get("token").and_then(|x| x.as_str()).unwrap_or("").to_string();
    Ok((end, tok))
}

/// The ceiling for an ordinary engine call: a stalled call has to end, and every caller
/// of this used to run on the UI thread.
const HTTP_TIMEOUT_SECONDS: u64 = 25;

/// The ceiling for a call that runs a model. The engine gives whisper 300 seconds for the
/// same work, so a window that gave up at 25 reported "cannot reach the engine" while the
/// engine was still transcribing into a socket nobody was reading: a fixed ceiling turning
/// slow into broken. Any route whose engine side is measured in minutes takes this one.
const HTTP_MODEL_TIMEOUT_SECONDS: u64 = 320;

fn http(method: &str, path: &str, body: Option<&serde_json::Value>) -> Result<(u16, Option<serde_json::Value>), String> {
    http_with_timeout(method, path, body, HTTP_TIMEOUT_SECONDS)
}

/// The same call with its own ceiling, so the next slow route does not inherit the wrong
/// number by sitting on the generic one.
fn http_with_timeout(method: &str, path: &str, body: Option<&serde_json::Value>, seconds: u64)
    -> Result<(u16, Option<serde_json::Value>), String> {
    let (end, tok) = session()?;
    let url = format!("{end}{path}");
    // A connect timeout alone leaves a call that connected and then never answered
    // waiting forever. The overall timeout is the one that ends a stalled call.
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(std::time::Duration::from_secs(10))
        .timeout(std::time::Duration::from_secs(seconds))
        .build();
    let req = agent.request(method, &url).set("Authorization", &format!("Bearer {tok}"));
    let resp = match body {
        Some(b) => req.set("Content-Type", "application/json").send_string(&b.to_string()),
        None => req.call(),
    };
    let (code, raw) = match resp {
        Ok(r) => (r.status(), r.into_string().unwrap_or_default()),
        Err(ureq::Error::Status(code, r)) => (code, r.into_string().unwrap_or_default()),
        Err(e) => { eprintln!("{e}"); return Err(tr("مش قادر أوصل للمحرّك.", "Cannot reach the engine.").to_string()); }
    };
    Ok((code, serde_json::from_str(&raw).ok()))
}

/// The contestants are the models the engine lists for the providers it can call.
///
/// Three rules, and each one is an order of his:
/// - Eight is the arena. This list used to stop at five whatever the engine offered, and the
///   eight-model panel the engine already runs could never be reached from this screen.
/// - He picks the models, or leaves the choice to the engine. Picking is the tick on the keys
///   page: a ticked model takes part, an unticked one does not. Nothing ticked means he left it
///   to the engine, and each card then asks for the model the engine picks - the same rule the
///   chat uses when it names no model - instead of this screen choosing one for him.
/// - Nothing is invented here: a provider this engine cannot call is not on the panel, and an
///   empty list means the screen says so.
fn contestants(limit: usize) -> Vec<serde_json::Value> {
    let mut per_provider: Vec<Vec<serde_json::Value>> = Vec::new();
    let mut automatic: Vec<serde_json::Value> = Vec::new();
    let Ok((code, providers)) = http("GET", "/v1/providers", None) else { return automatic };
    if code != 200 {
        return automatic;
    }
    let Some(rows) = providers.as_ref().and_then(|v| v.get("providers")).and_then(|x| x.as_array()) else {
        return automatic;
    };
    for p in rows {
        let id = p.get("id").and_then(|x| x.as_str()).unwrap_or("");
        let base = p.get("api_base").and_then(|x| x.as_str()).unwrap_or("");
        if id.is_empty() {
            continue;
        }
        // Only a provider this engine can actually call goes on the panel. Offering a model
        // whose provider has no key builds a round that cannot run: every call fails, fewer
        // than two answer, and the person gets a refusal after waiting instead of being told
        // before it starts. A keyless provider (the local model, the free chains) is callable
        // by definition and stays.
        let has_key = p.get("has_key").and_then(|x| x.as_bool()).unwrap_or(false);
        let keyless = p.get("keyless").and_then(|x| x.as_bool()).unwrap_or(false);
        if !has_key && !keyless {
            continue;
        }
        // The engine's own choice, one card per provider, kept for the case where he has not
        // ticked a single model: an empty `model` is how the engine is asked to choose.
        automatic.push(serde_json::json!({
            "name": format!("{id}/{}", tr("تلقائي", "automatic")), "provider": id,
            "base_url": base, "model": ""
        }));
        let Ok((c, models)) = http("GET", &format!("/v1/providers/{id}/models"), None) else { continue };
        if c != 200 {
            continue;
        }
        let list = models
            .as_ref()
            .and_then(|v| v.get("models").or_else(|| v.get("data")))
            .and_then(|x| x.as_array())
            .cloned()
            .unwrap_or_default();
        let mut mine: Vec<serde_json::Value> = Vec::new();
        for m in list {
            let mid = m.get("id").and_then(|x| x.as_str()).or_else(|| m.as_str()).unwrap_or("");
            if mid.is_empty() || !is_ticked(id, mid) {
                continue;
            }
            mine.push(serde_json::json!({
                "name": format!("{id}/{mid}"), "provider": id, "base_url": base, "model": mid
            }));
        }
        if !mine.is_empty() {
            per_provider.push(mine);
        }
    }
    // One from each provider, then the second from each, and so on: two providers still take
    // turns, and a provider that lists eight models can fill the arena on its own instead of
    // being cut at four.
    let mut out: Vec<serde_json::Value> = Vec::new();
    let mut depth = 0;
    'fill: loop {
        let mut took = false;
        for list in &per_provider {
            if let Some(row) = list.get(depth) {
                out.push(row.clone());
                took = true;
                if out.len() >= limit {
                    break 'fill;
                }
            }
        }
        if !took {
            break;
        }
        depth += 1;
    }
    if out.is_empty() {
        automatic.truncate(limit);
        return automatic;
    }
    out
}

/// The models this round asks, in the order it asks them: the four in front, and the
/// whole set. The order turns by one each round, so the same model is not always the
/// first card the judge reads.
fn round_models(round: usize, n: usize) -> (Vec<serde_json::Value>, Vec<serde_json::Value>,
                                            Option<serde_json::Value>) {
    let all = turn_order(contestants(9), round);
    let (contestants_in_round, judge) = split_round(&all, n);
    (contestants_in_round.clone(), contestants_in_round, judge)
}

/// A round of n, and the model after them as the judge.
///
/// The judge is his, not the engine's: it is the model that follows the round. When the engine
/// has no model left over, the round is still the round he chose and nobody is named as judge -
/// the engine then judges with one of its own, and the page says so in words.
fn split_round(all: &[serde_json::Value], n: usize) -> (Vec<serde_json::Value>, Option<serde_json::Value>) {
    let n = n.clamp(2, 8).min(all.len());
    let contestants: Vec<serde_json::Value> = all.iter().take(n).cloned().collect();
    let judge = if all.len() > n { all.get(n).cloned() } else { None };
    (contestants, judge)
}

/// The order this round asks in: the list turned by one each round, so the model that was
/// first last time is not first again. Position carries no signal about which model it is.
fn turn_order(mut list: Vec<serde_json::Value>, round: usize) -> Vec<serde_json::Value> {
    if !list.is_empty() {
        let turn = round % list.len();
        list.rotate_left(turn);
    }
    list
}

/// Draws the row of four that is in front: the first four, or the ones behind them.
fn push_page(ui: &AppWindow, all: &[Card], second: bool) {
    set_cards(ui, page_slice(all, second));
}

/// Which card a press landed on: the card in front, or the one the swap brought forward. The row
/// holds four, so a press is that card's position plus four once the rows have turned over.
fn card_slot(index: i32, second: bool) -> usize {
    index.max(0) as usize + if second { 4 } else { 0 }
}

/// What the page draws: the four in front. His reference puts four cards in one row and reaches
/// the other four with «بدّل النماذج», so the swap shows the second four and nothing else - never
/// more cards than the row holds, and never a card that was not run.
fn page_slice(all: &[Card], second: bool) -> Vec<Card> {
    let from = if second { all.len().min(4) } else { 0 };
    let to = if second { all.len().min(8) } else { all.len().min(4) };
    all[from..to].to_vec()
}

/// One round of the arena, from the press to the cards. `whole` sends the question to every
/// model the engine lists; otherwise it goes to the four in front. A refusal from the engine
/// for want of permission is not silence: it leaves the page in a state where the same
/// control records the permission and runs the question it was holding.
fn start_round(ui_weak: slint::Weak<AppWindow>, run_id: std::sync::Arc<std::sync::Mutex<String>>,
               all_cards: std::sync::Arc<std::sync::Mutex<Vec<Card>>>,
               page: std::sync::Arc<std::sync::atomic::AtomicBool>,
               round: std::sync::Arc<std::sync::atomic::AtomicUsize>,
               need: std::sync::Arc<std::sync::atomic::AtomicBool>,
               question: String) {
    let round_for_work = round.clone();
    // Whether this round has a judge of his choosing or the engine's. It is said on the page:
    // a round judged by a model he did not pick is not the round he asked for, and silence
    // about it would make the screen claim a thing that is not true.
    let judge_missing = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    let judge_missing_work = judge_missing.clone();
    off(ui_weak, move || {
        let n = ARENA_PICK.load(std::sync::atomic::Ordering::Relaxed).clamp(2, 8) as usize;
        let (visible, everything, judge) = round_models(
            round_for_work.load(std::sync::atomic::Ordering::Relaxed), n);
        let total = everything.len();
        if judge.is_none() && total < n + 1 {
            judge_missing_work.store(true, std::sync::atomic::Ordering::Relaxed);
        }
        let ask = visible.clone();
        if need.load(std::sync::atomic::Ordering::Relaxed) {
            // The words are the interface's, and the engine reads them as such: granting is
            // itself gated by the automation setting, so on a fresh install this answers 403
            // and the person has to give the permission in his own words in the chat. The
            // answer is carried back rather than swallowed, because a press that says nothing
            // is the defect this branch used to be.
            let words = tr("شغل الموافقة تلقائي", "run the approval automatically").to_string();
            match http("POST", "/v1/permissions/grant", Some(&serde_json::json!({ "words": words }))) {
                Ok((200, _)) => {}
                Ok((code, v)) => {
                    let why = v.as_ref()
                        .and_then(|x| x.get("error"))
                        .and_then(|e| e.get("message"))
                        .and_then(|m| m.as_str())
                        .unwrap_or("")
                        .to_string();
                    return (Round { code, run: None, why, code_name: String::new(), failed: Vec::new() },
                            true, total);
                }
                Err(e) => return (Round { code: 0, run: None, why: e, code_name: String::new(),
                                          failed: Vec::new() }, true, total),
            }
        }
        match ask_arena(&question, ask, judge) {
            Ok(round) => (round, false, total),
            Err(e) => (Round { code: 0, run: None, why: e, code_name: String::new(), failed: Vec::new() }, false, total),
        }
    }, move |ui, res| {
        let (answer, refused, total) = res;
        // `answer`, not `round`: the counter that turns the order is also called round, and
        // shadowing it here is what made this file fail to compile with a struct that has no
        // fetch_add.
        let Round { code, run, why, code_name, failed } = answer;
        ui.set_arena_need_permission(code == 403 && !refused);
        if judge_missing.load(std::sync::atomic::Ordering::Relaxed) {
            // Said before anything else about the round: the judge is the engine's, not his.
            ui.set_arena_status(trf(
                "الحكم في الجولة دي مش من اختيارك: الموديلات على المحرّك أقل من العدد المختار + حكم، فالمحرّك بيحكم بموديل من عنده.".to_string(),
                "This round's judge is not one you chose: the engine has fewer models than the round plus a judge, so it judges with a model of its own.".to_string()).into());
        }
        // The number beside الساحة is how many models the engine lists, not how many
        // answered: a round of four on an install of eight still says eight.
        // The pill carries the round's size - four unless he chose otherwise - not the whole
        // list: the number on it is the number that will run.
        let picked = ui.get_arena_pick().clamp(2, 8).min(total.max(2) as i32);
        ui.set_arena_count_text(digits(&format!("{picked}")).into());
        if refused {
            // What came back, in the open: the code and the engine's own words. The route that
            // grants is gated by the automation setting, so this is where a person learns that
            // the permission has to be given in the chat rather than here.
            let said = if why.is_empty() {
                trf(format!("المحرّك مردّش على الإذن ({code})"), format!("the engine did not record the permission ({code})"))
            } else {
                why.clone()
            };
            ui.set_arena_status(said.clone().into());
            ui.set_arena_engine(format!("{said} ({code})").into());
            return;
        }
        let Some(run) = run else {
            if code_name == "no_models" {
                // Nothing to compete, and the reason is the person's next step rather than a
                // status code: the arena needs two providers that have a key.
                ui.set_arena_status(trf(
                    "الساحة محتاجة مزوّدين اتنين على الأقل عندهم مفاتيح، ومفيش ولا واحد دلوقتي. حط مفتاح من صفحة المفاتيح، وبعدها ارجع هنا.".to_string(),
                    "The arena needs at least two providers with keys, and none has one yet. Set a key on the keys page, then come back here.".to_string()).into());
                ui.set_arena_engine("".into());
                ui.set_arena_can_approve(false);
                return;
            }
            if code_name == "not_enough_answers" {
                // The refusal an install with no keys reaches every time. The page says what
                // happened and which models it happened to, rather than printing the engine's
                // English sentence with a status code after it.
                let head = tr("مفيش إجابتين من الموديلات، فمفيش حاجة أقيّمها.",
                              "Fewer than two models answered, so there is nothing to review.").to_string();
                let who = if failed.is_empty() {
                    String::new()
                } else {
                    let named: Vec<String> = failed.iter().take(6)
                        .map(|(m, w)| format!("{m} — {w}")).collect();
                    trf(format!(" اللي مردّش: {}", named.join(" · ")),
                        format!(" Not answered: {}", named.join(" · "))).to_string()
                };
                ui.set_arena_status(format!("{head}{who}").into());
                ui.set_arena_engine(trf(format!("كلام المحرّك: {why}"), format!("the engine says: {why}")).into());
                ui.set_arena_can_approve(false);
                return;
            }
            let line = if code == 403 {
                tr("المحرّك محتاج إذنك مرة واحدة، وبتديهاله في المحادثة: اكتب «شغل الموافقة تلقائي» وابعتها، وبعدها ارجع هنا وابعت تاني.",
                   "The engine needs your permission once, and you give it in the chat: write \"run the approval automatically\" and send it, then come back here and send again.").to_string()
            } else if why.is_empty() {
                trf(format!("المحرّك مردّش على الطلب ({code})"), format!("the engine did not answer the request ({code})"))
            } else {
                tr("المحرّك رفض الطلب، والسبب تحت في التفاصيل", "The engine refused the request. The reason is below, in the details.").to_string()
            };
            ui.set_arena_status(page_digits(&line).into());
            ui.set_arena_engine(format!("{why} ({code})").into());
            ui.set_arena_can_approve(false);
            return;
        };
        // The round as a report, in the folder the Reports page reads: the question it was
        // asked, the judge's verdict and why, and how many models answered. One file per
        // round, so the page lists rounds and chat turns together instead of only one of them.
        {
            let asked = run.pointer("/question").and_then(|x| x.as_str()).unwrap_or("");
            let winner = run.pointer("/arena/judge/winner").and_then(|x| x.as_str()).unwrap_or("");
            let reasons = run.pointer("/arena/judge/reasons").and_then(|x| x.as_str()).unwrap_or("");
            let answered = run.get("models").and_then(|x| x.as_array()).map(|a| a.len()).unwrap_or(0);
            let who = if winner.is_empty() { "no verdict".to_string() } else { winner.to_string() };
            report_write_turn(asked, reasons, &format!("arena · {who}"), answered as u32);
        }
        ui.set_arena_need_permission(false);
        let id = run.get("run_id").and_then(|x| x.as_str()).unwrap_or("").to_string();
        if let Ok(mut held) = run_id.lock() {
            *held = id.clone();
        }
        let line = apply_arena(ui, &run);
        // The four in front come from what was drawn, so the page cannot claim a model it
        // did not run, and the count beside الساحة is the engine's own list.
        if let Some(vm) = ui.get_cards().as_any().downcast_ref::<slint::VecModel<Card>>() {
            let drawn: Vec<Card> = (0..vm.row_count()).filter_map(|i| vm.row_data(i)).collect();
            if let Ok(mut held) = all_cards.lock() {
                *held = drawn.clone();
            }
            page.store(false, std::sync::atomic::Ordering::Relaxed);
            ui.set_arena_page_two(false);
            push_page(ui, &drawn, false);
            ui.set_arena_has_more(drawn.len() > 4);
        }
        round.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        ui.set_arena_status(page_digits(&line).into());
    });
}

/// One question to one model, for the card that was pressed. Not an arena run: a single
/// answer, in the card it belongs to, so the judge can single a model out instead of only
/// comparing the whole set.
/// A question for the judge alone: the engine picks the judge the way the arena does and
/// runs that one model. Nothing here names a competitor, and the round is not re-run.
fn ask_judge(question: &str) -> Result<String, String> {
    let body = serde_json::json!({ "request": question, "models": [],
                                   "messages": [{ "role": "user", "content": question }],
                                   "judge_only": true });
    let (code, v) = http("POST", "/v1/runs", Some(&body))?;
    if code != 200 {
        let why = v.as_ref().and_then(|x| x.get("error")).and_then(|e| e.get("message"))
            .and_then(|x| x.as_str()).unwrap_or("").to_string();
        return Err(if why.is_empty() { format!("({code})") } else { format!("{why} ({code})") });
    }
    let m = v.as_ref().and_then(|x| x.get("run")).and_then(|r| r.get("models"))
        .and_then(|x| x.as_array()).and_then(|a| a.first()).cloned().unwrap_or_default();
    let out = m.get("output").and_then(|x| x.as_str()).unwrap_or("").trim().to_string();
    let err = m.get("error").and_then(|x| x.as_str()).unwrap_or("").trim().to_string();
    if out.is_empty() && !err.is_empty() {
        return Err(err);
    }
    Ok(out)
}

fn ask_one(question: &str, name: &str) -> Result<(String, String), String> {
    let spec = contestants(8).into_iter()
        .find(|m| m.get("name").and_then(|x| x.as_str()) == Some(name))
        .ok_or_else(|| tr("الموديل ده مش في قايمة المحرّك دلوقتي", "that model is not in the engine's list now").to_string())?;
    let body = serde_json::json!({ "request": question, "models": [spec],
                                   "messages": [{ "role": "user", "content": question }] });
    let (code, v) = http("POST", "/v1/runs", Some(&body))?;
    if code != 200 {
        let why = v.as_ref().and_then(|x| x.get("error")).and_then(|e| e.get("message"))
            .and_then(|x| x.as_str()).unwrap_or("").to_string();
        return Err(if why.is_empty() { format!("({code})") } else { format!("{why} ({code})") });
    }
    let m = v.as_ref().and_then(|x| x.get("run")).and_then(|r| r.get("models"))
        .and_then(|x| x.as_array()).and_then(|a| a.first()).cloned().unwrap_or_default();
    Ok((m.get("output").and_then(|x| x.as_str()).unwrap_or("").to_string(),
        m.get("error").and_then(|x| x.as_str()).unwrap_or("").to_string()))
}

/// What the round came back as: the status, the run if there is one, the engine's own words,
/// the error code, and one line per model that did not answer.
struct Round {
    code: u16,
    run: Option<serde_json::Value>,
    why: String,
    code_name: String,
    failed: Vec<(String, String)>,
}

/// One model's failure in the page's own words. The engine's text is a class name and a
/// sentence in English; what a person needs is which condition they are in.
fn reason_in_words(error: &str, status: Option<i64>) -> String {
    let low = error.to_lowercase();
    if low.contains("no key") || low.contains("keystore") || low.contains("no_key") {
        return tr("مفيش مفتاح للمزوّد ده", "this provider has no key").to_string();
    }
    if low.contains("auth") || status == Some(401) {
        return tr("المفتاح مرفوض", "the key was refused").to_string();
    }
    if status == Some(403) {
        return tr("المزوّد رفض الطلب", "the provider refused the request").to_string();
    }
    if status == Some(429) {
        return tr("المزوّد بيحدّد عدد الطلبات", "the provider is rate limiting").to_string();
    }
    if low.contains("timeout") || low.contains("timed out") {
        return tr("المزوّد ماردّش في الوقت", "the provider did not answer in time").to_string();
    }
    if low.contains("connect") || low.contains("resolve") || low.contains("network") {
        return tr("مفيش اتصال بالمزوّد", "the provider could not be reached").to_string();
    }
    match status {
        Some(code) => trf(format!("المزوّد رد {}", code), format!("the provider answered {}", code)),
        None => tr("مردّش", "no answer").to_string(),
    }
}

fn ask_arena(question: &str, models: Vec<serde_json::Value>,
             judge: Option<serde_json::Value>) -> Result<Round, String> {
    if models.is_empty() {
        return Ok(Round {
            code: 0, run: None, code_name: "no_models".into(),
            why: tr("مفيش مزوّد متأكد على المحرّك، فمفيش متسابقين",
                    "no provider is confirmed on the engine, so there is nothing to compete").into(),
            failed: Vec::new(),
        });
    }
    // The judge is named, not left to the engine: it is the model after the round, and the
    // engine keeps it out of the contest so it is not judging its own answer.
    let judge_name = judge.as_ref()
        .and_then(|j| j.get("model").and_then(|x| x.as_str()).map(|m| m.to_string()))
        .unwrap_or_default();
    let mut body = serde_json::json!({ "request": question, "models": models, "arena": true });
    if !judge_name.is_empty() {
        body["judge"] = serde_json::Value::String(judge_name);
    }
    // The judge goes as a whole spec, not only as a name: the engine then runs exactly the
    // model the panel names, instead of looking a name up and judging with its own when the
    // lookup misses. The name stays in the body for the record.
    if let Some(j) = judge.as_ref() {
        let field = |k: &str| j.get(k).and_then(|x| x.as_str()).unwrap_or("").to_string();
        body["judge_spec"] = serde_json::json!({
            "name": field("name"), "provider": field("provider"),
            "base_url": field("base_url"), "model": field("model"),
        });
    }
    let (code, v) = http("POST", "/v1/runs", Some(&body))?;
    let why = v.as_ref()
        .and_then(|x| x.get("error"))
        .and_then(|e| e.get("message"))
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .to_string();
    let code_name = v.as_ref()
        .and_then(|x| x.get("error"))
        .and_then(|e| e.get("code"))
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .to_string();
    // The engine names each model's own failure on a refusal. That list is what turns
    // "fewer than two answered" into "these three have no key".
    let failed: Vec<(String, String)> = v.as_ref()
        .and_then(|x| x.get("models"))
        .and_then(|m| m.as_array())
        .map(|rows| rows.iter().filter_map(|r| {
            let name = r.get("model").and_then(|x| x.as_str()).unwrap_or("").to_string();
            let error = r.get("error").and_then(|x| x.as_str()).unwrap_or("").to_string();
            let status = r.get("status").and_then(|x| x.as_i64());
            let answered = r.get("output_len").and_then(|x| x.as_i64()).unwrap_or(0) > 0;
            if name.is_empty() || (answered && error.is_empty()) {
                return None;
            }
            Some((name, reason_in_words(&error, status)))
        }).collect())
        .unwrap_or_default();
    Ok(Round { code, run: v.and_then(|x| x.get("run").cloned()), why, code_name, failed })
}

/// The gate: the engine decides, and its answer is what the line says.
fn approve_run(run_id: &str) -> (u16, String) {
    match http("POST", &format!("/v1/runs/{run_id}/approve"), Some(&serde_json::json!({}))) {
        Ok((200, Some(v))) => {
            let status = v.get("run").and_then(|r| r.get("status")).and_then(|x| x.as_str()).unwrap_or("");
            // The engine's state name is a field name; it goes through the one table that turns
            // it into words, the same way the arena's own status line does.
            let (state_ar, state_en) = state_words(status);
            (200, trf(format!("اتنفّذ · الحالة: {state_ar}"), format!("ran · state: {state_en}")))
        }
        Ok((code, v)) => {
            let msg = v
                .as_ref()
                .and_then(|x| x.get("error"))
                .and_then(|e| e.get("message"))
                .and_then(|x| x.as_str())
                .map(|x| x.to_string())
                .unwrap_or_else(|| tr("المحرّك رفض", "the engine refused"));
            (code, trf(format!("مرفوض ({code}): {msg}"), format!("refused ({code}): {msg}")))
        }
        Err(e) => (0, no_connection(&e)),
    }
}


/// When each provider was last asked. A state without an age is a claim from an
/// unknown time: a key that answered last week and was revoked since reads exactly
/// like a key that answered a minute ago, and that is the shape of "stored, looked
/// fine, did not work".
fn checks_path() -> std::path::PathBuf {
    let mut p = prefs_path();
    p.set_file_name("key_checks.json");
    p
}

/// One writer at a time: two checks answering together used to read the same file and
/// write it back, and one of the two entries was lost.
fn checks_lock() -> &'static std::sync::Mutex<()> {
    static LOCK: std::sync::OnceLock<std::sync::Mutex<()>> = std::sync::OnceLock::new();
    LOCK.get_or_init(|| std::sync::Mutex::new(()))
}

fn note_check(id: &str) {
    // A clock that cannot be read writes nothing. Writing 0 would read as "20833 days ago",
    // which is a worse lie than no timestamp at all.
    let Some(now) = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH).ok().map(|d| d.as_secs()) else { return };
    let _guard = checks_lock().lock();
    let path = checks_path();
    let raw = std::fs::read_to_string(&path).unwrap_or_default();
    let mut v: serde_json::Value = serde_json::from_str(&raw).unwrap_or_else(|_| serde_json::json!({}));
    if !v.is_object() {
        v = serde_json::json!({});
    }
    v[id] = serde_json::Value::from(now);
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let _ = std::fs::write(&path, v.to_string());
}

fn last_check(id: &str) -> Option<u64> {
    let raw = std::fs::read_to_string(checks_path()).ok()?;
    let v: serde_json::Value = serde_json::from_str(&raw).ok()?;
    v.get(id).and_then(|x| x.as_u64())
}

/// One unit of age, counted properly in both languages.
///
/// English needs its singular back (one hour, one day). Arabic needs the dual, which is a
/// form of its own - ساعتين, دقيقتين, يومين - and then the plural for three to ten. The
/// number is printed only where Arabic prints it: 1 and 2 carry it inside the word.
fn age_unit(n: u64, ar_one: &str, ar_two: &str, ar_few: &str, ar_many: &str, en_one: &str, en_many: &str) -> String {
    if n == 1 {
        trf(ar_one.to_string(), format!("1 {en_one}"))
    } else if n == 2 {
        trf(ar_two.to_string(), format!("2 {en_many}"))
    } else if n <= 10 {
        // The count in the page's own digits, the same way every other count on the page is
        // written: a card reading «آخر نداء رد · 3 أيام» beside a chip reading «٣» is two
        // numbering systems on one screen.
        trf(format!("{} {ar_few}", digits(&format!("{n}"))), format!("{n} {en_many}"))
    } else {
        trf(format!("{} {ar_many}", digits(&format!("{n}"))), format!("{n} {en_many}"))
    }
}

/// How long ago, in words a person reads. Nothing here rounds a week into "now", and a
/// timestamp ahead of the clock is not "now" either: a clock that moved backwards is a
/// reason to distrust the age, not to hide it.
fn age_words(ts: u64) -> String {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    if ts > now + 60 {
        return tr("الوقت على الجهاز مش مظبوط", "clock is off");
    }
    let mins = now.saturating_sub(ts) / 60;
    if mins < 2 {
        tr("دلوقتي", "just now")
    } else if mins < 60 {
        age_unit(mins, "دقيقة واحدة", "دقيقتين", "دقايق", "دقيقة", "minute", "minutes")
    } else if mins < 60 * 24 {
        let h = mins / 60;
        age_unit(h, "ساعة واحدة", "ساعتين", "ساعات", "ساعة", "hour", "hours")
    } else {
        let d = mins / (60 * 24);
        age_unit(d, "يوم واحد", "يومين", "أيام", "يوم", "day", "days")
    }
}

/// The engine's own state words, said in Arabic. An unknown word is shown as it
/// came rather than folded into a nicer one.
fn arabic_state(state: &str) -> String {
    match state {
        "verified" => tr("متأكد — آخر نداء رد", "confirmed — the last call answered").to_string(),
        "stored_unverified" => tr("مخزّن، لسه مااتأكدش", "stored, not confirmed yet").to_string(),
        "key_authenticated" => tr("المفتاح اتقبل من المزوّد، ولسه مفيش رد كامل", "the provider accepted the key, and there is no full answer yet").to_string(),
        "auth_failed" => tr("المفتاح مرفوض", "the key was refused").to_string(),
        "forbidden" => tr("المزوّد رفض الطلب", "the provider refused the request").to_string(),
        "rate_limited" => tr("المزوّد بيحدّد عدد الطلبات", "the provider is rate limiting").to_string(),
        "not_configured" => tr("مفيش مفتاح", "no key").to_string(),
        "unreachable" => tr("المزوّد مش واصل", "the provider is unreachable").to_string(),
        "" => tr("مفيش حالة", "no state").to_string(),
        other => other.to_string(),
    }
}

/// What the worker thread reads for one provider: plain data, all of it Send.
///
/// The window's own row type cannot cross a thread boundary - it carries a Slint image, and an
/// image is not Send - so the engine's answer travels as this and becomes a KeyRow on the event
/// loop, where the mark is loaded and attached.
struct KeyData {
    id: String,
    label: String,
    state: String,
    callable: bool,
    detail: String,
    light: i32,
    site: String,
    site_label: String,
    mark: String,
    tint: slint::Color,
    fingerprint: String,
    has_key: bool,
    models_count: i64,
    models_listed: bool,
}

/// The engine's provider table, kept where the search box can reach it without asking the
/// engine again for every keystroke. A Mutex is what lets the closures that must be Send use
/// it; the rows themselves never carry an image.

/// Six rows in the key store, for the harness: the picture's providers are a fixture in the
/// list model, and the popup reads the store, so without this the popup of a fixture provider
/// opens on an empty row - no letter, no site, which is exactly the state Amr described.
#[cfg(not(feature = "frames"))]
fn seed_key_store() {}

#[cfg(feature = "frames")]
fn seed_key_store() {
    if std::env::var("PROTO_KEY_STORE").is_err() {
        return;
    }
    let ids = std::env::var("PROTO_KEYS_IDS").unwrap_or_default();
    let mut rows: Vec<KeyData> = Vec::new();
    for id in ids.split(',').map(|x| x.trim()).filter(|x| !x.is_empty()) {
        let letter = id.chars().next().unwrap_or('?').to_uppercase().to_string();
        rows.push(KeyData {
            id: id.to_string(),
            label: id.to_string(),
            state: "verified".into(),
            callable: true,
            detail: "".into(),
            light: 1,
            site: format!("https://{id}.example/provider"),
            site_label: id.to_string(),
            mark: letter,
            tint: slint::Color::from_rgb_u8(0x8a, 0x93, 0xa3),
            fingerprint: "".into(),
            has_key: false,
            models_count: 0,
            models_listed: false,
        });
    }
    if let Ok(mut store) = key_store().lock() {
        *store = rows;
    }
    println!("PROTO_KEY_STORE seeded {} rows", key_store().lock().map(|s| s.len()).unwrap_or(0));
}

fn key_store() -> &'static std::sync::Mutex<Vec<KeyData>> {
    static STORE: std::sync::OnceLock<std::sync::Mutex<Vec<KeyData>>> = std::sync::OnceLock::new();
    STORE.get_or_init(|| std::sync::Mutex::new(Vec::new()))
}

/// Plain rows -> the window's rows, each provider's own mark attached here, on the event loop.
fn to_key_rows(data: Vec<KeyData>) -> Vec<KeyRow> {
    data.into_iter().map(|row| {
        let image = provider_mark(&row.id);
        // The state with its age, so "confirmed" cannot read as confirmed-now when the call
        // behind it was a week ago.
        let detail: slint::SharedString = match last_check(&row.id) {
            // The age is information of its own: a row with no engine detail still says when
            // it was last asked, because that is the only thing there is to know about it.
            Some(ts) if row.detail.is_empty() => age_words(ts).into(),
            Some(ts) => format!("{} · {}", row.detail, age_words(ts)).into(),
            None => row.detail.clone().into(),
        };
        KeyRow {
            id: row.id.into(), label: row.label.into(), state: row.state.into(),
            callable: row.callable, detail, light: row.light,
            has_mark: image.is_some(),
            mark_image: image.unwrap_or_default(),
            site: row.site.into(), site_label: row.site_label.into(),
            mark: row.mark.into(), tint: row.tint,
            fingerprint: row.fingerprint.into(), has_key: row.has_key,
            models_count: row.models_count as i32, models_listed: row.models_listed,
        }
    }).collect()
}

/// One provider's own mark, from the files this payload ships beside the shell.
///
/// The files come from each provider's own site and are recorded in
/// shell-slint/assets/providers/SOURCES.json with the URL they were taken from. Nothing here
/// draws a logo: a provider with no usable file gets the letter mark and is named in that file.
fn provider_mark(id: &str) -> Option<slint::Image> {
    if id.is_empty() || id.contains('/') || id.contains('\\') || id.contains("..") {
        return None;
    }
    let exe = std::env::current_exe().ok()?;
    let dir = exe.parent()?.to_path_buf();
    for base in [dir.clone(), dir.parent().map(|p| p.to_path_buf()).unwrap_or_else(|| dir.clone())] {
        let path = base.join("assets").join("providers").join(format!("{id}.png"));
        if path.exists() {
            if let Ok(img) = slint::Image::load_from_path(&path) {
                return Some(img);
            }
        }
    }
    None
}

/// Per provider: how many models the merged data file attributes to it, and whether a list
/// exists behind that number.
///
/// The merged file is built from the pack and litellm, and for 324 of the 446 providers it
/// carries a count and no list at all. So the picker can show a count everywhere and offer to
/// open the models only where opening it leads somewhere. Read once, from beside the shell,
/// like the marks: a 2.2 MB parse on every keystroke would make the search the slow thing.
fn model_counts() -> &'static std::collections::HashMap<String, (i64, bool)> {
    static COUNTS: std::sync::OnceLock<std::collections::HashMap<String, (i64, bool)>> =
        std::sync::OnceLock::new();
    COUNTS.get_or_init(|| {
        let mut map = std::collections::HashMap::new();
        let Ok(exe) = std::env::current_exe() else { return map };
        let Some(dir) = exe.parent().map(|p| p.to_path_buf()) else { return map };
        let mut found = None;
        for base in [dir.clone(), dir.parent().map(|p| p.to_path_buf()).unwrap_or_else(|| dir.clone())] {
            let path = base.join("assets").join("providers.merged.json");
            if path.exists() { found = Some(path); break; }
        }
        let Some(path) = found else { return map };
        let Ok(text) = std::fs::read_to_string(&path) else { return map };
        let Ok(v) = serde_json::from_str::<serde_json::Value>(&text) else { return map };
        let Some(rows) = v.get("providers").and_then(|x| x.as_array()) else { return map };
        for row in rows {
            let Some(id) = row.get("id").and_then(|x| x.as_str()) else { continue };
            let count = row.get("models_count").and_then(|x| x.as_i64()).unwrap_or(0);
            let listed = row.get("models").and_then(|x| x.as_array()).map(|a| !a.is_empty()).unwrap_or(false);
            map.insert(id.to_string(), (count, listed));
        }
        map
    })
}

/// One provider's count and whether a list stands behind it. A provider the merged file does
/// not carry gets no count rather than a zero: a zero is a claim, and this is an absence.
fn model_count(id: &str) -> (i64, bool) {
    model_counts().get(id).copied().unwrap_or((0, false))
}

fn load_providers() -> Vec<KeyData> {
    let mut out = Vec::new();
    let Ok((code, v)) = http("GET", "/v1/providers", None) else { return out };
    if code != 200 {
        return out;
    }
    let Some(rows) = v.as_ref().and_then(|x| x.get("providers")).and_then(|x| x.as_array()) else {
        return out;
    };
    for p in rows {
        let id = p.get("id").and_then(|x| x.as_str()).unwrap_or("").to_string();
        let label = p
            .get("display_name")
            .and_then(|x| x.as_str())
            .filter(|s| !s.is_empty())
            .unwrap_or(&id)
            .to_string();
        let state = p
            .get("key_state")
            .and_then(|k| k.get("state"))
            .and_then(|x| x.as_str())
            .unwrap_or("");
        let callable = p.get("callable").and_then(|x| x.as_bool()).unwrap_or(false);
        // The provider's own page, in the order a person needs it: the page that issues a
        // key, then its docs, then its home page. Only an http(s) address is used, because a
        // field holding a word opens nothing.
        let pick = |k: &str| -> String {
            p.get(k).and_then(|x| x.as_str()).unwrap_or("").trim().to_string()
        };
        let key_url = pick("key_url");
        let docs = pick("docs");
        let home = pick("homepage");
        let ok_url = |u: &str| u.starts_with("http://") || u.starts_with("https://");
        // The label says what the press does, not what the page is: "المستندات" over a control
        // that opens a browser reads as a document that is already here, and he said so.
        let (site, site_label) = if ok_url(&key_url) {
            (key_url, trf("افتح صفحة المفتاح".to_string(), "Open the key page".to_string()))
        } else if ok_url(&docs) {
            (docs, trf("افتح التوثيق".to_string(), "Open the docs".to_string()))
        } else if ok_url(&home) {
            (home, trf("افتح الموقع".to_string(), "Open the site".to_string()))
        } else {
            (String::new(), String::new())
        };
        let mark = label.chars().next().map(|c| c.to_uppercase().to_string()).unwrap_or_default();
        // A colour per provider, from the id, so the same row always looks the same and no
        // two neighbours are likely to share one. Six values, spread by the id's own hash.
        let mut h: u32 = 0;
        for b in id.bytes() { h = h.wrapping_mul(31).wrapping_add(b as u32); }
        let tint = match h % 6 {
            0 => slint::Color::from_rgb_u8(0x5b, 0x8d, 0xef),
            1 => slint::Color::from_rgb_u8(0x8f, 0xd8, 0xa2),
            2 => slint::Color::from_rgb_u8(0xe0, 0xb3, 0x6a),
            3 => slint::Color::from_rgb_u8(0xc9, 0x8b, 0xd8),
            4 => slint::Color::from_rgb_u8(0x6a, 0xc7, 0xd1),
            _ => slint::Color::from_rgb_u8(0xd8, 0x8b, 0x8b),
        };
        // What the provider itself said on the last check. The engine redacted it against
        // the stored key before it left, so this is a line that is safe to draw and is the
        // provider's own words rather than a translation of them.
        let detail = p.get("key_state").and_then(|k| k.get("last_message"))
            .and_then(|x| x.as_str()).unwrap_or("").to_string();
        // The light is the measurement, not a decoration: green when the provider answered,
        // red when it refused, nothing when nothing has been asked yet.
        let light = match state {
            "verified" | "key_authenticated" => 1,
            "auth_failed" | "forbidden" | "rate_limited" | "unreachable" => 2,
            _ => 0,
        };
        // The provider's own icon file, shipped beside the shell in the payload. A missing
        // file is not an error: the letter mark is drawn instead, and the sources file names
        // the providers that have no usable mark and why.
        // The mark is attached on the UI thread, not here: this runs on a worker, and a
        // Slint image is not Send. What crosses the thread boundary is the row's data.
        // The fingerprint the engine computed from the stored key. Shown as it comes: a
        // scheme name the shell invents would be a claim about how the key is protected.
        let fingerprint = p.get("fingerprint").and_then(|x| x.as_str()).unwrap_or("").to_string();
        let has_key = p.get("key_state").and_then(|k| k.get("state")).and_then(|x| x.as_str())
            .map(|s| s != "" && s != "not_configured")
            .unwrap_or(false);
        let (models_count, models_listed) = model_count(&id);
        out.push(KeyData {
            id, label, state: arabic_state(state), callable,
            detail, light, site, site_label, mark, tint,
            fingerprint, has_key, models_count, models_listed,
        });
    }
    out
}


/// The engine's run log, newest first, read as the ndjson it sends. Each row is
/// shown with its event name and the few fields that matter, and nothing is
/// summarised into a sentence the engine did not write.
fn load_log(limit: usize) -> (Vec<LogRow>, String) {
    let (end, tok) = match session() {
        Ok(v) => v,
        // No engine running. Its output still went somewhere: the launcher starts it with
        // both streams sent to files beside the session file it never wrote. Saying "there
        // is no engine session" leaves a person with nothing to read after a failed start,
        // which is the complaint this page exists to answer, so the page reads those files
        // itself and prints their tails with the path.
        Err(_) => return engine_log_tail(limit),
    };
    let url = format!("{end}/v1/log");
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(std::time::Duration::from_secs(10))
        .timeout(std::time::Duration::from_secs(25))
        .build();
    let raw = match agent.get(&url).set("Authorization", &format!("Bearer {tok}")).call() {
        Ok(r) => r.into_string().unwrap_or_default(),
        Err(ureq::Error::Status(code, r)) => return (Vec::new(), trf(format!("المحرّك رد ({code})"), format!("the engine answered ({code})"))),
        Err(e) => return (Vec::new(), no_connection(&e)),
    };
    let mut rows = Vec::new();
    for line in raw.lines() {
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        let Ok(v) = serde_json::from_str::<serde_json::Value>(line) else { continue };
        let event = v.get("event").and_then(|x| x.as_str()).unwrap_or("").to_string();
        let mut bits = Vec::new();
        for key in ["provider", "model", "scope", "state", "status", "tool", "reason", "chars_delivered"] {
            if let Some(val) = v.get(key) {
                if !val.is_null() {
                    let text = match val {
                        serde_json::Value::String(s) => s.clone(),
                        other => other.to_string(),
                    };
                    if !text.is_empty() {
                        bits.push(format!("{key}={text}"));
                    }
                }
            }
        }
        // The event name is padded to one width so the columns line up; the face is
        // monospace for the same reason, and the detail keeps its own spacing.
        let name = format!("{event:<18}");
        rows.push(LogRow { event: name.into(), detail: bits.join(" ").into() });
    }
    let total = rows.len();
    rows.reverse();
    rows.truncate(limit);
    let status = trf(format!("{total} سطر من المحرّك، الأحدث فوق"), format!("{total} lines from the engine, newest first"));
    (rows, status)
}


/// Where the engine keeps its data: the folder the session file lives in. With no session
/// variable set, the same place the launcher uses on Windows.
fn engine_data_dir() -> Option<std::path::PathBuf> {
    let session = std::env::var("PROTO_SESSION").unwrap_or_default();
    if !session.is_empty() {
        if let Some(dir) = std::path::Path::new(&session).parent() {
            if !dir.as_os_str().is_empty() {
                return Some(dir.to_path_buf());
            }
        }
    }
    std::env::var("LOCALAPPDATA").ok().filter(|s| !s.trim().is_empty())
        .map(|base| std::path::Path::new(&base).join("Continuum").join("data"))
}

// ---- the engine's own process, and the data folder it holds open ----
//
// A move or a clear starts by stopping the engine, and the only honest way to name it is the
// pid it writes about itself into session.json at start (http_api.py:934). A port hunt can
// pick the wrong process on a machine running two copies, which is exactly the machine this
// runs on. If the field is missing, or the pid is not alive, the stop says so and does
// nothing else - it never guesses and never kills something else.

/// The engine's pid, from the session file the launcher points at.
fn engine_pid() -> Option<u32> {
    let path = std::env::var("PROTO_SESSION").ok()?;
    let text = std::fs::read_to_string(path).ok()?;
    let v: serde_json::Value = serde_json::from_str(&text).ok()?;
    v.get("pid").and_then(|x| x.as_u64()).map(|n| n as u32)
}

/// Whether that process is still there. Asks the system rather than trusting the file: a
/// session file outlives the process that wrote it whenever the process is killed.
fn pid_alive(pid: u32) -> bool {
    if pid == 0 {
        return false;
    }
    #[cfg(windows)]
    {
        let out = std::process::Command::new("tasklist")
            .args(["/FI", &format!("PID eq {pid}"), "/NH", "/FO", "CSV"])
            .output();
        match out {
            Ok(o) => String::from_utf8_lossy(&o.stdout).contains(&format!("\"{pid}\"")),
            Err(_) => false,
        }
    }
    #[cfg(not(windows))]
    {
        std::process::Command::new("kill")
            .args(["-0", &pid.to_string()])
            .status()
            .map(|s| s.success())
            .unwrap_or(false)
    }
}

/// Stop the engine, and say whether it stopped. The wait is part of the answer: a pid that is
/// still alive ten seconds later is a stop that failed, and the caller must not copy a folder
/// that something is still writing to.
fn engine_stop() -> Result<u32, String> {
    let pid = engine_pid().ok_or_else(|| tr(
        "ملف الجلسة مش بيقول رقم عملية المحرّك، فمش هوقف حاجة.",
        "the session file does not name the engine's process, so nothing will be stopped.").to_string())?;
    if !pid_alive(pid) {
        return Err(trf(
            format!("المحرّك مش شغّال أصلًا (العملية {pid} مش موجودة)."),
            format!("the engine is not running (process {pid} is not there).")));
    }
    #[cfg(windows)]
    {
        let _ = std::process::Command::new("taskkill").args(["/PID", &pid.to_string(), "/F"]).output();
    }
    #[cfg(not(windows))]
    {
        let _ = std::process::Command::new("kill").args(["-TERM", &pid.to_string()]).status();
    }
    for _ in 0..100 {
        if !pid_alive(pid) {
            return Ok(pid);
        }
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
    Err(trf(
        format!("المحرّك مرديش يقف: العملية {pid} لسه شغالة بعد ١٠ ثواني."),
        format!("the engine would not stop: process {pid} is still alive after 10 seconds.")))
}

/// Where the pointer that tells the launcher where the data lives is kept. Beside the install,
/// which is what package/launcher.ps1 reads; the override exists so a harness can prove the
/// move on a scratch folder instead of on the folder this shell runs from.
fn pointer_path() -> std::path::PathBuf {
    if let Ok(p) = std::env::var("PROTO_POINTER") {
        if !p.trim().is_empty() {
            return std::path::PathBuf::from(p);
        }
    }
    let exe = std::env::current_exe().unwrap_or_default();
    exe.parent().map(|d| d.join("data-path.txt"))
        .unwrap_or_else(|| std::path::PathBuf::from("data-path.txt"))
}

/// Two files, byte for byte, read in chunks so a large one is not held in memory. A copy that
/// is only checked by "the copy call returned Ok" is how a half-written folder passes for a
/// moved one.
fn files_identical(a: &std::path::Path, b: &std::path::Path) -> bool {
    let (Ok(mut fa), Ok(mut fb)) = (std::fs::File::open(a), std::fs::File::open(b)) else { return false };
    let (Ok(ma), Ok(mb)) = (fa.metadata(), fb.metadata()) else { return false };
    if ma.len() != mb.len() {
        return false;
    }
    use std::io::Read;
    let mut ba = vec![0u8; 65536];
    let mut bb = vec![0u8; 65536];
    loop {
        let na = fa.read(&mut ba).unwrap_or(0);
        let nb = fb.read(&mut bb).unwrap_or(0);
        if na != nb {
            return false;
        }
        if na == 0 {
            return true;
        }
        if ba[..na] != bb[..nb] {
            return false;
        }
    }
}

/// Copy a folder, then prove the copy: every file present on the other side, same size, same
/// bytes. Returns the counts it verified, or the first file that did not match. Nothing is
/// deleted here - removing the old copy is a separate, confirmed action.
fn copy_tree_verified(src: &std::path::Path, dst: &std::path::Path) -> Result<(usize, u64), String> {
    fn walk(src: &std::path::Path, dst: &std::path::Path, files: &mut usize, bytes: &mut u64) -> Result<(), String> {
        let rd = std::fs::read_dir(src).map_err(|e| format!("{}: {e}", src.display()))?;
        for e in rd.flatten() {
            let from = e.path();
            let to = dst.join(e.file_name());
            let md = std::fs::symlink_metadata(&from).map_err(|e| format!("{}: {e}", from.display()))?;
            if md.is_dir() {
                std::fs::create_dir_all(&to).map_err(|e| format!("{}: {e}", to.display()))?;
                walk(&from, &to, files, bytes)?;
            } else {
                std::fs::copy(&from, &to).map_err(|e| format!("{} -> {}: {e}", from.display(), to.display()))?;
                if !files_identical(&from, &to) {
                    return Err(trf(
                        format!("النسخة مش مطابقة للأصل: {}", from.display()),
                        format!("the copy does not match the original: {}", from.display())).to_string());
                }
                *files += 1;
                *bytes += md.len();
            }
        }
        Ok(())
    }
    let (mut files, mut bytes) = (0usize, 0u64);
    walk(src, dst, &mut files, &mut bytes)?;
    Ok((files, bytes))
}

/// Compare a copy against its original without writing anything: every file on both sides,
/// same size, same bytes, and nothing missing on either side. This is the check that has to
/// fail when a copy is damaged after it was made, so it must never repair as it goes.
fn verify_tree(src: &std::path::Path, dst: &std::path::Path) -> Result<(usize, u64), String> {
    fn walk(src: &std::path::Path, dst: &std::path::Path, files: &mut usize, bytes: &mut u64) -> Result<(), String> {
        let rd = std::fs::read_dir(src).map_err(|e| format!("{}: {e}", src.display()))?;
        for e in rd.flatten() {
            let from = e.path();
            let to = dst.join(e.file_name());
            let md = std::fs::symlink_metadata(&from).map_err(|e| format!("{}: {e}", from.display()))?;
            if md.is_dir() {
                if !to.is_dir() {
                    return Err(trf(format!("مجلد ناقص في النسخة: {}", to.display()),
                                   format!("a folder is missing from the copy: {}", to.display())).to_string());
                }
                walk(&from, &to, files, bytes)?;
            } else {
                if !to.is_file() {
                    return Err(trf(format!("ملف ناقص في النسخة: {}", to.display()),
                                   format!("a file is missing from the copy: {}", to.display())).to_string());
                }
                if !files_identical(&from, &to) {
                    return Err(trf(format!("ملف مش مطابق: {}", to.display()),
                                   format!("a file does not match: {}", to.display())).to_string());
                }
                *files += 1;
                *bytes += md.len();
            }
        }
        Ok(())
    }
    let (mut files, mut bytes) = (0usize, 0u64);
    walk(src, dst, &mut files, &mut bytes)?;
    Ok((files, bytes))
}

/// Write the pointer, and nothing else. Called only after the copy has been verified, so a
/// launcher that reads it never lands on a folder that is not there.
fn write_pointer(dir: &std::path::Path) -> Result<(), String> {
    let p = pointer_path();
    let tmp = p.with_extension("txt.tmp");
    std::fs::write(&tmp, dir.to_string_lossy().as_bytes())
        .map_err(|e| format!("{}: {e}", tmp.display()))?;
    std::fs::rename(&tmp, &p).map_err(|e| format!("{}: {e}", p.display()))
}

/// The gate the clear has to pass before anything is deleted: the keys are in the engine's
/// store and it says so. A key store that was never imported is the one file this app must
/// never delete, so the proof is read back from the engine that owns it, and an engine that
/// does not answer is not a pass - it is a refusal.
fn keys_import_proof() -> Result<String, String> {
    let held = providers_with_keys().map_err(|why| trf(
        format!("مش عارف أتأكد إن المفاتيح في المحرّك: {why}"),
        format!("could not confirm the keys are in the engine: {why}")).to_string())?;
    let with: Vec<&String> = held.iter().filter(|(_, has)| **has).map(|(id, _)| id).collect();
    if with.is_empty() {
        return Err(tr("مفيش مزوّد واحد شايل مفتاح في المحرّك، فمش همسح حاجة.",
                      "not one provider holds a key in the engine, so nothing will be deleted.").to_string());
    }
    let mut names: Vec<String> = with.into_iter().cloned().collect();
    names.sort();
    Ok(trf(
        format!("المفاتيح موجودة في المحرّك: {}", names.join(" · ")),
        format!("the keys are in the engine: {}", names.join(" · "))).to_string())
}

/// The local data a clear removes, named one at a time. A clear is about session state - the
/// settings, the session, the key store, the logs, the update state and the cache - and nothing
/// else in this folder belongs to it. The speech-model registry and the files it names, the
/// engine's knowledge store, its run journals and its audit trail are the person's own work: a
/// control labelled "clear local" that took them would be a bigger action than it offers, and a
/// control that took the install folder as well would leave one running exe and no program.
fn local_data_targets(dir: &std::path::Path) -> Vec<std::path::PathBuf> {
    let mut out: Vec<std::path::PathBuf> = Vec::new();
    for name in ["prefs.json", "session.json", "update-state.json"] {
        let p = dir.join(name);
        if p.is_file() {
            out.push(p);
        }
    }
    for name in ["secrets", "cache"] {
        let p = dir.join(name);
        if p.exists() {
            out.push(p);
        }
    }
    // The logs are written by the launcher and by the engine under names of their own, so they
    // are taken by shape rather than by a list that goes stale the next time one is added.
    if let Ok(rd) = std::fs::read_dir(dir) {
        let mut logs: Vec<std::path::PathBuf> = rd.flatten()
            .map(|e| e.path())
            .filter(|p| p.is_file())
            .filter(|p| {
                let n = p.file_name().map(|x| x.to_string_lossy().to_string()).unwrap_or_default();
                n.ends_with(".log") || n.ends_with(".log.err")
            })
            .collect();
        logs.sort();
        for p in logs {
            if !out.iter().any(|q| q == &p) {
                out.push(p);
            }
        }
    }
    out
}

/// Clear the local data: the settings, the session, the key store, the logs, the update state
/// and the cache. The engine is stopped first when it is running, so nothing is writing while
/// its files go; on a machine where it is not running there is nothing to stop, and that is not
/// a reason to refuse. The models, the engine and the person's own work stay, and the answer
/// names what went and what stayed rather than reporting a folder as cleared.
fn storage_clear(confirmed: bool) -> Result<String, String> {
    if !confirmed {
        return Err(tr("المسح محتاج تأكيد تاني.", "clearing needs a second confirmation.").to_string());
    }
    let dir = engine_data_dir().ok_or_else(|| tr(
        "مش عارف مكان البيانات على الجهاز ده، فمفيش حاجة تتمسح.",
        "this machine does not say where the data is, so nothing will be deleted.").to_string())?;
    if !dir.exists() {
        return Err(trf(format!("المجلد مش موجود أصلًا: {}", dir.display()),
                       format!("the folder is not even there: {}", dir.display())).to_string());
    }
    let targets = local_data_targets(&dir);
    if targets.is_empty() {
        return Err(trf(
            format!("مفيش حاجة من بيانات الجلسة في {}، فمفيش حاجة تتمسح.", dir.display()),
            format!("there is none of the session data in {}, so there is nothing to clear.", dir.display())).to_string());
    }
    let stopped = match engine_pid() {
        Some(pid) if pid_alive(pid) => Some(engine_stop()?),
        _ => None,
    };
    let mut removed: Vec<String> = Vec::new();
    let mut kept: Vec<String> = Vec::new();
    for t in &targets {
        let name = t.file_name().map(|x| x.to_string_lossy().to_string())
            .unwrap_or_else(|| t.display().to_string());
        let done = if t.is_dir() { std::fs::remove_dir_all(t) } else { std::fs::remove_file(t) };
        match done {
            Ok(()) => removed.push(name),
            Err(e) => kept.push(format!("{name} ({e})")),
        }
    }
    // What is still there, by name. A clear that says "done" and not what it left behind is how
    // a folder that kept half its files reads as cleared.
    if let Ok(rd) = std::fs::read_dir(&dir) {
        for e in rd.flatten() {
            let name = e.file_name().to_string_lossy().to_string();
            if !removed.iter().any(|r| r == &name) && !kept.iter().any(|k| k.starts_with(&name)) {
                kept.push(name);
            }
        }
    }
    kept.sort();
    let engine = match stopped {
        Some(pid) => trf(format!("المحرّك وقف (العملية {pid})"), format!("the engine stopped (process {pid})")),
        None => tr("مفيش محرّك شغّال، فمفيش حاجة اتوقفت", "no engine was running, so nothing was stopped").to_string(),
    };
    let mut said = trf(
        format!("{engine}. اتمسح {} عنصر من بيانات الجلسة: {}.", removed.len(), removed.join(" · ")),
        format!("{engine}. {n} item(s) of session data removed: {list}.", n = removed.len(), list = removed.join(" · "))).to_string();
    if !kept.is_empty() {
        said.push_str(&trf(
            format!(" وفضل زي ما هو: {}.", kept.join(" · ")),
            format!(" Left where they are: {list}.", list = kept.join(" · "))));
    }
    Ok(said)
}

/// What the last full wipe removed and what it left, so the list press can show the result
/// rather than a fresh plan. Held in memory only: the folder it describes may be gone.
static LAST_WIPE_RESULT: std::sync::Mutex<Option<(Vec<String>, Vec<String>)>> =
    std::sync::Mutex::new(None);

/// Every path a full wipe would remove right now, in full. The running exe is listed too, with
/// what happens to it: a list that leaves it out would be a list that does not add up.
fn wipe_plan() -> Vec<String> {
    fn walk(p: &std::path::Path, exe: &std::path::Path, out: &mut Vec<String>) {
        let same_file = p == exe || p.canonicalize().ok().zip(exe.canonicalize().ok())
            .map(|(a, b)| a == b).unwrap_or(false);
        if same_file {
            // The one line in this list that is a sentence rather than a path, so it is the
            // one line that has to follow the interface's language: it was English inside an
            // Arabic card, and the frame of the list before the press showed it.
            let why = tr(
                "(الملف اللي شغّال - البرنامج مش بيقدر يمسح نفسه)",
                "(this is the file that is running - it will stay)",
            );
            out.push(format!("{} {}", p.display(), why));
            return;
        }
        out.push(p.to_string_lossy().to_string());
        if p.is_dir() {
            if let Ok(rd) = std::fs::read_dir(p) {
                let mut kids: Vec<std::path::PathBuf> = rd.flatten().map(|e| e.path()).collect();
                kids.sort();
                for k in kids {
                    walk(&k, exe, out);
                }
            }
        }
    }
    let exe = std::env::current_exe().unwrap_or_default();
    let mut out: Vec<String> = Vec::new();
    for t in wipe_targets() {
        if t.exists() {
            walk(&t, &exe, &mut out);
        }
    }
    // The data folder is one of the targets and also sits inside the install folder, so the
    // walk reaches it twice. A list that names the same file twice is not a list of what will be
    // deleted, and the count it prints would be wrong by exactly the overlap.
    let mut seen: std::collections::HashSet<String> = std::collections::HashSet::new();
    out.retain(|line| seen.insert(line.clone()));
    out
}

/// Everything a full wipe removes: the data folder the app is using, and the folder it was
/// installed into. The running executable is never removed - a program cannot delete the file
/// it is running from - and the answer names it with that reason rather than skipping it
/// quietly.
/// The local model files a full wipe would take, with their size, because a confirmation that
/// says only "the data folder" hides the one file the person cannot replace: on a machine with
/// no network a wiped model cannot be fetched again, and the sentence that warns him has to say
/// so rather than leaving it to be discovered afterwards.
fn local_model_note(dir: &std::path::Path) -> Option<(String, String)> {
    let mut found: Vec<(String, u64)> = Vec::new();
    if let Ok(rd) = std::fs::read_dir(dir.join("models")) {
        for entry in rd.flatten() {
            let path = entry.path();
            let name = path.file_name().map(|x| x.to_string_lossy().to_string()).unwrap_or_default();
            if !name.to_lowercase().ends_with(".gguf") {
                continue;
            }
            if let Ok(meta) = path.metadata() {
                if meta.is_file() {
                    found.push((name, meta.len()));
                }
            }
        }
    }
    if found.is_empty() {
        return None;
    }
    found.sort_by(|a, b| b.1.cmp(&a.1));
    let total: u64 = found.iter().map(|(_, bytes)| *bytes).sum();
    let biggest = &found[0].0;
    let mib = total as f64 / (1024.0 * 1024.0);
    Some((
        format!("ومعاهم موديل الموديل المحلي: {biggest} ({mib:.0} ميجابايت)، ومش هينفع يتحمّل تاني من غير إنترنت."),
        format!("and with them the local model file: {biggest} ({mib:.0} MB), which cannot be downloaded again without a network."),
    ))
}

fn wipe_targets() -> Vec<std::path::PathBuf> {
    let mut out: Vec<std::path::PathBuf> = Vec::new();
    if let Some(data) = engine_data_dir() {
        out.push(data);
    }
    // The harness names an install folder instead of the one this binary was built in: a
    // frame build lives inside a target directory, and a wipe proved against that would
    // delete the build rather than a scratch copy of an install.
    #[cfg(feature = "frames")]
    if let Ok(dir) = std::env::var("PROTO_INSTALL") {
        if !dir.trim().is_empty() {
            let install = std::path::PathBuf::from(dir);
            if !out.iter().any(|p| p == &install) {
                out.push(install);
            }
            return out;
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        // <install>\shell\continuum-ui.exe -> <install>
        if let Some(shell) = exe.parent() {
            if let Some(install) = shell.parent() {
                if !out.iter().any(|p| p == install) {
                    out.push(install.to_path_buf());
                }
            }
        }
    }
    out
}

/// Remove one entry of a full wipe, walking folders so that every file inside them is named.
/// The path the process was started from and the path in the folder can differ in case or in
/// their prefix on Windows, and the one entry that must never be touched is that file: both
/// spellings are compared before anything is removed.
fn wipe_remove(p: &std::path::Path, exe: &std::path::Path,
               removed: &mut Vec<String>, kept: &mut Vec<String>) {
    let same_file = p == exe || p.canonicalize().ok().zip(exe.canonicalize().ok())
        .map(|(a, b)| a == b).unwrap_or(false);
    if same_file {
        kept.push(format!("{} ({})", p.display(),
                          tr("الملف اللي شغّال - البرنامج مش بيقدر يمسح نفسه",
                             "the file that is running - a program cannot delete itself")));
        return;
    }
    if p.is_dir() {
        match std::fs::read_dir(p) {
            Ok(rd) => {
                let mut kids: Vec<std::path::PathBuf> = rd.flatten().map(|e| e.path()).collect();
                kids.sort();
                for k in kids {
                    wipe_remove(&k, exe, removed, kept);
                }
                // The folder itself goes once it is empty. A folder that still holds the running
                // exe stays, and it is not reported again: the exe inside it already carries the
                // reason, and "the folder could not be removed" next to it says nothing a person
                // can act on.
                let _ = std::fs::remove_dir(p);
            }
            Err(e) => kept.push(format!("{} ({e})", p.display())),
        }
        return;
    }
    match std::fs::remove_file(p) {
        Ok(()) => removed.push(p.to_string_lossy().to_string()),
        Err(e) => kept.push(format!("{} ({e})", p.display())),
    }
}

/// The full wipe he asked for by name: every one of the program's own files, the data folder
/// with them, removed after two confirmations and reported item by item. No key gate stands in
/// front of it - a full wipe is not conditional on a provider holding a key, and a machine that
/// had just been wiped could never satisfy such a gate again. The one file that cannot go is
/// the exe that is running, and it is named with that reason instead of being skipped.
fn storage_wipe(confirmed: bool) -> Result<String, String> {
    if !confirmed {
        return Err(tr("المسح الكامل محتاج تأكيد تاني.", "the full wipe needs a second confirmation.").to_string());
    }
    let targets = wipe_targets();
    if targets.is_empty() {
        return Err(tr("مش عارف مكان ملفات البرنامج على الجهاز ده، فمفيش حاجة تتمسح.",
                      "this machine does not say where the app's files are, so nothing will be deleted.").to_string());
    }
    let stopped = match engine_pid() {
        Some(pid) if pid_alive(pid) => Some(engine_stop()?),
        _ => None,
    };
    let exe = std::env::current_exe().unwrap_or_default();
    let mut removed: Vec<String> = Vec::new();
    let mut kept: Vec<String> = Vec::new();
    let mut groups: Vec<(String, usize)> = Vec::new();
    for t in &targets {
        if !t.exists() {
            continue;
        }
        // One folder is removed one entry at a time rather than in a single recursive delete.
        // The running exe sits inside the shell folder, so a recursive delete of that folder
        // fails on the exe and reports the folder - which hides the one thing a person has to be
        // told. Walking it names every file that went and leaves the exe as the one entry with a
        // reason.
        let before = removed.len();
        match std::fs::read_dir(t) {
            Ok(rd) => {
                let mut entries: Vec<std::path::PathBuf> = rd.flatten().map(|e| e.path()).collect();
                entries.sort();
                for p in entries {
                    wipe_remove(&p, &exe, &mut removed, &mut kept);
                }
            }
            Err(e) => kept.push(format!("{} ({})", t.display(),
                                        tr("مش قادر أقراه", "could not be read"))),
        }
        groups.push((t.to_string_lossy().to_string(), removed.len() - before));
    }
    // The whole list, every file, goes to the log as it happens. The status line names the
    // groups and their counts; the names themselves are in the log and one press away on the
    // card, so "names exactly what it deletes" is available without a status line nobody reads.
    for p in &removed {
        println!("WIPE removed: {p}");
    }
    for p in &kept {
        println!("WIPE left: {p}");
    }
    if let Ok(mut slot) = LAST_WIPE_RESULT.lock() {
        *slot = Some((removed.clone(), kept.clone()));
    }
    // The same list the card offers, written where a harness can show it again. The result of a
    // wipe lives in the memory of the process that performed it, and the window that shows the
    // result afterwards is a different process - so the picture of "after a wipe" needs the
    // product's own words in a file, not a header somebody typed into a script.
    #[cfg(feature = "frames")]
    if let Ok(path) = std::env::var("PROTO_WIPE_RESULT_FILE") {
        let mut lines: Vec<String> = Vec::new();
        lines.push(trf(format!("اللي آخر مسح كامل شاله ({}):", removed.len()),
                        format!("what the last full wipe removed ({}):", removed.len())).to_string());
        lines.extend(removed.iter().cloned());
        if !kept.is_empty() {
            lines.push(trf(format!("وفضل ({}):", kept.len()),
                           format!("left behind ({}):", kept.len())).to_string());
            lines.extend(kept.iter().cloned());
        }
        let _ = std::fs::write(&path, lines.join("\n"));
    }
    let engine = match stopped {
        Some(pid) => trf(format!("المحرّك وقف (العملية {pid})"), format!("the engine stopped (process {pid})")),
        None => tr("مفيش محرّك شغّال، فمفيش حاجة اتوقفت", "no engine was running, so nothing was stopped").to_string(),
    };
    // The status line names the groups and the count inside each, so it stays readable at any
    // size, and it names the individual files while they are few enough to name.
    let grouped: Vec<String> = groups.iter()
        .filter(|(_, n)| *n > 0)
        .map(|(t, n)| format!("{t} ({n})"))
        .collect();
    let listed = if removed.len() <= 12 {
        removed.join(" · ")
    } else {
        grouped.join(" · ")
    };
    let mut said = trf(
        format!("{engine}. اتمسح {} عنصر: {}.", removed.len(), listed),
        format!("{engine}. {n} item(s) removed: {list}.", n = removed.len(), list = listed)).to_string();
    if !kept.is_empty() {
        said.push_str(&trf(
            format!(" وفضل {}: {}.", kept.len(), kept.join(" · ")),
            format!(" {n} left behind: {list}.", n = kept.len(), list = kept.join(" · "))));
    }
    Ok(said)
}

/// Move the data folder: stop the engine, copy and verify, then write the pointer. The old
/// copy is left where it is - removing it is its own confirmed action, and a move that also
/// deletes in the same breath has no way back.
///
/// Every step can fail, and the answer says which one did. If the stop fails, nothing is
/// copied: a folder something is still writing to is not a folder to duplicate.
fn storage_move(dest: &std::path::Path) -> Result<String, String> {
    let src = engine_data_dir().ok_or_else(|| tr(
        "مش عارف مكان البيانات على الجهاز ده، فمفيش حاجة تتنقل.",
        "this machine does not say where the data is, so there is nothing to move.").to_string())?;
    if !src.exists() {
        return Err(trf(format!("مجلد البيانات مش موجود: {}", src.display()),
                       format!("the data folder is not there: {}", src.display())).to_string());
    }
    if dest.starts_with(&src) || src.starts_with(dest) {
        return Err(tr("المجلد الجديد جوه القديم أو العكس.", "the new folder is inside the old one, or the other way round.").to_string());
    }
    let stopped = engine_stop()?;
    std::fs::create_dir_all(dest).map_err(|e| format!("{}: {e}", dest.display()))?;
    // The frame build can be told to damage one file after the copy, so the check that the
    // copy matches is proved by a copy that does not match rather than by a claim.
    #[cfg(feature = "frames")]
    let corrupt = std::env::var("PROTO_MOVE_CORRUPT").is_ok();
    #[cfg(not(feature = "frames"))]
    let corrupt = false;
    let copied = copy_tree_verified(&src, dest);
    if corrupt {
        if let Ok(rd) = std::fs::read_dir(dest) {
            for e in rd.flatten() {
                let p = e.path();
                if p.is_file() {
                    if let Ok(mut f) = std::fs::OpenOptions::new().write(true).open(&p) {
                        use std::io::Write;
                        let _ = f.write_all(b"x");
                    }
                    break;
                }
            }
        }
    }
    match copied {
        Ok((files, bytes)) => {
            // Re-verified against the tree as it now stands, which is what catches a copy
            // damaged after the fact as well as one that was never right.
            let after = verify_tree(&src, dest);
            if let Err(why) = after {
                return Err(trf(format!("النسخة اتأكدت إنها مش مطابقة: {why}"),
                               format!("the copy did not verify: {why}")).to_string());
            }
            write_pointer(dest)?;
            Ok(trf(
                format!("المحرّك وقف (العملية {stopped}). اتنقل {} ملف · {} واتأكدوا ملف ملف، والمكان الجديد اتكتب في المؤشر: {}",
                        files, human_bytes(bytes), dest.display()),
                format!("the engine stopped (process {stopped}). {files} file(s), {} copied and verified file by file, and the new place is in the pointer: {}",
                        human_bytes(bytes), dest.display())).to_string())
        }
        Err(why) => Err(trf(format!("النقل وقف: {why}"), format!("the move stopped: {why}")).to_string()),
    }
}

/// What is in the data folder: total bytes, how many files, and the top-level entries
/// with their own sizes, largest first. Read from the disk, so an empty folder and a
/// folder that is not there are different answers rather than the same blank line.
fn storage_scan(dir: &std::path::Path) -> (u64, usize, String) {
    fn walk(p: &std::path::Path, bytes: &mut u64, files: &mut usize) {
        let Ok(rd) = std::fs::read_dir(p) else { return };
        for e in rd.flatten() {
            let path = e.path();
            match std::fs::symlink_metadata(&path) {
                Ok(m) if m.is_dir() => walk(&path, bytes, files),
                Ok(m) => { *bytes += m.len(); *files += 1; }
                Err(_) => {}
            }
        }
    }
    let (mut bytes, mut files) = (0u64, 0usize);
    walk(dir, &mut bytes, &mut files);
    let mut tops: Vec<(String, u64)> = Vec::new();
    if let Ok(rd) = std::fs::read_dir(dir) {
        for e in rd.flatten() {
            let path = e.path();
            let mut b = 0u64;
            let mut f = 0usize;
            match std::fs::symlink_metadata(&path) {
                Ok(m) if m.is_dir() => walk(&path, &mut b, &mut f),
                Ok(m) => b = m.len(),
                Err(_) => {}
            }
            tops.push((e.file_name().to_string_lossy().to_string(), b));
        }
    }
    tops.sort_by(|a, b| b.1.cmp(&a.1));
    let line: Vec<String> = tops.iter().take(6)
        .map(|(n, b)| format!("{n} · {}", human_bytes(*b)))
        .collect();
    (bytes, files, line.join("   "))
}

/// Bytes as a person reads them. Two places at most, so a number in a panel stays a number.
/// The same measurement in Arabic units. "47 B" in a line that reads right to left puts the
/// unit on the wrong side of its number and looks like a letter that fell off something.
fn human_bytes_ar(b: u64) -> String {
    const KB: f64 = 1024.0;
    let f = b as f64;
    if f < KB { format!("{b} بايت") }
    else if f < KB * KB { format!("{:.1} كيلو", f / KB) }
    else if f < KB * KB * KB { format!("{:.1} ميجا", f / (KB * KB)) }
    else { format!("{:.2} جيجا", f / (KB * KB * KB)) }
}

fn human_bytes(b: u64) -> String {
    const KB: f64 = 1024.0;
    let f = b as f64;
    if f < KB { format!("{b} B") }
    else if f < KB * KB { format!("{:.1} KB", f / KB) }
    else if f < KB * KB * KB { format!("{:.1} MB", f / (KB * KB)) }
    else { format!("{:.2} GB", f / (KB * KB * KB)) }
}

/// The last lines of the engine's two output files, with the folder they came from. A file
/// that is not there is said to be not there, with its path: an empty page and a missing
/// file are different facts, and only one of them is the person's to act on.
fn engine_log_tail(limit: usize) -> (Vec<LogRow>, String) {
    match engine_data_dir() {
        Some(dir) => engine_log_tail_in(&dir, limit),
        None => (Vec::new(),
                 tr("المحرّك مش شغّال، ومش عارف مكان ملفاته على الجهاز ده.",
                    "The engine is not running, and this machine does not say where its files are.").to_string()),
    }
}

/// The same, for a folder that is already known: this is what the tests drive, so the page's
/// behaviour with no engine can be checked without one.
fn engine_log_tail_in(dir: &std::path::Path, limit: usize) -> (Vec<LogRow>, String) {
    let mut rows = Vec::new();
    let mut missing = Vec::new();
    for (label, name) in [("err", "engine.err.log"), ("out", "engine.out.log")] {
        let path = dir.join(name);
        match std::fs::read_to_string(&path) {
            Ok(text) => {
                let lines: Vec<&str> = text.lines().filter(|l| !l.trim().is_empty()).collect();
                let from = lines.len().saturating_sub(limit);
                for line in &lines[from..] {
                    // The file keeps its own order: a tail read bottom-up is a tail read
                    // backwards, and the last line is the reason the engine stopped.
                    rows.push(LogRow { event: format!("{label:<6}").into(),
                                       detail: line.chars().take(300).collect::<String>().into() });
                }
            }
            Err(_) => missing.push(format!("{}", path.display())),
        }
    }
    let status = if rows.is_empty() {
        if missing.len() == 2 {
            trf(format!("المحرّك مش شغّال، ومفيش ملفات ليه في {}. لو شغّلته من الاختصار، الملفين بيتكتبوا هنا.",
                        dir.display()),
                format!("The engine is not running, and it has no files in {}. A start from the shortcut writes them here.",
                        dir.display()))
        } else {
            trf(format!("المحرّك مش شغّال، والملفين فاضيين في {}.", dir.display()),
                format!("The engine is not running, and both files are empty in {}.", dir.display()))
        }
    } else {
        let mut line = trf(format!("المحرّك مش شغّال. دي آخر سطور ملفيه في {}، والأحدث تحت في كل ملف.",
                                   dir.display()),
                           format!("The engine is not running. These are the last lines of its files in {}, newest at the bottom of each.",
                                   dir.display()));
        if !missing.is_empty() {
            line.push_str(&trf(format!(" · مش موجود: {}", missing.join(" · ")),
                               format!(" · not there: {}", missing.join(" · "))));
        }
        line
    };
    (rows, status)
}

/// The line that goes under the person's message when the engine left a file out. The
/// engine's own sentence is the fallback; the Arabic is built here from its reason code, so
/// nothing is translated from free prose and no English reaches an Arabic screen.
fn aside_line(items: &[serde_json::Value]) -> String {
    let lines: Vec<String> = items.iter().map(|row| {
        let name = row.get("name").and_then(|x| x.as_str()).unwrap_or("");
        let kind = row.get("kind").and_then(|x| x.as_str()).unwrap_or("");
        let reason = row.get("reason").and_then(|x| x.as_str()).unwrap_or("");
        if en() {
            return row.get("said").and_then(|x| x.as_str()).unwrap_or("").to_string();
        }
        match reason {
            "unsupported_kind" => format!("«{name}»: الشات مش بيقرا ملفات {kind}، فاتساب بره الرسالة."),
            "unreadable_image" => format!("«{name}»: الصورة وصلت من غير بيانات تتحمّل، فاتسابت بره الرسالة."),
            "unreadable_text" => format!("«{name}»: الملف النصي وصل من غير نصه، فاتساب بره الرسالة."),
            "too_large" => format!("«{name}»: الملفات مع بعضها فوق حد ٨ ميجا، فاتساب بره الرسالة."),
            "not_an_object" => format!("«{name}»: مش وصل كملف، فاتساب بره الرسالة."),
            "unsupported_drawing" => format!("«{name}»: القارئ مش بيعرف الصيغة دي من الرسومات، فاتساب بره الرسالة."),
            "drawing_read_failed" => format!("«{name}»: القارئ ماقدرش يفتح الرسمة، فاتسابت بره الرسالة."),
            "dwg_no_converter" => format!("«{name}»: محوّل الـDWG مش موجود على الجهاز، فاتساب بره الرسالة."),
            "no_geometry" => format!("«{name}»: الرسمة اتقرأت ومفيش فيها حاجة تترسم، فاتسابت بره الرسالة."),
            "ifc_needs_cloud" => format!("«{name}»: الـIFC بيتقرا عن طريق Autodesk على السحابة، مش على الجهاز، فاتساب بره الرسالة."),
            "rvt_needs_product" => format!("«{name}»: ملف ريفيت محتاج ريفيت متثبّت، فاتساب بره الرسالة."),
            "no_reader" => format!("«{name}»: البيلد ده مفيهوش قارئ للصيغة دي، فاتساب بره الرسالة."),
            _ => row.get("said").and_then(|x| x.as_str()).unwrap_or("").to_string(),
        }
    }).filter(|l| !l.is_empty()).collect();
    lines.join("\n")
}

/// What the engine has recorded about the automation setting, in its own terms.
/// The screen never decides this: it reads it.
fn load_automation() -> (String, String, String, String, bool) {
    let (code, v) = match http("GET", "/v1/settings/automation", None) {
        Ok(v) => v,
        Err(e) => return (tr("مفيش اتصال بالمحرّك", "no connection to the engine").into(), String::new(), String::new(), format!("{e}"), false),
    };
    if code != 200 {
        return (trf(format!("المحرّك رد ({code})"), format!("the engine answered ({code})")), String::new(), String::new(), String::new(), false);
    }
    let auto = v.as_ref().and_then(|x| x.get("automation"));
    let project = auto.and_then(|a| a.get("project"));
    match project {
        Some(p) => {
            let on = p.get("automatic").and_then(|x| x.as_bool()).unwrap_or(false);
            let words = p.get("words").and_then(|x| x.as_str()).unwrap_or("");
            let when = p.get("granted_at").and_then(|x| x.as_str()).unwrap_or("");
            let state = if on { tr("مفتوح — المحرّك بيشتغل من غير سؤال", "on — the engine runs without asking") } else { tr("مقفول", "off") };
            let note = if on {
                tr("الإذن ده جه من كلامك انت، والمحرّك سجّل الجملة والوقت. قفله بنفس الطريقة: «اقفل الموافقة تلقائي».", "That permission came from your own words, and the engine recorded the sentence and the time. Close it the same way: «اقفل الموافقة تلقائي».")
            } else {
                tr("مقفول يعني مفيش تشغيل من غير سؤالك. تفتحه بكلامك في المحادثة: «شغل الموافقة تلقائي».", "Off means nothing runs without asking you. Turn it on with your words in the chat: «شغل الموافقة تلقائي».")
            };
            // A close from the settings surface carries no sentence, and an empty line
            // reads as something lost. It says which surface closed it instead.
            let sentence_line = if words.trim().is_empty() {
                // Off with no sentence is also what a fresh machine looks like, so the line
                // does not claim who closed it: a cause it cannot know is the same defect as
                // a value it does not have.
                if on {
                    tr("اتفتح من غير جملة مسجّلة", "turned on with no recorded sentence").to_string()
                } else {
                    tr("مفيش جملة مسجّلة — التشغيل التلقائي مقفول", "no sentence recorded - auto-run is off").to_string()
                }
            } else {
                trf(format!("الجملة اللي فتحته: {words}"), format!("the sentence that turned it on: {words}"))
            };
            // A time only exists when something was granted. Off has no time, and a label
            // with nothing after it is a field that looks filled and shows nothing - so the
            // line is empty, and the card does not draw an empty line.
            let when_line = if when.trim().is_empty() {
                String::new()
            } else {
                trf(format!("الوقت: {when}"), format!("time: {when}"))
            };
            (state.into(), sentence_line, when_line, note.into(), on)
        }
        None => (
            tr("مفيش تشغيل تلقائي متسجل", "no auto-run recorded").into(),
            String::new(),
            String::new(),
            tr("المحرّك مالوش سجل تشغيل تلقائي لحد دلوقتي. تفتحه بكلامك في المحادثة: «شغل الموافقة تلقائي».", "The engine has no auto-run record yet. Turn it on with your words in the chat: «شغل الموافقة تلقائي».").into(),
            false,
        ),
    }
}


/// The engine's reason codes, in Arabic. A code this screen does not know is
/// shown as nothing rather than guessed at.
fn arabic_reason(code: &str) -> &'static str {
    let english = en();
    match code {
        "short_single" => {
            if english { "a short question with one thing in it" } else { "سؤال قصير فيه حاجة واحدة" }
        }
        "ordinary" => {
            if english { "an ordinary message" } else { "رسالة عادية" }
        }
        "long_multi" => {
            if english { "a long message, or one asking more than one thing" } else { "رسالة طويلة أو بتسأل أكتر من حاجة" }
        }
        "code" => {
            if english { "a message with code in it" } else { "رسالة فيها كود" }
        }
        "attachment" => {
            if english { "a message with a file to read" } else { "رسالة فيها ملف محتاج قراية" }
        }
        _ => "",
    }
}

/// Every model the person's own providers list, each with its provider's name, so the
/// menu shows what the engine will actually accept.
/// What the message actually carries for each kind of pick. Automatic, default and the
/// keyless row send nothing at all - provider, model and base_url are all cleared - so a
/// model chosen earlier cannot survive behind a pick that says "automatic".
fn send_choice(kind: &str, provider: &str, model: &str, base: &str) -> Option<serde_json::Value> {
    match kind {
        "named" if !model.is_empty() => Some(serde_json::json!({
            "provider": provider, "model": model, "base_url": base,
        })),
        "local" if !model.is_empty() => Some(serde_json::json!({
            "provider": "continuum-local", "model": model, "base_url": "",
        })),
        _ => None,
    }
}

/// The two entries that are always in the list, in this order. Automatic is the first
/// thing in the list and not only the word in the capsule: choosing it clears provider,
/// model and base_url, so no stale model survives behind it.
fn fixed_model_rows() -> Vec<ModelRow> {
    vec![
        ModelRow { axis: "".into(), band: 9, ticked: true, label: tr("تلقائي", "Automatic").into(),
                   sub: tr("المحرّك بيختار الموديل بحجم السؤال",
                          "The engine picks the model by the size of the question").into(),
                   provider: "".into(), model: "".into(), base: "".into(), kind: "auto".into() },
        ModelRow { axis: "".into(), band: 9, ticked: true, label: tr("الافتراضية", "Default").into(),
                   sub: tr("المزوّدين بلا مفتاح، وبعدهم المحلي",
                          "Keyless providers first, then the local one").into(),
                   provider: "".into(), model: "".into(), base: "".into(), kind: "default".into() },
    ]
}

// ---- the old shell's keys, moved into the engine's store, once ----
//
// The 0.3 shell kept every provider key in one DPAPI-sealed JSON map of provider id to key.
// The new shell keeps them in the engine's store and never reads that file, so an upgrade
// leaves the only copy of his keys on disk and an empty store. This moves them: POST each key,
// READ the provider back to confirm it is there, and only when every key reads back does the
// file go. A POST that returns 200 is not proof - the read-back is.

/// Where the previous shell kept its file. It built the path from its own prefs file, so these
/// are the shapes that produces, plus the two the installer lane's check names.
fn legacy_key_files() -> Vec<std::path::PathBuf> {
    let mut out: Vec<std::path::PathBuf> = Vec::new();
    let prefs = prefs_path();
    if let Some(dir) = prefs.parent() {
        if !dir.as_os_str().is_empty() {
            out.push(dir.join("data").join("keys.bin"));
            out.push(dir.join("keys.bin"));
        }
    }
    if let Ok(base) = std::env::var("LOCALAPPDATA") {
        let root = std::path::Path::new(&base).join("Continuum");
        out.push(root.join("data").join("keys.bin"));
        out.push(root.join("data").join("data").join("keys.bin"));
    }
    out.sort();
    out.dedup();
    out
}

#[cfg(windows)]
mod dpapi_unseal {
    use std::ffi::c_void;
    #[repr(C)]
    struct DataBlob {
        cb: u32,
        pb: *mut u8,
    }
    #[link(name = "crypt32")]
    extern "system" {
        fn CryptUnprotectData(
            data: *const DataBlob,
            description: *mut *mut u16,
            entropy: *const DataBlob,
            reserved: *mut c_void,
            prompt: *mut c_void,
            flags: u32,
            out: *mut DataBlob,
        ) -> i32;
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn LocalFree(mem: *mut c_void) -> *mut c_void;
    }
    pub fn unprotect(sealed: &[u8]) -> Option<Vec<u8>> {
        let mut input = sealed.to_vec();
        let blob = DataBlob { cb: input.len() as u32, pb: input.as_mut_ptr() };
        let mut out = DataBlob { cb: 0, pb: std::ptr::null_mut() };
        let ok = unsafe {
            CryptUnprotectData(&blob, std::ptr::null_mut(), std::ptr::null(), std::ptr::null_mut(),
                               std::ptr::null_mut(), 0, &mut out)
        };
        if ok == 0 || out.pb.is_null() {
            return None;
        }
        let body = unsafe { std::slice::from_raw_parts(out.pb, out.cb as usize).to_vec() };
        unsafe { LocalFree(out.pb as *mut c_void) };
        Some(body)
    }
}

#[cfg(not(windows))]
mod dpapi_unseal {
    pub fn unprotect(_sealed: &[u8]) -> Option<Vec<u8>> {
        None
    }
}

/// The old file's map, or why it will not open. A file sealed by another Windows user stays
/// shut and is reported as such: the person is asked for the key again instead of losing it.
fn legacy_map(path: &std::path::Path) -> Result<std::collections::BTreeMap<String, String>, String> {
    let raw = std::fs::read(path).map_err(|e| e.to_string())?;
    let body = dpapi_unseal::unprotect(&raw).or_else(|| {
        // The engine's own switch, so a harness can plant a plain file and prove this path on a
        // machine with no Windows account to seal one with. A shipped build never sets it.
        if std::env::var("CONTINUUM_ALLOW_PLAINTEXT_KEYS").is_ok() { Some(raw.clone()) } else { None }
    }).ok_or_else(|| tr("الملف مش بيتفتح بالحساب ده", "the file will not open for this user"))?;
    serde_json::from_slice(&body).map_err(|e| e.to_string())
}

/// Which providers hold a key in the engine's store right now, with a bounded wait.
///
/// The migration starts on a thread when the window opens, and the window can come up before
/// the engine answers. One attempt made that race look like a failed migration: the old key
/// file stayed where it was and the same sentence was thrown for a reason that had nothing to
/// do with the keys. Six tries over about three seconds is enough for an engine that is
/// starting and short enough that a real failure still reports promptly.
fn providers_with_keys_waiting() -> Result<std::collections::HashMap<String, bool>, String> {
    let mut last = String::new();
    for attempt in 0..6 {
        match providers_with_keys() {
            Ok(v) => return Ok(v),
            Err(why) => last = why,
        }
        if attempt < 5 {
            std::thread::sleep(std::time::Duration::from_millis(500));
        }
    }
    Err(last)
}

/// Which providers hold a key in the engine's store right now.
fn providers_with_keys() -> Result<std::collections::HashMap<String, bool>, String> {
    let (code, v) = http("GET", "/v1/providers", None)?;
    if code != 200 {
        return Err(format!("{code}"));
    }
    let mut out = std::collections::HashMap::new();
    if let Some(rows) = v.as_ref().and_then(|x| x.get("providers")).and_then(|x| x.as_array()) {
        for p in rows {
            let id = p.get("id").and_then(|x| x.as_str()).unwrap_or("");
            if id.is_empty() {
                continue;
            }
            out.insert(id.to_string(), p.get("has_key").and_then(|x| x.as_bool()).unwrap_or(false));
        }
    }
    Ok(out)
}

/// One sentence for the log page, and the file's fate. Ok(n) means n keys moved and the file is
/// gone; Err(sentence) means the file is still there and says why.
fn migrate_one_legacy_file(path: &std::path::Path) -> Result<usize, String> {
    let map = legacy_map(path)?;
    if map.is_empty() {
        return Err(tr("الملف فاضي", "the file holds no keys"));
    }
    let before = providers_with_keys_waiting()?;
    let mut moved = 0usize;
    let mut kept_new = 0usize;
    let mut failed: Vec<String> = Vec::new();
    for (id, key) in map.iter() {
        // A key already in the new store wins: he may have re-entered it in this build, and the
        // older sealed copy must not overwrite what he typed.
        if before.get(id).copied().unwrap_or(false) {
            kept_new += 1;
            continue;
        }
        match http("POST", &format!("/v1/providers/{id}/key"), Some(&serde_json::json!({ "key": key }))) {
            Ok((200, _)) => moved += 1,
            _ => failed.push(id.clone()),
        }
    }
    // The read-back. A POST that answered 200 is a claim; this is the proof.
    let after = providers_with_keys_waiting()?;
    let missing: Vec<String> = map.keys()
        .filter(|id| !after.get(*id).copied().unwrap_or(false))
        .cloned()
        .collect();
    if !missing.is_empty() {
        return Err(trf(
            format!("مش اتنقلت {} مفتاح: {}", missing.len(), missing.join(", ")),
            format!("{} keys did not arrive: {}", missing.len(), missing.join(", "))));
    }
    std::fs::remove_file(path).map_err(|e| e.to_string())?;
    println!("LEGACY KEYS {}: moved {moved}, already in the new store {kept_new}, file removed", path.display());
    Ok(moved + kept_new)
}

/// Every candidate file, in order. The first one that opens decides; the rest are left alone.
fn migrate_legacy_keys() -> Option<String> {
    for path in legacy_key_files() {
        if !path.exists() {
            continue;
        }
        return Some(match migrate_one_legacy_file(&path) {
            Ok(n) => trf(format!("مفاتيح النسخة القديمة اتنقلت ({n}) والملف اتشال"),
                         format!("the old shell's keys moved over ({n}) and its file removed")),
            Err(why) => trf(format!("ملف المفاتيح القديم لسه مكانه: {why}"),
                            format!("the old key file is still there: {why}")),
        });
    }
    None
}

/// The band a local tier's bytes fall in, in GB: under 1, 1 to 3, 3 to 6, over 6. His
/// weakest machine has a 4 GB GPU, so the 3-to-6 band is the one that answers "will this
/// run here" before he downloads it.
fn gb_band(mib: u64) -> i32 {
    let mb = mib as f64;
    if mb < 1024.0 { 0 } else if mb < 3072.0 { 1 } else if mb < 6144.0 { 2 } else { 3 }
}

/// The band a hosted model's stated parameter count falls in: up to 7B, 8 to 30B, over 30B.
/// A name that states no single count - nothing at all, or "8x7B", which is two numbers and
/// a total the name does not give - lands in band 4, not known, and is never placed by
/// inference. A local tier's bytes and a hosted model's parameters are different quantities,
/// which is why the band is meaningless without its axis.
fn param_band(model: &str) -> i32 {
    let s = model.to_ascii_lowercase();
    let b = s.as_bytes();
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'b' && i > 0 && (b[i - 1].is_ascii_digit() || b[i - 1] == b'.') {
            let mut j = i;
            while j > 0 && (b[j - 1].is_ascii_digit() || b[j - 1] == b'.') {
                j -= 1;
            }
            let num = &s[j..i];
            // "8x7b" states two numbers and no total: not a count this can band.
            let multi = j >= 2 && b[j - 1] == b'x' && b[j - 2].is_ascii_digit();
            let after = b.get(i + 1).copied().unwrap_or(b' ');
            if !multi && !after.is_ascii_alphabetic() {
                if let Ok(v) = num.parse::<f64>() {
                    return if v <= 7.0 { 0 } else if v <= 30.0 { 1 } else { 2 };
                }
            }
        }
        i += 1;
    }
    4
}

/// Where the ticks are written. Beside the preferences, so one file per install and no
/// second location to disagree with.
fn ticks_path() -> std::path::PathBuf {
    let mut p = prefs_path();
    p.set_file_name("model_ticks.json");
    p
}

fn tick_key(provider: &str, model: &str) -> String {
    format!("{provider}|{model}")
}

/// A model is offered until someone unticks it: an absent entry means on. That is what keeps
/// an existing install's chat list unchanged by this feature until the person touches it.
fn is_ticked(provider: &str, model: &str) -> bool {
    let raw = std::fs::read_to_string(ticks_path()).unwrap_or_default();
    let v: serde_json::Value = serde_json::from_str(&raw).unwrap_or(serde_json::Value::Null);
    v.get(tick_key(provider, model)).and_then(|x| x.as_bool()).unwrap_or(true)
}

fn set_ticked(provider: &str, model: &str, on: bool) {
    let path = ticks_path();
    let raw = std::fs::read_to_string(&path).unwrap_or_default();
    let mut v: serde_json::Value = serde_json::from_str(&raw).unwrap_or_else(|_| serde_json::json!({}));
    if !v.is_object() {
        v = serde_json::json!({});
    }
    v[tick_key(provider, model)] = serde_json::Value::Bool(on);
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let _ = std::fs::write(&path, v.to_string());
}

/// The state word beside a local tier, from the engine's own answer.
///
/// One function, so the sentence can be tested without a window: `downloaded` is the engine's
/// disk check and nothing else may stand in for it.
fn local_row_state(mib: u64, on_disk: bool) -> String {
    if on_disk {
        trf(format!("محلي · على الجهاز · {mib} ميجا"), format!("local · on disk · {mib} MiB"))
    } else {
        trf(format!("محلي · بيتحمّل لما تختاره · {mib} ميجا"),
            format!("local · downloads when chosen · {mib} MiB"))
    }
}

fn provider_models() -> Vec<ModelRow> {
    let mut out = Vec::new();
    // The models Amr settled on come first, and they read their state from the engine:
    // the two local tiers, then the keyless chain as one row that names what it tries.
    // They were only in Settings before, so the picker offered everything except the
    // models the product is actually built around.
    if let Ok((200, v)) = http("GET", "/v1/local", None) {
        if let Some(models) = v.as_ref().and_then(|x| x.get("local")).and_then(|l| l.get("models")).and_then(|x| x.as_array()) {
            for m in models {
                let id = m.get("id").and_then(|x| x.as_str()).unwrap_or("");
                if id.is_empty() {
                    continue;
                }
                let display = m.get("display").and_then(|x| x.as_str()).unwrap_or(id);
                let mib = m.get("mib").and_then(|x| x.as_u64()).unwrap_or(0);
                let selected = m.get("selected").and_then(|x| x.as_bool()).unwrap_or(false);
                // `downloaded` is what the engine's rows carry, and it is the engine's own
                // disk check: the file exists in the models folder and its size is the pinned
                // size. This asked for `weights_present`, which only exists on the runtime's
                // status object and never on a tier row, so the answer was false for every
                // tier on every machine - including a machine with the 1.7B weights sitting on
                // disk. The size beside it stays the manifest's number, which is the model's
                // size and is honest as a size; the word on disk comes from the disk.
                let on_disk = m.get("downloaded").and_then(|x| x.as_bool()).unwrap_or(false);
                let tier = m.get("tier_ar").and_then(|x| x.as_str())
                    .or_else(|| m.get("tier_en").and_then(|x| x.as_str())).unwrap_or("");
                let where_ = local_row_state(mib, on_disk);
                let sub = if tier.is_empty() { where_ } else { format!("{tier} · {where_}") };
                out.push(ModelRow {
                    label: if selected {
                        trf(format!("{display} · مختار"), format!("{display} · selected")).into()
                    } else {
                        display.to_string().into()
                    },
                    sub: sub.into(),
                    provider: "continuum-local".into(),
                    model: id.to_string().into(),
                    base: "".into(),
                    kind: "local".into(),
                    axis: "gb".into(),
                    band: gb_band(mib),
                    ticked: is_ticked("continuum-local", id),
                });
            }
        }
    }
    // One row for the chain that answers with no key at all. Choosing it is choosing the
    // engine's rule, not a model: the engine tries them in its own order.
    out.push(ModelRow {
        label: tr("بلا مفتاح · Free.ai ← Kilo ← Pollinations", "no key · Free.ai → Kilo → Pollinations").into(),
        sub: tr("المحرّك بيجرّبهم بالترتيب لما مفيش مفتاح", "the engine tries them in order when no key answers").into(),
        provider: "".into(),
        model: "".into(),
        base: "".into(),
        kind: "keyless".into(),
        axis: "".into(),
        band: 9,
        ticked: true,
    });
    let Ok((code, v)) = http("GET", "/v1/providers", None) else { return out };
    if code != 200 {
        return out;
    }
    let rows = v.as_ref().and_then(|x| x.get("providers")).and_then(|x| x.as_array()).cloned().unwrap_or_default();
    for p in rows {
        if p.get("key_state").and_then(|k| k.get("state")).and_then(|x| x.as_str()) != Some("verified") {
            continue;
        }
        let id = p.get("id").and_then(|x| x.as_str()).unwrap_or("").to_string();
        let base = p.get("api_base").and_then(|x| x.as_str()).unwrap_or("").to_string();
        let name = p.get("display_name").and_then(|x| x.as_str()).unwrap_or(&id).to_string();
        let Ok((c, models)) = http("GET", &format!("/v1/providers/{id}/models"), None) else { continue };
        if c != 200 {
            continue;
        }
        let list = models.as_ref()
            .and_then(|x| x.get("models").or_else(|| x.get("data")))
            .and_then(|x| x.as_array()).cloned().unwrap_or_default();
        for m in list.into_iter().take(8) {
            let mid = m.get("id").and_then(|x| x.as_str()).or_else(|| m.as_str()).unwrap_or("").to_string();
            if mid.is_empty() {
                continue;
            }
            out.push(ModelRow {
                label: mid.clone().into(),
                sub: name.clone().into(),
                provider: id.clone().into(),
                model: mid.clone().into(),
                base: base.clone().into(),
                kind: "named".into(),
                axis: "param".into(),
                band: param_band(&mid),
                ticked: is_ticked(&id, &mid),
            });
        }
    }
    out
}

/// The tiers the engine pins, with its own sizes and names, and its own note about the
/// chosen one. An empty list is an empty list: this screen does not invent a tier.
/// The engine's own line about the local model, and its state. The error wins when there
/// is one: a download that stopped must not read like a download that is going, and the
/// card shows the engine's words, not this screen's guess about them.
/// The card's line, in the product's own language. The engine's note is an English
/// sentence written for logs and tests, and the Settings row is Arabic - so the sentence
/// is built here from the engine's own numbers, and the engine's words are carried up
/// only when it is reporting a failure, which is its fact and not a sentence we author.
fn local_said(local: Option<&serde_json::Value>) -> String {
    let get = |k: &str| local.and_then(|l| l.get(k));
    let state = get("state").and_then(|x| x.as_str()).unwrap_or("");
    let error = get("error").and_then(|x| x.as_str()).unwrap_or("").trim().to_string();
    if !error.is_empty() {
        // The engine's own sentence is English and belongs in the log; the card says what
        // happened in his language, and the exact words are one grep away.
        eprintln!("local model failed: {error}");
        let low = error.to_lowercase();
        let said = if get("offline").and_then(|x| x.as_bool()).unwrap_or(false)
            || low.contains("no network") || low.contains("getaddrinfo") || low.contains("connecterror")
        {
            // No network is a fact, not a failure: the engine refused to start a download and
            // nothing was attempted. The transport exception it used to print here - the raw
            // `ConnectError: [Errno 11001] getaddrinfo failed` - belongs in the log above.
            tr("مفيش شبكة، فالموديل ما اتنزّلش. جرّب لما النت يرجع.",
               "there is no network, so the model was not downloaded. Try again when it is back.").to_string()
        } else if low.contains("downloads are turned off") || low.contains("not on this machine") {
            tr("التحميل مقفول على الجهاز ده، والموديل مش موجود.", "downloads are off on this machine, and the model is not here.").to_string()
        } else if low.contains("sha256") || low.contains("pins") {
            tr("الملف اللي وصل مش مطابق للبصمة، فاتشال. جرّب تاني.", "the file that arrived did not match its hash, so it was removed. Try again.").to_string()
        } else if low.contains("http") || low.contains("connection") || low.contains("timed out") {
            tr("التحميل وقف: المزوّد مردّش. جرّب تاني بعد شوية.", "the download stopped: the provider did not answer. Try again in a while.").to_string()
        } else if low.contains("no pinned") {
            tr("مفيش نسخة من محرّك التشغيل مناسبة للجهاز ده.", "there is no runtime build for this machine.").to_string()
        } else {
            tr("التحميل وقف — السبب اتسجل في السجل.", "the download stopped - the reason is in the log.").to_string()
        };
        return said;
    }
    let mib = |n: u64| n / (1 << 20);
    let received = get("progress").and_then(|p| p.get("received")).and_then(|x| x.as_u64()).unwrap_or(0);
    let total = get("progress").and_then(|p| p.get("total")).and_then(|x| x.as_u64()).unwrap_or(0);
    let display = get("display").and_then(|x| x.as_str()).unwrap_or("").to_string();
    let weights = get("weights_bytes").and_then(|x| x.as_u64()).unwrap_or(0);
    let present = get("weights_present").and_then(|x| x.as_bool()).unwrap_or(false);
    match state {
        "preparing" if total > 0 => {
            // The percentage sits beside the megabytes, never instead of them: a figure that
            // moves in whole percent says the download is alive, and the two byte counts say
            // how much of it is left. Every number in the sentence goes through digits().
            let pct = received * 100 / total.max(1);
            trf(format!("بيتحمّل: {}٪ · {} من {} ميجا", digits(&pct.to_string()),
                        digits(&mib(received).to_string()), digits(&mib(total).to_string())),
                format!("downloading: {pct}% · {} of {} MiB", mib(received), mib(total)))
        }
        "preparing" =>
            tr("بيتحمّل…", "downloading…"),
        "ready" =>
            trf(format!("{display} شغّال على الجهاز"), format!("{display} is running on this machine")),
        "starting" =>
            tr("الموديل بيقوم…", "the model is starting…"),
        "failed" =>
            tr("الموديل وقف بعد ما اشتغل", "the model stopped after it had started"),
        "stopped" if present =>
            trf(format!("{display} جاهز على القرص ({} ميجا)", digits(&mib(weights).to_string())),
                format!("{display} is ready on disk ({} MiB)", mib(weights))),
        "absent" =>
            trf(format!("{display} مش على الجهاز لسه؛ بيتحمّل لما تختاره"),
                format!("{display} is not on this machine yet; it downloads when it is chosen")),
        _ => get("note").and_then(|x| x.as_str()).unwrap_or("").to_string(),
    }
}

/// One read of the local model: its state, its byte counter and the card's own sentence.
/// The poll loop needs the counter as well as the state, because a download that is still
/// moving is still alive whatever else the row happens to be saying.
fn local_now() -> (String, u64, u64, String) {
    let Ok((200, v)) = http("GET", "/v1/local", None) else {
        return (String::new(), 0, 0,
                tr("مفيش اتصال بالمحرّك", "no connection to the engine"));
    };
    let local = v.as_ref().and_then(|x| x.get("local"));
    let state = local.and_then(|l| l.get("state")).and_then(|x| x.as_str()).unwrap_or("").to_string();
    let received = local.and_then(|l| l.get("progress"))
        .and_then(|p| p.get("received")).and_then(|x| x.as_u64()).unwrap_or(0);
    let total = local.and_then(|l| l.get("progress"))
        .and_then(|p| p.get("total")).and_then(|x| x.as_u64()).unwrap_or(0);
    let said = local_said(local);
    (state, received, total, said)
}

/// What the engine's store holds right now: the tier's own display name, the bytes the
/// manifest pins for it, and whether those bytes are on this machine. The delete's first
/// press names the space from here; the second press answers with what was really removed.
fn local_footprint() -> (String, u64, bool) {
    let Ok((200, v)) = http("GET", "/v1/local", None) else {
        return (String::new(), 0, false);
    };
    let local = v.as_ref().and_then(|x| x.get("local"));
    let display = local.and_then(|l| l.get("display")).and_then(|x| x.as_str()).unwrap_or("").to_string();
    let bytes = local.and_then(|l| l.get("weights_bytes")).and_then(|x| x.as_u64()).unwrap_or(0);
    let present = local.and_then(|l| l.get("weights_present")).and_then(|x| x.as_bool()).unwrap_or(false);
    (display, bytes, present)
}

fn local_line() -> (String, String) {
    let Ok((200, v)) = http("GET", "/v1/local", None) else {
        return (String::new(), tr("مفيش اتصال بالمحرّك", "no connection to the engine").to_string());
    };
    let local = v.as_ref().and_then(|x| x.get("local"));
    let state = local.and_then(|l| l.get("state")).and_then(|x| x.as_str()).unwrap_or("").to_string();
    // The engine's English note is not what the card prints: the sentence is built from
    // its own numbers, and its words are kept for the failure case only.
    (state, local_said(local))
}

fn local_tiers() -> (Vec<TierRow>, String) {
    let Ok((code, v)) = http("GET", "/v1/local", None) else {
        return (Vec::new(), tr("مفيش اتصال بالمحرّك", "no connection to the engine").to_string());
    };
    if code != 200 {
        return (Vec::new(), trf(format!("المحرّك رد ({code})"), format!("the engine answered ({code})")));
    }
    let local = v.as_ref().and_then(|x| x.get("local"));
    // The status line is the card's own Arabic sentence, built from the engine's numbers.
    let note = local_said(local);
    let mut rows = Vec::new();
    if let Some(models) = local.and_then(|l| l.get("models")).and_then(|x| x.as_array()) {
        for m in models {
            let id = m.get("id").and_then(|x| x.as_str()).unwrap_or("");
            if id.is_empty() {
                continue;
            }
            let tier_ar = m.get("tier_ar").and_then(|x| x.as_str()).unwrap_or("");
            let tier_en = m.get("tier_en").and_then(|x| x.as_str()).unwrap_or("");
            let display = m.get("display").and_then(|x| x.as_str()).unwrap_or("");
            let mib = m.get("mib").and_then(|x| x.as_u64()).unwrap_or(0);
            let selected = m.get("selected").and_then(|x| x.as_bool()).unwrap_or(false);
            let (ar, en) = if selected { ("مختار", "Selected") } else { ("اختار", "Select") };
            // The three facts that decide whether the model is usable, from the numbers the
            // engine measured and pinned with the model. "On one core" travels with them:
            // a laptop with four cores is several times faster, and a row that hid that
            // would be quoting a worst case as if it were his machine.
            let measured = m.get("measured");
            let tok = measured.and_then(|x| x.get("tokens_per_second_one_core"))
                .and_then(|x| x.as_f64()).unwrap_or(0.0);
            let ram = measured.and_then(|x| x.get("peak_rss_mib"))
                .and_then(|x| x.as_u64()).unwrap_or(0);
            let arabic = measured.and_then(|x| x.get("arabic_quality_5"))
                .and_then(|x| x.as_f64()).unwrap_or(0.0);
            let facts = if tok > 0.0 && ram > 0 {
                trf(format!("{tok:.1} توكن/ث على كور واحد · {ram} ميجا رام · عربي {arabic:.1} من ٥"),
                    format!("{tok:.1} tok/s on one core · {ram} MiB RAM · Arabic {arabic:.1} of 5"))
            } else {
                tr("مفيش قياس على الجهاز ده لسه", "not measured on this machine yet")
            };
            rows.push(TierRow {
                id: id.into(),
                label: format!("{} · {}", tr(tier_ar, tier_en), display).into(),
                size: trf(format!("{mib} ميجا"), format!("{mib} MiB")).into(),
                facts: facts.into(),
                action: tr(ar, en).into(),
                selected,
            });
        }
    }
    (rows, note)
}

/// What the engine says about the local model: never a guess, and never a download
/// started from here.
fn local_model() -> (String, String) {
    let Ok((code, v)) = http("GET", "/v1/local-model", None) else {
        return (tr("مفيش اتصال بالمحرّك", "no connection to the engine").to_string(), String::new());
    };
    if code != 200 {
        return (trf(format!("المحرّك رد ({code})"), format!("the engine answered ({code})")), String::new());
    }
    let state = v.as_ref().and_then(|x| x.get("state")).and_then(|x| x.as_str()).unwrap_or("");
    let url = v.as_ref().and_then(|x| x.get("url")).and_then(|x| x.as_str()).unwrap_or("").to_string();
    let line = match state {
        "ready" => tr("الموديل موجود على الجهاز", "the model is on this machine").to_string(),
        "link_known" => trf(format!("لينك التحميل: {url}"), format!("download link: {url}")),
        _ => tr("الموديل هيتحمّل من هنا لما تجهزه", "the model downloads from here when you prepare it").to_string(),
    };
    (line, url)
}

#[cfg(test)]
mod core_zoom_tests {
    use super::*;

    // The handler, with the numbers a wheel event produces. A synthetic wheel event never
    // reached the page in this harness, so the proof is here instead: the same call the
    // handler makes, and the camera's own distance before and after.
    #[test]
    fn the_wheel_moves_the_eye_in_the_solid_view() {
        let mut c = crate::core::Core::default();
        c.load_demo().expect("the demo model loads");
        c.mode_3d = true;
        c.view = (1200, 800);
        let before = c.live_camera().distance;
        // One notch up arrives as a negative delta-y, so core_wheel passes -(-40)/40 = +1.
        c.zoom_3d(1.0, Some([600.0, 400.0]));
        let after = c.live_camera().distance;
        println!("ZOOM3D distance {before:.3} -> {after:.3}");
        assert!(after < before, "a wheel up must move the eye in: {before} -> {after}");
        c.zoom_3d(-1.0, Some([600.0, 400.0]));
        let back = c.live_camera().distance;
        println!("ZOOM3D distance back {back:.3}");
        assert!(back > after, "a wheel down must move the eye back: {after} -> {back}");
    }

    #[test]
    fn a_round_is_the_number_he_chose_and_the_model_after_them_judges() {
        let models: Vec<serde_json::Value> = (0..9)
            .map(|i| serde_json::json!({ "model": format!("m{i}") }))
            .collect();
        // Four: four contestants and the fifth judges, and the judge is not among them.
        let (four, judge) = split_round(&models, 4);
        assert_eq!(four.len(), 4, "four contestants");
        assert_eq!(judge.as_ref().unwrap()["model"], "m4", "the fifth judges");
        assert!(!four.iter().any(|c| c["model"] == "m4"), "the judge is not a contestant");
        // Eight: eight and the ninth.
        let (eight, judge) = split_round(&models, 8);
        assert_eq!(eight.len(), 8);
        assert_eq!(judge.as_ref().unwrap()["model"], "m8");
        // Two: two and the third.
        let (two, judge) = split_round(&models, 2);
        assert_eq!(two.len(), 2);
        assert_eq!(judge.as_ref().unwrap()["model"], "m2");
        // A choice larger than the list is the list, and no judge is named: the engine judges.
        let few: Vec<serde_json::Value> = models.iter().take(3).cloned().collect();
        let (three, judge) = split_round(&few, 8);
        assert_eq!(three.len(), 3);
        assert!(judge.is_none(), "no model left over, so the engine judges");
        println!("ROUND 4+1 / 8+1 / 2+1 / 3+engine");
    }

    #[test]
    fn a_dimension_is_written_as_the_drawing_writes_it() {
        // Whole millimetres stay whole, a fraction stays a fraction, and the file's own text
        // wins over its measurement.
        assert_eq!(dim_number(Some(5000.0), ""), "5000");
        assert_eq!(dim_number(Some(1234.5), ""), "1234.5");
        assert_eq!(dim_number(Some(350.0000000012893), ""), "350");
        assert_eq!(dim_number(Some(349.9999999877588), ""), "350");
        assert_eq!(dim_number(Some(7700.000000000019), "700x11=7700"), "700x11=7700");
        assert_eq!(dim_number(Some(1234.5), "<> mm"), "1234.5 mm");
        println!("DIMNUM 5000/1234.5/350/700x11=7700");
    }

    // The page is centred on the box its scale is taken from.
    //
    // The 2D scale comes from `plan_extents`, which is the scene's box, while the centre used to
    // come from the biggest cluster of element shapes. On 26-3 those are two different places -
    // a 93 m building on (0,0) and a 38 m cluster in its corner at (-29.4, 29.4) m - and the
    // drawing was put 29 m right and 29 m down until its bottom fell outside the canvas.
    #[test]
    fn the_page_is_centred_on_the_box_its_scale_comes_from() {
        let mut c = crate::core::Core::default();
        c.load_demo().expect("the demo model loads");
        assert!(c.scene.is_some(), "the demo model carries a scene");
        let square = |x0: f32, y0: f32, x1: f32, y1: f32| {
            vec![[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
        };
        // The building's own wall, and two columns that cluster together in its corner: the
        // cluster holds more shapes than the wall does, so it is the cluster that used to win.
        c.plan = vec![
            crate::core::geom::PlanShape {
                kind: crate::core::geom::PlanKind::Wall,
                points: square(-46520.0, -46520.0, 46520.0, 46520.0),
                id: "W1".into(),
                label: String::new(),
                step: 0.0,
            },
            crate::core::geom::PlanShape {
                kind: crate::core::geom::PlanKind::Column,
                points: square(-40000.0, -40000.0, -39500.0, -39500.0),
                id: "C1".into(),
                label: String::new(),
                step: 0.0,
            },
            crate::core::geom::PlanShape {
                kind: crate::core::geom::PlanKind::Column,
                points: square(-39000.0, -40000.0, -38500.0, -39500.0),
                id: "C2".into(),
                label: String::new(),
                step: 0.0,
            },
        ];
        if let Some(sc) = c.scene.as_mut() {
            sc.bbox_min = [-46520.0, -46520.0, 0.0];
            sc.bbox_max = [46520.0, 46520.0, 3000.0];
        }
        super::fit_plan_to_plan(&mut c);
        println!("PAGECENTRE {:?} extents {:?}", c.plan_center, c.plan_extents);
        assert!(
            c.plan_center[0].abs() < 1.0 && c.plan_center[1].abs() < 1.0,
            "the page must be centred on the box it is scaled to, not on the corner cluster: {:?}",
            c.plan_center
        );
        assert_eq!(c.plan_extents, [93040.0, 93040.0]);
    }

    // The full path on a real drawing: the shell's own fit, then the shell's own raster, and the
    // drawn pixels measured against the canvas they were drawn into. Nothing here is a copy of
    // the arithmetic - `fit_plan_to_plan` and `Core::frame` are the two functions the app runs,
    // so if the fit goes back to centring on the corner cluster this test goes red.
    //
    // The drawing is 26-3, read by the engine into `CONTINUUM_PLAN_JSON`; with no such file the
    // test runs on the demo's own plan, so it still runs everywhere.
    #[test]
    fn a_real_drawings_box_lands_inside_the_canvas() {
        let mut c = crate::core::Core::default();
        let source = match std::env::var("CONTINUUM_PLAN_JSON") {
            Ok(p) => {
                let text = std::fs::read_to_string(&p)
                    .unwrap_or_else(|e| panic!("CONTINUUM_PLAN_JSON={p}: {e}"));
                let v: serde_json::Value =
                    serde_json::from_str(&text).expect("the plan JSON parses");
                c.load_file(&v).expect("the drawing loads");
                p
            }
            Err(_) => {
                c.load_demo().expect("the demo model loads");
                "the demo plan".to_string()
            }
        };
        let (w, h) = (687u32, 876u32);
        c.view = (w, h);
        super::fit_plan_to_plan(&mut c);
        let frame = c.frame().expect("the page renders");
        assert_eq!((frame.width, frame.height), (w, h));
        // The page's own background is what it fills first; everything that differs from the
        // top-left pixel is something it drew.
        let bg = [frame.rgba[0], frame.rgba[1], frame.rgba[2], frame.rgba[3]];
        let (mut x0, mut y0, mut x1, mut y1) = (u32::MAX, u32::MAX, 0u32, 0u32);
        let mut drawn = 0usize;
        for y in 0..frame.height {
            for x in 0..frame.width {
                let i = ((y * frame.width + x) * 4) as usize;
                let p = [frame.rgba[i], frame.rgba[i + 1], frame.rgba[i + 2], frame.rgba[i + 3]];
                if p != bg {
                    drawn += 1;
                    x0 = x0.min(x); y0 = y0.min(y);
                    x1 = x1.max(x); y1 = y1.max(y);
                }
            }
        }
        println!(
            "CANVASBOX {source}: canvas {w}x{h}, drawn {drawn} px, box ({x0},{y0})..({x1},{y1})"
        );
        assert!(drawn > 0, "the page drew nothing");
        // The page's centre is the centre of the box its scale comes from. These are the values
        // the production fit wrote, read back - not a second copy of its arithmetic - so a fit
        // that goes back to the corner cluster shows up here as the cluster's centre.
        if let Some(sc) = c.scene.as_ref() {
            let centre = [(sc.bbox_min[0] + sc.bbox_max[0]) / 2.0, (sc.bbox_min[1] + sc.bbox_max[1]) / 2.0];
            assert!(
                (c.plan_center[0] - centre[0]).abs() < 1.0 && (c.plan_center[1] - centre[1]).abs() < 1.0,
                "the page is centred on {:?} but the box its scale comes from is centred on {:?}",
                c.plan_center, centre
            );
            assert_eq!(
                c.plan_extents,
                [(sc.bbox_max[0] - sc.bbox_min[0]).max(1.0), (sc.bbox_max[1] - sc.bbox_min[1]).max(1.0)]
            );
        }
        // A drawing that reaches the last row or column was cut by the canvas: the whole page is
        // the canvas, so a building that fits leaves a margin on all four sides.
        assert!(y1 + 1 < h, "the drawing reaches the canvas' bottom row ({y1} of {h}): it was cut");
        assert!(x1 + 1 < w, "the drawing reaches the canvas' right column ({x1} of {w}): it was cut");
        assert!(y0 > 0 && x0 > 0, "the drawing reaches the canvas' top or left edge");
    }

    /// Every screen the window draws has a decision about what opening it loads.
    ///
    /// The defect this holds shut: `screen.show` moved to the keys and the arena and loaded
    /// nothing, so "open the arena" was answered with a blank page. A screen added without an
    /// entry here - or an entry with no sentence - fails, so the next one cannot be forgotten.
    #[test]
    fn every_screen_says_what_opening_it_loads() {
        let ids: Vec<i32> = super::SCREEN_LOADS.iter().map(|(id, _)| *id).collect();
        assert_eq!(ids, (0..=8).collect::<Vec<i32>>(), "every screen 0..=8, once");
        for (id, said) in super::SCREEN_LOADS.iter() {
            assert!(!said.trim().is_empty(), "screen {id} says nothing about what it loads");
        }
        // The two with no loader are named, not silently empty: a page with nothing to load
        // is a decision, and the decision is written down where the next person will read it.
        let no_loader: Vec<i32> = super::SCREEN_LOADS
            .iter()
            .filter(|(_, said)| said.contains("no loader") || said.contains("nothing to load"))
            .map(|(id, _)| *id)
            .collect();
        println!("SCREENLOADS {:?} no-loader {:?}", ids, no_loader);
        assert_eq!(no_loader, vec![0, 4, 5]);
    }

    #[test]
    fn the_plan_zooms_on_ctrl_wheel_only() {
        let mut c = crate::core::Core::default();
        c.load_demo().expect("the demo model loads");
        c.mode_3d = false;
        let before = c.plan_zoom;
        c.zoom_3d(-1.0, None);
        let after = c.plan_zoom;
        println!("PLANZOOM {before:.3} -> {after:.3}");
        assert!(after > before, "ctrl-wheel in the plan must zoom in: {before} -> {after}");
    }
}

#[cfg(test)]
mod chat_log_tests {
    use super::*;

    fn temp(name: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("continuum-chat-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir.join("chat.jsonl")
    }

    #[test]
    fn a_conversation_survives_the_window_closing() {
        let path = temp("roundtrip");
        append_chat_at(&path, &serde_json::json!({"id": 1, "mine": true, "text": "سؤال",
            "files": [{"name": "خطة.pdf", "kind": "pdf", "path": "/tmp/خطة.pdf"}]}));
        append_chat_at(&path, &serde_json::json!({"id": 2, "mine": false, "text": "رد", "model": "P1/a", "tokens": 12}));
        let (saved, bad) = load_chat_at(&path);
        assert_eq!(bad, 0);
        assert_eq!(saved.len(), 2);
        assert_eq!(saved[0]["text"], "سؤال");
        assert_eq!(saved[0]["files"][0]["name"], "خطة.pdf");
        assert_eq!(saved[1]["model"], "P1/a");
    }

    #[test]
    fn the_set_aside_line_rides_on_the_message_it_belongs_to() {
        let path = temp("aside");
        append_chat_at(&path, &serde_json::json!({"id": 7, "mine": true, "text": "شوف الملف"}));
        append_chat_at(&path, &serde_json::json!({"id": 7, "note": "plan.dxf: المشروع مش قادر يقرا dxf"}));
        let (saved, _) = load_chat_at(&path);
        assert_eq!(saved.len(), 1, "a note is not a message of its own");
        assert!(saved[0]["note"].as_str().unwrap_or("").contains("plan.dxf"));
    }

    #[test]
    fn a_line_that_will_not_parse_is_skipped_and_the_rest_is_kept() {
        let path = temp("corrupt");
        std::fs::write(&path, "{\"id\":1,\"text\":\"one\"}\nnot json at all\n{\"id\":2,\"text\":\"two\"}\n").unwrap();
        let (saved, bad) = load_chat_at(&path);
        assert_eq!(bad, 1);
        assert_eq!(saved.len(), 2);
        assert_eq!(saved[1]["text"], "two");
        // and the file is left exactly as it was found
        let raw = std::fs::read_to_string(&path).unwrap();
        assert!(raw.contains("not json at all"), "the file must not be rewritten");
    }

    #[test]
    fn an_old_log_is_rotated_not_rewritten() {
        let path = temp("rotate");
        let filler = "x".repeat(CHAT_LOG_CAP as usize + 10);
        std::fs::write(&path, format!("{{\"id\":1,\"text\":\"{filler}\"}}\n")).unwrap();
        append_chat_at(&path, &serde_json::json!({"id": 2, "text": "new"}));
        let rotated = path.with_file_name("chat.1.jsonl");
        assert!(rotated.exists(), "the old log must still exist");
        let kept = std::fs::read_to_string(&rotated).unwrap();
        assert!(kept.contains(&filler), "nothing of the old conversation may be lost");
        let (saved, _) = load_chat_at(&path);
        assert_eq!(saved.len(), 1);
        assert_eq!(saved[0]["text"], "new");
    }

    #[test]
    fn a_key_in_a_message_is_masked_before_it_is_written() {
        let text = "المفتاح هو sk-abc123DEF456ghi789 وبعده كلام عادي";
        let out = redact_with(text, "");
        assert!(!out.contains("sk-abc123DEF456ghi789"), "{out}");
        assert!(out.contains("وبعده كلام عادي"), "{out}");
    }

    #[test]
    fn the_engines_own_token_never_reaches_the_file() {
        let token = "9f3a1c2b7d4e5f60";
        let out = redact_with("الجلسة شغالة والتوكن 9f3a1c2b7d4e5f60 خلاص", token);
        assert!(!out.contains(token), "{out}");
        assert!(out.contains("الجلسة شغالة"), "{out}");
    }

    #[test]
    fn ordinary_words_are_left_exactly_as_they_were() {
        let text = "الفاتورة رقم 2026 والتاريخ 17 ديسمبر، والملف plan-draft-final.pdf";
        assert_eq!(redact_with(text, ""), text);
    }
}

#[cfg(test)]
mod arena_round_tests {
    use super::*;

    fn a_card(name: &str) -> Card {
        Card { name: name.into(), output: "".into(), error: "".into(), badge: "".into(), tone: 0,
               order: "".into(), meta: "".into(), verdict: "".into(), h: 56, full_h: 56 }
    }

    fn eight() -> Vec<Card> {
        (1..=8).map(|i| a_card(&format!("m{i}"))).collect()
    }

    #[test]
    fn the_page_shows_four_and_the_other_four_sit_behind_the_swap() {
        let all = eight();
        let front: Vec<String> = page_slice(&all, false).iter().map(|c| c.name.to_string()).collect();
        let behind: Vec<String> = page_slice(&all, true).iter().map(|c| c.name.to_string()).collect();
        assert_eq!(front, ["m1", "m2", "m3", "m4"]);
        assert_eq!(behind, ["m5", "m6", "m7", "m8"]);
    }

    #[test]
    fn a_round_of_five_shows_four_and_puts_the_fifth_behind_the_swap() {
        let all: Vec<Card> = (1..=5).map(|i| a_card(&format!("m{i}"))).collect();
        assert_eq!(page_slice(&all, false).len(), 4);
        assert_eq!(page_slice(&all, true).len(), 1, "the fifth card has somewhere to go");
        assert_eq!(page_slice(&all, true)[0].name, "m5");
    }

    #[test]
    fn swapping_never_changes_a_card_it_only_changes_which_four_are_in_front() {
        let all = eight();
        let before = all.clone();
        let _ = page_slice(&all, true);
        let _ = page_slice(&all, false);
        assert_eq!(all.len(), before.len());
        assert_eq!(all[0].name, before[0].name);
    }

    #[test]
    fn the_order_turns_by_one_each_round_so_no_model_keeps_first_place() {
        let list: Vec<serde_json::Value> = (1..=8).map(|i| serde_json::json!({"name": format!("m{i}")})).collect();
        let names = |v: &Vec<serde_json::Value>| -> Vec<String> {
            v.iter().map(|m| m["name"].as_str().unwrap_or("").to_string()).collect()
        };
        assert_eq!(names(&turn_order(list.clone(), 0))[0], "m1");
        assert_eq!(names(&turn_order(list.clone(), 1))[0], "m2");
        assert_eq!(names(&turn_order(list.clone(), 3))[0], "m4");
        assert_eq!(names(&turn_order(list.clone(), 8))[0], "m1", "it comes round again");
        // Nothing is lost or duplicated by turning it.
        let mut sorted = names(&turn_order(list, 5));
        sorted.sort();
        assert_eq!(sorted, ["m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8"]);
    }

    #[test]
    fn a_press_on_a_card_asks_the_model_whose_card_it_is() {
        assert_eq!(card_slot(0, false), 0);
        assert_eq!(card_slot(3, false), 3);
        assert_eq!(card_slot(0, true), 4, "the first card behind the swap is the fifth model");
        assert_eq!(card_slot(3, true), 7);
        assert_eq!(card_slot(-1, false), 0, "a press that arrives out of range does not panic");
    }

    #[test]
    fn the_judge_view_numbers_the_answers_and_never_names_the_models() {
        let run = serde_json::json!({
            "run_id": "run-3", "status": "awaiting_approval",
            "models": [{"name": "P1/a", "output": "one", "error": ""},
                       {"name": "P2/b", "output": "two", "error": ""}],
            "table": [{"model": "P1/a", "review_average": 9.0, "reviews_received": 4},
                      {"model": "P2/b", "review_average": 6.5, "reviews_received": 4}],
            "arena": {"calls": 6, "judge": {"winner": "P1/a", "reasons": "واضحة."}}
        });
        let v = arena_view(&run);
        let names: Vec<String> = v.scores.iter().map(|r| r.name.to_string()).collect();
        assert_eq!(names, ["١", "٢"], "the table is numbers, in the judge's own order");
        assert!(v.judge_winner.contains("١"), "{}", v.judge_winner);
        assert!(!v.judge_winner.contains("P1/a"), "{}", v.judge_winner);
    }

    #[test]
    fn a_judge_that_answered_in_prose_is_not_drawn_as_a_decision() {
        let run = serde_json::json!({
            "run_id": "run-1", "status": "awaiting_approval",
            "models": [{"name": "P1/a", "output": "one", "error": ""}],
            "table": [],
            "arena": {"calls": 3, "judge": {"winner": "P1/a",
                "reasons": "judge reply was not parseable JSON; the review ranking decided it"}}
        });
        let v = arena_view(&run);
        assert!(!v.verdict_real, "a fallback must not read as the judge deciding");
        assert!(v.verdict_line.contains("المراجعات"), "{}", v.verdict_line);
    }

    #[test]
    fn a_judge_that_decided_is_drawn_as_a_decision() {
        let run = serde_json::json!({
            "run_id": "run-2", "status": "awaiting_approval",
            "models": [{"name": "P1/a", "output": "one", "error": ""}],
            "table": [],
            "arena": {"calls": 3, "judge": {"winner": "P1/a", "reasons": "أربع إجابات اتفقت."}}
        });
        let v = arena_view(&run);
        assert!(v.verdict_real);
        assert!(v.verdict_line.contains("قرر"), "{}", v.verdict_line);
    }
}

#[cfg(test)]
mod media_tests {
    use super::*;

    fn att(name: &str, path: &str, kind: &str, mime: &str) -> Att {
        Att { path: path.to_string(), name: name.to_string(), size: 1,
              kind: kind.to_string(), mime: mime.to_string() }
    }

    fn an_image_on_disk() -> String {
        format!("{}/../shell/assets/mark.png", env!("CARGO_MANIFEST_DIR"))
    }

    #[test]
    fn a_picture_attached_to_a_message_keeps_its_thumbnail_and_its_name() {
        let path = an_image_on_disk();
        let pics = pics_of(&[att("mark.png", &path, "image", "image/png")]);
        assert_eq!(pics.len(), 1);
        assert_eq!(pics[0].name, "mark.png");
        assert_eq!(pics[0].kind, "image");
        assert_eq!(pics[0].path, path);
        // Loaded here, once, rather than on every repaint of the row.
        assert!(pics[0].thumb.size().width > 0, "the thumbnail did not load");
    }

    #[test]
    fn a_document_and_a_recording_are_named_without_a_thumbnail() {
        let pics = pics_of(&[
            att("plan.dxf", "/tmp/plan.dxf", "dxf", ""),
            att("note.m4a", "/tmp/note.m4a", "m4a", ""),
        ]);
        assert_eq!(pics.len(), 2);
        assert_eq!(pics[0].kind, "document");
        assert_eq!(pics[1].kind, "audio");
        assert!(pics[0].thumb.size().width == 0 && pics[1].thumb.size().width == 0);
        assert_eq!(pics[0].name, "plan.dxf");
        assert_eq!(pics[1].name, "note.m4a");
    }

    #[test]
    fn a_picture_whose_file_cannot_be_read_still_appears_under_its_name() {
        let pics = pics_of(&[att("gone.png", "/tmp/definitely-not-here-9f3a.png", "image", "image/png")]);
        assert_eq!(pics.len(), 1, "the message must not lose the file it carried");
        assert_eq!(pics[0].name, "gone.png");
        assert!(pics[0].thumb.size().width == 0);
    }

    #[test]
    fn a_message_with_no_files_carries_no_pictures() {
        assert!(pics_of(&[]).is_empty());
    }
}

#[cfg(test)]
mod arena_tests {
    use super::*;

    fn run_with(models: serde_json::Value, table: serde_json::Value, status: &str) -> serde_json::Value {
        serde_json::json!({
            "run_id": "run-1", "status": status,
            "models": models, "table": table,
            "arena": {"calls": 11, "judge": {"winner": "P1/a", "reasons": "أربع إجابات اتفقت."}}
        })
    }

    fn five_models() -> serde_json::Value {
        serde_json::json!([
            {"name": "P1/a", "output": "answer one", "error": ""},
            {"name": "P2/b", "output": "answer two", "error": ""},
            {"name": "P3/c", "output": "answer three", "error": ""},
            {"name": "P4/d", "output": "answer four", "error": ""},
            {"name": "P5/e", "output": "answer five", "error": ""}
        ])
    }

    fn five_rows() -> serde_json::Value {
        serde_json::json!([
            {"model": "P1/a", "latency_ms": 8000, "tokens": {"total_tokens": 300}, "review_average": 9.0, "reviews_received": 4},
            {"model": "P2/b", "latency_ms": 2000, "tokens": {"total_tokens": 300}, "review_average": 8.25, "reviews_received": 4},
            {"model": "P3/c", "latency_ms": 2000, "tokens": {"total_tokens": 300}, "review_average": 7.5, "reviews_received": 4},
            {"model": "P4/d", "latency_ms": 2000, "tokens": {"total_tokens": 300}, "review_average": 6.75, "reviews_received": 4},
            {"model": "P5/e", "latency_ms": 2000, "tokens": {"total_tokens": 300}, "review_average": 6.0, "reviews_received": 4}
        ])
    }

    #[test]
    fn a_file_the_engine_left_out_is_named_under_the_message_in_arabic() {
        let items = vec![serde_json::json!({"name": "plan.dxf", "kind": "dxf",
                                            "reason": "unsupported_kind",
                                            "said": "plan.dxf: the chat cannot read dxf files, so it was left out"})];
        let line = aside_line(&items);
        assert!(line.contains("plan.dxf"), "{line}");
        assert!(line.contains("dxf"), "{line}");
        assert!(!line.contains("the chat cannot read"), "no English on an Arabic screen: {line}");
    }

    #[test]
    fn several_files_left_out_each_get_their_own_line() {
        let items = vec![
            serde_json::json!({"name": "a.dwg", "kind": "dwg", "reason": "unsupported_kind", "said": "a"}),
            serde_json::json!({"name": "b.png", "kind": "image", "reason": "unreadable_image", "said": "b"}),
        ];
        let line = aside_line(&items);
        assert_eq!(line.lines().count(), 2, "{line}");
        assert!(line.contains("a.dwg") && line.contains("b.png"), "{line}");
    }

    #[test]
    fn nothing_left_out_is_no_line_at_all() {
        assert!(aside_line(&[]).is_empty());
    }

    #[test]
    fn with_no_engine_and_no_files_the_page_names_the_paths_instead_of_printing_nothing() {
        let dir = std::env::temp_dir().join("continuum-log-empty");
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let (rows, status) = engine_log_tail_in(&dir, 40);
        assert!(rows.is_empty());
        assert!(status.contains("engine.err.log") || status.contains(&dir.display().to_string()),
                "the status names where it looked: {status}");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_failed_start_shows_the_tail_of_the_run_that_died() {
        let dir = std::env::temp_dir().join("continuum-log-tail");
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("engine.err.log"),
                       "Traceback (most recent call last):\nModuleNotFoundError: No module named 'httpx'\n").unwrap();
        std::fs::write(dir.join("engine.out.log"), "CONTINUUM API starting\n").unwrap();
        let (rows, status) = engine_log_tail_in(&dir, 40);
        assert_eq!(rows.len(), 3, "two lines from err and one from out");
        assert!(rows[1].detail.contains("ModuleNotFoundError"), "the reason is the line the person needs");
        assert!(status.contains("not running") || status.contains("مش شغّال"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_tail_keeps_the_last_lines_and_not_the_first_ones() {
        let dir = std::env::temp_dir().join("continuum-log-limit");
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let body: String = (1..=100).map(|i| format!("line {i}\n")).collect();
        std::fs::write(dir.join("engine.err.log"), body).unwrap();
        let (rows, _status) = engine_log_tail_in(&dir, 5);
        assert_eq!(rows.len(), 5);
        assert!(rows[4].detail.contains("line 100"), "the last line is the newest");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_saved_size_below_the_minimum_returns_to_the_default() {
        assert_eq!(usable_saved_size((Some(700), Some(500)), None), None);
        assert_eq!(usable_saved_size((Some(1200), Some(500)), None), None, "one axis short is short");
    }

    #[test]
    fn a_saved_size_exactly_at_the_minimum_is_left_alone() {
        assert_eq!(usable_saved_size((Some(MIN_W as i64), Some(MIN_H as i64)), None),
                   Some((MIN_W as i64, MIN_H as i64)));
    }

    #[test]
    fn a_saved_size_larger_than_the_work_area_returns_to_the_default() {
        // A 1366x768 work area: the frame takes 16 wide and 39 tall.
        let area = Some((0, 0, 1366, 768));
        assert_eq!(usable_saved_size((Some(1600), Some(1000)), area), None);
        assert_eq!(usable_saved_size((Some(1350), Some(729)), area), Some((1350, 729)),
                   "exactly the largest that fits is a size they can have meant");
    }

    #[test]
    fn no_saved_size_returns_to_the_default() {
        assert_eq!(usable_saved_size((None, None), None), None);
        assert_eq!(usable_saved_size((Some(1200), None), None), None);
    }

    #[test]
    fn a_full_run_draws_five_cards_with_their_facts() {
        let v = arena_view(&run_with(five_models(), five_rows(), "awaiting_approval"));
        assert_eq!(v.cards.len(), 5);
        assert!(v.cards.iter().all(|c| !c.meta.is_empty()), "every card has its measured line");
        assert_eq!(v.cards[0].badge, "P");
        assert_eq!(v.scores.len(), 5);
        assert!(v.can_approve, "a run awaiting approval offers the verdict");
    }

    #[test]
    fn no_models_draws_no_cards_and_offers_no_verdict() {
        let v = arena_view(&run_with(serde_json::json!([]), five_rows(), "awaiting_approval"));
        assert_eq!(v.cards.len(), 0);
        assert!(!v.can_approve);
    }

    #[test]
    fn a_card_with_no_table_row_draws_no_measured_line() {
        let v = arena_view(&run_with(five_models(), serde_json::json!([]), "awaiting_approval"));
        assert_eq!(v.cards.len(), 5);
        assert!(v.cards.iter().all(|c| c.meta.is_empty()), "no row means no numbers, not zeros");
    }

    #[test]
    fn a_row_of_real_zeros_still_prints_zeros() {
        let table = serde_json::json!([
            {"model": "P1/a", "latency_ms": 0, "tokens": {"total_tokens": 0}, "review_average": 0.0, "reviews_received": 0}
        ]);
        let v = arena_view(&run_with(five_models(), table, "awaiting_approval"));
        assert!(!v.cards[0].meta.is_empty(), "a measured zero is a fact and it is printed");
        assert!(v.cards[0].meta.contains('0') || v.cards[0].meta.contains('٠'));
        assert!(v.cards[1].meta.is_empty(), "the cards with no row still print nothing");
    }

    #[test]
    fn a_status_that_is_not_awaiting_approval_leaves_the_verdict_dead() {
        let v = arena_view(&run_with(five_models(), five_rows(), "executed"));
        assert!(!v.can_approve);
    }

    #[test]
    fn a_missing_file_is_an_error_that_names_the_path() {
        let why = load_fixture("/nonexistent/arena-fixture.json").unwrap_err();
        assert!(why.contains("/nonexistent/arena-fixture.json"), "{why}");
    }

    #[test]
    fn a_file_with_no_run_object_says_so() {
        let path = std::env::temp_dir().join("arena-fixture-no-run.json");
        std::fs::write(&path, "{\"cards\": []}").unwrap();
        let why = load_fixture(path.to_str().unwrap()).unwrap_err();
        assert!(why.contains("no run object"), "{why}");
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn a_file_that_is_not_json_says_so() {
        let path = std::env::temp_dir().join("arena-fixture-not-json.json");
        std::fs::write(&path, "not json at all").unwrap();
        let why = load_fixture(path.to_str().unwrap()).unwrap_err();
        assert!(why.contains("not JSON"), "{why}");
        let _ = std::fs::remove_file(&path);
    }
}

#[cfg(test)]
mod loader_tests {
    use super::*;

    /// A Windows path goes into the query whole. A raw one is cut at the first space,
    /// and the engine is then asked about a path nobody named.
    #[test]
    fn a_path_with_spaces_and_backslashes_is_encoded_whole() {
        let p = r"C:\Users\Amr\My Plans\ground floor.dxf";
        let e = query_escape(p);
        assert!(!e.contains(' ') && !e.contains('\\') && !e.contains(':'), "{e}");
        assert_eq!(e.matches("%20").count(), 2);
        assert!(e.starts_with("C%3A%5CUsers%5CAmr"), "{e}");
    }

    /// A tier on disk and a tier that is not are two different sentences, and the disk is the
    /// engine's answer, not this file's opinion.
    #[test]
    fn a_local_row_says_on_disk_only_when_the_engine_says_downloaded() {
        let here = local_row_state(1056, true);
        let absent = local_row_state(1056, false);
        assert_ne!(here, absent);
        assert!(here.contains("على الجهاز") || here.contains("on disk"), "{here}");
        assert!(absent.contains("بيتحمّل") || absent.contains("downloads when chosen"), "{absent}");
        assert!(here.contains("1056") && absent.contains("1056"), "{here} / {absent}");
    }

    /// The refusal keeps the engine's own words. For a DXF with nothing recognisable,
    /// the layers it saw are the fact, and they are not paraphrased away.
    #[test]
    fn a_refusal_keeps_the_engines_own_reason() {
        let (line, detail) = core_refusal(
            "no_elements",
            "no walls and no columns were recognised in notes.dxf; its layers are: A-ANNO-TEXT",
        );
        assert!(line.contains("طبقة"), "{line}");
        assert!(detail.contains("A-ANNO-TEXT"), "{detail}");
        // A DWG with no converter says which file it left unread and that the drawing is not
        // empty, and it no longer sends the person off to convert it by hand.
        let (dwg, _) = core_refusal(
            "dwg_no_converter",
            "dwg2dxf is not available, so plan.dwg was not read. The drawing is not empty; the converter is missing.",
        );
        assert!(dwg.contains("dwg2dxf"), "{dwg}");
        assert!(dwg.contains("المحوّل"), "{dwg}");
        assert!(!dwg.contains("احفظه DXF"), "{dwg}");
        let (_, kept) = core_refusal("something_new", "engine said so");
        assert_eq!(kept, "engine said so");
    }
}

#[cfg(test)]
mod lock_recovery_tests {
    use super::*;

    /// A panic while the state is locked must not take the page with it. The lock is poisoned
    /// here the way a real panic under it would poison it, and the next action still gets the
    /// state and changes it. A recovery path that is only reasoned about is not a recovery path.
    #[test]
    fn a_poisoned_lock_still_lets_an_action_through() {
        let state = std::sync::Arc::new(std::sync::Mutex::new(core::Core::default()));
        let poisoner = state.clone();
        let died = std::thread::spawn(move || {
            let _guard = poisoner.lock().unwrap();
            panic!("poison the lock on purpose");
        })
        .join();
        assert!(died.is_err(), "the poisoning thread was supposed to panic");
        assert!(state.is_poisoned(), "the lock was not poisoned, so this proves nothing");
        {
            let mut c = lock_core(&state);
            c.status = "the page still answers".to_string();
        }
        let c = lock_core(&state);
        assert_eq!(c.status, "the page still answers");
    }
}

// The conversation as one HTML file. Returns the path, how many images were written, and how
// many could not be read - the caller says all three out loud, so a file that lost a picture
// is never handed over as if it had everything.
fn export_conversation(vm: &slint::VecModel<Msg>) -> Result<(std::path::PathBuf, usize, usize), String> {
    fn esc(s: &str) -> String {
        s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;")
    }
    let mut body = String::new();
    let mut images = 0usize;
    let mut missing: Vec<String> = Vec::new();
    let mut messages = 0usize;
    for i in 0..vm.row_count() {
        let Some(r) = vm.row_data(i) else { continue };
        messages += 1;
        let who = if r.mine {
            "أنت".to_string()
        } else if r.model.is_empty() {
            "Continuum".to_string()
        } else {
            r.model.to_string()
        };
        body.push_str(&format!(
            "<div class=\"m{}\">\n<div class=\"who\">{}</div>\n",
            if r.mine { " mine" } else { "" },
            esc(&who)
        ));
        if !r.text.is_empty() {
            body.push_str(&format!(
                "<div class=\"t\">{}</div>\n",
                esc(&r.text).replace('\n', "<br>")
            ));
        }
        let pics = r.pics;
        for j in 0..pics.row_count() {
            let Some(p) = pics.row_data(j) else { continue };
            let path = p.path.to_string();
            let name = if p.name.is_empty() { path.clone() } else { p.name.to_string() };
            if p.kind.as_str() == "image" {
                images += 1;
                match std::fs::read(&path) {
                    Ok(bytes) => {
                        let mime = match path.rsplit('.').next().unwrap_or("").to_ascii_lowercase().as_str() {
                            "jpg" | "jpeg" => "image/jpeg",
                            "gif" => "image/gif",
                            "webp" => "image/webp",
                            _ => "image/png",
                        };
                        body.push_str(&format!(
                            "<img alt=\"{}\" src=\"data:{};base64,{}\">\n",
                            esc(&name),
                            mime,
                            b64(&bytes)
                        ));
                    }
                    Err(_) => missing.push(name),
                }
            } else {
                body.push_str(&format!("<div class=\"f\">ملف: {}</div>\n", esc(&name)));
            }
        }
        body.push_str("</div>\n");
    }

    let embedded = images - missing.len();
    let mut tail = String::new();
    if !missing.is_empty() {
        tail.push_str(&format!(
            "<div class=\"miss\"><b>صور ما اتضمّنتش ({}):</b><br>{}</div>\n",
            missing.len(),
            missing.iter().map(|n| esc(n)).collect::<Vec<_>>().join("<br>")
        ));
    }
    let said = if messages == 1 {
        "رسالة واحدة".to_string()
    } else {
        format!("{messages} رسايل")
    };
    tail.push_str(&format!(
        "<div class=\"foot\">{} · {} من {} صورة اتضمّنت</div>\n",
        said, embedded, images
    ));

    let html = format!(
        "<!doctype html>\n<html lang=\"ar\" dir=\"rtl\"><head><meta charset=\"utf-8\">\n<title>محادثة Continuum</title>\n<style>\nbody{{margin:0;padding:32px 0;background:#f7f7f5;color:#1b1b1a;\
font-family:'Segoe UI','Noto Sans Arabic',system-ui,sans-serif;font-size:15px;line-height:1.7}}\n.wrap{{max-width:720px;margin:0 auto;padding:0 20px}}\n.m{{margin:0 0 18px;padding:14px 16px;border-radius:12px;background:#fff;border:1px solid #e6e6e2}}\n.m.mine{{background:#f0f0ec;border-color:#e0e0da}}\n.who{{font-size:11.5px;color:#77776f;margin-bottom:6px}}\n.t{{white-space:normal}}\nimg{{max-width:100%;border-radius:8px;margin-top:10px;display:block}}\n.f{{font-size:12px;color:#77776f;margin-top:8px}}\n.miss{{margin:22px 0;padding:12px 14px;border-radius:10px;background:#fdf1f0;border:1px solid #f0cfcb;font-size:12.5px}}\n.foot{{margin-top:26px;font-size:11.5px;color:#8a8a82;text-align:center}}\n</style></head><body><div class=\"wrap\">\n{body}{tail}</div></body></html>\n"
    );

    let dir = std::env::var("USERPROFILE")
        .ok()
        .map(|p| std::path::PathBuf::from(p).join("Documents"))
        .or_else(|| std::env::var("HOME").ok().map(|p| std::path::PathBuf::from(p).join("Documents")))
        .unwrap_or_else(std::env::temp_dir);
    let _ = std::fs::create_dir_all(&dir);
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let path = dir.join(format!("continuum-chat-{stamp}.html"));
    std::fs::write(&path, html).map_err(|e| e.to_string())?;
    Ok((path, images, missing.len()))
}

/// The clipboard round trip, on the only platform that has one.
///
/// This does not run on the machine the interface is developed on - `clip` is a Windows API
/// and the other build returns false by construction. It is here so the Windows build proves
/// the claim instead of assuming it: the same call the copy mark makes, then a read back
/// through user32 to see what the clipboard actually holds. NOT RUN on the development
/// machine, and not to be read as passing until it has run on Windows.
#[cfg(all(test, windows))]
mod clipboard_round_trip {
    use std::ffi::c_void;
    #[link(name = "user32")]
    extern "system" {
        fn OpenClipboard(h: *mut c_void) -> i32;
        fn GetClipboardData(fmt: u32) -> *mut c_void;
        fn CloseClipboard() -> i32;
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn GlobalLock(mem: *mut c_void) -> *mut c_void;
        fn GlobalUnlock(mem: *mut c_void) -> i32;
    }

    #[test]
    fn what_was_copied_is_what_the_clipboard_holds() {
        let said = "رسالة رقم 12 في المحادثة";
        assert!(super::clip::copy(said), "the copy itself failed");
        unsafe {
            assert!(OpenClipboard(std::ptr::null_mut()) != 0, "the clipboard would not open");
            let handle = GetClipboardData(13); // CF_UNICODETEXT
            assert!(!handle.is_null(), "the clipboard holds no unicode text");
            let start = GlobalLock(handle) as *const u16;
            assert!(!start.is_null(), "the clipboard's memory would not lock");
            let mut len = 0usize;
            while *start.add(len) != 0 {
                len += 1;
            }
            let got = String::from_utf16_lossy(std::slice::from_raw_parts(start, len));
            GlobalUnlock(handle);
            CloseClipboard();
            assert_eq!(got, said, "the clipboard holds something else");
        }
    }
}
