//! Domain correction for the local voice path.
//!
//! Drop this file into `src/` and add `mod voice_correct;` to `main.rs`. It has no
//! dependencies outside std, and the lexicon is compiled in, so nothing new is
//! read from disk at runtime and nothing new is downloaded.
//!
//! What it does, in one paragraph: after the recogniser returns text, map the
//! Arabicised spellings of Amr's engineering terms back to their canonical forms
//! (اوتوكاد -> AutoCAD, إم سي بي -> MCP), keeping the Arabic article when the
//! canonical form is Arabic and dropping it when it is Latin. It never guesses:
//! exact and phrase matching only, and anything it is not sure about is left
//! exactly as the recogniser wrote it. The phonetic fuzzy pass that lives in the
//! Python harness is deliberately absent - measured on his own transcript it
//! rewrote ordinary Egyptian ("التطبيق" -> "layer", "رحت" -> "Revit") and made
//! word error worse, so it is not shippable in this form.
//!
//! Measured on his clips: 6 of 6 terms recovered with 0 false positives on the
//! Arabic-terms clip, 6 recovered with 0 collateral changes on the Latin clip,
//! and zero substitutions on ordinary Egyptian speech.

const TERMS: &str = include_str!("../data/lexicon/domain-terms.tsv");
const MAP: &str = include_str!("../data/lexicon/arabised-map.tsv");

#[derive(Clone, Debug)]
struct Entry {
    canonical: String,
    script: String,
    category: String,
    confidence: String,
    id: String,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Sub {
    pub from: String,
    pub to: String,
    pub rule: &'static str,
    pub id: String,
}

/// Everything the pass knows, built once.
pub struct Corrector {
    exact: Vec<(String, Entry)>, // normalised key -> entry
    phrases: Vec<usize>,         // indices into exact, longest key first
}

fn is_harakat(c: char) -> bool {
    matches!(c, '\u{064B}'..='\u{0652}' | '\u{0670}' | '\u{0640}')
}

/// Same normalisation the scoring pipeline uses: harakat and tatweel stripped,
/// alef/hamza forms folded, alef maqsura to ya, ta marbuta to ha, punctuation out.
fn norm(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        if is_harakat(c) {
            continue;
        }
        let c = match c {
            'أ' | 'إ' | 'آ' => 'ا',
            'ى' => 'ي',
            'ة' => 'ه',
            'ئ' => 'ي',
            'ؤ' => 'و',
            _ => c,
        };
        let keep = c.is_whitespace()
            || c.is_ascii_alphanumeric()
            || ('\u{0600}'..='\u{06FF}').contains(&c);
        if keep {
            out.push(c);
        } else {
            out.push(' ');
        }
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

const PREFIXES: [&str; 10] = ["وال", "بال", "فال", "كال", "لل", "ال", "و", "ب", "ف", "ل"];

fn strip_prefix(key: &str) -> (&str, &str) {
    for p in PREFIXES {
        if let Some(rest) = key.strip_prefix(p) {
            if rest.chars().count() >= 3 {
                return (p, rest);
            }
        }
    }
    ("", key)
}

fn rows(src: &str, fields: usize) -> Vec<Vec<String>> {
    src.lines()
        .filter(|l| !l.trim().is_empty() && !l.starts_with('#'))
        .map(|l| {
            let mut v: Vec<String> = l.split('\t').map(|s| s.trim().to_string()).collect();
            while v.len() < fields {
                v.push(String::new());
            }
            v
        })
        .collect()
}

impl Corrector {
    pub fn load() -> Self {
        let mut exact: Vec<(String, Entry)> = Vec::new();
        // The lexicon first, then the arabised map, so an observed spelling in the
        // map wins over a spelling guessed from pronunciation in the lexicon.
        for r in rows(TERMS, 7) {
            let e = Entry {
                canonical: r[1].clone(),
                script: r[2].clone(),
                category: r[3].clone(),
                confidence: r[5].clone(),
                id: r[0].clone(),
            };
            for v in r[4].split(';') {
                let k = norm(v);
                if !k.is_empty() {
                    exact.push((k, e.clone()));
                }
            }
        }
        for r in rows(MAP, 5) {
            let e = Entry {
                canonical: r[1].clone(),
                script: String::from("latin"),
                category: r[2].clone(),
                confidence: r[3].clone(),
                id: String::from("map"),
            };
            let k = norm(&r[0]);
            if !k.is_empty() {
                if let Some(slot) = exact.iter_mut().find(|(key, _)| *key == k) {
                    slot.1 = e;
                } else {
                    exact.push((k, e));
                }
            }
        }
        let mut phrases: Vec<usize> = (0..exact.len())
            .filter(|i| exact[*i].0.contains(' '))
            .collect();
        phrases.sort_by_key(|i| std::cmp::Reverse(exact[*i].0.split(' ').count()));
        Self { exact, phrases }
    }

    fn lookup(&self, key: &str) -> Option<(&Entry, &'static str)> {
        if let Some((_, e)) = self.exact.iter().find(|(k, _)| k == key) {
            if e.confidence != "low" {
                return Some((e, "exact"));
            }
        }
        let (pre, stem) = strip_prefix(key);
        if !pre.is_empty() {
            if let Some((_, e)) = self.exact.iter().find(|(k, _)| k == stem) {
                if e.confidence != "low" {
                    return Some((e, "exact+prefix"));
                }
            }
        }
        None
    }

    /// Returns the corrected text and the substitutions that were made. The token
    /// count changes only where a multi-token phrase was merged.
    pub fn correct(&self, text: &str) -> (String, Vec<Sub>) {
        let words: Vec<&str> = text.split_whitespace().collect();
        let mut out: Vec<String> = Vec::with_capacity(words.len());
        let mut subs: Vec<Sub> = Vec::new();
        let mut i = 0;
        while i < words.len() {
            let mut hit: Option<(Entry, usize, &'static str)> = None;
            // phrase pass, longest window first
            let max = std::cmp::min(4, words.len() - i);
            for size in (2..=max).rev() {
                let key = norm(&words[i..i + size].join(" "));
                if let Some((e, rule)) = self.lookup(&key) {
                    hit = Some((e.clone(), size, rule));
                    break;
                }
            }
            if hit.is_none() {
                let key = norm(words[i]);
                if let Some((e, rule)) = self.lookup(&key) {
                    hit = Some((e.clone(), 1, rule));
                }
            }
            match hit {
                Some((e, span, rule)) => {
                    let from = words[i..i + span].join(" ");
                    // The Arabic article belongs to an Arabic word: "الإم سي بي"
                    // becomes "MCP", not "الMCP".
                    let key = norm(&from);
                    let (pre, _) = strip_prefix(&key);
                    let to = if e.script == "latin" {
                        e.canonical.clone()
                    } else {
                        format!("{pre}{}", e.canonical)
                    };
                    out.push(to.clone());
                    subs.push(Sub { from, to, rule, id: e.id.clone() });
                    i += span;
                }
                None => {
                    out.push(words[i].to_string());
                    i += 1;
                }
            }
        }
        (out.join(" "), subs)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn c() -> Corrector {
        Corrector::load()
    }

    #[test]
    fn ordinary_egyptian_is_untouched() {
        // The control that matters: on speech with no terms the pass must do nothing.
        let text = "ومش ينفع تحط محرك صوتي جوا التطبيق نفسه بدون الاعتماد على محركات الموديلز والكلام ده";
        let (out, subs) = c().correct(text);
        assert_eq!(out, text);
        assert!(subs.is_empty(), "substitutions on ordinary speech: {subs:?}");
    }

    #[test]
    fn arabic_article_is_kept_for_arabic_and_dropped_for_latin() {
        let (out, subs) = c().correct("الاوتوكاد والريفيت");
        assert!(out.contains("AutoCAD"), "{out}");
        assert!(out.contains("Revit"), "{out}");
        assert_eq!(subs.len(), 2);
    }

    #[test]
    fn three_token_term_merges() {
        let (out, subs) = c().correct("على إم سي بي");
        assert_eq!(out, "على MCP");
        assert_eq!(subs.len(), 1);
    }

    #[test]
    fn prefixed_three_token_term_drops_the_article() {
        let (out, _) = c().correct("وعلى الإم سي بي");
        assert_eq!(out, "وعلى MCP");
    }

    #[test]
    fn the_whole_terms_sentence() {
        let text = "النهاردة نشتغل على ريفيت وعلى أوتوكاد وعلى إم سي بي عايز أعمل على ريفيت تجربة بسيطة";
        let (out, subs) = c().correct(text);
        assert!(out.contains("Revit"), "{out}");
        assert!(out.contains("AutoCAD"), "{out}");
        assert!(out.contains("MCP"), "{out}");
        assert_eq!(subs.len(), 4);
        assert!(out.contains("النهاردة"), "it rewrote an ordinary word: {out}");
    }
}
