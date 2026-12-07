"""Canonical skill, certification, role, seniority, track, and employer taxonomy.

Provides boundary-aware three-tier matching that handles symbol-bearing skills
(``c++``, ``c#``, ``.net``, ``ci/cd``, ``node.js``, ``next.js``) and prevents
false positives on short ambiguous tokens (``go``, ``c``, ``r``, ``ai``, ``tf``).
"""

from __future__ import annotations

import functools
import importlib.resources
import re
from pathlib import Path
from typing import Any

import yaml

from ai_job_crawler.models import CareerTrack, EmployerType, SeniorityLevel

# Ultra-ambiguous single-word tokens excluded from generic free-text loops and
# matched only via high-precision contextual matchers in Tier C.
_CONTEXTUAL_ONLY_TOKENS: frozenset[str] = frozenset({"go", "c", "r"})

# Tier C contextual regexes for Go, C, and R.
_GO_CONTEXT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?<![A-Za-z0-9_]-)Go(?![A-Za-z0-9_])(?!-[A-Za-z0-9_])"
    r"(?!\s+(?:to|live|beyond|forward|through|deep|from|further|fast|ahead|back|"
    r"into|over|out|up|down|with\s+us|get|on|for|at|in|by|all)\b)"
)

_C_EXPLICIT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:ANSI\s+C|Embedded\s+C|C99|C11|C17|C23|"
    r"C\s+programming|C\s+language|C\s*/\s*C\+\+|C,\s*C\+\+|C\s+and\s+C\+\+)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

_C_NEG_PREFIX_RE = re.compile(
    r"\b(?:Series|Section|Appendix|Grade|Option|Plan|Part|Vitamin|Schedule|Track|"
    r"Class|Type|Tier|Level|Category|Phase|Group|Band|Annex|Exhibit|Table|Figure|"
    r"Column|Item|Unit|Model)\s+C\b",
    re.IGNORECASE,
)

_C_LIST_RE = re.compile(
    r"(?:(?:Python|Rust|Java|Go|Assembly|Linux|Kernel|POSIX|Languages?|Skills?)"
    r"[^.\n]{0,40}[,:/\s(]|[,/]\s*)"
    r"C(?=[,;/)\s.]|$)(?![+#])(?!\s*-\s*(?:level|suite|corp))"
    r"|"
    r"(?<![A-Za-z0-9_\-])C(?=\s*(?:,|/|and)\s*(?:C\+\+|Rust|Python|Go|Java|Assembly|Linux)\b)"
)

_R_EXPLICIT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:RStudio|R\s+programming|R\s+language|R-lang|tidyverse|ggplot2|"
    r"R\s*/\s*Python|Python\s*/\s*R|Python,\s*R\b|Python\s+and\s+R\b|"
    r"R,\s*SQL\b|SQL,\s*R\b)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

_R_LIST_RE = re.compile(
    r"(?:(?:Python|SQL|SAS|Stata|MATLAB|Julia|Statistical|Statistics|Data\s+Science|"
    r"Shiny|Languages?|Skills?)[^.\n]{0,40}[,:/\s(])"
    r"R(?=[,;/)\s.]|$)(?!\s*&\s*D)(?!\.[A-Za-z])"
    r"|"
    r"(?<![A-Za-z0-9_\-&])R(?=\s*(?:,|/|and)\s*(?:Python|SQL|SAS|Stata|MATLAB|Julia|Scala)\b)"
)

_EMPLOYER_PRECEDENCE: tuple[EmployerType, ...] = (
    EmployerType.MSSP,
    EmployerType.AI_LAB,
    EmployerType.SECURITY_VENDOR,
    EmployerType.CONSULTANCY,
    EmployerType.GOVERNMENT,
    EmployerType.STARTUP,
    EmployerType.TECH_SAAS,
    EmployerType.ENTERPRISE,
)


def _compile_skill_pattern(token: str) -> re.Pattern[str]:
    """Compile a boundary-aware regex for Tier A (standard/symbol) or Tier B (short alpha)."""
    escaped = re.escape(token)
    if len(token) <= 2 and token.isalpha():
        # Tier B: guard against hyphenated/dotted identifiers (TF-IDF, utf-8, tf.keras, company.ai)
        pattern = (
            rf"(?<![A-Za-z0-9_])(?<![A-Za-z0-9_]\.)(?<![A-Za-z0-9_]-)"
            rf"{escaped}"
            rf"(?![A-Za-z0-9_+#])(?!\.[A-Za-z0-9_])(?!-[A-Za-z0-9_])"
        )
    else:
        # Tier A: alphanumeric exclusion handles symbols (+, #, ., /) reliably
        pattern = rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_+#])"
    return re.compile(pattern, re.IGNORECASE)


def _compile_cert_pattern(token: str) -> re.Pattern[str]:
    """Compile a boundary-aware regex for certification matching."""
    escaped = re.escape(token)
    pattern = rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_+#])"
    # Require uppercase match for short pure-alpha acronyms (e.g., CKA, PMP, CSM, CEH)
    # to avoid false positives in ordinary lowercase prose.
    if len(token) <= 5 and token.isalpha() and token.isupper():
        return re.compile(pattern)
    return re.compile(pattern, re.IGNORECASE)


@functools.lru_cache(maxsize=4)
def _load_taxonomy_yaml(path_str: str | None) -> dict[str, Any]:
    """Read and cache the raw taxonomy YAML dictionary."""
    if path_str is not None:
        raw_text = Path(path_str).read_text(encoding="utf-8")
    else:
        try:
            resource = importlib.resources.files("ai_job_crawler").joinpath(
                "data", "skill_taxonomy.yaml"
            )
            raw_text = resource.read_text(encoding="utf-8")
        except (FileNotFoundError, ModuleNotFoundError, TypeError):
            fallback = Path(__file__).resolve().parent.parent / "data" / "skill_taxonomy.yaml"
            raw_text = fallback.read_text(encoding="utf-8")
    data = yaml.safe_load(raw_text)
    if not isinstance(data, dict):
        raise ValueError("Skill taxonomy YAML must contain a top-level mapping.")
    return data


class SkillTaxonomy:
    """Boundary-aware skill, certification, role, seniority, track, and employer matcher."""

    def __init__(
        self,
        taxonomy_path: Path | None = None,
        custom_aliases: dict[str, str] | None = None,
    ) -> None:
        path_key = str(taxonomy_path.resolve()) if taxonomy_path is not None else None
        raw = _load_taxonomy_yaml(path_key)

        self._categories: dict[str, str] = {
            str(k).strip().lower(): str(v).strip()
            for k, v in (raw.get("categories") or {}).items()
        }

        # Skill maps
        self._skill_categories: dict[str, str] = {}
        self._alias_to_canonical: dict[str, str] = {}
        self._skill_patterns: dict[str, list[re.Pattern[str]]] = {}

        for canonical_raw, entry in (raw.get("skills") or {}).items():
            canonical = str(canonical_raw).strip().lower()
            if not canonical:
                continue
            entry_dict = entry if isinstance(entry, dict) else {}
            category = str(entry_dict.get("category", "other")).strip().lower()
            self._skill_categories[canonical] = category
            self._alias_to_canonical[canonical] = canonical

            patterns = self._skill_patterns.setdefault(canonical, [])
            if canonical not in _CONTEXTUAL_ONLY_TOKENS:
                patterns.append(_compile_skill_pattern(canonical))

            for alias_raw in entry_dict.get("aliases") or []:
                alias = str(alias_raw).strip().lower()
                if not alias:
                    continue
                self._alias_to_canonical[alias] = canonical
                if alias not in _CONTEXTUAL_ONLY_TOKENS:
                    patterns.append(_compile_skill_pattern(alias))

        # Certification maps (equivalencies enforced symmetrically)
        self._cert_alias_to_canonical: dict[str, str] = {}
        self._cert_equivalents: dict[str, set[str]] = {}
        self._cert_patterns: dict[str, list[re.Pattern[str]]] = {}

        raw_certs: dict[str, Any] = raw.get("certifications") or {}
        for canonical_raw, entry in raw_certs.items():
            canonical = str(canonical_raw).strip()
            if not canonical:
                continue
            self._cert_alias_to_canonical[canonical.lower()] = canonical
            self._cert_equivalents.setdefault(canonical, set())
            patterns = self._cert_patterns.setdefault(canonical, [])
            patterns.append(_compile_cert_pattern(canonical))

            entry_dict = entry if isinstance(entry, dict) else {}
            for alias_raw in entry_dict.get("aliases") or []:
                alias = str(alias_raw).strip()
                if not alias:
                    continue
                self._cert_alias_to_canonical[alias.lower()] = canonical
                patterns.append(_compile_cert_pattern(alias))

        # Second pass: wire symmetric equivalencies once all canonical cert names exist
        for canonical_raw, entry in raw_certs.items():
            canonical = str(canonical_raw).strip()
            entry_dict = entry if isinstance(entry, dict) else {}
            for eq_raw in entry_dict.get("equivalents") or []:
                eq_canon = self.normalize_certification(str(eq_raw))
                if eq_canon and eq_canon != canonical:
                    self._cert_equivalents.setdefault(canonical, set()).add(eq_canon)
                    self._cert_equivalents.setdefault(eq_canon, set()).add(canonical)

        # Role synonyms (bidirectional lookup groups)
        self._role_groups: list[list[str]] = []
        for canonical_role, synonyms in (raw.get("role_synonyms") or {}).items():
            group = [str(canonical_role).strip().lower()]
            for syn in synonyms or []:
                norm = str(syn).strip().lower()
                if norm and norm not in group:
                    group.append(norm)
            if group:
                self._role_groups.append(group)

        # Seniority keyword rules (ordered top-down)
        self._seniority_rules: list[tuple[SeniorityLevel, list[re.Pattern[str]]]] = []
        for rule in raw.get("seniority_keywords") or []:
            if not isinstance(rule, dict):
                continue
            level = SeniorityLevel(str(rule["level"]).strip().lower())
            compiled = [re.compile(str(pat), re.IGNORECASE) for pat in (rule.get("patterns") or [])]
            if compiled:
                self._seniority_rules.append((level, compiled))

        # Track keyword patterns
        self._track_patterns: dict[CareerTrack, list[re.Pattern[str]]] = {}
        for track_key, phrases in (raw.get("track_keywords") or {}).items():
            track = CareerTrack(str(track_key).strip().lower())
            self._track_patterns[track] = [
                _compile_skill_pattern(str(p).strip().lower())
                for p in (phrases or [])
                if str(p).strip()
            ]

        # Employer type keyword patterns
        self._employer_patterns: dict[EmployerType, list[re.Pattern[str]]] = {}
        for emp_key, phrases in (raw.get("employer_type_keywords") or {}).items():
            emp = EmployerType(str(emp_key).strip().lower())
            self._employer_patterns[emp] = [
                _compile_skill_pattern(str(p).strip().lower())
                for p in (phrases or [])
                if str(p).strip()
            ]

        if custom_aliases:
            self.add_aliases(custom_aliases)

    @classmethod
    def default(cls, custom_aliases: dict[str, str] | None = None) -> SkillTaxonomy:
        """Instantiate the default bundled taxonomy with optional custom aliases."""
        return cls(taxonomy_path=None, custom_aliases=custom_aliases)

    @classmethod
    def load_default(cls, custom_aliases: dict[str, str] | None = None) -> SkillTaxonomy:
        """Alias for :meth:`default`."""
        return cls.default(custom_aliases=custom_aliases)

    def add_aliases(self, custom_aliases: dict[str, str]) -> None:
        """Merge user-defined alias mappings, resolving chained targets cleanly."""
        for alias_raw, target_raw in custom_aliases.items():
            alias = alias_raw.strip().lower()
            target_input = target_raw.strip().lower()
            if not alias or not target_input:
                continue
            canonical = self.normalize(target_input)
            self._alias_to_canonical[canonical] = canonical
            self._alias_to_canonical[alias] = canonical

            patterns = self._skill_patterns.setdefault(canonical, [])
            if canonical not in _CONTEXTUAL_ONLY_TOKENS and not patterns:
                patterns.append(_compile_skill_pattern(canonical))
            if alias not in _CONTEXTUAL_ONLY_TOKENS:
                patterns.append(_compile_skill_pattern(alias))

    def normalize(self, skill: str) -> str:
        """Normalise a single skill name or alias to its canonical lowercase form."""
        cleaned = " ".join(skill.strip().lower().split())
        if not cleaned:
            return ""
        return self._alias_to_canonical.get(cleaned, cleaned)

    def normalize_skill(self, raw: str) -> str:
        """Alias for :meth:`normalize`."""
        return self.normalize(raw)

    def get_skill_category(self, canonical_skill: str) -> str | None:
        """Return the taxonomy category key for a skill, or ``None`` if uncategorised."""
        canonical = self.normalize(canonical_skill)
        return self._skill_categories.get(canonical)

    def get_category_display_name(self, category: str) -> str:
        """Return a human-readable category display name."""
        key = category.strip().lower()
        return self._categories.get(key, key.replace("_", " ").title())

    def normalize_certification(self, cert: str) -> str:
        """Normalise a certification name or alias to its canonical casing."""
        cleaned = " ".join(cert.strip().split())
        if not cleaned:
            return ""
        return self._cert_alias_to_canonical.get(cleaned.lower(), cleaned)

    def get_cert_equivalents(self, cert: str) -> set[str]:
        """Return the set of canonical certifications equivalent to ``cert``."""
        canonical = self.normalize_certification(cert)
        return set(self._cert_equivalents.get(canonical, set()))

    def are_certs_equivalent(self, cert_a: str, cert_b: str) -> bool:
        """Return ``True`` if two certifications are identical or symmetrically equivalent."""
        canon_a = self.normalize_certification(cert_a)
        canon_b = self.normalize_certification(cert_b)
        if not canon_a or not canon_b:
            return False
        if canon_a.lower() == canon_b.lower():
            return True
        return canon_b in self._cert_equivalents.get(canon_a, set())

    def _count_contextual_matches(self, text: str) -> dict[str, int]:
        """Run Tier C contextual matchers for ultra-ambiguous tokens (``go``, ``c``, ``r``)."""
        counts: dict[str, int] = {}

        go_hits = len(_GO_CONTEXT_RE.findall(text))
        if go_hits:
            counts["go"] = go_hits

        c_spans: set[tuple[int, int]] = set()
        for match in _C_EXPLICIT_RE.finditer(text):
            c_spans.add(match.span())
        cleaned_for_c = _C_NEG_PREFIX_RE.sub(lambda m: " " * len(m.group(0)), text)
        for match in _C_LIST_RE.finditer(cleaned_for_c):
            c_spans.add(match.span())
        if c_spans:
            counts["c"] = len(c_spans)

        r_spans: set[tuple[int, int]] = set()
        for match in _R_EXPLICIT_RE.finditer(text):
            r_spans.add(match.span())
        for match in _R_LIST_RE.finditer(text):
            r_spans.add(match.span())
        if r_spans:
            counts["r"] = len(r_spans)

        return counts

    def count_skill_mentions(self, text: str) -> dict[str, int]:
        """Count distinct boundary-aware mentions of each canonical skill in ``text``."""
        if not text or not text.strip():
            return {}

        counts: dict[str, int] = {}
        for canonical, patterns in self._skill_patterns.items():
            matched_spans: list[tuple[int, int]] = []
            for pattern in patterns:
                for match in pattern.finditer(text):
                    span = match.span()
                    if not any(
                        not (span[1] <= existing[0] or span[0] >= existing[1])
                        for existing in matched_spans
                    ):
                        matched_spans.append(span)
            if matched_spans:
                counts[canonical] = len(matched_spans)

        for canonical, extra_count in self._count_contextual_matches(text).items():
            if canonical in self._alias_to_canonical:
                counts[canonical] = counts.get(canonical, 0) + extra_count

        return dict(sorted(counts.items()))

    def extract_skills(self, text: str) -> list[str]:
        """Extract deduplicated canonical skills found in free text, sorted alphabetically."""
        if not text or not text.strip():
            return []

        found: set[str] = set()
        for canonical, patterns in self._skill_patterns.items():
            if any(pattern.search(text) for pattern in patterns):
                found.add(canonical)

        for canonical in self._count_contextual_matches(text):
            if canonical in self._alias_to_canonical:
                found.add(canonical)

        return sorted(found)

    def extract_certifications(self, text: str) -> list[str]:
        """Extract deduplicated canonical certifications found in free text, sorted."""
        if not text or not text.strip():
            return []

        found: set[str] = set()
        for canonical, patterns in self._cert_patterns.items():
            if any(pattern.search(text) for pattern in patterns):
                found.add(canonical)
        return sorted(found)

    def expand_title_synonyms(self, title: str) -> list[str]:
        """Return related canonical and synonym role titles matching ``title``."""
        norm = " ".join(title.strip().lower().split())
        if not norm:
            return []
        expanded: list[str] = [norm]
        for group in self._role_groups:
            if any(term in norm or norm in term for term in group):
                for term in group:
                    if term not in expanded:
                        expanded.append(term)
        return expanded

    def infer_seniority(self, title: str, text: str = "") -> SeniorityLevel:
        """Infer seniority level from title first, falling back to body text."""
        for candidate in (title, text):
            if not candidate or not candidate.strip():
                continue
            for level, patterns in self._seniority_rules:
                if any(pattern.search(candidate) for pattern in patterns):
                    return level
        return SeniorityLevel.UNKNOWN

    def infer_track(self, title: str, text: str = "") -> CareerTrack:
        """Infer career track (advisory, hybrid, management, ic) from title and text."""
        combined = f"{title}\n{text}".strip()
        if not combined:
            return CareerTrack.UNKNOWN

        def _hits(track: CareerTrack, target: str) -> int:
            return sum(1 for pat in self._track_patterns.get(track, []) if pat.search(target))

        # Check explicit hybrid/advisory markers first in title and body
        if _hits(CareerTrack.HYBRID, combined) > 0:
            return CareerTrack.HYBRID

        advisory_title = _hits(CareerTrack.ADVISORY, title)
        advisory_all = _hits(CareerTrack.ADVISORY, combined)
        mgmt_hits = _hits(CareerTrack.MANAGEMENT, combined)
        ic_hits = _hits(CareerTrack.IC, combined)

        if advisory_title > 0:
            return CareerTrack.ADVISORY
        if mgmt_hits > 0 and ic_hits > 0:
            return CareerTrack.HYBRID
        if advisory_all > 0 and mgmt_hits == 0:
            return CareerTrack.ADVISORY
        if mgmt_hits > 0:
            return CareerTrack.MANAGEMENT
        if ic_hits > 0:
            return CareerTrack.IC
        return CareerTrack.UNKNOWN

    def infer_employer_type(self, company: str, text: str = "") -> EmployerType:
        """Infer employer archetype using weighted keyword hits with domain precedence."""
        company_clean = company.strip()
        combined = f"{company_clean}\n{text}".strip()
        if not combined:
            return EmployerType.UNKNOWN

        scores: dict[EmployerType, int] = {}
        for emp_type in _EMPLOYER_PRECEDENCE:
            patterns = self._employer_patterns.get(emp_type, [])
            company_hits = (
                sum(2 for pat in patterns if pat.search(company_clean)) if company_clean else 0
            )
            body_hits = sum(1 for pat in patterns if pat.search(text)) if text else 0
            total = company_hits + body_hits
            if total > 0:
                scores[emp_type] = total

        if not scores:
            return EmployerType.UNKNOWN

        best_score = max(scores.values())
        for emp_type in _EMPLOYER_PRECEDENCE:
            if scores.get(emp_type) == best_score:
                return emp_type
        return EmployerType.UNKNOWN
