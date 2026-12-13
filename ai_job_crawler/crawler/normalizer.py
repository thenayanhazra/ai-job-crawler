"""Job posting normalisation: URL canonicalisation, HTML->text, salary, work-mode,
seniority, track, employer type, years, and content hash.

Imports only ``ai_job_crawler.models``, ``bs4``, and the Python standard library
to preserve the strictly acyclic module graph.
"""

from __future__ import annotations

import hashlib
import html
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from ai_job_crawler.models import (
    CareerTrack,
    EmployerType,
    NormalizedJob,
    RawJob,
    SeniorityLevel,
    WorkMode,
    utc_now,
)

# Tracking query parameters stripped during URL canonicalisation.
_TRACKING_PARAM_EXACT: frozenset[str] = frozenset(
    {
        "gh_src",
        "lever-source",
        "lever-origin",
        "lever-via",
        "ref",
        "ref_src",
        "referrer",
        "source",
        "src",
        "fbclid",
        "gclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "trk",
        "trkinfo",
        "igshid",
        "si",
        "share",
        "utm",
    }
)

_BLOCK_TAGS: frozenset[str] = frozenset(
    {
        "p",
        "div",
        "br",
        "li",
        "ul",
        "ol",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "tr",
        "section",
        "article",
        "header",
        "footer",
        "blockquote",
    }
)

_CURRENCY_SYMBOL_MAP: dict[str, str] = {
    "$": "USD",
    "US$": "USD",
    "USD": "USD",
    "£": "GBP",
    "GBP": "GBP",
    "€": "EUR",
    "EUR": "EUR",
    "CA$": "CAD",
    "C$": "CAD",
    "CAD": "CAD",
    "AU$": "AUD",
    "A$": "AUD",
    "AUD": "AUD",
    "₹": "INR",
    "INR": "INR",
    "RS": "INR",
    "RS.": "INR",
    "CHF": "CHF",
    "SGD": "SGD",
    "S$": "SGD",
}

# Matches currency-prefixed or suffixed salary numbers and ranges, including k/K and LPA/lac.
_SALARY_RANGE_RE = re.compile(
    r"(?P<curr1>US\$|CA\$|AU\$|C\$|A\$|S\$|USD|GBP|EUR|CAD|AUD|INR|CHF|SGD|Rs\.?|[$£€₹])?\s*"
    r"(?P<min>\d{1,3}(?:,\d{2,3})+|\d+(?:\.\d+)?)\s*(?P<min_k>[kK]|LPA|lpa|lakhs?|lacs?)?"
    r"(?:\s*(?:[-–—]|to)\s*"
    r"(?P<curr2>US\$|CA\$|AU\$|C\$|A\$|S\$|USD|GBP|EUR|CAD|AUD|INR|CHF|SGD|Rs\.?|[$£€₹])?\s*"
    r"(?P<max>\d{1,3}(?:,\d{2,3})+|\d+(?:\.\d+)?)\s*(?P<max_k>[kK]|LPA|lpa|lakhs?|lacs?)?)?"
    r"(?:\s*(?P<curr3>USD|GBP|EUR|CAD|AUD|INR|CHF|SGD|LPA|lpa))?"
    r"(?:\s*(?:/|per\s+)?(?P<period>yr|year|annually|annual|annum|p\.a\.|pa|mo|month|monthly|wk|week|weekly|day|daily|hr|hour|hourly))?",
    re.IGNORECASE,
)

_PERIOD_MULTIPLIER: dict[str, int] = {
    "yr": 1,
    "year": 1,
    "annually": 1,
    "annual": 1,
    "annum": 1,
    "p.a.": 1,
    "pa": 1,
    "mo": 12,
    "month": 12,
    "monthly": 12,
    "wk": 52,
    "week": 52,
    "weekly": 52,
    "day": 240,
    "daily": 240,
    "hr": 2080,
    "hour": 2080,
    "hourly": 2080,
}

_YEARS_RANGE_RE = re.compile(
    r"\b(?P<min>\d{1,2})\s*(?:[-–—]|to)\s*(?P<max>\d{1,2})\+?\s*years?\b"
    r"(?:\s+of\b)?(?:\s+[a-zA-Z/+&-]+){0,4}?\s*(?:experience|working|leading|in\b|building|security|engineering|architecture)?",
    re.IGNORECASE,
)
_YEARS_MIN_RE = re.compile(
    r"(?:(?:minimum(?:\s+of)?|at\s+least|over|more\s+than)\s+)?"
    r"\b(?P<min>\d{1,2})\s*\+?\s*years?\b\s*(?:of\s+)?(?:[a-zA-Z/+&-]+\s+){0,4}?"
    r"(?:experience|background|track\s+record|working|leading|hands-on)",
    re.IGNORECASE,
)
_YEARS_PLUS_RE = re.compile(r"\b(?P<min>\d{1,2})\+\s*years?\b", re.IGNORECASE)

_SENIORITY_RULES: tuple[tuple[SeniorityLevel, tuple[re.Pattern[str], ...]], ...] = (
    (
        SeniorityLevel.EXECUTIVE,
        (
            re.compile(
                r"\b(?:ciso|cto|cio|ceo|chief\s+\w+\s+officer|vp\b|vice\s+president|svp|evp|head\s+of)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    (
        SeniorityLevel.DIRECTOR,
        (re.compile(r"\b(?:senior\s+director|director|dir\.)\b", re.IGNORECASE),),
    ),
    (
        SeniorityLevel.MANAGER,
        (
            re.compile(
                r"\b(?:engineering\s+manager|security\s+manager|product\s+manager|group\s+manager|manager)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    (
        SeniorityLevel.PRINCIPAL,
        (re.compile(r"\b(?:principal|distinguished|fellow)\b", re.IGNORECASE),),
    ),
    (
        SeniorityLevel.STAFF,
        (re.compile(r"\b(?:senior\s+staff|staff)\b", re.IGNORECASE),),
    ),
    (
        SeniorityLevel.SENIOR,
        (re.compile(r"\b(?:senior|sr\.?|lead|architect)\b", re.IGNORECASE),),
    ),
    (
        SeniorityLevel.INTERN,
        (re.compile(r"\b(?:intern|internship|co-op|student)\b", re.IGNORECASE),),
    ),
    (
        SeniorityLevel.JUNIOR,
        (
            re.compile(
                r"\b(?:junior|jr\.?|entry[- ]level|associate|graduate|tier\s*1|l1)\b", re.IGNORECASE
            ),
        ),
    ),
    (
        SeniorityLevel.MID,
        (re.compile(r"\b(?:mid[- ]level|intermediate|ii|iii)\b", re.IGNORECASE),),
    ),
)

_HYBRID_TRACK_RE = re.compile(
    r"\b(?:player[- ]coach|hands[- ]on\s+leader|hands[- ]on\s+director|hands[- ]on\s+head|"
    r"technical\s+leader|architect\s*(?:&|and)\s*leader)\b",
    re.IGNORECASE,
)
_ADVISORY_TRACK_RE = re.compile(
    r"\b(?:advisory|advisor|vciso|virtual\s+ciso|field\s+ciso|fractional|consultant|consulting)\b",
    re.IGNORECASE,
)
_MGMT_TRACK_RE = re.compile(
    r"\b(?:director|vp\b|vice\s+president|head\s+of|ciso|cto|manager|people\s+management|"
    r"direct\s+reports|hire\s+and\s+mentor|manage\s+a\s+team)\b",
    re.IGNORECASE,
)
_IC_TRACK_RE = re.compile(
    r"\b(?:individual\s+contributor|staff\s+engineer|principal\s+engineer|principal\s+architect|"
    r"security\s+architect|software\s+engineer|security\s+engineer|researcher|research\s+scientist)\b",
    re.IGNORECASE,
)

_EMPLOYER_RULES: tuple[tuple[EmployerType, tuple[re.Pattern[str], ...]], ...] = (
    (
        EmployerType.MSSP,
        (
            re.compile(
                r"\b(?:mssp|managed\s+security\s+service|managed\s+soc|managed\s+detection)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    (
        EmployerType.AI_LAB,
        (
            re.compile(
                r"\b(?:anthropic|openai|deepmind|cohere|mistral|perplexity|hugging\s*face|"
                r"frontier\s+ai|foundation\s+models?|ai\s+research\s+lab|ai\s+safety\s+lab)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    (
        EmployerType.SECURITY_VENDOR,
        (
            re.compile(
                r"\b(?:cloudflare|crowdstrike|wiz\b|snyk|palo\s+alto\s+networks|sentinelone|"
                r"cybersecurity\s+platform|security\s+vendor|cloud\s+security\s+platform)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    (
        EmployerType.CONSULTANCY,
        (
            re.compile(
                r"\b(?:deloitte|pwc|kpmg|accenture|mckinsey|bain|bcg|ey\b|ernst\s*&\s*young|"
                r"big\s*4|management\s+consulting|security\s+consultancy|professional\s+services\s+firm)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    (
        EmployerType.GOVERNMENT,
        (
            re.compile(
                r"\b(?:federal\s+agency|public\s+sector|government\s+department|ministry\s+of|"
                r"defence\s+contractor|national\s+security\s+agency)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    (
        EmployerType.STARTUP,
        (
            re.compile(
                r"\b(?:seed[- ]stage|pre[- ]seed|series\s+[ab]\b|"
                r"early[- ]stage\s+startup|founding\s+engineer)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    (
        EmployerType.TECH_SAAS,
        (
            re.compile(
                r"\b(?:stripe|linear|vercel|datadog|snowflake|palantir|saas|b2b\s+saas|"
                r"developer\s+platform|cloud[- ]native\s+platform|api\s+platform)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    (
        EmployerType.ENTERPRISE,
        (
            re.compile(
                r"\b(?:fortune\s+500|ftse\s+100|global\s+bank|financial\s+institution|"
                r"multinational\s+enterprise|global\s+enterprise)\b",
                re.IGNORECASE,
            ),
        ),
    ),
)

_NON_REMOTE_RE = re.compile(
    r"\b(?:not\s+remote|no\s+remote|onsite\s+only|on-site\s+only|"
    r"in[- ]office\s+only|5\s+days\s+(?:in|on)[- ]?(?:office|site))\b",
    re.IGNORECASE,
)
_HYBRID_MODE_RE = re.compile(
    r"\b(?:hybrid|\d+\s+days?\s+(?:a\s+week\s+)?in[- ]?(?:the\s+)?office|"
    r"partial(?:ly)?\s+remote)\b",
    re.IGNORECASE,
)
_REMOTE_MODE_RE = re.compile(
    r"\b(?:fully\s+remote|100%\s+remote|remote[- ]first|"
    r"work\s+from\s+(?:home|anywhere)|distributed\s+team|remote)\b",
    re.IGNORECASE,
)
_ONSITE_MODE_RE = re.compile(
    r"\b(?:on[- ]site|onsite|in[- ]office|in[- ]person)\b",
    re.IGNORECASE,
)


def canonicalize_url(url: str) -> str:
    """Normalise URL scheme/host, stripping default ports, tracking params, and fragments.

    Rejects non-HTTP(S) schemes (such as ``javascript:`` or ``data:``) and malformed ports
    by returning an empty string.
    """
    raw = url.strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    scheme = (parts.scheme or "https").lower()
    if scheme not in {"http", "https"}:
        return ""
    host = (parts.hostname or "").lower()
    if not host:
        return ""
    try:
        port = parts.port
    except ValueError:
        return ""
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        netloc = f"{host}:{port}"
    else:
        netloc = host

    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    kept_params: list[tuple[str, str]] = []
    for k, v in parse_qsl(parts.query, keep_blank_values=False):
        kl = k.lower()
        if kl.startswith("utm_") or kl in _TRACKING_PARAM_EXACT:
            continue
        kept_params.append((k, v))
    kept_params.sort(key=lambda pair: (pair[0].lower(), pair[1]))
    query = urlencode(kept_params, doseq=True)

    return urlunsplit((scheme, netloc, path, query, ""))


def html_to_text(raw_html: str) -> str:
    """Convert HTML job descriptions to clean, structured plain text."""
    if not raw_html or not raw_html.strip():
        return ""
    unescaped = html.unescape(raw_html)
    if "<" not in unescaped or ">" not in unescaped:
        lines = [" ".join(line.split()) for line in unescaped.splitlines()]
        return "\n".join(line for line in lines if line)

    soup = BeautifulSoup(unescaped, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "template"]):
        tag.decompose()
    for tag in soup.find_all(_BLOCK_TAGS):
        tag.insert_before("\n")
        if tag.name == "li":
            tag.insert_before("- ")
        tag.insert_after("\n")

    raw_text = soup.get_text(separator=" ")
    cleaned_lines: list[str] = []
    for line in raw_text.splitlines():
        compact = " ".join(line.split())
        if compact:
            cleaned_lines.append(compact)
    return "\n".join(cleaned_lines)


def _normalise_currency_token(token: str | None) -> str | None:
    if not token:
        return None
    cleaned = token.strip().upper()
    if cleaned == "LPA":
        return "INR"
    return _CURRENCY_SYMBOL_MAP.get(cleaned) or _CURRENCY_SYMBOL_MAP.get(token.strip())


def _parse_numeric_amount(num_str: str, suffix: str | None, period: str | None) -> int | None:
    cleaned = num_str.replace(",", "").strip()
    try:
        value = float(cleaned)
    except ValueError:
        return None
    suf = (suffix or "").strip().lower()
    if suf == "k":
        value *= 1_000
    elif suf in {"lpa", "lakh", "lakhs", "lac", "lacs"}:
        value *= 100_000
    per = (period or "").strip().lower()
    if per in _PERIOD_MULTIPLIER:
        value *= _PERIOD_MULTIPLIER[per]
    return int(round(value))


def parse_salary(
    raw: str,
    *,
    salary_min: int | None = None,
    salary_max: int | None = None,
    currency: str | None = None,
) -> tuple[int | None, int | None, str | None]:
    """Parse or normalise salary range and currency into annualised integer bounds."""
    norm_curr = _normalise_currency_token(currency) or (
        currency.strip().upper() if currency and currency.strip() else None
    )

    if salary_min is not None or salary_max is not None:
        lo = salary_min
        hi = salary_max
        if lo is not None and hi is not None and lo > hi:
            lo, hi = hi, lo
        return lo, hi, norm_curr or "USD"

    if not raw or not raw.strip():
        return None, None, norm_curr

    best: tuple[int | None, int | None, str | None] = (None, None, norm_curr)
    for match in _SALARY_RANGE_RE.finditer(raw):
        c1 = _normalise_currency_token(match.group("curr1"))
        c2 = _normalise_currency_token(match.group("curr2"))
        c3 = _normalise_currency_token(match.group("curr3"))
        period = match.group("period")
        min_k = match.group("min_k")
        max_k = match.group("max_k")

        detected_curr = c1 or c2 or c3 or norm_curr
        # Require at least one strong salary cue (currency, k/LPA, or period).
        if not (detected_curr or min_k or max_k or period):
            continue

        effective_min_k = min_k or (
            max_k
            if match.group("max") and float(match.group("min").replace(",", "")) < 1000
            else None
        )
        lo = _parse_numeric_amount(match.group("min"), effective_min_k, period)
        hi = (
            _parse_numeric_amount(match.group("max"), max_k, period) if match.group("max") else None
        )

        if lo is None:
            continue

        # Sanity bounds: exclude small counts, plain years, or phone numbers.
        is_inr = detected_curr == "INR"
        min_plausible = 10_000
        max_plausible = 100_000_000 if is_inr else 5_000_000
        if lo < min_plausible or lo > max_plausible:
            continue
        if hi is not None and (hi < min_plausible or hi > max_plausible):
            hi = None
        if hi is not None and lo > hi:
            lo, hi = hi, lo

        best = (lo, hi, detected_curr or "USD")
        break

    return best


def infer_work_mode(
    work_mode: WorkMode,
    location: str,
    title: str,
    text: str,
    tags: list[str] | None = None,
) -> WorkMode:
    """Infer ``WorkMode`` from explicit field, title/location/tags, then description text."""
    if work_mode != WorkMode.UNKNOWN:
        return work_mode

    header = " ".join(filter(None, [title, location, " ".join(tags or [])]))
    for scope in (header, text):
        if not scope or not scope.strip():
            continue
        if _NON_REMOTE_RE.search(scope):
            return WorkMode.ONSITE
        if _HYBRID_MODE_RE.search(scope):
            return WorkMode.HYBRID
        if _REMOTE_MODE_RE.search(scope):
            return WorkMode.REMOTE
        if _ONSITE_MODE_RE.search(scope):
            return WorkMode.ONSITE
    return WorkMode.UNKNOWN


def infer_seniority(title: str, text: str = "") -> SeniorityLevel:
    """Infer role seniority from title first, falling back to description text."""
    for scope in (title, text):
        if not scope or not scope.strip():
            continue
        for level, patterns in _SENIORITY_RULES:
            if any(p.search(scope) for p in patterns):
                return level
    return SeniorityLevel.UNKNOWN


def infer_track(title: str, text: str = "") -> CareerTrack:
    """Infer career track (advisory, hybrid, management, ic) from title and body."""
    combined = f"{title}\n{text}".strip()
    if not combined:
        return CareerTrack.UNKNOWN
    if _HYBRID_TRACK_RE.search(combined):
        return CareerTrack.HYBRID
    if _ADVISORY_TRACK_RE.search(title):
        return CareerTrack.ADVISORY
    has_mgmt = bool(_MGMT_TRACK_RE.search(combined))
    has_ic = bool(_IC_TRACK_RE.search(combined))
    if has_mgmt and has_ic:
        return CareerTrack.HYBRID
    if _ADVISORY_TRACK_RE.search(combined) and not has_mgmt:
        return CareerTrack.ADVISORY
    if has_mgmt:
        return CareerTrack.MANAGEMENT
    if has_ic:
        return CareerTrack.IC
    return CareerTrack.UNKNOWN


def infer_employer_type(company: str, text: str = "") -> EmployerType:
    """Infer employer archetype from company name (weighted higher) and description text."""
    company_clean = company.strip()
    if not company_clean and not text.strip():
        return EmployerType.UNKNOWN
    scores: dict[EmployerType, int] = {}
    for emp_type, patterns in _EMPLOYER_RULES:
        c_hits = sum(2 for p in patterns if company_clean and p.search(company_clean))
        t_hits = sum(1 for p in patterns if text and p.search(text))
        total = c_hits + t_hits
        if total > 0:
            scores[emp_type] = total
    if not scores:
        return EmployerType.UNKNOWN
    best_score = max(scores.values())
    for emp_type, _ in _EMPLOYER_RULES:
        if scores.get(emp_type) == best_score:
            return emp_type
    return EmployerType.UNKNOWN


def extract_years_required(text: str) -> tuple[int | None, int | None]:
    """Extract required years of experience bounds ``(min_years, max_years)`` from JD text."""
    if not text or not text.strip():
        return None, None

    for match in _YEARS_RANGE_RE.finditer(text):
        lo = int(match.group("min"))
        hi = int(match.group("max"))
        if 0 <= lo <= hi <= 30:
            return lo, hi

    for pattern in (_YEARS_MIN_RE, _YEARS_PLUS_RE):
        match = pattern.search(text)
        if match:
            lo = int(match.group("min"))
            if 0 <= lo <= 30:
                return lo, None

    return None, None


def compute_content_hash(company: str, title: str, description_text: str) -> str:
    """Compute a deterministic SHA-256 content fingerprint for cross-source deduplication."""

    def _norm(value: str) -> str:
        lowered = value.lower()
        stripped = re.sub(r"[^a-z0-9]+", " ", lowered)
        return " ".join(stripped.split())

    snippet = _norm(description_text)[:2000]
    payload = f"{_norm(company)}|{_norm(title)}|{snippet}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class JobNormaliser:
    """Transforms ``RawJob`` adapter output into canonical ``NormalizedJob`` records."""

    def normalize(self, raw: RawJob) -> NormalizedJob:
        """Normalise a single ``RawJob`` into a ``NormalizedJob``."""
        canonical_url = canonicalize_url(raw.url)
        description_raw = raw.description_html or raw.description_text
        if raw.description_text and raw.description_text.strip():
            description_text = (
                html_to_text(raw.description_text)
                if "<" in raw.description_text and ">" in raw.description_text
                else html_to_text(raw.description_text)
            )
        elif raw.description_html:
            description_text = html_to_text(raw.description_html)
        else:
            description_text = ""

        company = " ".join(raw.company.split()).strip() or "Unknown Company"
        title = " ".join(raw.title.split()).strip() or "Untitled Role"
        location = " ".join(raw.location.split()).strip()
        department = " ".join(raw.department.split()).strip()

        salary_min, salary_max, salary_currency = parse_salary(
            raw.salary_raw or description_text,
            salary_min=raw.salary_min,
            salary_max=raw.salary_max,
            currency=raw.salary_currency,
        )
        # If salary_raw was absent, fall back to scanning description_text.
        if not raw.salary_raw and raw.salary_min is None and raw.salary_max is None:
            salary_min, salary_max, salary_currency = parse_salary(
                description_text,
                salary_min=None,
                salary_max=None,
                currency=raw.salary_currency,
            )

        tags = sorted({t.strip() for t in raw.tags if t and t.strip()})
        work_mode = infer_work_mode(raw.work_mode, location, title, description_text, tags)
        seniority = infer_seniority(title, description_text)
        track = infer_track(title, description_text)
        employer_type = infer_employer_type(company, description_text)
        min_years, max_years = extract_years_required(description_text)
        content_hash = compute_content_hash(company, title, description_text)
        now = utc_now()

        return NormalizedJob(
            canonical_url=canonical_url,
            content_hash=content_hash,
            source_name=raw.source_name.strip(),
            source_type=raw.source_type.strip().lower(),
            external_id=raw.external_id.strip()
            if raw.external_id and raw.external_id.strip()
            else None,
            company=company,
            title=title,
            location=location,
            department=department,
            work_mode=work_mode,
            inferred_seniority=seniority,
            inferred_track=track,
            inferred_employer_type=employer_type,
            min_years_required=min_years,
            max_years_required=max_years,
            salary_min=salary_min,
            salary_max=salary_max,
            salary_currency=salary_currency,
            description_raw=description_raw,
            description_text=description_text,
            tags=tags,
            posted_at=raw.posted_at,
            first_seen_at=now,
            last_seen_at=now,
            is_active=True,
        )


def normalize_job(raw: RawJob) -> NormalizedJob:
    """Convenience function to normalise a single ``RawJob``."""
    return JobNormaliser().normalize(raw)
