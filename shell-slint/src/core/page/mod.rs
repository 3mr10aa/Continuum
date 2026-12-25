//! The Core page, built on the foundation instead of on the page it replaces.
//!
//! The renderer (`geom`, `raster`) and the reader's wire format (`model_json`) are the base
//! and stay as they are. Everything above them is here, one file per responsibility:
//!
//! * `sheet`   - the reader's answer made drawable: the model, the solid, one level's plan,
//!               the drawing's own ink, and the numbers the header states.
//! * `layers`  - the drawing's layers as the person works them: current, off, frozen, locked.
//! * `state`   - what the page is showing right now: the drawing, the open section, the panel.
//! * `view2d`  - the plan's camera: fit, zoom at the cursor, the stack the back arrow walks.
//! * `view3d`  - the solid's camera: orbit, the four presets, level by level.
//! * `overlay` - what the page draws and takes away again: a snap mark, a temporary dimension.
//!
//! Nothing in this tree knows about Slint. `ui.rs` is the one file that does, so every
//! decision below can be tested without a window and a drawing can be drawn without a GPU.
//!
//! The rule the whole tab is divided by, recorded here because every file below answers to it:
//! **a tool either writes into the drawing file or it does not.** Reading and annotating what
//! is on the display can be built on what exists today. Writing into the file waits for the
//! editor that does not exist yet, and says so in its own row, in Arabic, on the page - never
//! only in the log, and never as a button that goes quiet when it is pressed. That is the line
//! the 82 tools fall on: 39 run, 43 declared.

pub mod aids;
pub mod controller;
pub mod annotate;
pub mod history;
pub mod layers;
pub mod measure;
pub mod overlay;
pub mod palette;
pub mod pen;
pub mod record;
pub mod sheet;
pub mod snap;
pub mod state;
pub mod view2d;
pub mod view3d;

pub use aids::Aids;
pub use controller::{CommandResult, Controller};
pub use annotate::{Dim, DimKind};
pub use layers::{Layer, LayerTable};
pub use measure::{Kind as MeasureKind, Measure, Measured};
pub use overlay::{Mark, Overlay, Snap};
pub use palette::keys::Keys;
pub use palette::{Ready, Tool, TOOLS};
pub use history::{Entry, Kind as LogKind, Log};
pub use record::{ElementRow, Unknowns};
pub use sheet::{Sheet, SheetCounts};
pub use snap::{Caught, Modes};
pub use state::{PageState, Panel, Section, Selection, Tab};
pub use view2d::View2D;
pub use view3d::View3D;

/// Why the page has nothing to put on it.
///
/// One value carries the reader's own code, the sentence a person reads in Arabic, and the
/// same sentence for the log. The page shows the Arabic in the row that refused instead of
/// a blank canvas: a page with nothing on it looks like a successful read, and that is the
/// one thing a refusal must never look like.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PageError {
    /// The engine's own refusal code where there is one, so the screen, the log and the
    /// answer that produced it say one word for one failure.
    pub code: String,
    /// The sentence the page shows.
    pub ar: String,
    /// The same sentence for the log.
    pub en: String,
}

impl PageError {
    pub fn new(code: impl Into<String>, ar: impl Into<String>, en: impl Into<String>) -> Self {
        PageError { code: code.into(), ar: ar.into(), en: en.into() }
    }

    /// A refusal the reader named. The known codes are translated once, here, so no row has
    /// to carry its own copy of the sentence; an unknown code keeps the engine's words
    /// rather than losing them.
    pub fn from_reader(code: &str, detail: &str) -> Self {
        let ar = match code {
            "no_geometry" => "الملف اتقرأ ومفيش فيه أي حاجة تترسم.",
            "not_found" => "مفيش ملف على المسار ده.",
            "no_path" => "مفيش رسمة محددة.",
            "no_preview" => "الملف مفيهوش صورة معاينة البناء ده يقراها.",
            "unsupported" => "البناء ده مش بيفتح الصيغة دي.",
            _ => detail,
        };
        PageError::new(code, ar, detail)
    }

    /// The one line the page prints: the code, then the sentence.
    pub fn line(&self) -> String {
        if self.ar.trim().is_empty() {
            self.code.clone()
        } else {
            format!("{} · {}", self.code, self.ar)
        }
    }
}

impl std::fmt::Display for PageError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.line())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_reader_refusal_is_said_in_arabic_on_the_page_and_keeps_its_code() {
        let e = PageError::from_reader("no_geometry", "the answer holds no elements");
        assert_eq!(e.code, "no_geometry");
        assert!(e.ar.contains("مفيش فيه أي حاجة تترسم"));
        assert_eq!(e.en, "the answer holds no elements");
        assert_eq!(e.line(), "no_geometry · الملف اتقرأ ومفيش فيه أي حاجة تترسم.");
    }

    #[test]
    fn a_code_nobody_translated_keeps_the_readers_own_words() {
        let e = PageError::from_reader("locked_file", "the file is open in another program");
        assert_eq!(e.ar, "the file is open in another program");
        assert!(e.line().starts_with("locked_file · "));
    }
}
