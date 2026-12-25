//! The command line.
//!
//! AutoCAD's oldest idea and still its best one: every command has a name, and a name is
//! always enough. A person who does not know where a tool is can type it. A person who knows
//! the shortcut never opens a panel. That is why this machine sits under the page and not
//! beside it: the table of 82 rows is the vocabulary, and this is the mouth.
//!
//! What it does not do is guess. A line that fits no row says so; a line that fits two rows
//! lists them instead of picking one; a row that waits for the editor answers with the same
//! Arabic sentence its row shows, so the command line and the panel never disagree.

use super::{by_key, count_line, resolve, Ready, Resolved, Tool};

/// What the last press did. The page prints it; nothing here touches the page.
#[derive(Debug, Clone, PartialEq)]
pub enum Did {
    /// Nothing typed yet.
    Idle,
    /// A letter landed. The page shows the buffer and does nothing else.
    Typing,
    /// A row that runs: the name of the tool that was asked for.
    Ran(&'static str),
    /// A row that waits: the sentence its row carries, in Arabic.
    Declared(&'static str),
    /// Two or more rows fit. The page lists the shortcuts rather than choosing one.
    Ambiguous(Vec<&'static str>),
    /// Nothing fits. The page says the line is not a command and keeps it in the history.
    Unknown(String),
    /// Escape. Whatever was open above the sheet closes; the sheet itself stays.
    Cancelled,
}

impl Did {
    /// The one line the page prints for this press. Empty when there is nothing to say, so a
    /// keystroke does not overwrite the status line with noise.
    pub fn line(&self) -> String {
        match self {
            Did::Idle | Did::Typing => String::new(),
            Did::Ran(name) => name.to_string(),
            Did::Declared(why) => why.to_string(),
            Did::Ambiguous(keys) => format!("أكتر من أمر: {}", keys.join(" · ")),
            Did::Unknown(text) => format!("مش أمر: {text}"),
            Did::Cancelled => String::new(),
        }
    }

    pub fn ran(&self) -> Option<&'static str> {
        match self {
            Did::Ran(name) => Some(name),
            _ => None,
        }
    }
}

/// How many lines the history keeps. Deep enough to walk back to the command from ten minutes
/// ago, short enough that the list is still a history of this drawing.
const HISTORY: usize = 50;

#[derive(Debug, Clone)]
pub struct Keys {
    /// What has been typed and not yet entered.
    pub buf: String,
    /// The lines that were entered, oldest first.
    pub history: Vec<String>,
    /// Where a walk back through the history currently is. None means "not walking".
    walk: Option<usize>,
    pub did: Did,
}

impl Default for Keys {
    fn default() -> Self {
        Keys {
            buf: String::new(),
            history: Vec::new(),
            walk: None,
            did: Did::Idle,
        }
    }
}

impl Keys {
    pub fn new() -> Self {
        Keys::default()
    }

    pub fn is_typing(&self) -> bool {
        !self.buf.is_empty()
    }

    /// The line the command bar shows.
    pub fn line(&self) -> &str {
        &self.buf
    }

    /// A letter. Letters land in upper case, the way a drafting program has echoed a command
    /// since the first one: what the person types and what the page shows are one word.
    pub fn type_char(&mut self, c: char) -> Did {
        if c.is_control() {
            return self.did.clone();
        }
        if c.is_ascii_alphabetic() {
            self.buf.push(c.to_ascii_uppercase());
        } else {
            self.buf.push(c);
        }
        self.walk = None;
        self.did = Did::Typing;
        self.did.clone()
    }

    pub fn backspace(&mut self) -> Did {
        self.buf.pop();
        self.walk = None;
        self.did = if self.buf.is_empty() { Did::Idle } else { Did::Typing };
        self.did.clone()
    }

    pub fn clear(&mut self) -> Did {
        self.buf.clear();
        self.walk = None;
        self.did = Did::Idle;
        self.did.clone()
    }

    /// Enter. The line is resolved against the table of 82 and the buffer is emptied: a
    /// command that leaves its own name behind is a command that runs twice.
    pub fn enter(&mut self) -> Did {
        let line = self.buf.trim().to_string();
        if line.is_empty() {
            self.did = Did::Idle;
            return self.did.clone();
        }
        if self.history.last().map(|h| h != &line).unwrap_or(true) {
            self.history.push(line.clone());
            if self.history.len() > HISTORY {
                self.history.remove(0);
            }
        }
        self.walk = None;
        self.buf.clear();
        self.did = match resolve(&line) {
            Resolved::Found(t) => match t.ready {
                Ready::Run { .. } => Did::Ran(t.en),
                Ready::Declared { why } => Did::Declared(why),
            },
            Resolved::Ambiguous(keys) => Did::Ambiguous(keys),
            Resolved::None => Did::Unknown(line),
        };
        self.did.clone()
    }

    /// Escape: the one key that always works. It empties the buffer first; when there is
    /// nothing typed it means "close whatever is open above the sheet".
    pub fn escape(&mut self) -> Did {
        self.buf.clear();
        self.walk = None;
        self.did = Did::Cancelled;
        self.did.clone()
    }

    /// A chord, pressed with a modifier held. Ctrl+Z and Ctrl+Y are rows in the table like
    /// any other, so a chord resolves through the same door a typed line does.
    pub fn chord(&mut self, chord: &str) -> Did {
        self.did = match by_key(chord) {
            Some(t) => match t.ready {
                Ready::Run { .. } => Did::Ran(t.en),
                Ready::Declared { why } => Did::Declared(why),
            },
            None => Did::Unknown(chord.to_string()),
        };
        self.did.clone()
    }

    /// Walk back through what was entered. The first press brings back the last line.
    pub fn history_prev(&mut self) -> Option<&str> {
        if self.history.is_empty() {
            return None;
        }
        let at = match self.walk {
            None => self.history.len() - 1,
            Some(0) => 0,
            Some(i) => i - 1,
        };
        self.walk = Some(at);
        self.buf = self.history[at].clone();
        Some(self.buf.as_str())
    }

    pub fn history_next(&mut self) -> Option<&str> {
        let at = self.walk?;
        if at + 1 >= self.history.len() {
            self.walk = None;
            self.buf.clear();
            return None;
        }
        self.walk = Some(at + 1);
        self.buf = self.history[at + 1].clone();
        Some(self.buf.as_str())
    }

    /// The row a typed line names, when it names exactly one. What a caller needs to run it.
    pub fn pending(&self) -> Option<&'static Tool> {
        match resolve(&self.buf) {
            Resolved::Found(t) => Some(t),
            _ => None,
        }
    }

    /// The line the log prints once per run, so the count that was promised is the count that
    /// shipped. It is the table's own arithmetic, not a sentence someone typed.
    pub fn startup_line() -> String {
        count_line()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use super::super::TOOLS;

    fn typed(keys: &mut Keys, line: &str) {
        for c in line.chars() {
            keys.type_char(c);
        }
    }

    #[test]
    fn a_shortcut_entered_runs_its_row() {
        let mut k = Keys::default();
        typed(&mut k, "z");
        assert_eq!(k.line(), "Z", "letters land in upper case");
        assert_eq!(k.enter(), Did::Ran("Zoom selection"));
        assert_eq!(k.line(), "", "a command that leaves its name behind runs twice");
        assert_eq!(k.history, vec!["Z".to_string()]);
    }

    #[test]
    fn a_row_that_waits_answers_with_its_own_arabic_sentence() {
        let mut k = Keys::default();
        typed(&mut k, "line");
        let did = k.enter();
        match did {
            Did::Declared(why) => {
                assert!(why.contains("محرر"), "the sentence the row shows: {why}");
            }
            other => panic!("expected a declared answer, got {other:?}"),
        }
    }

    #[test]
    fn a_line_nobody_owns_is_refused_and_kept_in_the_history() {
        let mut k = Keys::default();
        typed(&mut k, "qqq");
        assert_eq!(k.enter(), Did::Unknown("QQQ".to_string()));
        assert_eq!(k.history, vec!["QQQ".to_string()]);
        assert!(Did::Unknown("QQQ".into()).line().contains("QQQ"));
    }

    #[test]
    fn a_chord_reaches_the_same_row_a_typed_line_would() {
        let mut k = Keys::default();
        assert_eq!(k.chord("Ctrl+Z"), Did::Ran("View back"));
        assert_eq!(k.chord("Ctrl+Y"), Did::Ran("View forward"));
        assert_eq!(k.chord("Ctrl+Q"), Did::Unknown("Ctrl+Q".to_string()));
        assert!(k.buf.is_empty(), "a chord does not type anything");
    }

    #[test]
    fn escape_empties_the_buffer_and_closes_what_is_open() {
        let mut k = Keys::default();
        typed(&mut k, "Z");
        assert_eq!(k.escape(), Did::Cancelled);
        assert!(k.buf.is_empty());
        assert_eq!(k.did, Did::Cancelled);
    }

    #[test]
    fn the_history_walks_back_to_the_last_line_and_forward_again() {
        let mut k = Keys::default();
        for line in ["Z", "PL", "TOP"] {
            typed(&mut k, line);
            k.enter();
        }
        assert_eq!(k.history_prev(), Some("TOP"));
        assert_eq!(k.history_prev(), Some("PL"));
        assert_eq!(k.history_prev(), Some("Z"));
        assert_eq!(k.history_prev(), Some("Z"), "the oldest line is the end of the walk");
        assert_eq!(k.history_next(), Some("PL"));
        assert_eq!(k.history_next(), Some("TOP"));
        assert_eq!(k.history_next(), None);
        assert!(k.buf.is_empty());
    }

    #[test]
    fn the_same_line_twice_is_one_history_entry() {
        let mut k = Keys::default();
        for _ in 0..3 {
            typed(&mut k, "Z");
            k.enter();
        }
        assert_eq!(k.history.len(), 1);
    }

    #[test]
    fn the_startup_line_states_the_tables_own_count() {
        assert_eq!(Keys::startup_line(), "core tools: 39/82 run · 43 declared · 22 new this build");
    }

    #[test]
    fn every_typed_shortcut_reaches_its_row_through_the_command_line() {
        for t in TOOLS.iter() {
            let mut k = Keys::default();
            typed(&mut k, t.key);
            assert_eq!(k.pending().map(|p| p.n), Some(t.n), "{} does not reach row {}", t.key, t.n);
        }
    }
}
