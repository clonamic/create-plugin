use std::collections::{BTreeMap, BTreeSet, HashMap, VecDeque};
use std::env;
use std::fs;
use std::path::{Component, Path, PathBuf};
use std::process;
use std::time::Instant;

const PREFIXES: &[&str] = &[
    "playbooks/",
    "modules/",
    "principles/",
    "schemas/",
    "scripts/",
    "assets/",
];

#[derive(Clone, Debug)]
struct Finding {
    code: &'static str,
    severity: &'static str,
    file: String,
    line: usize,
    message: String,
    fix: String,
}

#[derive(Clone, Debug)]
struct RefHit {
    target: String,
    line: usize,
}

#[derive(Clone, Debug, PartialEq, Eq)]
enum PyTok {
    Ident(String),
    Str(String),
    Punct(char),
    Newline,
}

fn escape_json(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 8);
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out
}

fn is_ref_char(b: u8) -> bool {
    b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'/' | b'-')
}

fn is_cli_flag(s: &str) -> bool {
    let bytes = s.as_bytes();
    if bytes.len() < 3 || &bytes[0..2] != b"--" || !bytes[2].is_ascii_lowercase() {
        return false;
    }
    bytes[3..]
        .iter()
        .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || *b == b'-')
}

fn is_pattern_placeholder(s: &str) -> bool {
    s.ends_with('/')
        || s.bytes()
            .any(|b| matches!(b, b'*' | b'<' | b'>' | b'{' | b'}'))
}

fn parse_fence(line: &str) -> Option<(u8, usize, String)> {
    let trimmed = line.trim_start();
    let bytes = trimmed.as_bytes();
    if bytes.len() < 3 {
        return None;
    }
    let ch = bytes[0];
    if ch != b'`' && ch != b'~' {
        return None;
    }
    let mut count = 0;
    while count < bytes.len() && bytes[count] == ch {
        count += 1;
    }
    if count < 3 {
        return None;
    }
    let rest = trimmed[count..].trim();
    if rest
        .bytes()
        .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
    {
        Some((ch, count, rest.to_ascii_lowercase()))
    } else {
        None
    }
}

fn push_unique(
    hits: &mut Vec<RefHit>,
    seen: &mut BTreeSet<(String, usize)>,
    target: &str,
    line: usize,
) {
    if is_pattern_placeholder(target) {
        return;
    }
    let key = (target.to_string(), line);
    if seen.insert(key.clone()) {
        hits.push(RefHit {
            target: key.0,
            line,
        });
    }
}

fn extract_shell_refs(
    line: &str,
    lineno: usize,
    hits: &mut Vec<RefHit>,
    seen: &mut BTreeSet<(String, usize)>,
) {
    for &(prefix, suffix) in &[("scripts/", ".py"), ("schemas/", ".json")] {
        let mut offset = 0;
        while let Some(pos) = line[offset..].find(prefix) {
            let start = offset + pos;
            let bytes = line.as_bytes();
            let valid_before = start == 0
                || (!bytes[start - 1].is_ascii_alphanumeric() && bytes[start - 1] != b'_');
            let mut end = start + prefix.len();
            while end < bytes.len() && is_ref_char(bytes[end]) {
                end += 1;
            }
            let cand = &line[start..end];
            if valid_before && cand.ends_with(suffix) {
                push_unique(hits, seen, cand, lineno);
            }
            offset = end.max(start + 1);
        }
    }
}

fn extract_references(raw: &str) -> Vec<RefHit> {
    let mut hits = Vec::new();
    let mut seen = BTreeSet::new();
    let mut in_fence = false;
    let mut fence_ch = 0u8;
    let mut fence_len = 0usize;
    let mut fence_lang = String::new();

    for (idx, line_raw) in raw.lines().enumerate() {
        let line = line_raw.strip_suffix('\r').unwrap_or(line_raw);
        let lineno = idx + 1;
        if let Some((ch, len, lang)) = parse_fence(line) {
            if !in_fence {
                in_fence = true;
                fence_ch = ch;
                fence_len = len;
                fence_lang = lang;
                continue;
            } else if ch == fence_ch && len >= fence_len {
                in_fence = false;
                fence_ch = 0;
                fence_len = 0;
                fence_lang.clear();
                continue;
            }
        }

        if in_fence {
            if matches!(fence_lang.as_str(), "bash" | "sh" | "zsh" | "shell") {
                extract_shell_refs(line, lineno, &mut hits, &mut seen);
            }
            continue;
        }

        // Backtick references using UTF-8 safe byte-offset scanning on ASCII backticks
        let mut i = 0;
        while let Some(rel_open) = line[i..].find('`') {
            let open = i + rel_open;
            if let Some(rel_close) = line[open + 1..].find('`') {
                let inner = &line[open + 1..open + 1 + rel_close];
                if PREFIXES.iter().any(|p| inner.starts_with(p))
                    && inner.bytes().all(is_ref_char)
                {
                    push_unique(&mut hits, &mut seen, inner, lineno);
                }
                i = open + 2 + rel_close;
            } else {
                break;
            }
        }

        let mut pos = 0;
        while let Some(rel_open) = line[pos..].find("](") {
            let start = pos + rel_open + 2;
            if let Some(rel_close) = line[start..].find(')') {
                let inner = &line[start..start + rel_close];
                if PREFIXES.iter().any(|p| inner.starts_with(p))
                    && inner.bytes().all(is_ref_char)
                {
                    push_unique(&mut hits, &mut seen, inner, lineno);
                }
                pos = start + rel_close + 1;
            } else {
                break;
            }
        }
    }
    hits
}

/// UTF-8 safe angle-bracket placeholder masking (`<repo>` -> `PLACEHOLDER`).
fn mask_angle_placeholders(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut rest = s;
    while let Some(open) = rest.find('<') {
        out.push_str(&rest[..open]);
        let after = &rest[open + 1..];
        if let Some(close) = after.find('>') {
            if !after[..close].contains('\n') {
                out.push_str("PLACEHOLDER");
                rest = &after[close + 1..];
                continue;
            }
        }
        out.push('<');
        rest = after;
    }
    out.push_str(rest);
    out
}

/// UTF-8 safe shell operator splitting outside single/double quotes.
fn split_shell_segments(line: &str) -> Vec<&str> {
    let mut segs = Vec::new();
    let bytes = line.as_bytes();
    let mut start = 0;
    let mut i = 0;
    let mut in_single = false;
    let mut in_double = false;
    while i < bytes.len() {
        let b = bytes[i];
        if b == b'\'' && !in_double {
            in_single = !in_single;
            i += 1;
            continue;
        }
        if b == b'"' && !in_single {
            in_double = !in_double;
            i += 1;
            continue;
        }
        if !in_single && !in_double {
            if i + 1 < bytes.len()
                && ((b == b'&' && bytes[i + 1] == b'&') || (b == b'|' && bytes[i + 1] == b'|'))
            {
                segs.push(&line[start..i]);
                i += 2;
                start = i;
                continue;
            }
            if b == b';' {
                segs.push(&line[start..i]);
                i += 1;
                start = i;
                continue;
            }
            if i >= 1
                && i + 1 < bytes.len()
                && b == b'|'
                && bytes[i - 1].is_ascii_whitespace()
                && bytes[i + 1].is_ascii_whitespace()
            {
                segs.push(&line[start..i - 1]);
                i += 2;
                start = i;
                continue;
            }
        }
        i += 1;
    }
    segs.push(&line[start..]);
    segs
}

fn shlex_tokens(s: &str) -> Vec<String> {
    let mut tokens = Vec::new();
    let mut cur = String::new();
    let mut in_single = false;
    let mut in_double = false;
    let mut chars = s.chars().peekable();
    while let Some(c) = chars.next() {
        if in_single {
            if c == '\'' {
                in_single = false;
            } else {
                cur.push(c);
            }
        } else if in_double {
            if c == '"' {
                in_double = false;
            } else if c == '\\' {
                if let Some(nxt) = chars.next() {
                    cur.push(nxt);
                }
            } else {
                cur.push(c);
            }
        } else if c == '\'' {
            in_single = true;
        } else if c == '"' {
            in_double = true;
        } else if c.is_ascii_whitespace() {
            if !cur.is_empty() {
                tokens.push(std::mem::take(&mut cur));
            }
        } else {
            cur.push(c);
        }
    }
    if !cur.is_empty() {
        tokens.push(cur);
    }
    tokens
}

fn extract_shell_invocations(raw: &str) -> Vec<(String, Vec<String>, usize)> {
    let lines: Vec<&str> = raw
        .lines()
        .map(|l| l.strip_suffix('\r').unwrap_or(l))
        .collect();
    let mut out = Vec::new();
    let mut in_fence = false;
    let mut fence_ch = 0u8;
    let mut fence_len = 0usize;
    let mut fence_lang = String::new();

    let mut idx = 0;
    while idx < lines.len() {
        let line = lines[idx];
        if let Some((ch, len, lang)) = parse_fence(line) {
            if !in_fence {
                in_fence = true;
                fence_ch = ch;
                fence_len = len;
                fence_lang = lang;
            } else if ch == fence_ch && len >= fence_len {
                in_fence = false;
                fence_ch = 0;
                fence_len = 0;
                fence_lang.clear();
            }
            idx += 1;
            continue;
        }

        if in_fence && matches!(fence_lang.as_str(), "bash" | "sh" | "zsh" | "shell") {
            let start_lineno = idx + 1;
            let mut cmd_line = line.to_string();
            while cmd_line.trim_end().ends_with('\\') && idx + 1 < lines.len() {
                let trimmed_len = cmd_line.trim_end().len();
                cmd_line.truncate(trimmed_len - 1);
                cmd_line.push(' ');
                idx += 1;
                cmd_line.push_str(lines[idx].trim());
            }
            let masked = mask_angle_placeholders(&cmd_line);
            for seg in split_shell_segments(&masked) {
                let mut offset = 0;
                while let Some(pos) = seg[offset..].find("scripts/") {
                    let start = offset + pos;
                    let bytes = seg.as_bytes();
                    let valid_before = start == 0
                        || (!bytes[start - 1].is_ascii_alphanumeric() && bytes[start - 1] != b'_');
                    let mut end = start + "scripts/".len();
                    while end < bytes.len() && is_ref_char(bytes[end]) {
                        end += 1;
                    }
                    let cand = &seg[start..end];
                    if valid_before && cand.ends_with(".py") {
                        let after_raw = &seg[end..];
                        let after = after_raw.split(" > ").next().unwrap_or(after_raw);
                        let mut flags = Vec::new();
                        for tok in shlex_tokens(after) {
                            if tok.starts_with("--") {
                                let name = tok.split('=').next().unwrap_or(&tok);
                                if is_cli_flag(name) {
                                    flags.push(name.to_string());
                                }
                            }
                        }
                        out.push((cand.to_string(), flags, start_lineno));
                        break;
                    }
                    offset = end.max(start + 1);
                }
            }
        }
        idx += 1;
    }
    out
}

/// UTF-8 safe lightweight Python tokenizer skipping comments, single/double/triple strings cleanly.
fn tokenize_python(raw: &str) -> Vec<PyTok> {
    let mut toks = Vec::new();
    let chars: Vec<(usize, char)> = raw.char_indices().collect();
    let n = chars.len();
    let mut i = 0;

    while i < n {
        let (byte_idx, ch) = chars[i];
        match ch {
            '#' => {
                while i < n && chars[i].1 != '\n' {
                    i += 1;
                }
            }
            '\n' => {
                toks.push(PyTok::Newline);
                i += 1;
            }
            ' ' | '\t' | '\r' => {
                i += 1;
            }
            '\\' => {
                // Line continuation backslash skips newline
                if i + 1 < n && chars[i + 1].1 == '\n' {
                    i += 2;
                } else if i + 2 < n && chars[i + 1].1 == '\r' && chars[i + 2].1 == '\n' {
                    i += 3;
                } else {
                    i += 1;
                }
            }
            '"' | '\'' => {
                let quote = ch;
                let is_triple = i + 2 < n && chars[i + 1].1 == quote && chars[i + 2].1 == quote;
                let mut lit = String::new();
                if is_triple {
                    i += 3;
                    while i < n {
                        if chars[i].1 == '\\' && i + 1 < n {
                            lit.push(chars[i + 1].1);
                            i += 2;
                            continue;
                        }
                        if i + 2 < n
                            && chars[i].1 == quote
                            && chars[i + 1].1 == quote
                            && chars[i + 2].1 == quote
                        {
                            i += 3;
                            break;
                        }
                        lit.push(chars[i].1);
                        i += 1;
                    }
                } else {
                    i += 1;
                    while i < n {
                        if chars[i].1 == '\\' && i + 1 < n {
                            lit.push(chars[i + 1].1);
                            i += 2;
                            continue;
                        }
                        if chars[i].1 == quote {
                            i += 1;
                            break;
                        }
                        if chars[i].1 == '\n' {
                            break;
                        }
                        lit.push(chars[i].1);
                        i += 1;
                    }
                }
                toks.push(PyTok::Str(lit));
            }
            c if c.is_alphabetic() || c == '_' => {
                let start = byte_idx;
                let mut end = byte_idx + c.len_utf8();
                i += 1;
                while i < n && (chars[i].1.is_alphanumeric() || chars[i].1 == '_') {
                    end = chars[i].0 + chars[i].1.len_utf8();
                    i += 1;
                }
                let ident = &raw[start..end];
                // Check string prefixes like r"...", f"...", b"...", rb"..."
                if i < n
                    && (chars[i].1 == '"' || chars[i].1 == '\'')
                    && ident.len() <= 2
                    && ident
                        .bytes()
                        .all(|b| matches!(b, b'r' | b'R' | b'f' | b'F' | b'b' | b'B' | b'u' | b'U'))
                {
                    continue;
                }
                toks.push(PyTok::Ident(ident.to_string()));
            }
            '.' | '(' | ')' | '[' | ']' | '{' | '}' | ',' | '=' | ':' | ';' => {
                toks.push(PyTok::Punct(ch));
                i += 1;
            }
            _ => {
                i += 1;
            }
        }
    }
    toks
}

/// Extract `--flag` arguments from real `.add_argument(...)` calls only (ignoring comments & strings).
fn declared_cli_flags_from_tokens(toks: &[PyTok]) -> BTreeSet<String> {
    let mut flags = BTreeSet::new();
    flags.insert("--help".to_string());
    let n = toks.len();
    let mut i = 0;

    while i + 2 < n {
        if toks[i] == PyTok::Punct('.')
            && matches!(&toks[i + 1], PyTok::Ident(id) if id == "add_argument")
            && toks[i + 2] == PyTok::Punct('(')
        {
            i += 3;
            let mut depth = 1usize;
            let mut is_kw_val = false;
            while i < n && depth > 0 {
                match &toks[i] {
                    PyTok::Punct('(') | PyTok::Punct('[') | PyTok::Punct('{') => {
                        depth += 1;
                    }
                    PyTok::Punct(')') | PyTok::Punct(']') | PyTok::Punct('}') => {
                        depth -= 1;
                    }
                    PyTok::Punct(',') if depth == 1 => {
                        is_kw_val = false;
                    }
                    PyTok::Punct('=') if depth == 1 => {
                        is_kw_val = true;
                    }
                    PyTok::Str(s) if depth == 1 && !is_kw_val && s.starts_with("--") => {
                        flags.insert(s.clone());
                    }
                    _ => {}
                }
                i += 1;
            }
            continue;
        }
        i += 1;
    }
    flags
}

/// Extract `lib` and relative imports from Python token stream (supports multiline parenthesized imports).
fn imported_lib_modules_from_tokens(toks: &[PyTok]) -> BTreeSet<String> {
    let mut mods = BTreeSet::new();
    let n = toks.len();
    let mut i = 0;

    while i < n {
        let at_stmt_start = i == 0 || matches!(toks[i - 1], PyTok::Newline | PyTok::Punct(';') | PyTok::Punct(':'));
        if !at_stmt_start {
            i += 1;
            continue;
        }

        match &toks[i] {
            PyTok::Ident(kw) if kw == "from" => {
                i += 1;
                let mut dot_count = 0usize;
                while i < n && toks[i] == PyTok::Punct('.') {
                    dot_count += 1;
                    i += 1;
                }
                let mut mod_parts: Vec<String> = Vec::new();
                while i < n {
                    if let PyTok::Ident(id) = &toks[i] {
                        if id == "import" {
                            break;
                        }
                        mod_parts.push(id.clone());
                        i += 1;
                        if i < n && toks[i] == PyTok::Punct('.') {
                            i += 1;
                        }
                    } else {
                        break;
                    }
                }
                if i < n && matches!(&toks[i], PyTok::Ident(id) if id == "import") {
                    i += 1;
                    if dot_count >= 1 {
                        if let Some(first) = mod_parts.first() {
                            mods.insert(first.clone());
                        }
                    } else if mod_parts.len() == 1 && mod_parts[0] == "lib" {
                        let mut paren_depth = 0usize;
                        let mut expect_name = true;
                        while i < n {
                            match &toks[i] {
                                PyTok::Punct('(') => {
                                    paren_depth += 1;
                                }
                                PyTok::Punct(')') => {
                                    if paren_depth > 0 {
                                        paren_depth -= 1;
                                        if paren_depth == 0 {
                                            i += 1;
                                            break;
                                        }
                                    } else {
                                        break;
                                    }
                                }
                                PyTok::Newline if paren_depth == 0 => break,
                                PyTok::Punct(';') if paren_depth == 0 => break,
                                PyTok::Punct(',') => {
                                    expect_name = true;
                                }
                                PyTok::Ident(id) if id == "as" => {
                                    expect_name = false;
                                }
                                PyTok::Ident(id) if expect_name => {
                                    mods.insert(id.clone());
                                    expect_name = false;
                                }
                                _ => {}
                            }
                            i += 1;
                        }
                    } else if mod_parts.len() >= 2 && mod_parts[0] == "lib" {
                        mods.insert(mod_parts[1].clone());
                    }
                }
            }
            PyTok::Ident(kw) if kw == "import" => {
                i += 1;
                while i < n && !matches!(toks[i], PyTok::Newline | PyTok::Punct(';')) {
                    let mut parts: Vec<String> = Vec::new();
                    while i < n {
                        if let PyTok::Ident(id) = &toks[i] {
                            if id == "as" {
                                i += 2; // skip `as alias`
                                break;
                            }
                            parts.push(id.clone());
                            i += 1;
                            if i < n && toks[i] == PyTok::Punct('.') {
                                i += 1;
                            } else {
                                break;
                            }
                        } else {
                            break;
                        }
                    }
                    if parts.len() >= 2 && parts[0] == "lib" {
                        mods.insert(parts[1].clone());
                    }
                    if i < n && toks[i] == PyTok::Punct(',') {
                        i += 1;
                    } else if i < n && !matches!(toks[i], PyTok::Newline | PyTok::Punct(';')) {
                        i += 1;
                    }
                }
            }
            _ => {
                i += 1;
            }
        }
    }
    mods
}

fn canonical_cached(p: &Path, cache: &mut HashMap<PathBuf, PathBuf>) -> PathBuf {
    if let Some(hit) = cache.get(p) {
        return hit.clone();
    }
    let resolved = fs::canonicalize(p).unwrap_or_else(|_| p.to_path_buf());
    cache.insert(p.to_path_buf(), resolved.clone());
    resolved
}

fn rel_posix_cached(path: &Path, base_can: &Path, cache: &mut HashMap<PathBuf, PathBuf>) -> String {
    let p_abs = canonical_cached(path, cache);
    let rel = p_abs.strip_prefix(base_can).unwrap_or(path);
    rel.to_string_lossy().replace('\\', "/")
}

fn is_within_plugin_cached(
    plugin_can: &Path,
    target_rel: &str,
    tp: &Path,
    cache: &mut HashMap<PathBuf, PathBuf>,
) -> bool {
    if Path::new(target_rel)
        .components()
        .any(|c| matches!(c, Component::ParentDir))
    {
        return false;
    }
    if tp.exists() {
        return canonical_cached(tp, cache).starts_with(plugin_can);
    }
    true
}

fn list_files_with_ext(dir: &Path, ext: &str) -> Vec<PathBuf> {
    let mut out = Vec::new();
    if let Ok(rd) = fs::read_dir(dir) {
        for entry in rd.flatten() {
            let p = entry.path();
            if p.is_file() && p.extension().and_then(|s| s.to_str()) == Some(ext) {
                out.push(p);
            }
        }
    }
    out.sort();
    out
}

fn find_plugin_sources(repo: &Path) -> Vec<PathBuf> {
    let src_root = repo.join("source");
    let mut out = Vec::new();
    if let Ok(rd) = fs::read_dir(&src_root) {
        for entry in rd.flatten() {
            let p = entry.path();
            if p.is_dir() && p.join("plugin.json").is_file() {
                out.push(p);
            }
        }
    }
    out.sort();
    out
}

fn main() {
    let started = Instant::now();
    let args: Vec<String> = env::args().skip(1).collect();
    let mut repo_arg = String::from(".");
    let mut as_json = false;

    let mut idx = 0;
    while idx < args.len() {
        match args[idx].as_str() {
            "--repo" if idx + 1 < args.len() => {
                repo_arg = args[idx + 1].clone();
                idx += 2;
            }
            "--json" => {
                as_json = true;
                idx += 1;
            }
            _ => idx += 1,
        }
    }

    let repo = PathBuf::from(&repo_arg);
    let mut findings: Vec<Finding> = Vec::new();
    let mut error_mode = false;
    let mut plugins = 0usize;
    let mut playbooks = 0usize;
    let mut modules = 0usize;
    let mut principles = 0usize;
    let mut schemas = 0usize;
    let mut scripts = 0usize;
    let mut refs_checked = 0usize;

    if !repo.is_dir() {
        error_mode = true;
        findings.push(Finding {
            code: "REPO_NOT_FOUND",
            severity: "error",
            file: repo_arg.clone(),
            line: 0,
            message: format!("Target repository does not exist: {}", repo_arg),
            fix: "Pass a valid plugin repository path via --repo.".to_string(),
        });
    } else {
        let sources = find_plugin_sources(&repo);
        plugins = sources.len();
        if sources.is_empty() {
            findings.push(Finding {
                code: "NO_PLUGIN_SOURCE",
                severity: "error",
                file: "source".to_string(),
                line: 0,
                message: "No source/<plugin>/plugin.json found in repository.".to_string(),
                fix: "Create source/<plugin>/plugin.json before running graph checks.".to_string(),
            });
        }

        let mut token_cache: BTreeMap<PathBuf, Vec<PyTok>> = BTreeMap::new();
        let mut canon_cache: HashMap<PathBuf, PathBuf> = HashMap::new();
        let repo_can = canonical_cached(&repo, &mut canon_cache);

        for plugin_dir in sources {
            let plugin_can = canonical_cached(&plugin_dir, &mut canon_cache);
            let plugin_name = plugin_dir
                .file_name()
                .and_then(|s| s.to_str())
                .unwrap_or("")
                .to_string();
            let router = plugin_dir.join("skills").join(&plugin_name).join("SKILL.md");
            if !router.is_file() {
                let r_rel = rel_posix_cached(&router, &repo_can, &mut canon_cache);
                findings.push(Finding {
                    code: "ROUTER_MISSING",
                    severity: "error",
                    file: r_rel.clone(),
                    line: 0,
                    message: format!("Router skill not found for plugin '{}'.", plugin_name),
                    fix: format!("Create {} with a routing table to playbooks/*.md.", r_rel),
                });
                continue;
            }

            let router_rel = rel_posix_cached(&router, &repo_can, &mut canon_cache);
            let router_raw = fs::read_to_string(&router).unwrap_or_default();
            let mut routed_playbooks: BTreeSet<PathBuf> = BTreeSet::new();

            for hit in extract_references(&router_raw) {
                refs_checked += 1;
                let tp = plugin_dir.join(&hit.target);
                if !is_within_plugin_cached(&plugin_can, &hit.target, &tp, &mut canon_cache) {
                    findings.push(Finding {
                        code: "PATH_ESCAPE",
                        severity: "error",
                        file: router_rel.clone(),
                        line: hit.line,
                        message: format!("Reference '{}' escapes plugin root directory.", hit.target),
                        fix: "Keep all internal plugin references strictly inside the plugin source directory.".to_string(),
                    });
                    continue;
                }
                if !tp.exists() {
                    let tp_rel = rel_posix_cached(&tp, &repo_can, &mut canon_cache);
                    findings.push(Finding {
                        code: "BROKEN_REF",
                        severity: "error",
                        file: router_rel.clone(),
                        line: hit.line,
                        message: format!("Broken reference '{}' in router.", hit.target),
                        fix: format!("Create {} or fix the path in {}:{}.", tp_rel, router_rel, hit.line),
                    });
                    continue;
                }
                if hit.target.starts_with("playbooks/") && hit.target.ends_with(".md") {
                    routed_playbooks.insert(canonical_cached(&tp, &mut canon_cache));
                } else if hit.target.starts_with("modules/") || hit.target.starts_with("principles/") {
                    findings.push(Finding {
                        code: "ROUTER_BYPASS_PLAYBOOK",
                        severity: "error",
                        file: router_rel.clone(),
                        line: hit.line,
                        message: format!(
                            "Router references '{}' directly instead of routing through a playbook.",
                            hit.target
                        ),
                        fix: "Move module/principle references into the relevant playbooks/*.md file.".to_string(),
                    });
                }
            }

            if routed_playbooks.is_empty() {
                findings.push(Finding {
                    code: "ROUTER_NO_PLAYBOOK",
                    severity: "error",
                    file: router_rel.clone(),
                    line: 1,
                    message: "Router does not reference any playbook under playbooks/*.md.".to_string(),
                    fix: "Add at least one concrete `playbooks/<name>.md` entry to the router table.".to_string(),
                });
            }

            let mut reachable: BTreeSet<PathBuf> = routed_playbooks.clone();
            let mut module_usage: BTreeMap<PathBuf, usize> = BTreeMap::new();
            let mut cli_flag_cache: BTreeMap<PathBuf, BTreeSet<String>> = BTreeMap::new();

            for pb in list_files_with_ext(&plugin_dir.join("playbooks"), "md") {
                playbooks += 1;
                let pb_can = canonical_cached(&pb, &mut canon_cache);
                let pb_rel = rel_posix_cached(&pb, &repo_can, &mut canon_cache);
                let pb_raw = fs::read_to_string(&pb).unwrap_or_default();
                if !routed_playbooks.contains(&pb_can) {
                    findings.push(Finding {
                        code: "ORPHAN_FILE",
                        severity: "error",
                        file: pb_rel.clone(),
                        line: 0,
                        message: "Playbook is not reachable from the router SKILL.md.".to_string(),
                        fix: format!(
                            "Add `playbooks/{}` to {} or remove the unused playbook.",
                            pb.file_name().unwrap_or_default().to_string_lossy(),
                            router_rel
                        ),
                    });
                }

                let mut pb_mods_seen: BTreeSet<PathBuf> = BTreeSet::new();
                for hit in extract_references(&pb_raw) {
                    refs_checked += 1;
                    let tp = plugin_dir.join(&hit.target);
                    if !is_within_plugin_cached(&plugin_can, &hit.target, &tp, &mut canon_cache) {
                        findings.push(Finding {
                            code: "PATH_ESCAPE",
                            severity: "error",
                            file: pb_rel.clone(),
                            line: hit.line,
                            message: format!("Reference '{}' escapes plugin root directory.", hit.target),
                            fix: "Keep all internal plugin references strictly inside the plugin source directory.".to_string(),
                        });
                        continue;
                    }
                    if !tp.exists() {
                        let tp_rel = rel_posix_cached(&tp, &repo_can, &mut canon_cache);
                        findings.push(Finding {
                            code: "BROKEN_REF",
                            severity: "error",
                            file: pb_rel.clone(),
                            line: hit.line,
                            message: format!("Broken reference '{}' in playbook.", hit.target),
                            fix: format!("Create {} or correct the reference.", tp_rel),
                        });
                        continue;
                    }
                    if hit.target.starts_with("playbooks/") && hit.target.ends_with(".md") {
                        findings.push(Finding {
                            code: "PLAYBOOK_CHAIN",
                            severity: "error",
                            file: pb_rel.clone(),
                            line: hit.line,
                            message: format!(
                                "Playbook references another playbook '{}', violating shallow 1-hop depth.",
                                hit.target
                            ),
                            fix: "Extract shared steps into modules/*.md or route sequentially via the router.".to_string(),
                        });
                        continue;
                    }
                    if routed_playbooks.contains(&pb_can) {
                        let tp_can = canonical_cached(&tp, &mut canon_cache);
                        reachable.insert(tp_can.clone());
                        if hit.target.starts_with("modules/") && hit.target.ends_with(".md") {
                            pb_mods_seen.insert(tp_can);
                        }
                    }
                }
                for mp in pb_mods_seen {
                    *module_usage.entry(mp).or_insert(0) += 1;
                }

                for (script_rel, flags, lineno) in extract_shell_invocations(&pb_raw) {
                    let sp = plugin_dir.join(&script_rel);
                    if !sp.is_file() {
                        continue;
                    }
                    let sp_can = canonical_cached(&sp, &mut canon_cache);
                    let declared = cli_flag_cache.entry(sp_can.clone()).or_insert_with(|| {
                        let toks = token_cache.entry(sp_can.clone()).or_insert_with(|| {
                            tokenize_python(&fs::read_to_string(&sp_can).unwrap_or_default())
                        });
                        declared_cli_flags_from_tokens(toks)
                    });
                    if !declared.is_empty() {
                        for flag in flags {
                            if !declared.contains(&flag) {
                                let valid_list: Vec<&str> = declared.iter().map(|s| s.as_str()).collect();
                                findings.push(Finding {
                                    code: "INVALID_CLI_FLAG",
                                    severity: "error",
                                    file: pb_rel.clone(),
                                    line: lineno,
                                    message: format!(
                                        "Playbook invokes `{}` with undeclared CLI flag `{}`.",
                                        script_rel, flag
                                    ),
                                    fix: format!(
                                        "Use a valid flag from {:?} or add `{}` to {}.",
                                        valid_list, flag, script_rel
                                    ),
                                });
                            }
                        }
                    }
                }
            }

            for &(folder, is_mod) in &[("modules", true), ("principles", false)] {
                for md in list_files_with_ext(&plugin_dir.join(folder), "md") {
                    if is_mod { modules += 1; } else { principles += 1; }
                    let can = canonical_cached(&md, &mut canon_cache);
                    let md_rel = rel_posix_cached(&md, &repo_can, &mut canon_cache);
                    let fname = md.file_name().unwrap_or_default().to_string_lossy().to_string();
                    if !reachable.contains(&can) {
                        findings.push(Finding {
                            code: "ORPHAN_FILE",
                            severity: "error",
                            file: md_rel.clone(),
                            line: 0,
                            message: format!(
                                "{} file is not referenced by any routed playbook.",
                                if is_mod { "Module" } else { "Principle" }
                            ),
                            fix: format!(
                                "Reference `{}/{}` from a routed playbook or delete the unused file.",
                                folder, fname
                            ),
                        });
                    } else if is_mod && routed_playbooks.len() >= 2 && module_usage.get(&can).copied().unwrap_or(0) == 1 {
                        findings.push(Finding {
                            code: "SINGLE_USE_MODULE",
                            severity: "error",
                            file: md_rel.clone(),
                            line: 0,
                            message: format!("Module 'modules/{}' is referenced by only 1 routed playbook.", fname),
                            fix: "Inline single-playbook steps into that playbook per principles/split-by-trigger-and-reuse.md.".to_string(),
                        });
                    }
                    let raw_leaf = fs::read_to_string(&md).unwrap_or_default();
                    for hit in extract_references(&raw_leaf) {
                        refs_checked += 1;
                        let tp = plugin_dir.join(&hit.target);
                        if !is_within_plugin_cached(&plugin_can, &hit.target, &tp, &mut canon_cache) {
                            findings.push(Finding {
                                code: "PATH_ESCAPE",
                                severity: "error",
                                file: md_rel.clone(),
                                line: hit.line,
                                message: format!("Reference '{}' escapes plugin root directory.", hit.target),
                                fix: "Keep all internal plugin references strictly inside the plugin source directory.".to_string(),
                            });
                            continue;
                        }
                        if !tp.exists() {
                            findings.push(Finding {
                                code: "BROKEN_REF",
                                severity: "error",
                                file: md_rel.clone(),
                                line: hit.line,
                                message: format!("Broken reference '{}' in leaf document.", hit.target),
                                fix: format!("Fix or remove the broken reference in {}:{}.", md_rel, hit.line),
                            });
                        } else if hit.target.ends_with(".md") {
                            findings.push(Finding {
                                code: "DEPTH_EXCEEDED",
                                severity: "error",
                                file: md_rel.clone(),
                                line: hit.line,
                                message: format!(
                                    "Leaf document '{}/{}' references markdown '{}' (depth > 1).",
                                    folder, fname, hit.target
                                ),
                                fix: "Keep modules and principles self-contained; list every needed file directly in the playbook.".to_string(),
                            });
                        }
                    }
                }
            }

            for sf in list_files_with_ext(&plugin_dir.join("schemas"), "json") {
                schemas += 1;
                if !reachable.contains(&canonical_cached(&sf, &mut canon_cache)) {
                    let fname = sf.file_name().unwrap_or_default().to_string_lossy().to_string();
                    let sf_rel = rel_posix_cached(&sf, &repo_can, &mut canon_cache);
                    findings.push(Finding {
                        code: "ORPHAN_FILE",
                        severity: "error",
                        file: sf_rel,
                        line: 0,
                        message: "Schema file is not referenced by any routed playbook.".to_string(),
                        fix: format!(
                            "Reference `schemas/{}` from the playbook step that validates against it or remove it.",
                            fname
                        ),
                    });
                }
            }

            let mut used_libs: BTreeSet<String> = BTreeSet::new();
            for pyf in list_files_with_ext(&plugin_dir.join("scripts"), "py") {
                let fname = pyf.file_name().unwrap_or_default().to_string_lossy().to_string();
                if fname == "__init__.py" {
                    continue;
                }
                scripts += 1;
                let py_can = canonical_cached(&pyf, &mut canon_cache);
                if !reachable.contains(&py_can) {
                    let py_rel = rel_posix_cached(&pyf, &repo_can, &mut canon_cache);
                    findings.push(Finding {
                        code: "ORPHAN_FILE",
                        severity: "error",
                        file: py_rel,
                        line: 0,
                        message: "Gate/helper script is not invoked by any routed playbook.".to_string(),
                        fix: format!("Add `scripts/{}` to the relevant playbook gate step or delete it.", fname),
                    });
                } else {
                    let toks = token_cache.entry(py_can.clone()).or_insert_with(|| {
                        tokenize_python(&fs::read_to_string(&py_can).unwrap_or_default())
                    });
                    for m in imported_lib_modules_from_tokens(toks) {
                        used_libs.insert(m);
                    }
                }
            }

            for hpy in list_files_with_ext(&plugin_dir.join("hooks"), "py") {
                let h_can = canonical_cached(&hpy, &mut canon_cache);
                let toks = token_cache.entry(h_can.clone()).or_insert_with(|| {
                    tokenize_python(&fs::read_to_string(&h_can).unwrap_or_default())
                });
                for m in imported_lib_modules_from_tokens(toks) {
                    used_libs.insert(m);
                }
            }

            let lib_dir = plugin_dir.join("scripts").join("lib");
            if lib_dir.is_dir() {
                let mut lib_files: BTreeMap<String, PathBuf> = BTreeMap::new();
                for lf in list_files_with_ext(&lib_dir, "py") {
                    let fname = lf.file_name().unwrap_or_default().to_string_lossy();
                    if fname == "__init__.py" {
                        continue;
                    }
                    if let Some(stem) = lf.file_stem().and_then(|s| s.to_str()) {
                        lib_files.insert(stem.to_string(), lf);
                    }
                }
                let mut queue: VecDeque<String> = VecDeque::new();
                let mut visited: BTreeSet<String> = BTreeSet::new();
                for name in &used_libs {
                    if lib_files.contains_key(name) && visited.insert(name.clone()) {
                        queue.push_back(name.clone());
                    }
                }
                while let Some(cur) = queue.pop_front() {
                    if let Some(path) = lib_files.get(&cur) {
                        let p_can = canonical_cached(path, &mut canon_cache);
                        let toks = token_cache.entry(p_can.clone()).or_insert_with(|| {
                            tokenize_python(&fs::read_to_string(&p_can).unwrap_or_default())
                        });
                        for nxt in imported_lib_modules_from_tokens(toks) {
                            if lib_files.contains_key(&nxt) && visited.insert(nxt.clone()) {
                                queue.push_back(nxt);
                            }
                        }
                    }
                }
                for (stem, lib_path) in &lib_files {
                    if !visited.contains(stem) {
                        let lp_rel = rel_posix_cached(lib_path, &repo_can, &mut canon_cache);
                        findings.push(Finding {
                            code: "ORPHAN_FILE",
                            severity: "error",
                            file: lp_rel,
                            line: 0,
                            message: "Library module under scripts/lib/ is never imported by any active script.".to_string(),
                            fix: format!("Import `lib.{}` from a script or remove the unused module.", stem),
                        });
                    }
                }
            }
        }
    }

    let has_error = findings.iter().any(|f| f.severity == "error");
    let (status, exit_code) = if error_mode {
        ("error", 2)
    } else if has_error {
        ("fail", 1)
    } else {
        ("pass", 0)
    };
    let duration_ms = (started.elapsed().as_secs_f64() * 100000.0).round() / 100.0;
    let target_str = fs::canonicalize(&repo)
        .unwrap_or(repo)
        .to_string_lossy()
        .to_string();

    if as_json {
        let mut f_items = Vec::with_capacity(findings.len());
        for f in &findings {
            f_items.push(format!(
                "{{\"code\":\"{}\",\"severity\":\"{}\",\"file\":\"{}\",\"line\":{},\"message\":\"{}\",\"fix\":\"{}\"}}",
                escape_json(f.code),
                escape_json(f.severity),
                escape_json(&f.file),
                f.line,
                escape_json(&f.message),
                escape_json(&f.fix)
            ));
        }
        println!(
            "{{\"gate\":\"gate_graph\",\"status\":\"{}\",\"exit_code\":{},\"target\":\"{}\",\"duration_ms\":{:.2},\"metrics\":{{\"engine\":\"rust\",\"plugins\":{},\"playbooks\":{},\"modules\":{},\"principles\":{},\"schemas\":{},\"scripts\":{},\"references_checked\":{}}},\"findings\":[{}]}}",
            status,
            exit_code,
            escape_json(&target_str),
            duration_ms,
            plugins,
            playbooks,
            modules,
            principles,
            schemas,
            scripts,
            refs_checked,
            f_items.join(",")
        );
    } else {
        println!(
            "[gate_graph] {} (exit={}, {:.2}ms, findings={})",
            status.to_uppercase(),
            exit_code,
            duration_ms,
            findings.len()
        );
        for f in &findings {
            if f.line > 0 {
                println!("  - {} {} {}:{}: {}", f.severity.to_uppercase(), f.code, f.file, f.line, f.message);
            } else {
                println!("  - {} {} {}: {}", f.severity.to_uppercase(), f.code, f.file, f.message);
            }
            println!("    fix: {}", f.fix);
        }
    }
    process::exit(exit_code);
}
