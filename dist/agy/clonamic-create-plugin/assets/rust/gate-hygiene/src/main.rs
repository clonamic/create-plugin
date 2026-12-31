use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process;
use std::time::Instant;

const RESERVED_PREFIXES: &[&str] = &["claude-", "anthropic-", "cc-plugin-"];
const ALLOWED_AGENT_MODELS: &[&str] = &["inherit", "flash_lite", "flash", "pro"];
const DEFAULT_HOOK_MODES: &[&str] = &[
    "session-start",
    "prompt-submit",
    "stop",
    "pre-tool",
    "post-tool",
];
const DEFAULT_FORBIDDEN_HOSTS: &[&str] = &[
    "claude-code",
    "claude code",
    "codex",
    "grok-build",
    "grok build",
    "opencode",
    "antigravity",
    "cursor-agent",
    "cursor",
    "agy",
];
const DEFAULT_FORBIDDEN_MODELS: &[&str] = &[
    "opus",
    "sonnet",
    "haiku",
    "fable",
    "gpt-5",
    "gpt-6",
    "gemini-4",
    "gemini-helium",
    "gemini-neon",
    "gemini-carbon",
    "grok-4",
];
const DEFAULT_FORBIDDEN_TOOLS: &[&str] = &[
    "AskUserQuestion",
    "request_user_input",
    "ask_question",
    "ask_user_question",
    "spawn_agent",
    "invoke_subagent",
    "spawn_subagent",
    "TaskCreate",
    "TaskUpdate",
    "TaskList",
    "TaskGet",
    "update_plan",
    "update_steps",
    "todowrite",
    "todo_write",
];
const AMBIGUOUS_LOWERCASE_TOOLS: &[&str] = &["agent", "question", "subagent"];
const SUBPROCESS_FUNCS: &[&str] = &["run", "Popen", "call", "check_call", "check_output"];

// Comprehensive Python 3.12-3.15 standard library top-level module names
const PY_STDLIB: &[&str] = &[
    "__future__", "_abc", "_ast", "_bisect", "_blake2", "_codecs", "_collections",
    "_collections_abc", "_compat_pickle", "_compression", "_contextvars", "_csv", "_ctypes",
    "_datetime", "_decimal", "_elementtree", "_functools", "_hashlib", "_heapq", "_imp",
    "_io", "_json", "_locale", "_lsprof", "_lzma", "_markupbase", "_md5", "_operator",
    "_osx_support", "_pickle", "_posixshmem", "_posixsubprocess", "_py_abc", "_pydatetime",
    "_pydecimal", "_pyio", "_pylong", "_queue", "_random", "_sha1", "_sha2", "_sha3",
    "_signal", "_sitebuiltins", "_socket", "_sqlite3", "_sre", "_ssl", "_stat", "_statistics",
    "_string", "_strptime", "_struct", "_symtable", "_sysconfig", "_thread", "_threading_local",
    "_tkinter", "_tokenize", "_tracemalloc", "_typing", "_uuid", "_warnings", "_weakref",
    "_weakrefset", "_zoneinfo", "abc", "annotationlib", "antigravity", "argparse", "array",
    "ast", "asyncio", "atexit", "base64", "bdb", "binascii", "bisect", "builtins", "bz2",
    "calendar", "cmath", "cmd", "code", "codecs", "codeop", "collections", "colorsys",
    "compileall", "compression", "concurrent", "configparser", "contextlib", "contextvars",
    "copy", "copyreg", "cProfile", "csv", "ctypes", "curses", "dataclasses", "datetime",
    "dbm", "decimal", "difflib", "dis", "doctest", "email", "encodings", "ensurepip", "enum",
    "errno", "faulthandler", "fcntl", "filecmp", "fileinput", "fnmatch", "fractions",
    "ftplib", "functools", "gc", "genericpath", "getopt", "getpass", "gettext", "glob",
    "graphlib", "grp", "gzip", "hashlib", "heapq", "hmac", "html", "http", "idlelib", "imaplib",
    "importlib", "inspect", "io", "ipaddress", "itertools", "json", "keyword", "linecache",
    "locale", "logging", "lzma", "mailbox", "marshal", "math", "mimetypes", "mmap",
    "modulefinder", "msvcrt", "multiprocessing", "netrc", "nt", "ntpath", "nturl2path",
    "numbers", "opcode", "operator", "optparse", "os", "pathlib", "pdb", "pickle",
    "pickletools", "pkgutil", "platform", "plistlib", "poplib", "posix", "posixpath", "pprint",
    "profile", "pstats", "pty", "pwd", "py_compile", "pyclbr", "pydoc", "pydoc_data",
    "pyexpat", "queue", "quopri", "random", "re", "readline", "reprlib", "resource",
    "rlcompleter", "runpy", "sched", "secrets", "select", "selectors", "shelve", "shlex",
    "shutil", "signal", "site", "smtplib", "socket", "socketserver", "sqlite3", "sre_compile",
    "sre_constants", "sre_parse", "ssl", "stat", "statistics", "string", "stringprep",
    "struct", "subprocess", "symtable", "sys", "sysconfig", "syslog", "tabnanny", "tarfile",
    "tempfile", "termios", "test", "textwrap", "this", "threading", "time", "timeit",
    "tkinter", "token", "tokenize", "tomllib", "trace", "traceback", "tracemalloc", "tty",
    "turtle", "turtledemo", "types", "typing", "unicodedata", "unittest", "urllib", "uuid",
    "venv", "warnings", "wave", "weakref", "webbrowser", "winreg", "winsound", "wsgiref",
    "xml", "xmlrpc", "zipapp", "zipfile", "zipimport", "zlib", "zoneinfo",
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

// --- Minimal zero-dependency RFC 8259 JSON parser with line numbers ---

#[derive(Clone, Debug)]
enum JsonVal {
    Null,
    Bool,
    Num,
    Str(String),
    Arr(Vec<JsonVal>),
    Obj(BTreeMap<String, JsonVal>),
}

struct JsonParser<'a> {
    bytes: &'a [u8],
    pos: usize,
    line: usize,
}

impl<'a> JsonParser<'a> {
    fn new(s: &'a str) -> Self {
        Self {
            bytes: s.as_bytes(),
            pos: 0,
            line: 1,
        }
    }

    fn skip_ws(&mut self) {
        while self.pos < self.bytes.len() {
            match self.bytes[self.pos] {
                b' ' | b'\t' | b'\r' => self.pos += 1,
                b'\n' => {
                    self.pos += 1;
                    self.line += 1;
                }
                _ => break,
            }
        }
    }

    fn parse(mut self) -> Result<JsonVal, (usize, String)> {
        self.skip_ws();
        let val = self.parse_value()?;
        self.skip_ws();
        if self.pos < self.bytes.len() {
            return Err((self.line, "Extra trailing data".to_string()));
        }
        Ok(val)
    }

    fn parse_value(&mut self) -> Result<JsonVal, (usize, String)> {
        self.skip_ws();
        if self.pos >= self.bytes.len() {
            return Err((self.line, "Unexpected end of JSON".to_string()));
        }
        match self.bytes[self.pos] {
            b'{' => self.parse_object(),
            b'[' => self.parse_array(),
            b'"' => self.parse_string().map(JsonVal::Str),
            b't' => self.expect_lit(b"true").map(|_| JsonVal::Bool),
            b'f' => self.expect_lit(b"false").map(|_| JsonVal::Bool),
            b'n' => self.expect_lit(b"null").map(|_| JsonVal::Null),
            b'-' | b'0'..=b'9' => self.parse_number(),
            _ => Err((self.line, "Unexpected character".to_string())),
        }
    }

    fn expect_lit(&mut self, lit: &[u8]) -> Result<(), (usize, String)> {
        if self.bytes[self.pos..].starts_with(lit) {
            self.pos += lit.len();
            Ok(())
        } else {
            Err((self.line, "Invalid JSON literal".to_string()))
        }
    }

    fn parse_number(&mut self) -> Result<JsonVal, (usize, String)> {
        if self.bytes[self.pos] == b'-' {
            self.pos += 1;
        }
        if self.pos >= self.bytes.len() {
            return Err((self.line, "Invalid number".to_string()));
        }
        if self.bytes[self.pos] == b'0' {
            self.pos += 1;
        } else if self.bytes[self.pos].is_ascii_digit() {
            while self.pos < self.bytes.len() && self.bytes[self.pos].is_ascii_digit() {
                self.pos += 1;
            }
        } else {
            return Err((self.line, "Invalid number".to_string()));
        }
        if self.pos < self.bytes.len() && self.bytes[self.pos] == b'.' {
            self.pos += 1;
            if self.pos >= self.bytes.len() || !self.bytes[self.pos].is_ascii_digit() {
                return Err((self.line, "Invalid fraction".to_string()));
            }
            while self.pos < self.bytes.len() && self.bytes[self.pos].is_ascii_digit() {
                self.pos += 1;
            }
        }
        if self.pos < self.bytes.len() && matches!(self.bytes[self.pos], b'e' | b'E') {
            self.pos += 1;
            if self.pos < self.bytes.len() && matches!(self.bytes[self.pos], b'+' | b'-') {
                self.pos += 1;
            }
            if self.pos >= self.bytes.len() || !self.bytes[self.pos].is_ascii_digit() {
                return Err((self.line, "Invalid exponent".to_string()));
            }
            while self.pos < self.bytes.len() && self.bytes[self.pos].is_ascii_digit() {
                self.pos += 1;
            }
        }
        Ok(JsonVal::Num)
    }

    fn parse_string(&mut self) -> Result<String, (usize, String)> {
        if self.bytes[self.pos] != b'"' {
            return Err((self.line, "Expected string".to_string()));
        }
        self.pos += 1;
        let mut out = String::new();
        while self.pos < self.bytes.len() {
            let b = self.bytes[self.pos];
            if b == b'"' {
                self.pos += 1;
                return Ok(out);
            }
            if b == b'\\' {
                self.pos += 1;
                if self.pos >= self.bytes.len() {
                    return Err((self.line, "Unterminated escape".to_string()));
                }
                match self.bytes[self.pos] {
                    b'"' => { out.push('"'); self.pos += 1; }
                    b'\\' => { out.push('\\'); self.pos += 1; }
                    b'/' => { out.push('/'); self.pos += 1; }
                    b'b' => { out.push('\u{0008}'); self.pos += 1; }
                    b'f' => { out.push('\u{000C}'); self.pos += 1; }
                    b'n' => { out.push('\n'); self.pos += 1; }
                    b'r' => { out.push('\r'); self.pos += 1; }
                    b't' => { out.push('\t'); self.pos += 1; }
                    b'u' => {
                        if self.pos + 5 > self.bytes.len() {
                            return Err((self.line, "Invalid unicode escape".to_string()));
                        }
                        let hex = std::str::from_utf8(&self.bytes[self.pos + 1..self.pos + 5])
                            .map_err(|_| (self.line, "Invalid unicode escape".to_string()))?;
                        let code = u32::from_str_radix(hex, 16)
                            .map_err(|_| (self.line, "Invalid unicode hex".to_string()))?;
                        if let Some(ch) = char::from_u32(code) {
                            out.push(ch);
                        }
                        self.pos += 5;
                    }
                    _ => return Err((self.line, "Invalid escape character".to_string())),
                }
                continue;
            }
            if b < 0x20 {
                return Err((self.line, "Unescaped control char in string".to_string()));
            }
            if b < 0x80 {
                out.push(b as char);
                self.pos += 1;
                continue;
            }
            // UTF-8 safe single-char decode (at most 4 bytes, O(1))
            let end_probe = (self.pos + 4).min(self.bytes.len());
            let mut ch_len = 0usize;
            for l in 2..=4 {
                if self.pos + l <= end_probe {
                    if let Ok(s) = std::str::from_utf8(&self.bytes[self.pos..self.pos + l]) {
                        if let Some(ch) = s.chars().next() {
                            out.push(ch);
                            ch_len = ch.len_utf8();
                            break;
                        }
                    }
                }
            }
            if ch_len == 0 {
                return Err((self.line, "Invalid UTF-8".to_string()));
            }
            self.pos += ch_len;
        }
        Err((self.line, "Unterminated string".to_string()))
    }

    fn parse_array(&mut self) -> Result<JsonVal, (usize, String)> {
        self.pos += 1;
        let mut items = Vec::new();
        self.skip_ws();
        if self.pos < self.bytes.len() && self.bytes[self.pos] == b']' {
            self.pos += 1;
            return Ok(JsonVal::Arr(items));
        }
        loop {
            items.push(self.parse_value()?);
            self.skip_ws();
            if self.pos >= self.bytes.len() {
                return Err((self.line, "Unterminated array".to_string()));
            }
            match self.bytes[self.pos] {
                b',' => self.pos += 1,
                b']' => {
                    self.pos += 1;
                    return Ok(JsonVal::Arr(items));
                }
                _ => return Err((self.line, "Expected ',' or ']'".to_string())),
            }
        }
    }

    fn parse_object(&mut self) -> Result<JsonVal, (usize, String)> {
        self.pos += 1;
        let mut map = BTreeMap::new();
        self.skip_ws();
        if self.pos < self.bytes.len() && self.bytes[self.pos] == b'}' {
            self.pos += 1;
            return Ok(JsonVal::Obj(map));
        }
        loop {
            self.skip_ws();
            let key = self.parse_string()?;
            self.skip_ws();
            if self.pos >= self.bytes.len() || self.bytes[self.pos] != b':' {
                return Err((self.line, "Expected ':' after key".to_string()));
            }
            self.pos += 1;
            let val = self.parse_value()?;
            map.insert(key, val);
            self.skip_ws();
            if self.pos >= self.bytes.len() {
                return Err((self.line, "Unterminated object".to_string()));
            }
            match self.bytes[self.pos] {
                b',' => self.pos += 1,
                b'}' => {
                    self.pos += 1;
                    return Ok(JsonVal::Obj(map));
                }
                _ => return Err((self.line, "Expected ',' or '}'".to_string())),
            }
        }
    }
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

fn canonical_cached(p: &Path, cache: &mut HashMap<PathBuf, PathBuf>) -> PathBuf {
    if let Some(hit) = cache.get(p) {
        return hit.clone();
    }
    let resolved = match fs::canonicalize(p) {
        Ok(c) => c,
        Err(_) => {
            // Mirror Python Path.resolve() for non-existent leaf paths under symlinked dirs (e.g. /tmp -> /private/tmp)
            let mut tail: Vec<std::ffi::OsString> = Vec::new();
            let mut cur = p;
            let mut base = None;
            while let Some(name) = cur.file_name() {
                tail.push(name.to_os_string());
                if let Some(parent) = cur.parent() {
                    if let Ok(pc) = fs::canonicalize(parent) {
                        base = Some(pc);
                        break;
                    }
                    cur = parent;
                } else {
                    break;
                }
            }
            if let Some(mut b) = base {
                for seg in tail.into_iter().rev() {
                    b.push(seg);
                }
                b
            } else {
                p.to_path_buf()
            }
        }
    };
    cache.insert(p.to_path_buf(), resolved.clone());
    resolved
}

fn rel_posix_cached(path: &Path, base_can: &Path, cache: &mut HashMap<PathBuf, PathBuf>) -> String {
    let p_abs = canonical_cached(path, cache);
    let rel = p_abs.strip_prefix(base_can).unwrap_or(path);
    rel.to_string_lossy().replace('\\', "/")
}

fn parse_fence(line: &str) -> Option<(u8, usize)> {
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
        Some((ch, count))
    } else {
        None
    }
}

fn prose_lines_without_fences(raw: &str) -> Vec<(usize, &str)> {
    let mut out = Vec::new();
    let mut in_fence = false;
    let mut f_ch = 0u8;
    let mut f_len = 0usize;
    for (idx, line_raw) in raw.lines().enumerate() {
        let line = line_raw.strip_suffix('\r').unwrap_or(line_raw);
        if let Some((ch, len)) = parse_fence(line) {
            if !in_fence {
                in_fence = true;
                f_ch = ch;
                f_len = len;
                continue;
            } else if ch == f_ch && len >= f_len {
                in_fence = false;
                f_ch = 0;
                f_len = 0;
                continue;
            }
        }
        if !in_fence {
            out.push((idx + 1, line));
        }
    }
    out
}

struct Frontmatter {
    has_fm: bool,
    error: Option<String>,
    meta: BTreeMap<String, String>,
}

fn parse_frontmatter(raw: &str) -> Frontmatter {
    let normalized = raw.replace("\r\n", "\n");
    let lines: Vec<&str> = normalized.split('\n').collect();
    if lines.is_empty() || lines[0].trim() != "---" {
        return Frontmatter {
            has_fm: false,
            error: None,
            meta: BTreeMap::new(),
        };
    }
    let mut end_idx = None;
    for (i, line) in lines.iter().enumerate().skip(1) {
        if line.trim() == "---" {
            end_idx = Some(i);
            break;
        }
    }
    let Some(end) = end_idx else {
        return Frontmatter {
            has_fm: true,
            error: Some("unterminated YAML frontmatter block".to_string()),
            meta: BTreeMap::new(),
        };
    };
    let mut meta = BTreeMap::new();
    for line in &lines[1..end] {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }
        if let Some((k, v)) = line.split_once(':') {
            let mut val = v.trim();
            if val.len() >= 2
                && ((val.starts_with('"') && val.ends_with('"'))
                    || (val.starts_with('\'') && val.ends_with('\'')))
            {
                val = &val[1..val.len() - 1];
            }
            meta.insert(k.trim().to_string(), val.to_string());
        }
    }
    Frontmatter {
        has_fm: true,
        error: None,
        meta,
    }
}

fn is_valid_plugin_name(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

fn is_word_boundary_char(b: u8, allow_hyphen: bool) -> bool {
    b.is_ascii_alphanumeric() || b == b'_' || (allow_hyphen && b == b'-')
}

fn find_term_bounded_lower<'a>(line: &'a str, lower_line: &str, lower_term: &str, allow_hyphen: bool) -> Option<&'a str> {
    if lower_term.is_empty() {
        return None;
    }
    let bytes = lower_line.as_bytes();
    let mut offset = 0;
    while let Some(pos) = lower_line[offset..].find(lower_term) {
        let start = offset + pos;
        let end = start + lower_term.len();
        let ok_before = start == 0 || !is_word_boundary_char(bytes[start - 1], allow_hyphen);
        let ok_after = end == bytes.len() || !is_word_boundary_char(bytes[end], allow_hyphen);
        if ok_before && ok_after {
            return Some(&line[start..end]);
        }
        offset = start + 1;
    }
    None
}

fn find_term_bounded_cs<'a>(line: &'a str, term: &str, allow_hyphen: bool) -> Option<&'a str> {
    if term.is_empty() {
        return None;
    }
    let bytes = line.as_bytes();
    let mut offset = 0;
    while let Some(pos) = line[offset..].find(term) {
        let start = offset + pos;
        let end = start + term.len();
        let ok_before = start == 0 || !is_word_boundary_char(bytes[start - 1], allow_hyphen);
        let ok_after = end == bytes.len() || !is_word_boundary_char(bytes[end], allow_hyphen);
        if ok_before && ok_after {
            return Some(&line[start..end]);
        }
        offset = start + 1;
    }
    None
}

fn scan_leakage(
    raw: &str,
    rel: &str,
    hosts_lower: &[String],
    models_lower: &[String],
    tools: &[String],
    findings: &mut Vec<Finding>,
) {
    for (lineno, line) in prose_lines_without_fences(raw) {
        if line.is_empty() {
            continue;
        }
        let lower_line = line.to_ascii_lowercase();
        for term in hosts_lower {
            if let Some(hit) = find_term_bounded_lower(line, &lower_line, term, true) {
                findings.push(Finding {
                    code: "HOST_LEAK",
                    severity: "error",
                    file: rel.to_string(),
                    line: lineno,
                    message: format!("Host-specific identifier '{}' found in host-agnostic core.", hit),
                    fix: "Replace with neutral wording (e.g., 'configured hosts in hosts/*.json' or 'the host environment').".to_string(),
                });
                break;
            }
        }
        for term in models_lower {
            if let Some(hit) = find_term_bounded_lower(line, &lower_line, term, true) {
                findings.push(Finding {
                    code: "MODEL_LEAK",
                    severity: "error",
                    file: rel.to_string(),
                    line: lineno,
                    message: format!("Vendor model identifier '{}' found in host-agnostic core.", hit),
                    fix: "Refer to model capability roles instead of hardcoded vendor model names.".to_string(),
                });
                break;
            }
        }
        for term in tools {
            if let Some(hit) = find_term_bounded_cs(line, term, false) {
                findings.push(Finding {
                    code: "TOOL_LEAK",
                    severity: "error",
                    file: rel.to_string(),
                    line: lineno,
                    message: format!("Host-specific tool name '{}' found in host-agnostic core.", hit),
                    fix: "Use neutral tool names (subagent, question card, todo list) and keep tool IDs in hosts/*.json.".to_string(),
                });
                break;
            }
        }
    }
}

fn has_hardcoded_home_path(line: &str) -> Option<String> {
    for prefix in &["/Users/", "/home/"] {
        let mut offset = 0;
        while let Some(pos) = line[offset..].find(prefix) {
            let start = offset + pos;
            let after = start + prefix.len();
            let bytes = line.as_bytes();
            let mut end = after;
            while end < bytes.len()
                && (bytes[end].is_ascii_alphanumeric() || matches!(bytes[end], b'.' | b'_' | b'-'))
            {
                end += 1;
            }
            if end > after && end < bytes.len() && bytes[end] == b'/' {
                return Some(line[start..=end].to_string());
            }
            offset = after;
        }
    }
    let bytes = line.as_bytes();
    let mut i = 0;
    while i + 9 < bytes.len() {
        if bytes[i].is_ascii_alphabetic() && &bytes[i + 1..i + 9] == b":\\Users\\" {
            let after = i + 9;
            let mut end = after;
            while end < bytes.len()
                && (bytes[end].is_ascii_alphanumeric() || matches!(bytes[end], b'.' | b'_' | b'-'))
            {
                end += 1;
            }
            if end > after && end < bytes.len() && bytes[end] == b'\\' {
                return Some(line[i..=end].to_string());
            }
        }
        i += 1;
    }
    None
}

fn scan_home_paths(raw: &str, rel: &str, findings: &mut Vec<Finding>) {
    for (idx, line_raw) in raw.lines().enumerate() {
        let line = line_raw.strip_suffix('\r').unwrap_or(line_raw);
        if let Some(hit) = has_hardcoded_home_path(line) {
            findings.push(Finding {
                code: "HARDCODED_HOME_PATH",
                severity: "error",
                file: rel.to_string(),
                line: idx + 1,
                message: format!("Machine-local home path '{}' hardcoded inside portable plugin source.", hit),
                fix: "Resolve paths relative to Path(__file__), --repo, or Path.home() / environment variables.".to_string(),
            });
        }
    }
}

fn estimate_tokens(text: &str) -> usize {
    if text.is_empty() {
        return 0;
    }
    let mut ascii_cnt = 0usize;
    let mut non_ascii_cnt = 0usize;
    for ch in text.chars() {
        if (ch as u32) < 128 {
            ascii_cnt += 1;
        } else {
            non_ascii_cnt += 1;
        }
    }
    (ascii_cnt * 25 + non_ascii_cnt * 65 + 99) / 100
}

fn is_ref_char(b: u8) -> bool {
    b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'/' | b'-')
}

fn extract_leaf_refs(raw: &str) -> BTreeSet<String> {
    let mut refs = BTreeSet::new();
    for (_, line) in prose_lines_without_fences(raw) {
        let bytes = line.as_bytes();
        let n = bytes.len();
        let mut i = 0usize;
        while i < n {
            if bytes[i] == b'`' || bytes[i] == b'(' {
                let start = i + 1;
                let rest = &line[start..];
                if rest.starts_with("modules/") || rest.starts_with("principles/") {
                    let mut end = start;
                    while end < n && is_ref_char(bytes[end]) {
                        end += 1;
                    }
                    if end < n && (bytes[end] == b'`' || bytes[end] == b')') {
                        let cand = &line[start..end];
                        if cand.ends_with(".md")
                            && !cand.bytes().any(|c| matches!(c, b'*' | b'<' | b'>' | b'{' | b'}'))
                        {
                            refs.insert(cand.to_string());
                        }
                        i = end + 1;
                        continue;
                    }
                }
            }
            i += 1;
        }
    }
    refs
}

fn is_router_step_heading(line: &str) -> bool {
    let t = line.trim_start();
    let hashes = t.bytes().take_while(|&b| b == b'#').count();
    if hashes != 2 && hashes != 3 {
        return false;
    }
    let after = t[hashes..].trim_start();
    let bytes = after.as_bytes();
    if bytes.len() < 2 || bytes[0] != b'S' || !bytes[1].is_ascii_digit() {
        return false;
    }
    let mut end = 2;
    while end < bytes.len() && bytes[end].is_ascii_digit() {
        end += 1;
    }
    end == bytes.len() || !(bytes[end].is_ascii_alphanumeric() || bytes[end] == b'_')
}

fn extract_playbook_step_id(line: &str) -> Option<String> {
    if !line.starts_with("## ") {
        return None;
    }
    let after = line[3..].trim_start();
    let bytes = after.as_bytes();
    if bytes.len() < 2 || bytes[0] != b'S' || !bytes[1].is_ascii_digit() {
        return None;
    }
    let mut end = 2;
    while end < bytes.len() && bytes[end].is_ascii_digit() {
        end += 1;
    }
    if end == bytes.len() || !(bytes[end].is_ascii_alphanumeric() || bytes[end] == b'_') {
        Some(after[..end].to_string())
    } else {
        None
    }
}

// --- Zero-copy Python tokenizer for imports, stubs, security invariants, syntax sanity, fake tests ---

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum PyTokKind<'a> {
    Ident(&'a str),
    Str,
    Ellipsis,
    Punct(char),
    Newline,
}

#[derive(Clone, Copy, Debug)]
struct PyTok<'a> {
    kind: PyTokKind<'a>,
    line: usize,
    col: usize,
}

fn tokenize_python<'a>(raw: &'a str) -> Result<Vec<PyTok<'a>>, (usize, String)> {
    let bytes = raw.as_bytes();
    let n = bytes.len();
    let mut toks = Vec::with_capacity(n / 6 + 16);
    let mut i = 0usize;
    let mut line = 1usize;
    let mut col = 0usize;
    let mut bracket_stack: Vec<(char, usize)> = Vec::new();

    while i < n {
        let b = bytes[i];
        match b {
            b'#' => {
                while i < n && bytes[i] != b'\n' {
                    i += 1;
                }
            }
            b'\n' => {
                toks.push(PyTok { kind: PyTokKind::Newline, line, col });
                line += 1;
                col = 0;
                i += 1;
            }
            b' ' | b'\t' | b'\r' => {
                col += 1;
                i += 1;
            }
            b'\\' => {
                if i + 1 < n && bytes[i + 1] == b'\n' {
                    line += 1;
                    col = 0;
                    i += 2;
                } else if i + 2 < n && bytes[i + 1] == b'\r' && bytes[i + 2] == b'\n' {
                    line += 1;
                    col = 0;
                    i += 3;
                } else {
                    col += 1;
                    i += 1;
                }
            }
            b'"' | b'\'' => {
                let start_line = line;
                let start_col = col;
                let quote = b;
                let is_triple = i + 2 < n && bytes[i + 1] == quote && bytes[i + 2] == quote;
                let mut closed = false;
                if is_triple {
                    i += 3;
                    col += 3;
                    while i < n {
                        if bytes[i] == b'\\' && i + 1 < n {
                            if bytes[i + 1] == b'\n' {
                                line += 1;
                                col = 0;
                            } else {
                                col += 2;
                            }
                            i += 2;
                            continue;
                        }
                        if i + 2 < n && bytes[i] == quote && bytes[i + 1] == quote && bytes[i + 2] == quote {
                            i += 3;
                            col += 3;
                            closed = true;
                            break;
                        }
                        if bytes[i] == b'\n' {
                            line += 1;
                            col = 0;
                        } else {
                            col += 1;
                        }
                        i += 1;
                    }
                } else {
                    i += 1;
                    col += 1;
                    while i < n {
                        if bytes[i] == b'\\' && i + 1 < n {
                            if bytes[i + 1] == b'\n' {
                                line += 1;
                                col = 0;
                            } else {
                                col += 2;
                            }
                            i += 2;
                            continue;
                        }
                        if bytes[i] == quote {
                            i += 1;
                            col += 1;
                            closed = true;
                            break;
                        }
                        if bytes[i] == b'\n' {
                            break;
                        }
                        col += 1;
                        i += 1;
                    }
                }
                if !closed {
                    return Err((start_line, "unterminated string literal".to_string()));
                }
                toks.push(PyTok { kind: PyTokKind::Str, line: start_line, col: start_col });
            }
            b'.' if i + 2 < n && bytes[i + 1] == b'.' && bytes[i + 2] == b'.' => {
                toks.push(PyTok { kind: PyTokKind::Ellipsis, line, col });
                i += 3;
                col += 3;
            }
            b'(' | b'[' | b'{' => {
                let ch = b as char;
                bracket_stack.push((ch, line));
                toks.push(PyTok { kind: PyTokKind::Punct(ch), line, col });
                i += 1;
                col += 1;
            }
            b')' | b']' | b'}' => {
                let ch = b as char;
                let expected = match ch {
                    ')' => '(',
                    ']' => '[',
                    _ => '{',
                };
                match bracket_stack.pop() {
                    Some((open, _)) if open == expected => {}
                    _ => return Err((line, format!("unmatched '{}'", ch))),
                }
                toks.push(PyTok { kind: PyTokKind::Punct(ch), line, col });
                i += 1;
                col += 1;
            }
            b'.' | b',' | b'=' | b':' | b';' | b'*' => {
                toks.push(PyTok { kind: PyTokKind::Punct(b as char), line, col });
                i += 1;
                col += 1;
            }
            b'a'..=b'z' | b'A'..=b'Z' | b'_' | 0x80..=0xFF => {
                let start = i;
                let start_col = col;
                i += 1;
                col += 1;
                while i < n && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_' || bytes[i] >= 0x80) {
                    i += 1;
                    col += 1;
                }
                let ident = &raw[start..i];
                if i < n
                    && (bytes[i] == b'"' || bytes[i] == b'\'')
                    && ident.len() <= 2
                    && ident
                        .bytes()
                        .all(|x| matches!(x, b'r' | b'R' | b'f' | b'F' | b'b' | b'B' | b'u' | b'U'))
                {
                    continue;
                }
                toks.push(PyTok {
                    kind: PyTokKind::Ident(ident),
                    line,
                    col: start_col,
                });
            }
            _ => {
                i += 1;
                col += 1;
            }
        }
    }
    if let Some((open, open_line)) = bracket_stack.pop() {
        return Err((open_line, format!("'{}' was never closed", open)));
    }
    Ok(toks)
}

fn check_python_syntax_headers(toks: &[PyTok<'_>]) -> Result<(), (usize, String)> {
    // Catch classic compound statement missing-colon syntax errors (e.g., `if True print(1)`)
    let n = toks.len();
    let mut i = 0;
    let mut paren = 0usize;
    while i < n {
        let at_start = i == 0 || matches!(toks[i - 1].kind, PyTokKind::Newline | PyTokKind::Punct(';'));
        if at_start && paren == 0 {
            let mut kw_idx = i;
            if matches!(toks[kw_idx].kind, PyTokKind::Ident("async")) && kw_idx + 1 < n {
                kw_idx += 1;
            }
            if let PyTokKind::Ident(kw) = toks[kw_idx].kind {
                if matches!(kw, "def" | "class" | "if" | "elif" | "while" | "for" | "with" | "try" | "except") {
                    let kw_line = toks[kw_idx].line;
                    let mut j = kw_idx + 1;
                    let mut depth = 0usize;
                    let mut found_colon = false;
                    while j < n {
                        match toks[j].kind {
                            PyTokKind::Punct('(') | PyTokKind::Punct('[') | PyTokKind::Punct('{') => depth += 1,
                            PyTokKind::Punct(')') | PyTokKind::Punct(']') | PyTokKind::Punct('}') => {
                                depth = depth.saturating_sub(1);
                            }
                            PyTokKind::Punct(':') if depth == 0 => {
                                found_colon = true;
                                break;
                            }
                            PyTokKind::Newline if depth == 0 => break,
                            _ => {}
                        }
                        j += 1;
                    }
                    if !found_colon {
                        return Err((kw_line, format!("expected ':' in '{}' statement", kw)));
                    }
                    i = j + 1;
                    continue;
                }
            }
        }
        match toks[i].kind {
            PyTokKind::Punct('(') | PyTokKind::Punct('[') | PyTokKind::Punct('{') => paren += 1,
            PyTokKind::Punct(')') | PyTokKind::Punct(']') | PyTokKind::Punct('}') => {
                paren = paren.saturating_sub(1);
            }
            _ => {}
        }
        i += 1;
    }
    Ok(())
}

fn check_python_file(
    py_path: &Path,
    rel: &str,
    stdlib: &BTreeSet<&str>,
    local_mods: &BTreeSet<String>,
    findings: &mut Vec<Finding>,
) {
    let raw = match fs::read_to_string(py_path) {
        Ok(s) => s,
        Err(_) => return,
    };
    scan_home_paths(&raw, rel, findings);
    let toks = match tokenize_python(&raw) {
        Ok(t) => t,
        Err((ln, msg)) => {
            findings.push(Finding {
                code: "PYTHON_SYNTAX_ERROR",
                severity: "error",
                file: rel.to_string(),
                line: ln,
                message: format!("Python syntax error: {}", msg),
                fix: format!("Fix Python syntax in {}:{}.", rel, ln),
            });
            return;
        }
    };
    if let Err((ln, msg)) = check_python_syntax_headers(&toks) {
        findings.push(Finding {
            code: "PYTHON_SYNTAX_ERROR",
            severity: "error",
            file: rel.to_string(),
            line: ln,
            message: format!("Python syntax error: {}", msg),
            fix: format!("Fix Python syntax in {}:{}.", rel, ln),
        });
        return;
    }

    let n = toks.len();
    let mut i = 0;
    while i < n {
        let at_stmt = i == 0 || matches!(toks[i - 1].kind, PyTokKind::Newline | PyTokKind::Punct(';') | PyTokKind::Punct(':'));

        if at_stmt {
            match toks[i].kind {
                PyTokKind::Ident("raise") => {
                    if i + 1 < n && matches!(toks[i + 1].kind, PyTokKind::Ident("NotImplementedError")) {
                        findings.push(Finding {
                            code: "PLACEHOLDER_STUB",
                            severity: "error",
                            file: rel.to_string(),
                            line: toks[i].line,
                            message: "Unimplemented NotImplementedError stub left in gate/helper script.".to_string(),
                            fix: "Implement the deterministic check before shipping.".to_string(),
                        });
                    }
                }
                PyTokKind::Ident("import") => {
                    let ln = toks[i].line;
                    i += 1;
                    while i < n && !matches!(toks[i].kind, PyTokKind::Newline | PyTokKind::Punct(';')) {
                        if let PyTokKind::Ident(top) = toks[i].kind {
                            if top != "as" {
                                if !stdlib.contains(top) && !local_mods.contains(top) {
                                    findings.push(Finding {
                                        code: "NON_STDLIB_IMPORT",
                                        severity: "error",
                                        file: rel.to_string(),
                                        line: ln,
                                        message: format!("Third-party import '{}' violates zero-dependency Python 3.12+ stdlib contract.", top),
                                        fix: "Replace with Python standard library or move behind an explicit external runtime.".to_string(),
                                    });
                                }
                                i += 1;
                                while i < n && toks[i].kind == PyTokKind::Punct('.') {
                                    i += 2;
                                }
                                if i < n && matches!(toks[i].kind, PyTokKind::Ident("as")) {
                                    i += 2;
                                }
                                if i < n && toks[i].kind == PyTokKind::Punct(',') {
                                    i += 1;
                                }
                                continue;
                            }
                        }
                        i += 1;
                    }
                    continue;
                }
                PyTokKind::Ident("from") => {
                    let ln = toks[i].line;
                    i += 1;
                    if i < n && toks[i].kind != PyTokKind::Punct('.') {
                        if let PyTokKind::Ident(top) = toks[i].kind {
                            if !stdlib.contains(top) && !local_mods.contains(top) {
                                findings.push(Finding {
                                    code: "NON_STDLIB_IMPORT",
                                    severity: "error",
                                    file: rel.to_string(),
                                    line: ln,
                                    message: format!("Third-party import '{}' violates zero-dependency Python 3.12+ stdlib contract.", top),
                                    fix: "Replace with Python standard library or move behind an explicit external runtime.".to_string(),
                                });
                            }
                        }
                    }
                }
                _ => {}
            }
        }

        // Security invariant checks across all calls
        if let PyTokKind::Ident(id) = toks[i].kind {
            // Bare eval(...) or exec(...) (not preceded by '.' or 'def')
            let prev_is_dot_or_def = i > 0
                && (toks[i - 1].kind == PyTokKind::Punct('.')
                    || matches!(toks[i - 1].kind, PyTokKind::Ident("def")));
            if !prev_is_dot_or_def
                && (id == "eval" || id == "exec")
                && i + 1 < n
                && toks[i + 1].kind == PyTokKind::Punct('(')
            {
                findings.push(Finding {
                    code: "UNSAFE_EVAL_EXEC",
                    severity: "error",
                    file: rel.to_string(),
                    line: toks[i].line,
                    message: format!("Forbidden dynamic code execution `{}(...)` in plugin script.", id),
                    fix: "Replace dynamic eval/exec with explicit safe parsing (json.loads, ast.literal_eval, or dispatch table).".to_string(),
                });
            }

            // os.system(...) / os.popen(...)
            if id == "os"
                && i + 3 < n
                && toks[i + 1].kind == PyTokKind::Punct('.')
                && matches!(toks[i + 2].kind, PyTokKind::Ident("system") | PyTokKind::Ident("popen"))
                && toks[i + 3].kind == PyTokKind::Punct('(')
            {
                if let PyTokKind::Ident(m) = toks[i + 2].kind {
                    findings.push(Finding {
                        code: "SHELL_INJECTION_RISK",
                        severity: "error",
                        file: rel.to_string(),
                        line: toks[i].line,
                        message: format!("Forbidden shell call `os.{}(...)` risks command injection.", m),
                        fix: "Use subprocess.run([...], shell=False) with an explicit argument list.".to_string(),
                    });
                }
            }

            // *.run/Popen/call/check_call/check_output(..., shell=True)
            if i > 0
                && toks[i - 1].kind == PyTokKind::Punct('.')
                && SUBPROCESS_FUNCS.contains(&id)
                && i + 1 < n
                && toks[i + 1].kind == PyTokKind::Punct('(')
            {
                let call_line = toks[i].line;
                let mut j = i + 2;
                let mut depth = 1usize;
                while j < n && depth > 0 {
                    match toks[j].kind {
                        PyTokKind::Punct('(') | PyTokKind::Punct('[') | PyTokKind::Punct('{') => depth += 1,
                        PyTokKind::Punct(')') | PyTokKind::Punct(']') | PyTokKind::Punct('}') => depth -= 1,
                        PyTokKind::Ident("shell")
                            if depth == 1
                                && j + 2 < n
                                && toks[j + 1].kind == PyTokKind::Punct('=')
                                && matches!(toks[j + 2].kind, PyTokKind::Ident("True")) =>
                        {
                            findings.push(Finding {
                                code: "SHELL_INJECTION_RISK",
                                severity: "error",
                                file: rel.to_string(),
                                line: call_line,
                                message: format!("`{}(..., shell=True)` risks shell command injection.", id),
                                fix: "Pass an explicit argv list with shell=False.".to_string(),
                            });
                            break;
                        }
                        _ => {}
                    }
                    j += 1;
                }
            }
        }
        i += 1;
    }
}

fn check_fake_tests(repo: &Path, repo_can: &Path, canon_cache: &mut HashMap<PathBuf, PathBuf>, findings: &mut Vec<Finding>) {
    let tests_dir = repo.join("tests");
    if !tests_dir.is_dir() {
        return;
    }
    let mut files = Vec::new();
    if let Ok(rd) = fs::read_dir(&tests_dir) {
        for entry in rd.flatten() {
            let p = entry.path();
            if let Some(name) = p.file_name().and_then(|s| s.to_str()) {
                if p.is_file() && name.starts_with("test_") && name.ends_with(".py") {
                    files.push(p);
                }
            }
        }
    }
    files.sort();

    for tf in files {
        let rel = rel_posix_cached(&tf, repo_can, canon_cache);
        let raw = match fs::read_to_string(&tf) {
            Ok(s) => s,
            Err(_) => continue,
        };
        let toks = match tokenize_python(&raw) {
            Ok(t) => t,
            Err(_) => continue,
        };
        // Group tokens by line
        let mut lines_map: BTreeMap<usize, Vec<PyTok<'_>>> = BTreeMap::new();
        for tok in toks {
            if tok.kind != PyTokKind::Newline {
                lines_map.entry(tok.line).or_default().push(tok);
            }
        }
        let line_nums: Vec<usize> = lines_map.keys().copied().collect();
        for (idx_pos, &ln) in line_nums.iter().enumerate() {
            let ltoks = &lines_map[&ln];
            if ltoks.len() >= 2 && matches!(ltoks[0].kind, PyTokKind::Ident("def")) {
                if let PyTokKind::Ident(fname) = ltoks[1].kind {
                    if !fname.starts_with("test_") {
                        continue;
                    }
                    let def_col = ltoks[0].col;
                    // Collect body statements strictly more indented than def_col (or inline after ':')
                    let mut body_stmts: Vec<&[PyTok<'_>]> = Vec::new();
                    let mut k = idx_pos + 1;
                    let mut sig_closed = false;
                    // Locate closing ':' at paren depth 0 on the def line
                    let mut d = 0usize;
                    let mut inline_colon: Option<usize> = None;
                    for (ci, t) in ltoks.iter().enumerate() {
                        match t.kind {
                            PyTokKind::Punct('(') | PyTokKind::Punct('[') | PyTokKind::Punct('{') => d += 1,
                            PyTokKind::Punct(')') | PyTokKind::Punct(']') | PyTokKind::Punct('}') => d = d.saturating_sub(1),
                            PyTokKind::Punct(':') if d == 0 => {
                                inline_colon = Some(ci);
                                sig_closed = true;
                                break;
                            }
                            _ => {}
                        }
                    }
                    if let Some(ci) = inline_colon {
                        if ci + 1 < ltoks.len() {
                            let rest = &ltoks[ci + 1..];
                            if !(rest.len() == 1 && rest[0].kind == PyTokKind::Str) {
                                body_stmts.push(rest);
                            }
                        }
                    }
                    while !sig_closed && k < line_nums.len() {
                        let next_toks = &lines_map[&line_nums[k]];
                        if next_toks.iter().any(|t| t.kind == PyTokKind::Punct(':')) {
                            sig_closed = true;
                        }
                        k += 1;
                    }
                    if body_stmts.is_empty() {
                        while k < line_nums.len() {
                            let btoks = &lines_map[&line_nums[k]];
                            if btoks[0].col <= def_col {
                                break;
                            }
                            if !(btoks.len() == 1 && btoks[0].kind == PyTokKind::Str) {
                                body_stmts.push(btoks.as_slice());
                            }
                            k += 1;
                        }
                    }
                    let is_trivial = |st: &[PyTok<'_>]| -> bool {
                        if st.len() == 1 && matches!(st[0].kind, PyTokKind::Ident("pass")) {
                            return true;
                        }
                        if st.len() == 1 && st[0].kind == PyTokKind::Ellipsis {
                            return true;
                        }
                        if st.len() == 2
                            && matches!(st[0].kind, PyTokKind::Ident("assert"))
                            && matches!(st[1].kind, PyTokKind::Ident("True"))
                        {
                            return true;
                        }
                        if st.len() == 6
                            && matches!(st[0].kind, PyTokKind::Ident(_))
                            && st[1].kind == PyTokKind::Punct('.')
                            && matches!(st[2].kind, PyTokKind::Ident("assertTrue"))
                            && st[3].kind == PyTokKind::Punct('(')
                            && matches!(st[4].kind, PyTokKind::Ident("True"))
                            && st[5].kind == PyTokKind::Punct(')')
                        {
                            return true;
                        }
                        false
                    };
                    if body_stmts.is_empty() || body_stmts.iter().all(|s| is_trivial(s)) {
                        findings.push(Finding {
                            code: "FAKE_TEST",
                            severity: "error",
                            file: rel.clone(),
                            line: ln,
                            message: format!("Test '{}' does not exercise any real behavior (pass / assert True).", fname),
                            fix: "Replace with real clean-pass, mutation-fail, and error-path assertions.".to_string(),
                        });
                    }
                }
            }
        }
    }
}

fn collect_py_files_recursive(dir: &Path, out: &mut Vec<PathBuf>) {
    if let Ok(rd) = fs::read_dir(dir) {
        let mut entries: Vec<PathBuf> = rd.flatten().map(|e| e.path()).collect();
        entries.sort();
        for p in entries {
            if p.is_dir() {
                if p.file_name().and_then(|s| s.to_str()) != Some("__pycache__") {
                    collect_py_files_recursive(&p, out);
                }
            } else if p.is_file() && p.extension().and_then(|s| s.to_str()) == Some("py") {
                out.push(p);
            }
        }
    }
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
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--repo" if i + 1 < args.len() => {
                repo_arg = args[i + 1].clone();
                i += 2;
            }
            "--json" => {
                as_json = true;
                i += 1;
            }
            _ => i += 1,
        }
    }

    let repo = PathBuf::from(&repo_arg);
    let mut findings: Vec<Finding> = Vec::new();
    let mut error_mode = false;
    let mut plugins = 0usize;
    let mut markdown_files = 0usize;
    let mut router_bytes = 0usize;
    let mut router_lines = 0usize;
    let mut router_est_tokens = 0usize;
    let mut worst_path_est_tokens = 0usize;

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
        let mut canon_cache: HashMap<PathBuf, PathBuf> = HashMap::new();
        let repo_can = canonical_cached(&repo, &mut canon_cache);
        let sources = find_plugin_sources(&repo);
        plugins = sources.len();
        if sources.is_empty() {
            findings.push(Finding {
                code: "NO_PLUGIN_SOURCE",
                severity: "error",
                file: "source".to_string(),
                line: 0,
                message: "No source/<plugin>/plugin.json found in repository.".to_string(),
                fix: "Create source/<plugin>/plugin.json.".to_string(),
            });
        } else {
            let mut forbidden_hosts: BTreeSet<String> =
                DEFAULT_FORBIDDEN_HOSTS.iter().map(|s| s.to_string()).collect();
            let mut forbidden_tools: BTreeSet<String> =
                DEFAULT_FORBIDDEN_TOOLS.iter().map(|s| s.to_string()).collect();
            let mut valid_hook_modes: BTreeSet<String> =
                DEFAULT_HOOK_MODES.iter().map(|s| s.to_string()).collect();

            for hf in list_files_with_ext(&repo.join("hosts"), "json") {
                if let Ok(raw) = fs::read_to_string(&hf) {
                    if let Ok(JsonVal::Obj(map)) = JsonParser::new(&raw).parse() {
                        if let Some(JsonVal::Str(h)) = map.get("host") {
                            if !h.is_empty() {
                                forbidden_hosts.insert(h.clone());
                            }
                        }
                        if let Some(JsonVal::Obj(tmap)) = map.get("tools") {
                            for v in tmap.values() {
                                match v {
                                    JsonVal::Str(s) => {
                                        if !AMBIGUOUS_LOWERCASE_TOOLS.contains(&s.to_ascii_lowercase().as_str()) {
                                            forbidden_tools.insert(s.clone());
                                        }
                                    }
                                    JsonVal::Arr(arr) => {
                                        for item in arr {
                                            if let JsonVal::Str(s) = item {
                                                if !AMBIGUOUS_LOWERCASE_TOOLS.contains(&s.to_ascii_lowercase().as_str()) {
                                                    forbidden_tools.insert(s.clone());
                                                }
                                            }
                                        }
                                    }
                                    _ => {}
                                }
                            }
                        }
                        if let Some(JsonVal::Obj(hcfg)) = map.get("hooks") {
                            if let Some(JsonVal::Obj(evmap)) = hcfg.get("events") {
                                for k in evmap.keys() {
                                    valid_hook_modes.insert(k.clone());
                                }
                            }
                        }
                    }
                }
            }

            let mut hosts_vec: Vec<String> = forbidden_hosts.into_iter().map(|s| s.to_ascii_lowercase()).collect();
            hosts_vec.sort_by(|a, b| b.len().cmp(&a.len()).then_with(|| a.cmp(b)));
            hosts_vec.dedup();
            let mut models_vec: Vec<String> = DEFAULT_FORBIDDEN_MODELS.iter().map(|s| s.to_ascii_lowercase()).collect();
            models_vec.sort_by(|a, b| b.len().cmp(&a.len()).then_with(|| a.cmp(b)));
            models_vec.dedup();
            let mut tools_vec: Vec<String> = forbidden_tools.into_iter().collect();
            tools_vec.sort_by(|a, b| b.len().cmp(&a.len()).then_with(|| a.cmp(b)));
            let stdlib_set: BTreeSet<&str> = PY_STDLIB.iter().copied().collect();

            for plugin_dir in sources {
                let plugin_dir_name = plugin_dir
                    .file_name()
                    .and_then(|s| s.to_str())
                    .unwrap_or("")
                    .to_string();
                let meta_file = plugin_dir.join("plugin.json");
                let rel_meta = rel_posix_cached(&meta_file, &repo_can, &mut canon_cache);
                let meta_raw = fs::read_to_string(&meta_file).unwrap_or_default();
                let meta_map = match JsonParser::new(&meta_raw).parse() {
                    Ok(JsonVal::Obj(m)) => m,
                    Ok(_) => {
                        findings.push(Finding {
                            code: "INVALID_PLUGIN_JSON",
                            severity: "error",
                            file: rel_meta,
                            line: 1,
                            message: "plugin.json must be a JSON object.".to_string(),
                            fix: "Fix the JSON syntax in plugin.json.".to_string(),
                        });
                        continue;
                    }
                    Err((ln, msg)) => {
                        findings.push(Finding {
                            code: "INVALID_PLUGIN_JSON",
                            severity: "error",
                            file: rel_meta,
                            line: ln,
                            message: format!("Invalid JSON in plugin.json: {}", msg),
                            fix: "Fix the JSON syntax in plugin.json.".to_string(),
                        });
                        continue;
                    }
                };

                match meta_map.get("name") {
                    Some(JsonVal::Str(name)) if is_valid_plugin_name(name) => {
                        if RESERVED_PREFIXES.iter().any(|p| name.starts_with(p)) {
                            findings.push(Finding {
                                code: "RESERVED_PLUGIN_NAME",
                                severity: "error",
                                file: rel_meta.clone(),
                                line: 1,
                                message: format!("Plugin name '{}' uses a reserved host prefix.", name),
                                fix: "Choose a plugin name without reserved prefixes.".to_string(),
                            });
                        } else if name != &plugin_dir_name {
                            findings.push(Finding {
                                code: "PLUGIN_DIR_MISMATCH",
                                severity: "error",
                                file: rel_meta.clone(),
                                line: 1,
                                message: format!("plugin.json name '{}' does not match directory name '{}'.", name, plugin_dir_name),
                                fix: "Align source/<dir> name with plugin.json 'name'.".to_string(),
                            });
                        }
                    }
                    _ => {
                        findings.push(Finding {
                            code: "INVALID_PLUGIN_NAME",
                            severity: "error",
                            file: rel_meta.clone(),
                            line: 1,
                            message: "Plugin name must match ^[a-z0-9-]+$.".to_string(),
                            fix: "Rename plugin using lowercase ASCII letters, digits, and hyphens only.".to_string(),
                        });
                    }
                }

                if meta_map.contains_key("version") {
                    findings.push(Finding {
                        code: "HARDCODED_VERSION",
                        severity: "error",
                        file: rel_meta.clone(),
                        line: 1,
                        message: "source/<plugin>/plugin.json must not hardcode 'version'; VERSION at repo root is the single source.".to_string(),
                        fix: "Remove 'version' from source/<plugin>/plugin.json so build_wrappers.py injects VERSION.".to_string(),
                    });
                }

                match meta_map.get("description") {
                    Some(JsonVal::Str(d)) if !d.trim().is_empty() => {}
                    _ => {
                        findings.push(Finding {
                            code: "MISSING_DESCRIPTION",
                            severity: "error",
                            file: rel_meta.clone(),
                            line: 1,
                            message: "plugin.json requires a non-empty 'description'.".to_string(),
                            fix: "Add a concise description to plugin.json.".to_string(),
                        });
                    }
                }

                if let Some(JsonVal::Arr(arr)) = meta_map.get("hooks") {
                    if !arr.is_empty() {
                        for item in arr {
                            let valid = matches!(item, JsonVal::Str(s) if valid_hook_modes.contains(s));
                            if !valid {
                                findings.push(Finding {
                                    code: "UNKNOWN_HOOK_MODE",
                                    severity: "error",
                                    file: rel_meta.clone(),
                                    line: 1,
                                    message: "Declared hook mode is not supported by any host.".to_string(),
                                    fix: "Use valid hook mode names in plugin.json.".to_string(),
                                });
                            }
                        }
                        let hook_runner = plugin_dir.join("hooks").join("hook.py");
                        if !hook_runner.is_file() {
                            let rel_hr = rel_posix_cached(&hook_runner, &repo_can, &mut canon_cache);
                            findings.push(Finding {
                                code: "HOOK_RUNNER_MISSING",
                                severity: "error",
                                file: rel_hr.clone(),
                                line: 0,
                                message: "plugin.json declares hooks, but hooks/hook.py runner is missing.".to_string(),
                                fix: format!("Create {} handling the declared hook modes.", rel_hr),
                            });
                        }
                    }
                }

                let mut plugin_router_tokens = 0usize;
                let mut plugin_always_on_tokens = 0usize;
                let mut leaf_tokens: HashMap<String, usize> = HashMap::new();
                let mut playbook_entries: Vec<(String, usize, BTreeSet<String>)> = Vec::new();

                let always_on_file = plugin_dir.join("always-on.md");
                if always_on_file.is_file() {
                    markdown_files += 1;
                    let ao_raw = fs::read_to_string(&always_on_file).unwrap_or_default();
                    plugin_always_on_tokens = estimate_tokens(&ao_raw);
                    let rel_ao = rel_posix_cached(&always_on_file, &repo_can, &mut canon_cache);
                    if ao_raw.trim().is_empty() {
                        findings.push(Finding {
                            code: "EMPTY_ALWAYS_ON",
                            severity: "error",
                            file: rel_ao.clone(),
                            line: 1,
                            message: "always-on.md exists but is empty.".to_string(),
                            fix: "Write concise always-on rules or remove the empty always-on.md file.".to_string(),
                        });
                    } else {
                        scan_leakage(&ao_raw, &rel_ao, &hosts_vec, &models_vec, &tools_vec, &mut findings);
                    }
                    scan_home_paths(&ao_raw, &rel_ao, &mut findings);
                }

                // Skills
                let skills_dir = plugin_dir.join("skills");
                if skills_dir.is_dir() {
                    let mut skill_dirs: Vec<PathBuf> = fs::read_dir(&skills_dir)
                        .into_iter()
                        .flatten()
                        .flatten()
                        .map(|e| e.path())
                        .filter(|p| p.is_dir())
                        .collect();
                    skill_dirs.sort();
                    for sdir in skill_dirs {
                        let skill_md = sdir.join("SKILL.md");
                        if !skill_md.is_file() {
                            continue;
                        }
                        markdown_files += 1;
                        let raw = fs::read_to_string(&skill_md).unwrap_or_default();
                        let fm = parse_frontmatter(&raw);
                        let rel = rel_posix_cached(&skill_md, &repo_can, &mut canon_cache);
                        let sname = sdir.file_name().and_then(|s| s.to_str()).unwrap_or("");
                        if !fm.has_fm || fm.error.is_some() {
                            findings.push(Finding {
                                code: "INVALID_FRONTMATTER",
                                severity: "error",
                                file: rel.clone(),
                                line: 1,
                                message: fm.error.unwrap_or_else(|| "SKILL.md is missing YAML frontmatter.".to_string()),
                                fix: "Add `---` YAML frontmatter with `name` and `description`.".to_string(),
                            });
                        } else {
                            if fm.meta.get("name").map(|s| s.as_str()) != Some(sname) {
                                findings.push(Finding {
                                    code: "SKILL_NAME_MISMATCH",
                                    severity: "error",
                                    file: rel.clone(),
                                    line: 2,
                                    message: format!("Skill frontmatter name != directory '{}'.", sname),
                                    fix: "Set frontmatter `name` to match the skill directory name.".to_string(),
                                });
                            }
                            let desc = fm.meta.get("description").map(|s| s.as_str()).unwrap_or("");
                            if desc.is_empty() {
                                findings.push(Finding {
                                    code: "SKILL_MISSING_DESC",
                                    severity: "error",
                                    file: rel.clone(),
                                    line: 2,
                                    message: "SKILL.md frontmatter is missing `description`.".to_string(),
                                    fix: "Add a trigger-oriented description (<= 1024 chars).".to_string(),
                                });
                            } else if desc.chars().count() > 1024 {
                                findings.push(Finding {
                                    code: "SKILL_DESC_TOO_LONG",
                                    severity: "error",
                                    file: rel.clone(),
                                    line: 2,
                                    message: format!("SKILL.md description is {} chars (limit 1024).", desc.chars().count()),
                                    fix: "Shorten description to <= 1024 characters.".to_string(),
                                });
                            }
                        }
                        if sname == plugin_dir_name {
                            let sz = raw.len();
                            let nl = raw.lines().count();
                            let rtok = estimate_tokens(&raw);
                            plugin_router_tokens = rtok;
                            router_bytes = router_bytes.max(sz);
                            router_lines = router_lines.max(nl);
                            router_est_tokens = router_est_tokens.max(rtok);
                            if sz > 4096 || nl > 80 {
                                findings.push(Finding {
                                    code: "ROUTER_BUDGET_EXCEEDED",
                                    severity: "error",
                                    file: rel.clone(),
                                    line: 1,
                                    message: format!("Router SKILL.md exceeds budget ({}B/{}L > 4096B/80L).", sz, nl),
                                    fix: "Keep only the routing table and classification rules in the router; move procedures to playbooks.".to_string(),
                                });
                            }
                            for (ln, line) in prose_lines_without_fences(&raw) {
                                if is_router_step_heading(line) {
                                    findings.push(Finding {
                                        code: "ROUTER_HAS_PROCEDURE",
                                        severity: "error",
                                        file: rel.clone(),
                                        line: ln,
                                        message: "Router SKILL.md appears to contain procedural step headings (S1, S2...).".to_string(),
                                        fix: "Move multi-step procedures out of the router into playbooks/*.md.".to_string(),
                                    });
                                }
                            }
                        }
                        scan_leakage(&raw, &rel, &hosts_vec, &models_vec, &tools_vec, &mut findings);
                        scan_home_paths(&raw, &rel, &mut findings);
                    }
                }

                // Playbooks, modules, principles
                for &(folder, expected_kind, max_lines) in &[
                    ("playbooks", "playbook", 260usize),
                    ("modules", "module", 200usize),
                    ("principles", "principle", 120usize),
                ] {
                    for md_file in list_files_with_ext(&plugin_dir.join(folder), "md") {
                        markdown_files += 1;
                        let raw = fs::read_to_string(&md_file).unwrap_or_default();
                        let fm = parse_frontmatter(&raw);
                        let rel = rel_posix_cached(&md_file, &repo_can, &mut canon_cache);
                        if !fm.has_fm || fm.error.is_some() {
                            findings.push(Finding {
                                code: "INVALID_FRONTMATTER",
                                severity: "error",
                                file: rel.clone(),
                                line: 1,
                                message: fm.error.unwrap_or_else(|| format!("{} document is missing YAML frontmatter.", expected_kind)),
                                fix: format!("Add frontmatter with `name`, `kind: {}`, and `when`.", expected_kind),
                            });
                        } else {
                            for key in &["name", "kind", "when"] {
                                if fm.meta.get(*key).map(|s| s.is_empty()).unwrap_or(true) {
                                    findings.push(Finding {
                                        code: "MISSING_FRONTMATTER_KEY",
                                        severity: "error",
                                        file: rel.clone(),
                                        line: 2,
                                        message: format!("Missing required frontmatter key '{}'.", key),
                                        fix: format!("Add `{}: ...` to the YAML frontmatter.", key),
                                    });
                                }
                            }
                            if let Some(k) = fm.meta.get("kind") {
                                if !k.is_empty() && k != expected_kind {
                                    findings.push(Finding {
                                        code: "FRONTMATTER_KIND_MISMATCH",
                                        severity: "error",
                                        file: rel.clone(),
                                        line: 2,
                                        message: format!("Frontmatter kind '{}' does not match '{}'.", k, expected_kind),
                                        fix: format!("Set `kind: {}` in frontmatter.", expected_kind),
                                    });
                                }
                            }
                        }
                        let nl = raw.lines().count();
                        let dtok = estimate_tokens(&raw);
                        if folder == "modules" || folder == "principles" {
                            if let Some(fname) = md_file.file_name().and_then(|s| s.to_str()) {
                                leaf_tokens.insert(format!("{}/{}", folder, fname), dtok);
                            }
                        } else if folder == "playbooks" {
                            playbook_entries.push((rel.clone(), dtok, extract_leaf_refs(&raw)));
                        }
                        if nl > max_lines {
                            findings.push(Finding {
                                code: "DOC_BUDGET_EXCEEDED",
                                severity: "error",
                                file: rel.clone(),
                                line: 1,
                                message: format!("{} length {} lines exceeds budget ({}).", expected_kind, nl, max_lines),
                                fix: "Split repeated logic into modules/*.md or trim redundant prose.".to_string(),
                            });
                        }
                        if expected_kind == "playbook" {
                            let lines_list: Vec<&str> = raw.lines().map(|l| l.strip_suffix('\r').unwrap_or(l)).collect();
                            let mut step_bounds: Vec<(String, usize, usize)> = Vec::new();
                            for (idx_l, &line) in lines_list.iter().enumerate() {
                                if let Some(sid) = extract_playbook_step_id(line) {
                                    if let Some(last) = step_bounds.last_mut() {
                                        if last.2 == lines_list.len() {
                                            last.2 = idx_l;
                                        }
                                    }
                                    step_bounds.push((sid, idx_l, lines_list.len()));
                                } else if line.starts_with("## ") {
                                    if let Some(last) = step_bounds.last_mut() {
                                        if last.2 == lines_list.len() {
                                            last.2 = idx_l;
                                        }
                                    }
                                }
                            }
                            if step_bounds.is_empty() {
                                if !raw.contains("On failure") && !raw.contains("실패") {
                                    findings.push(Finding {
                                        code: "MISSING_FAILURE_PATH",
                                        severity: "error",
                                        file: rel.clone(),
                                        line: 1,
                                        message: "Playbook does not declare an explicit failure/rollback path (`On failure`).".to_string(),
                                        fix: "Add an `On failure` rollback rule to every step.".to_string(),
                                    });
                                }
                                if !raw.contains("Pass condition") && !raw.contains("통과 조건") {
                                    findings.push(Finding {
                                        code: "MISSING_PASS_CONDITION",
                                        severity: "error",
                                        file: rel.clone(),
                                        line: 1,
                                        message: "Playbook does not declare explicit step pass conditions.".to_string(),
                                        fix: "Add a `Pass condition` line to every step.".to_string(),
                                    });
                                }
                            } else {
                                for (sid, start_i, end_i) in step_bounds {
                                    let block = lines_list[start_i..end_i].join("\n");
                                    if !block.contains("Pass condition") && !block.contains("통과 조건") {
                                        findings.push(Finding {
                                            code: "STEP_MISSING_PASS_CONDITION",
                                            severity: "error",
                                            file: rel.clone(),
                                            line: start_i + 1,
                                            message: format!("Playbook step {} is missing an explicit `Pass condition`.", sid),
                                            fix: format!("Add `- Pass condition: ...` inside section {}.", sid),
                                        });
                                    }
                                    if !block.contains("On failure") && !block.contains("실패") {
                                        findings.push(Finding {
                                            code: "STEP_MISSING_FAILURE_PATH",
                                            severity: "error",
                                            file: rel.clone(),
                                            line: start_i + 1,
                                            message: format!("Playbook step {} is missing an explicit `On failure` rollback rule.", sid),
                                            fix: format!("Add `- On failure: ...` inside section {}.", sid),
                                        });
                                    }
                                }
                            }
                        }
                        scan_leakage(&raw, &rel, &hosts_vec, &models_vec, &tools_vec, &mut findings);
                        scan_home_paths(&raw, &rel, &mut findings);
                    }
                }

                // Schemas
                for sf in list_files_with_ext(&plugin_dir.join("schemas"), "json") {
                    let rel_s = rel_posix_cached(&sf, &repo_can, &mut canon_cache);
                    let sraw = fs::read_to_string(&sf).unwrap_or_default();
                    match JsonParser::new(&sraw).parse() {
                        Ok(JsonVal::Obj(smap)) => {
                            if !smap.contains_key("type") {
                                findings.push(Finding {
                                    code: "SCHEMA_MISSING_META",
                                    severity: "error",
                                    file: rel_s.clone(),
                                    line: 1,
                                    message: "Schema JSON must be an object declaring at least 'type'.".to_string(),
                                    fix: format!("Add top-level 'type' and '$schema' fields to {}.", rel_s),
                                });
                            }
                        }
                        Ok(_) => {
                            findings.push(Finding {
                                code: "SCHEMA_MISSING_META",
                                severity: "error",
                                file: rel_s.clone(),
                                line: 1,
                                message: "Schema JSON must be an object declaring at least 'type'.".to_string(),
                                fix: format!("Add top-level 'type' and '$schema' fields to {}.", rel_s),
                            });
                        }
                        Err((ln, msg)) => {
                            findings.push(Finding {
                                code: "INVALID_SCHEMA_JSON",
                                severity: "error",
                                file: rel_s.clone(),
                                line: ln,
                                message: format!("Invalid JSON in schema: {}", msg),
                                fix: format!("Fix JSON syntax in {}.", rel_s),
                            });
                        }
                    }
                }

                // Scripts and hooks Python checks
                let scripts_dir = plugin_dir.join("scripts");
                let hooks_dir = plugin_dir.join("hooks");
                let mut local_mods: BTreeSet<String> = BTreeSet::new();
                local_mods.insert("lib".to_string());
                let mut py_files = Vec::new();
                if scripts_dir.is_dir() {
                    for p in list_files_with_ext(&scripts_dir, "py") {
                        if let Some(stem) = p.file_stem().and_then(|s| s.to_str()) {
                            local_mods.insert(stem.to_string());
                        }
                    }
                    for p in list_files_with_ext(&scripts_dir.join("lib"), "py") {
                        if let Some(stem) = p.file_stem().and_then(|s| s.to_str()) {
                            local_mods.insert(stem.to_string());
                        }
                    }
                    collect_py_files_recursive(&scripts_dir, &mut py_files);
                }
                if hooks_dir.is_dir() {
                    for p in list_files_with_ext(&hooks_dir, "py") {
                        if let Some(stem) = p.file_stem().and_then(|s| s.to_str()) {
                            local_mods.insert(stem.to_string());
                        }
                    }
                    collect_py_files_recursive(&hooks_dir, &mut py_files);
                }
                for pyf in py_files {
                    let rel_p = rel_posix_cached(&pyf, &repo_can, &mut canon_cache);
                    check_python_file(&pyf, &rel_p, &stdlib_set, &local_mods, &mut findings);
                }

                // Subagents
                for ag in list_files_with_ext(&plugin_dir.join("agents"), "md") {
                    markdown_files += 1;
                    let raw_ag = fs::read_to_string(&ag).unwrap_or_default();
                    let fm_ag = parse_frontmatter(&raw_ag);
                    let rel_ag = rel_posix_cached(&ag, &repo_can, &mut canon_cache);
                    if !fm_ag.has_fm || fm_ag.error.is_some() {
                        findings.push(Finding {
                            code: "INVALID_FRONTMATTER",
                            severity: "error",
                            file: rel_ag.clone(),
                            line: 1,
                            message: fm_ag.error.unwrap_or_else(|| "Subagent definition missing YAML frontmatter.".to_string()),
                            fix: "Add YAML frontmatter with `name`, `description`, and `model: inherit`.".to_string(),
                        });
                    } else {
                        for key in &["name", "description"] {
                            if fm_ag.meta.get(*key).map(|s| s.is_empty()).unwrap_or(true) {
                                findings.push(Finding {
                                    code: "MISSING_FRONTMATTER_KEY",
                                    severity: "error",
                                    file: rel_ag.clone(),
                                    line: 2,
                                    message: format!("Subagent missing required frontmatter key '{}'.", key),
                                    fix: format!("Add `{}: ...` to {}.", key, rel_ag),
                                });
                            }
                        }
                        if fm_ag.meta.contains_key("tools") {
                            findings.push(Finding {
                                code: "AGENT_FORBIDDEN_TOOLS_KEY",
                                severity: "error",
                                file: rel_ag.clone(),
                                line: 2,
                                message: "Subagent frontmatter uses host-specific `tools:` key instead of portable `disallowedTools:`.".to_string(),
                                fix: "Replace `tools:` with `disallowedTools:` and restate read-only limits in body prose.".to_string(),
                            });
                        }
                        if let Some(m) = fm_ag.meta.get("model") {
                            if !m.is_empty() && !ALLOWED_AGENT_MODELS.contains(&m.as_str()) {
                                findings.push(Finding {
                                    code: "AGENT_INVALID_MODEL",
                                    severity: "error",
                                    file: rel_ag.clone(),
                                    line: 2,
                                    message: format!("Subagent model '{}' is not a portable alias.", m),
                                    fix: "Set `model: inherit` and let the caller select concrete models.".to_string(),
                                });
                            }
                        }
                    }
                    scan_leakage(&raw_ag, &rel_ag, &hosts_vec, &models_vec, &tools_vec, &mut findings);
                    scan_home_paths(&raw_ag, &rel_ag, &mut findings);
                }

                let base_tokens = plugin_router_tokens + plugin_always_on_tokens;
                let mut plugin_worst = base_tokens;
                for (pb_rel, pb_tok, refs) in playbook_entries {
                    let ref_sum: usize = refs.iter().map(|r| leaf_tokens.get(r).copied().unwrap_or(0)).sum();
                    let path_tok = base_tokens + pb_tok + ref_sum;
                    if path_tok > plugin_worst {
                        plugin_worst = path_tok;
                    }
                    if path_tok > 8000 {
                        findings.push(Finding {
                            code: "CONTEXT_BUDGET_EXCEEDED",
                            severity: "error",
                            file: pb_rel.clone(),
                            line: 1,
                            message: format!(
                                "Worst-case session load for {} is ~{} est tokens (limit 8000).",
                                pb_rel, path_tok
                            ),
                            fix: "Trim router, always-on rules, playbook, or referenced leaf docs to keep per-task context compact.".to_string(),
                        });
                    }
                }
                worst_path_est_tokens = worst_path_est_tokens.max(plugin_worst);
            }

            check_fake_tests(&repo, &repo_can, &mut canon_cache, &mut findings);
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
            "{{\"gate\":\"gate_core_hygiene\",\"status\":\"{}\",\"exit_code\":{},\"target\":\"{}\",\"duration_ms\":{:.2},\"metrics\":{{\"engine\":\"rust\",\"plugins\":{},\"markdown_files\":{},\"router_bytes\":{},\"router_lines\":{},\"router_est_tokens\":{},\"worst_path_est_tokens\":{}}},\"findings\":[{}]}}",
            status,
            exit_code,
            escape_json(&target_str),
            duration_ms,
            plugins,
            markdown_files,
            router_bytes,
            router_lines,
            router_est_tokens,
            worst_path_est_tokens,
            f_items.join(",")
        );
    } else {
        println!(
            "[gate_core_hygiene] {} (exit={}, {:.2}ms, findings={})",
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
