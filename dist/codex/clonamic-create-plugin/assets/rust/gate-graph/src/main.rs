use std::collections::{BTreeMap, BTreeSet};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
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

fn extract_shell_refs(line: &str, lineno: usize, hits: &mut Vec<RefHit>, seen: &mut BTreeSet<(String, usize)>) {
    for &(prefix, suffix) in &[("scripts/", ".py"), ("schemas/", ".json")] {
        let mut offset = 0;
        while let Some(pos) = line[offset..].find(prefix) {
            let start = offset + pos;
            let bytes = line.as_bytes();
            let valid_before = start == 0
                || !bytes[start - 1].is_ascii_alphanumeric()
                    && bytes[start - 1] != b'_';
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

        // Backtick references: `prefix/...`
        let bytes = line.as_bytes();
        let mut i = 0;
        while i < bytes.len() {
            if bytes[i] == b'`' {
                if let Some(rel_end) = line[i + 1..].find('`') {
                    let inner = &line[i + 1..i + 1 + rel_end];
                    if PREFIXES.iter().any(|p| inner.starts_with(p))
                        && inner.bytes().all(is_ref_char)
                    {
                        push_unique(&mut hits, &mut seen, inner, lineno);
                    }
                    i = i + 2 + rel_end;
                    continue;
                }
            }
            i += 1;
        }

        // Markdown link references: [...](prefix/...)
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

fn rel_posix(path: &Path, base: &Path) -> String {
    let p_abs = fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    let b_abs = fs::canonicalize(base).unwrap_or_else(|_| base.to_path_buf());
    let rel = p_abs.strip_prefix(&b_abs).unwrap_or(path);
    rel.to_string_lossy().replace('\\', "/")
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

fn canonical_or(p: &Path) -> PathBuf {
    fs::canonicalize(p).unwrap_or_else(|_| p.to_path_buf())
}

fn is_within_plugin(plugin_can: &Path, target_rel: &str, tp: &Path) -> bool {
    if Path::new(target_rel)
        .components()
        .any(|c| matches!(c, std::path::Component::ParentDir))
    {
        return false;
    }
    if tp.exists() {
        return canonical_or(tp).starts_with(plugin_can);
    }
    true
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

        for plugin_dir in sources {
            let plugin_can = canonical_or(&plugin_dir);
            let plugin_name = plugin_dir
                .file_name()
                .and_then(|s| s.to_str())
                .unwrap_or("")
                .to_string();
            let router = plugin_dir.join("skills").join(&plugin_name).join("SKILL.md");
            if !router.is_file() {
                findings.push(Finding {
                    code: "ROUTER_MISSING",
                    severity: "error",
                    file: rel_posix(&router, &repo),
                    line: 0,
                    message: format!("Router skill not found for plugin '{}'.", plugin_name),
                    fix: format!("Create {} with a routing table to playbooks/*.md.", rel_posix(&router, &repo)),
                });
                continue;
            }

            let router_raw = fs::read_to_string(&router).unwrap_or_default();
            let mut routed_playbooks: BTreeSet<PathBuf> = BTreeSet::new();

            for hit in extract_references(&router_raw) {
                refs_checked += 1;
                let tp = plugin_dir.join(&hit.target);
                if !is_within_plugin(&plugin_can, &hit.target, &tp) {
                    findings.push(Finding {
                        code: "PATH_ESCAPE",
                        severity: "error",
                        file: rel_posix(&router, &repo),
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
                        file: rel_posix(&router, &repo),
                        line: hit.line,
                        message: format!("Broken reference '{}' in router.", hit.target),
                        fix: format!("Create {} or fix the path in {}:{}.", rel_posix(&tp, &repo), rel_posix(&router, &repo), hit.line),
                    });
                    continue;
                }
                if hit.target.starts_with("playbooks/") && hit.target.ends_with(".md") {
                    routed_playbooks.insert(canonical_or(&tp));
                } else if hit.target.starts_with("modules/") || hit.target.starts_with("principles/") {
                    findings.push(Finding {
                        code: "ROUTER_BYPASS_PLAYBOOK",
                        severity: "error",
                        file: rel_posix(&router, &repo),
                        line: hit.line,
                        message: format!("Router references '{}' directly instead of routing through a playbook.", hit.target),
                        fix: "Move module/principle references into the relevant playbooks/*.md file.".to_string(),
                    });
                }
            }

            if routed_playbooks.is_empty() {
                findings.push(Finding {
                    code: "ROUTER_NO_PLAYBOOK",
                    severity: "error",
                    file: rel_posix(&router, &repo),
                    line: 1,
                    message: "Router does not reference any playbook under playbooks/*.md.".to_string(),
                    fix: "Add at least one concrete `playbooks/<name>.md` entry to the router table.".to_string(),
                });
            }

            let mut reachable: BTreeSet<PathBuf> = routed_playbooks.clone();
            let mut module_usage: BTreeMap<PathBuf, usize> = BTreeMap::new();

            for pb in list_files_with_ext(&plugin_dir.join("playbooks"), "md") {
                playbooks += 1;
                let pb_can = canonical_or(&pb);
                let pb_raw = fs::read_to_string(&pb).unwrap_or_default();
                if !routed_playbooks.contains(&pb_can) {
                    findings.push(Finding {
                        code: "ORPHAN_FILE",
                        severity: "error",
                        file: rel_posix(&pb, &repo),
                        line: 0,
                        message: "Playbook is not reachable from the router SKILL.md.".to_string(),
                        fix: format!("Add `playbooks/{}` to {} or remove the unused playbook.", pb.file_name().unwrap_or_default().to_string_lossy(), rel_posix(&router, &repo)),
                    });
                }

                let mut pb_mods_seen: BTreeSet<PathBuf> = BTreeSet::new();
                for hit in extract_references(&pb_raw) {
                    refs_checked += 1;
                    let tp = plugin_dir.join(&hit.target);
                    if !is_within_plugin(&plugin_can, &hit.target, &tp) {
                        findings.push(Finding {
                            code: "PATH_ESCAPE",
                            severity: "error",
                            file: rel_posix(&pb, &repo),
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
                            file: rel_posix(&pb, &repo),
                            line: hit.line,
                            message: format!("Broken reference '{}' in playbook.", hit.target),
                            fix: format!("Create {} or correct the reference.", rel_posix(&tp, &repo)),
                        });
                        continue;
                    }
                    if hit.target.starts_with("playbooks/") && hit.target.ends_with(".md") {
                        findings.push(Finding {
                            code: "PLAYBOOK_CHAIN",
                            severity: "error",
                            file: rel_posix(&pb, &repo),
                            line: hit.line,
                            message: format!("Playbook references another playbook '{}', violating shallow 1-hop depth.", hit.target),
                            fix: "Extract shared steps into modules/*.md or route sequentially via the router.".to_string(),
                        });
                        continue;
                    }
                    if routed_playbooks.contains(&pb_can) {
                        let tp_can = canonical_or(&tp);
                        reachable.insert(tp_can.clone());
                        if hit.target.starts_with("modules/") && hit.target.ends_with(".md") {
                            pb_mods_seen.insert(tp_can);
                        }
                    }
                }
                for mp in pb_mods_seen {
                    *module_usage.entry(mp).or_insert(0) += 1;
                }
            }

            for &(folder, is_mod) in &[("modules", true), ("principles", false)] {
                for md in list_files_with_ext(&plugin_dir.join(folder), "md") {
                    if is_mod { modules += 1; } else { principles += 1; }
                    let can = canonical_or(&md);
                    let fname = md.file_name().unwrap_or_default().to_string_lossy().to_string();
                    if !reachable.contains(&can) {
                        findings.push(Finding {
                            code: "ORPHAN_FILE",
                            severity: "error",
                            file: rel_posix(&md, &repo),
                            line: 0,
                            message: format!("{} file is not referenced by any routed playbook.", if is_mod { "Module" } else { "Principle" }),
                            fix: format!("Reference `{}/{}` from a routed playbook or delete the unused file.", folder, fname),
                        });
                    } else if is_mod && routed_playbooks.len() >= 2 && module_usage.get(&can).copied().unwrap_or(0) == 1 {
                        findings.push(Finding {
                            code: "SINGLE_USE_MODULE",
                            severity: "error",
                            file: rel_posix(&md, &repo),
                            line: 0,
                            message: format!("Module 'modules/{}' is referenced by only 1 routed playbook.", fname),
                            fix: "Inline single-playbook steps into that playbook per principles/split-by-trigger-and-reuse.md.".to_string(),
                        });
                    }
                    let raw_leaf = fs::read_to_string(&md).unwrap_or_default();
                    for hit in extract_references(&raw_leaf) {
                        refs_checked += 1;
                        let tp = plugin_dir.join(&hit.target);
                        if !is_within_plugin(&plugin_can, &hit.target, &tp) {
                            findings.push(Finding {
                                code: "PATH_ESCAPE",
                                severity: "error",
                                file: rel_posix(&md, &repo),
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
                                file: rel_posix(&md, &repo),
                                line: hit.line,
                                message: format!("Broken reference '{}' in leaf document.", hit.target),
                                fix: format!("Fix or remove the broken reference in {}:{}.", rel_posix(&md, &repo), hit.line),
                            });
                        } else if hit.target.ends_with(".md") {
                            findings.push(Finding {
                                code: "DEPTH_EXCEEDED",
                                severity: "error",
                                file: rel_posix(&md, &repo),
                                line: hit.line,
                                message: format!("Leaf document '{}/{}' references markdown '{}' (depth > 1).", folder, fname, hit.target),
                                fix: "Keep modules and principles self-contained; list every needed file directly in the playbook.".to_string(),
                            });
                        }
                    }
                }
            }

            for sf in list_files_with_ext(&plugin_dir.join("schemas"), "json") {
                schemas += 1;
                if !reachable.contains(&canonical_or(&sf)) {
                    let fname = sf.file_name().unwrap_or_default().to_string_lossy().to_string();
                    findings.push(Finding {
                        code: "ORPHAN_FILE",
                        severity: "error",
                        file: rel_posix(&sf, &repo),
                        line: 0,
                        message: "Schema file is not referenced by any routed playbook.".to_string(),
                        fix: format!("Reference `schemas/{}` from the playbook step that validates against it or remove it.", fname),
                    });
                }
            }

            for pyf in list_files_with_ext(&plugin_dir.join("scripts"), "py") {
                let fname = pyf.file_name().unwrap_or_default().to_string_lossy().to_string();
                if fname == "__init__.py" {
                    continue;
                }
                scripts += 1;
                if !reachable.contains(&canonical_or(&pyf)) {
                    findings.push(Finding {
                        code: "ORPHAN_FILE",
                        severity: "error",
                        file: rel_posix(&pyf, &repo),
                        line: 0,
                        message: "Gate/helper script is not invoked by any routed playbook.".to_string(),
                        fix: format!("Add `scripts/{}` to the relevant playbook gate step or delete it.", fname),
                    });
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
