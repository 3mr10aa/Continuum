// What a file is, and how its bytes reach the engine.
//
// The engine's attachment contract is narrow on purpose: an image travels as base64
// with its mime, a text file as its text, and anything else is named and refused there.
// This module decides only what a file *is* from its own name, and encodes bytes; it
// holds no network and no window, so it can be tested without either.

/// One file waiting to go with the next message.
#[derive(Clone)]
pub struct Att {
    pub path: String,
    pub name: String,
    pub size: u64,
    pub kind: String,   // "image" or "text" or the file's own extension
    pub mime: String,
}

pub const MAX_ATT: usize = 10;                   // the engine's MAX_ATTACHMENTS
/// What one message may carry, in the file's OWN bytes.
///
/// The engine's ceiling is 8 MB on what it receives, and what it receives is base64: three bytes
/// of payload for every four of file. So 6 MB of file is 8 MB on the wire, and this is the number
/// the person is told, because "8 MB" of encoded text is a number nobody can check against a file
/// on their disk. Set to the engine's 8 MB directly, a 7 MB video was refused by the engine after
/// the shell had said it was fine - the two limits have to be the same limit.
pub const MAX_ATT_BYTES: u64 = 6 * 1024 * 1024;

/// What a file is, from its own name. Nothing is guessed from its contents: an
/// extension this module does not know becomes its own kind, and the engine says
/// whether it can read it.
pub fn att_of(path: &str) -> Option<Att> {
    let p = std::path::Path::new(path);
    let meta = std::fs::metadata(p).ok()?;
    if !meta.is_file() {
        return None;
    }
    let name = p.file_name()?.to_string_lossy().to_string();
    let ext = p.extension().map(|e| e.to_string_lossy().to_lowercase()).unwrap_or_default();
    let (kind, mime) = match ext.as_str() {
        "png" => ("image", "image/png"),
        "jpg" | "jpeg" => ("image", "image/jpeg"),
        "gif" => ("image", "image/gif"),
        "bmp" => ("image", "image/bmp"),
        "webp" => ("image", "image/webp"),
        "txt" | "md" | "csv" | "json" | "log" | "rs" | "py" | "js" | "ts" | "html" | "css" => ("text", ""),
        // Sound and film are their own kinds now, with the mime the model is told about. They
        // were carried as the extension itself ("mp4", "m4a") and refused by the engine as an
        // unsupported kind: the chip named the file and nothing ever read it.
        "m4a" => ("audio", "audio/mp4"),
        "mp3" => ("audio", "audio/mpeg"),
        "wav" => ("audio", "audio/wav"),
        "ogg" | "opus" => ("audio", "audio/ogg"),
        "mp4" | "m4v" => ("video", "video/mp4"),
        "mov" => ("video", "video/quicktime"),
        "webm" => ("video", "video/webm"),
        "mkv" => ("video", "video/x-matroska"),
        _ => (ext.as_str(), ""),
    };
    Some(Att { path: path.to_string(), name, size: meta.len(), kind: kind.to_string(),
               mime: mime.to_string() })
}

/// A size a person reads, not a byte count.
pub fn human_size(bytes: u64) -> String {
    if bytes >= 1024 * 1024 {
        format!("{:.1} MB", bytes as f64 / (1024.0 * 1024.0))
    } else if bytes >= 1024 {
        format!("{:.0} KB", bytes as f64 / 1024.0)
    } else {
        format!("{bytes} B")
    }
}

/// Base64, because the engine's image attachment is base64 and the shell carries no
/// encoder of its own. Padding included: the engine decodes with validate=True, which
/// rejects a missing pad rather than guessing.
pub fn b64(data: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity((data.len() + 2) / 3 * 4);
    for chunk in data.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = *chunk.get(1).unwrap_or(&0) as u32;
        let b2 = *chunk.get(2).unwrap_or(&0) as u32;
        let n = (b0 << 16) | (b1 << 8) | b2;
        out.push(T[(n >> 18) as usize & 63] as char);
        out.push(T[(n >> 12) as usize & 63] as char);
        out.push(if chunk.len() > 1 { T[(n >> 6) as usize & 63] as char } else { '=' });
        out.push(if chunk.len() > 2 { T[n as usize & 63] as char } else { '=' });
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_is_the_standard_alphabet_and_pads_to_four() {
        // The three cases that catch an off-by-one in the shift or the padding.
        assert_eq!(b64(b""), "");
        assert_eq!(b64(b"f"), "Zg==");
        assert_eq!(b64(b"fo"), "Zm8=");
        assert_eq!(b64(b"foo"), "Zm9v");
        assert_eq!(b64(b"foob"), "Zm9vYg==");
        assert_eq!(b64(b"fooba"), "Zm9vYmE=");
        assert_eq!(b64(b"foobar"), "Zm9vYmFy");
        // Every byte value, round-tripped through the engine's own decoder rules:
        // the length is always a multiple of four and the alphabet is the standard one.
        let all: Vec<u8> = (0u8..=255).collect();
        let encoded = b64(&all);
        assert_eq!(encoded.len() % 4, 0);
        assert!(encoded.chars().all(|c| c.is_ascii_alphanumeric() || c == '+' || c == '/' || c == '='));
        // The PNG signature, which is the first thing an image attachment carries.
        assert_eq!(b64(b"\x89PNG\r\n\x1a\n"), "iVBORw0KGgo=");
    }

    #[test]
    fn a_size_is_said_the_way_a_person_reads_it() {
        assert_eq!(human_size(512), "512 B");
        assert_eq!(human_size(2048), "2 KB");
        assert_eq!(human_size(3 * 1024 * 1024), "3.0 MB");
    }

    #[test]
    fn the_kind_comes_from_the_extension_and_an_unknown_one_is_named_not_guessed() {
        let dir = std::env::temp_dir().join(format!("att-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let png = dir.join("plan.png");
        std::fs::write(&png, b"x").unwrap();
        let a = att_of(&png.to_string_lossy()).unwrap();
        assert_eq!((a.kind.as_str(), a.mime.as_str(), a.size), ("image", "image/png", 1));

        let dwg = dir.join("plan.dwg");
        std::fs::write(&dwg, b"x").unwrap();
        let a = att_of(&dwg.to_string_lossy()).unwrap();
        assert_eq!(a.kind, "dwg", "an unknown extension keeps its own name for the engine to refuse");

        let md = dir.join("notes.md");
        std::fs::write(&md, b"# hi").unwrap();
        assert_eq!(att_of(&md.to_string_lossy()).unwrap().kind, "text");

        // A directory is not a file, and a path that is not there is not one either.
        assert!(att_of(&dir.to_string_lossy()).is_none());
        assert!(att_of(&dir.join("nope.txt").to_string_lossy()).is_none());
        std::fs::remove_dir_all(&dir).ok();
    }
}
