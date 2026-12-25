//! The log: what the page read, what it drew, and what the engine said.
//!
//! The log is the page's memory of itself. Three kinds of line go into it and they never mix:
//! a **read** (this file, this many primitives, at this time), a **tool** (this row ran and
//! said this), and the **engine's own history** for the drawing, which arrives from the
//! engine's history route and is kept as its own segment so a page line is never mistaken for
//! an engine line. A log that mixes the three is a log nobody can read, which is why the
//! segment is part of the type and not a label added later.

/// What a line is.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    /// A drawing was read.
    Read,
    /// A row ran.
    Tool,
    /// The engine's own record for this drawing.
    Engine,
    /// A read or a tool refused, and why.
    Refusal,
}

impl Kind {
    pub fn ar(self) -> &'static str {
        match self {
            Kind::Read => "قراءة",
            Kind::Tool => "أمر",
            Kind::Engine => "محرّك",
            Kind::Refusal => "رفض",
        }
    }
}

/// One line of the log.
#[derive(Debug, Clone, PartialEq)]
pub struct Entry {
    /// The time as the answer states it, or the page's own when the page made the line.
    pub at: String,
    pub kind: Kind,
    pub line: String,
}

/// The log itself.
#[derive(Debug, Clone, Default)]
pub struct Log {
    pub entries: Vec<Entry>,
    /// The engine's own history for this drawing, kept apart from the page's lines.
    pub engine: Vec<Entry>,
}

/// How many lines the log keeps.
const DEPTH: usize = 400;

impl Log {
    pub fn push(&mut self, at: impl Into<String>, kind: Kind, line: impl Into<String>) {
        self.entries.push(Entry { at: at.into(), kind, line: line.into() });
        if self.entries.len() > DEPTH {
            self.entries.remove(0);
        }
    }

    /// The engine's history for a drawing, from the answer its route returned: records with a
    /// time and a line. Anything else in the list is skipped rather than shown as a line
    /// nobody can read.
    pub fn take_engine(&mut self, value: &serde_json::Value) {
        self.engine.clear();
        let list = value
            .get("history")
            .and_then(|x| x.as_array())
            .or_else(|| value.as_array());
        let Some(list) = list else { return };
        for item in list {
            let at = item
                .get("at")
                .or_else(|| item.get("time"))
                .or_else(|| item.get("ts"))
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string();
            let line = item
                .get("line")
                .or_else(|| item.get("what"))
                .or_else(|| item.get("event"))
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string();
            if line.is_empty() {
                continue;
            }
            self.engine.push(Entry { at, kind: Kind::Engine, line });
        }
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty() && self.engine.is_empty()
    }

    /// The day a line belongs to, from the time the answer wrote. A line with no time is
    /// filed under its own heading rather than under today, because a wrong date is worse
    /// than no date.
    pub fn day_of(at: &str) -> Option<(i32, u32, u32)> {
        let date = at.split('T').next().unwrap_or("");
        let mut parts = date.split('-');
        let y = parts.next()?.parse().ok()?;
        let m = parts.next()?.parse().ok()?;
        let d = parts.next()?.parse().ok()?;
        Some((y, m, d))
    }

    /// The log grouped by day, newest day first, as the log tab lists it.
    pub fn by_day(&self) -> Vec<(String, Vec<&Entry>)> {
        let mut days: Vec<(String, Vec<&Entry>)> = Vec::new();
        for e in self.entries.iter().chain(self.engine.iter()) {
            let key = match Log::day_of(&e.at) {
                Some((y, m, d)) => format!("{y:04}-{m:02}-{d:02}"),
                None => "بلا تاريخ".to_string(),
            };
            match days.iter_mut().find(|(k, _)| *k == key) {
                Some((_, v)) => v.push(e),
                None => days.push((key, vec![e])),
            }
        }
        // Newest day first, and the undated lines last: a line with no date is not news, and
        // putting it above today's would read as if it had happened today.
        days.sort_by(|a, b| {
            let undated = |k: &str| k == "بلا تاريخ";
            match (undated(&a.0), undated(&b.0)) {
                (true, false) => std::cmp::Ordering::Greater,
                (false, true) => std::cmp::Ordering::Less,
                _ => b.0.cmp(&a.0),
            }
        });
        days
    }

    /// The line the log tab shows for the engine's own segment.
    pub fn engine_line(&self) -> String {
        if self.engine.is_empty() {
            "المحرّك: مفيش سجل للرسمة دي".to_string()
        } else {
            format!("المحرّك: {} سطر", self.engine.len())
        }
    }

    /// How many lines of each kind, for the tab's own counters.
    pub fn counts(&self) -> (usize, usize, usize) {
        let reads = self.entries.iter().filter(|e| e.kind == Kind::Read).count();
        let tools = self.entries.iter().filter(|e| e.kind == Kind::Tool).count();
        let refusals = self.entries.iter().filter(|e| e.kind == Kind::Refusal).count();
        (reads, tools, refusals)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_line_keeps_its_kind_and_the_log_says_how_many_of_each() {
        let mut log = Log::default();
        log.push("2026-12-25T09:14:00Z", Kind::Read, "قرأ 485 بدائي");
        log.push("2026-12-25T09:15:00Z", Kind::Tool, "زوم 125%");
        log.push("2026-12-25T09:16:00Z", Kind::Refusal, "not_found · مفيش ملف");
        assert_eq!(log.counts(), (1, 1, 1));
        assert_eq!(log.entries[0].kind.ar(), "قراءة");
    }

    #[test]
    fn the_engine_history_is_its_own_segment_and_never_mixed_into_the_page_lines() {
        let mut log = Log::default();
        log.push("2026-12-25T09:14:00Z", Kind::Read, "قرأ");
        log.take_engine(&serde_json::json!({
            "history": [
                {"at": "2026-12-24T18:00:00Z", "line": "engine wrote 26-3.dxf"},
                {"at": "2026-12-24T19:00:00Z", "event": "read"},
                {"noline": true}
            ]
        }));
        assert_eq!(log.entries.len(), 1);
        assert_eq!(log.engine.len(), 2, "two readable lines, the third skipped");
        assert_eq!(log.engine_line(), "المحرّك: 2 سطر");
        assert!(log.entries.iter().all(|e| e.kind != Kind::Engine));
    }

    #[test]
    fn the_log_is_grouped_by_the_day_the_answer_wrote_and_undated_lines_are_not_given_a_day() {
        let mut log = Log::default();
        log.push("2026-12-25T09:14:00Z", Kind::Read, "a");
        log.push("2026-12-24T09:14:00Z", Kind::Read, "b");
        log.push("", Kind::Tool, "c");
        let days = log.by_day();
        assert_eq!(days[0].0, "2026-12-25");
        assert_eq!(days[1].0, "2026-12-24");
        assert_eq!(days[2].0, "بلا تاريخ");
        assert_eq!(Log::day_of("2026-12-25T09:14:00Z"), Some((2026, 12, 25)));
        assert_eq!(Log::day_of("nonsense"), None);
    }

    #[test]
    fn a_log_with_nothing_in_it_says_so_rather_than_showing_an_empty_segment() {
        let log = Log::default();
        assert!(log.is_empty());
        assert_eq!(log.engine_line(), "المحرّك: مفيش سجل للرسمة دي");
    }

    #[test]
    fn the_log_keeps_its_depth_and_drops_the_oldest_line() {
        let mut log = Log::default();
        for i in 0..(DEPTH + 10) {
            log.push("2026-12-25T09:00:00Z", Kind::Tool, format!("line {i}"));
        }
        assert_eq!(log.entries.len(), DEPTH);
        assert_eq!(log.entries[0].line, "line 10");
    }
}
