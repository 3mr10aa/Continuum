//! The profile: every element the file states, one row each.
//!
//! The profile answers "what is in this drawing" without drawing anything: the number, the
//! engineering term in both languages, the level, the code, and the fields the element
//! carries. It reads the element's own data object, so a type the format gains later shows up
//! with its own keys and no new UI code.
//!
//! Two things the profile owns that nothing else does: the **coverage** (how many of the kinds
//! the reader can name are in this file) and the **unknowns** - elements the reader could not
//! name, which a person can define here. A definition is the page's own: it applies to this
//! page and never writes into the drawing.

use serde_json::Value;

use super::sheet::Sheet;

/// One element, as the profile lists it.
#[derive(Debug, Clone, PartialEq)]
pub struct ElementRow {
    pub id: String,
    pub kind_ar: String,
    pub kind_en: String,
    pub level: String,
    /// The fields the element carries, labelled where a label exists.
    pub fields: Vec<(String, String)>,
}

/// The kinds the reader can name. Coverage is counted against this list, so "8 of 8" means
/// something: every kind this build knows how to read is in the file.
pub const KINDS: [(&str, &str); 8] = [
    ("Level", "مستوى"),
    ("Wall", "حيطة"),
    ("Column", "عمود"),
    ("Opening", "فتحة"),
    ("Beam", "كمرة"),
    ("Stair", "سلم"),
    ("Foundation", "أساس"),
    ("Room", "غرفة"),
];

/// The Arabic label for a field the element carries. A key nobody labelled is printed as the
/// file writes it: an unknown key is the file's own word, not a guess.
fn label(key: &str) -> Option<&'static str> {
    Some(match key {
        "id" => "الكود",
        "level" => "المنسوب",
        "start" => "البداية",
        "end" => "النهاية",
        "center" => "المركز",
        "thickness" => "السماكة",
        "height" => "الارتفاع",
        "width" => "العرض",
        // A wall states its length, and an unmapped key is printed as its English field name in
        // the middle of an Arabic table.
        "length" => "الطول",
        "depth" => "العمق",
        "name" => "الاسم",
        "number" => "الرقم",
        "type" => "النوع",
        "kind" => "النوع",
        "layer" => "الطبقة",
        "elevation" => "المنسوب",
        "area" => "المساحة",
        _ => return None,
    })
}

/// A value as a person reads it.
fn shown(v: &Value) -> String {
    match v {
        Value::Number(n) => {
            let f = n.as_f64().unwrap_or(0.0);
            if (f.fract()).abs() < 0.05 {
                format!("{f:.0}")
            } else {
                format!("{f:.2}")
            }
        }
        Value::Array(a) => a.iter().map(shown).collect::<Vec<_>>().join(" · "),
        Value::String(s) => s.clone(),
        Value::Bool(b) => if *b { "نعم".to_string() } else { "لا".to_string() },
        Value::Null => "—".to_string(),
        other => other.to_string(),
    }
}

/// Every element in the drawing, in the order the file states them.
pub fn rows(sheet: &Sheet) -> Vec<ElementRow> {
    sheet
        .model
        .elements
        .iter()
        .map(|e| {
            let mut fields: Vec<(String, String)> = Vec::new();
            if let Some(obj) = e.data.as_object() {
                for (k, v) in obj {
                    let name = label(k).map(|l| l.to_string()).unwrap_or_else(|| k.clone());
                    fields.push((name, shown(v)));
                }
            }
            ElementRow {
                id: if e.id.trim().is_empty() { "—".to_string() } else { e.id.clone() },
                kind_ar: e.kind_ar.clone(),
                kind_en: e.kind_en.clone(),
                level: e.level.clone(),
                fields,
            }
        })
        .collect()
}

/// How many of the kinds this build can name are in the file, and which are missing.
pub fn coverage(sheet: &Sheet) -> (usize, Vec<&'static str>) {
    let mut missing = Vec::new();
    let mut found = 0;
    for (en, _) in KINDS {
        if sheet.model.elements.iter().any(|e| e.kind_en == en) {
            found += 1;
        } else {
            missing.push(en);
        }
    }
    (found, missing)
}

/// The coverage line the profile head prints.
pub fn coverage_line(sheet: &Sheet) -> String {
    let (found, missing) = coverage(sheet);
    if missing.is_empty() {
        format!("التعريف: {found} من {} أنواع كاملة", KINDS.len())
    } else {
        format!(
            "التعريف: {found} من {} أنواع · ناقص: {}",
            KINDS.len(),
            missing.join(" · ")
        )
    }
}

/// An element the reader could not name, waiting for the person to name it.
#[derive(Debug, Clone, PartialEq)]
pub struct Unknown {
    pub key: String,
    pub detail: String,
    /// What the person has typed so far.
    pub term: String,
    pub kind: String,
}

/// The unknown list, and the definitions the person has made on this page.
#[derive(Debug, Clone, Default)]
pub struct Unknowns {
    pub rows: Vec<Unknown>,
    /// Definitions made here, by the file's own key. They apply to this page and never write
    /// into the drawing: naming an element is a decision about what the page shows.
    pub defined: Vec<(String, String, String)>,
}

impl Unknowns {
    pub fn from_sheet(sheet: &Sheet) -> Self {
        let rows = sheet
            .unknown
            .iter()
            .filter_map(|v| {
                let key = v
                    .get("key")
                    .or_else(|| v.get("name"))
                    .or_else(|| v.get("id"))
                    .and_then(|x| x.as_str())?
                    .to_string();
                let detail = v
                    .get("detail")
                    .or_else(|| v.get("reason"))
                    .and_then(|x| x.as_str())
                    .unwrap_or("")
                    .to_string();
                Some(Unknown { key, detail, term: String::new(), kind: "other".to_string() })
            })
            .collect();
        Unknowns { rows, defined: Vec::new() }
    }

    pub fn is_empty(&self) -> bool {
        self.rows.is_empty()
    }

    /// Name one. An empty term is refused: a definition with no word in it is not a name.
    pub fn define(&mut self, key: &str, term: &str, kind: &str) -> bool {
        if term.trim().is_empty() {
            return false;
        }
        if let Some(row) = self.rows.iter_mut().find(|r| r.key == key) {
            row.term = term.to_string();
            row.kind = kind.to_string();
        }
        self.defined.push((key.to_string(), term.to_string(), kind.to_string()));
        true
    }

    /// The word the page shows for a key: the person's own, or nothing.
    pub fn term_of(&self, key: &str) -> Option<&str> {
        self.defined
            .iter()
            .rev()
            .find(|(k, _, _)| k == key)
            .map(|(_, t, _)| t.as_str())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn demo() -> Sheet {
        let v: Value = serde_json::from_str(crate::core::DEMO_JSON).unwrap();
        Sheet::from_answer(&v, "").expect("the demo reads")
    }

    #[test]
    fn every_element_the_file_states_has_a_row_with_its_own_fields() {
        let sheet = demo();
        let rows = rows(&sheet);
        assert_eq!(rows.len(), sheet.model.elements.len());
        assert!(!rows.is_empty());
        let wall = rows.iter().find(|r| r.kind_en == "Wall").expect("a wall row");
        assert_eq!(wall.kind_ar, "حيطة");
        assert!(wall.fields.iter().any(|(k, _)| k == "السماكة"), "{:?}", wall.fields);
        assert!(wall.fields.iter().any(|(k, _)| k == "الكود"));
    }

    #[test]
    fn coverage_counts_the_kinds_the_reader_can_name() {
        let sheet = demo();
        let (found, missing) = coverage(&sheet);
        assert!(found > 0);
        assert_eq!(found + missing.len(), KINDS.len());
        assert!(coverage_line(&sheet).contains("من 8"));
    }

    #[test]
    fn a_key_nobody_labelled_is_printed_as_the_file_writes_it() {
        assert_eq!(label("sill_height"), None);
        assert_eq!(shown(&serde_json::json!([0, 1000])), "0 · 1000");
        assert_eq!(shown(&serde_json::json!(3000)), "3000");
    }

    #[test]
    fn an_unknown_element_can_be_named_and_the_name_applies_to_this_page() {
        let mut u = Unknowns {
            rows: vec![Unknown {
                key: "A-FURN".to_string(),
                detail: "layer no rule names".to_string(),
                term: String::new(),
                kind: "other".to_string(),
            }],
            defined: Vec::new(),
        };
        assert!(!u.define("A-FURN", "  ", "furniture"), "an empty word is not a name");
        assert!(u.define("A-FURN", "أثاث", "furniture"));
        assert_eq!(u.term_of("A-FURN"), Some("أثاث"));
        assert_eq!(u.rows[0].term, "أثاث");
        assert_eq!(u.term_of("A-WALL"), None);
    }
}
