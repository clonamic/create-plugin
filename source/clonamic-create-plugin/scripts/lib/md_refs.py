"""Markdown frontmatter and structured internal reference parser."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

INTERNAL_PREFIXES = ("playbooks/", "modules/", "principles/", "schemas/", "scripts/", "assets/")
BACKTICK_REF_RE = re.compile(
    r"`((?:playbooks|modules|principles|schemas|scripts|assets)/[A-Za-z0-9._/-]+)`"
)
MD_LINK_RE = re.compile(
    r"\[[^\]]+\]\(((?:playbooks|modules|principles|schemas|scripts|assets)/[A-Za-z0-9._/-]+)\)"
)
SHELL_SCRIPT_RE = re.compile(
    r"(?:<plugin-root>/|\./|\$\{[^}]+\}/)?(scripts/[A-Za-z0-9._/-]+\.py)\b"
)
SHELL_SCHEMA_RE = re.compile(
    r"(?:<plugin-root>/|\./)?(schemas/[A-Za-z0-9._/-]+\.json)\b"
)
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})\s*([A-Za-z0-9_-]*)\s*$")


@dataclass(frozen=True)
class FrontmatterResult:
    meta: dict[str, str]
    body: str
    body_start_line: int
    has_frontmatter: bool
    error: str | None = None


@dataclass(frozen=True)
class RefHit:
    target: str
    line: int
    source: str


def parse_frontmatter(raw: str) -> FrontmatterResult:
    normalized = raw.replace("\r\n", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return FrontmatterResult(meta={}, body=normalized, body_start_line=1, has_frontmatter=False)

    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return FrontmatterResult(
            meta={},
            body=normalized,
            body_start_line=1,
            has_frontmatter=True,
            error="unterminated YAML frontmatter block",
        )

    meta: dict[str, str] = {}
    for line in lines[1:end_idx]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        val = val.strip()
        if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
            val = val[1:-1]
        meta[key.strip()] = val

    body = "\n".join(lines[end_idx + 1 :])
    return FrontmatterResult(
        meta=meta,
        body=body,
        body_start_line=end_idx + 2,
        has_frontmatter=True,
    )


def _is_pattern_placeholder(ref: str) -> bool:
    return any(ch in ref for ch in ("*", "<", ">", "{", "}")) or ref.endswith("/")


def extract_references(raw: str) -> list[RefHit]:
    """Extract concrete internal plugin references with 1-indexed line numbers."""
    normalized = raw.replace("\r\n", "\n")
    lines = normalized.split("\n")
    hits: list[RefHit] = []
    seen: set[tuple[str, int]] = set()

    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_lang = ""

    for lineno, line in enumerate(lines, start=1):
        fence_match = FENCE_RE.match(line)
        if fence_match:
            marker, lang = fence_match.group(1), fence_match.group(2).lower()
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                fence_lang = lang
                continue
            if marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
                fence_char = ""
                fence_len = 0
                fence_lang = ""
                continue

        if in_fence:
            if fence_lang in ("bash", "sh", "zsh", "shell"):
                for rx, kind in ((SHELL_SCRIPT_RE, "shell-script"), (SHELL_SCHEMA_RE, "shell-schema")):
                    for m in rx.finditer(line):
                        ref = m.group(1)
                        if not _is_pattern_placeholder(ref) and (ref, lineno) not in seen:
                            seen.add((ref, lineno))
                            hits.append(RefHit(target=ref, line=lineno, source=kind))
            continue

        for rx, kind in ((BACKTICK_REF_RE, "backtick"), (MD_LINK_RE, "link")):
            for m in rx.finditer(line):
                ref = m.group(1)
                if not _is_pattern_placeholder(ref) and (ref, lineno) not in seen:
                    seen.add((ref, lineno))
                    hits.append(RefHit(target=ref, line=lineno, source=kind))

    return hits


def prose_lines_without_fences(raw: str) -> list[tuple[int, str]]:
    """Yield (1-indexed line number, line) excluding fenced code blocks."""
    normalized = raw.replace("\r\n", "\n")
    result: list[tuple[int, str]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for lineno, line in enumerate(normalized.split("\n"), start=1):
        fence_match = FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            if marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
                fence_char = ""
                fence_len = 0
                continue
        if not in_fence:
            result.append((lineno, line))
    return result


def line_count(path: Path) -> int:
    text = path.read_text(encoding="utf-8")
    return len(text.replace("\r\n", "\n").splitlines())
