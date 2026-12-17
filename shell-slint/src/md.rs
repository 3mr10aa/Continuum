// What the model wrote, laid out for the bubble.
//
// The engine hands back markdown: pipes for a table, asterisks for emphasis, dashes for a
// list. A person reading an answer should not have to read the syntax, and the bubble is
// a Slint element, which has no markdown of its own. This turns the text into a short
// list of blocks the bubble can draw: paragraphs and list lines as one line of text each,
// and a table as rows of cells.
//
// Nothing here invents a visual language. It removes syntax and groups what is left; the
// font, size, colour and spacing are the bubble's, unchanged.


/// True when a table's separator row (`|---|---|`) carries no content of its own.
fn is_separator(line: &str) -> bool {
    let body: String = line
        .chars()
        .filter(|c| !c.is_whitespace())
        .collect();
    !body.is_empty()
        && body.chars().all(|c| c == '|' || c == '-' || c == ':' || c == '+')
        && body.contains('-')
}

/// Inline syntax goes, the words stay. Emphasis is not drawn: a Slint Text has one weight
/// per element, and splitting a wrapped line into weighted runs would move the text the
/// person is reading. Removing the markers is the defect fix; re-weighting is a redesign.
fn strip_inline(line: &str) -> String {
    let mut out = String::with_capacity(line.len());
    let mut rest = line;
    while let Some(pos) = rest.find("**") {
        out.push_str(&rest[..pos]);
        rest = &rest[pos + 2..];
    }
    out.push_str(rest);
    let mut out = out.replace("__", "");
    out = out.replace('`', "");
    out = out.replace("~~", "");
    out
}

fn cells_of(line: &str) -> Vec<String> {
    let trimmed = line.trim().trim_start_matches('|').trim_end_matches('|');
    trimmed
        .split('|')
        .map(|cell| strip_inline(cell.trim()).trim().to_string())
        .collect()
}

/// The rows a reply is drawn from, in order. A line of prose is a row with one cell, so
/// the bubble draws one shape: rows of cells, each cell sharing the width.
pub fn rows(text: &str) -> Vec<Vec<String>> {
    let mut out: Vec<Vec<String>> = Vec::new();
    for raw in text.lines() {
        let line = raw.trim_end();
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        if trimmed.starts_with('|') && trimmed.matches('|').count() >= 2 {
            if is_separator(trimmed) {
                continue;
            }
            out.push(cells_of(trimmed));
            continue;
        }
        if let Some(rest) = trimmed.strip_prefix("#") {
            let heading = rest.trim_start_matches('#').trim();
            if !heading.is_empty() {
                out.push(vec![strip_inline(heading)]);
            }
            continue;
        }
        if let Some(rest) = trimmed.strip_prefix("> ") {
            out.push(vec![strip_inline(rest.trim())]);
            continue;
        }
        let bullet = trimmed
            .strip_prefix("- ")
            .or_else(|| trimmed.strip_prefix("* "))
            .or_else(|| trimmed.strip_prefix("+ "));
        if let Some(rest) = bullet {
            out.push(vec![format!("• {}", strip_inline(rest.trim()))]);
            continue;
        }
        // A numbered line keeps its number: it is the model's own ordering, not syntax.
        let numbered = trimmed
            .split_once(". ")
            .filter(|(n, _)| !n.is_empty() && n.chars().all(|c| c.is_ascii_digit()));
        if let Some((number, rest)) = numbered {
            out.push(vec![format!("{}. {}", number, strip_inline(rest.trim()))]);
            continue;
        }
        out.push(vec![strip_inline(trimmed)]);
    }
    out
}

/// One block of a reply: a line of prose, or a table with all of its rows together.
///
/// The bubble needs the distinction because a table has to be laid out as one grid: only then
/// does a column take the width its own content needs, and only then do the columns of
/// different rows share one edge. Prose is not part of that grid, so it stays a block of its
/// own and keeps the full width of the bubble.
pub enum Block {
    Prose(String),
    Table(Vec<Vec<String>>),
}

/// A reply as blocks, in the order the model wrote them. Consecutive table lines are one
/// table; everything else is a line of prose, stripped of its syntax by the same rules
/// `rows` uses. Every table is padded to a rectangle, so a short row cannot leave a hole in
/// the grid.
pub fn blocks(text: &str) -> Vec<Block> {
    let mut out: Vec<Block> = Vec::new();
    for raw in text.lines() {
        let trimmed = raw.trim_end().trim();
        if trimmed.is_empty() {
            continue;
        }
        let is_table_line = trimmed.starts_with('|') && trimmed.matches('|').count() >= 2;
        if is_table_line {
            if is_separator(trimmed) {
                continue;
            }
            let cells = cells_of(trimmed);
            match out.last_mut() {
                Some(Block::Table(rows)) => rows.push(cells),
                _ => out.push(Block::Table(vec![cells])),
            }
            continue;
        }
        for row in rows(trimmed) {
            out.push(Block::Prose(row.into_iter().next().unwrap_or_default()));
        }
    }
    for block in out.iter_mut() {
        if let Block::Table(rows) = block {
            let cols = rows.iter().map(|r| r.len()).max().unwrap_or(0);
            for row in rows.iter_mut() {
                while row.len() < cols {
                    row.push(String::new());
                }
            }
        }
    }
    out
}

/// The bubble lays a row's cells out left to right - Slint's layouts run in one
/// direction and this interface reads right to left. So a row's first cell belongs on the
/// right edge, and the row is handed to the layout reversed. One cell is its own reverse,
/// which is why prose, headings and list lines are untouched by this.
pub fn right_to_left(cells: Vec<String>) -> Vec<String> {
    let mut out = cells;
    out.reverse();
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_table_becomes_rows_of_cells_and_its_separator_disappears() {
        let text = "بالطبع! إليك جدول:\n\n| المنطقة | العدد |\n|---|---|\n| القطر | 1000 |\n| الإمارات | 500 |";
        let got = rows(text);
        assert_eq!(got[0], vec!["بالطبع! إليك جدول:".to_string()]);
        assert_eq!(got[1], vec!["المنطقة".to_string(), "العدد".to_string()]);
        assert_eq!(got[2], vec!["القطر".to_string(), "1000".to_string()]);
        assert_eq!(got.len(), 4);
    }

    #[test]
    fn asterisks_and_backticks_do_not_reach_the_person() {
        let got = rows("**كميات** الخرسانة `C30` و__هذا__ و~~ذاك~~");
        assert_eq!(got, vec![vec!["كميات الخرسانة C30 وهذا وذاك".to_string()]]);
    }

    #[test]
    fn a_list_keeps_its_order_and_loses_its_markers() {
        let got = rows("- اختر المكونات\n- اختر الطريقة\n1. الخطوة الأولى");
        assert_eq!(
            got,
            vec![
                vec!["• اختر المكونات".to_string()],
                vec!["• اختر الطريقة".to_string()],
                vec!["1. الخطوة الأولى".to_string()],
            ]
        );
    }

    #[test]
    fn a_heading_loses_its_hashes_and_nothing_else() {
        let got = rows("### **الجدول**");
        assert_eq!(got, vec![vec!["الجدول".to_string()]]);
    }

    #[test]
    fn text_with_no_markdown_is_left_alone() {
        let text = "الخرسانة مادة إنشائية.\nتُصب في القوالب.";
        assert_eq!(
            rows(text),
            vec![
                vec!["الخرسانة مادة إنشائية.".to_string()],
                vec!["تُصب في القوالب.".to_string()],
            ]
        );
    }

    #[test]
    fn a_table_is_one_block_and_its_rows_are_a_rectangle() {
        let blocks = blocks("before\n| a | b |\n|---|---|\n| 1 |\n| 2 | 3 | 4 |\nafter");
        assert_eq!(blocks.len(), 3, "prose, one table, prose");
        match &blocks[1] {
            Block::Table(rows) => {
                assert_eq!(rows.len(), 3, "the separator is not a row");
                // The widest line here carries three cells, so three is what every row is
                // padded to - the short rows get empty cells, not a ragged edge.
                assert_eq!(rows.iter().map(|r| r.len()).max(), Some(3), "the widest row is three cells");
                assert!(rows.iter().all(|r| r.len() == 3), "every row is padded to the widest");
                assert_eq!(rows[0][0], "a");
                assert_eq!(rows[1][2], "", "a padded cell is empty, not invented");
            }
            _ => panic!("the middle block is the table"),
        }
    }

    #[test]
    fn a_row_reaches_the_layout_first_cell_rightmost() {
        // Source order is the document's: the first column is written first. The bubble
        // draws left to right, so the row goes to it reversed and the first column ends
        // up on the right, where an Arabic table starts.
        let got = right_to_left(vec!["المنطقة".to_string(), "العدد".to_string()]);
        assert_eq!(got, vec!["العدد".to_string(), "المنطقة".to_string()]);
        // A row of one cell - prose, a heading, a list line - has no direction to fix.
        assert_eq!(
            right_to_left(vec!["الخرسانة مادة إنشائية.".to_string()]),
            vec!["الخرسانة مادة إنشائية.".to_string()]
        );
        // Four columns: the last cell written is drawn first, so the first is rightmost.
        assert_eq!(
            right_to_left(rows("| أ | ب | ج | د |")[0].clone()),
            vec!["د".to_string(), "ج".to_string(), "ب".to_string(), "أ".to_string()]
        );
    }

    #[test]
    fn a_second_table_gets_its_own_header() {
        let text = "| a | b |\n|---|---|\n| 1 | 2 |\n\n| c | d |\n|---|---|\n| 3 | 4 |";
        let got = rows(text);
        assert_eq!(got[0], vec!["a".to_string(), "b".to_string()]);
        assert_eq!(got[1], vec!["1".to_string(), "2".to_string()]);
        assert_eq!(got[2], vec!["c".to_string(), "d".to_string()]);
    }
}
