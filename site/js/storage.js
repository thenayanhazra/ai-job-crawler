/**
 * Local browser storage (multi-profile, triage + timestamps, custom JDs, scoring weights,
 * dark-mode theme, last-visit freshness, session-scoped BYOK LLM) & file exporters.
 */

const PROFILE_KEY = "ai_job_crawler_profile_v1";
const PROFILES_STORE_KEY = "ai_job_crawler_profiles_v2";
const TRIAGE_KEY = "ai_job_crawler_triage_v1";
const WEIGHTS_KEY = "ai_job_crawler_weights_v2";
const CUSTOM_JDS_KEY = "ai_job_crawler_custom_jds_v2";
const THEME_KEY = "ai_job_crawler_theme_v2";
const LAST_VISIT_KEY = "ai_job_crawler_last_visit_v2";
const LLM_SESSION_KEY = "ai_job_crawler_llm_session_v1";

export const DEFAULT_WEIGHTS = {
  skills: 35,
  title: 20,
  domain: 15,
  similarity: 15,
  constraints: 15,
};

export function loadSavedProfile() {
  try {
    const raw = localStorage.getItem(PROFILE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function saveProfileLocal(profile) {
  try {
    localStorage.setItem(PROFILE_KEY, JSON.stringify(profile));
  } catch {
    // Ignore quota errors in restricted browsing modes
  }
}

export function loadSavedProfilesMap() {
  try {
    const raw = localStorage.getItem(PROFILES_STORE_KEY);
    const parsed = raw ? JSON.parse(raw) : null;
    if (parsed && typeof parsed === "object" && parsed.profiles) {
      return parsed;
    }
  } catch {
    // Ignore corrupted storage
  }
  return { activeId: "default", profiles: {} };
}

export function saveProfilesMap(store) {
  try {
    localStorage.setItem(PROFILES_STORE_KEY, JSON.stringify(store));
  } catch {
    // Ignore storage quota errors
  }
}

export function loadScoringWeights() {
  try {
    const raw = localStorage.getItem(WEIGHTS_KEY);
    return raw ? { ...DEFAULT_WEIGHTS, ...JSON.parse(raw) } : { ...DEFAULT_WEIGHTS };
  } catch {
    return { ...DEFAULT_WEIGHTS };
  }
}

export function saveScoringWeights(weights) {
  try {
    localStorage.setItem(WEIGHTS_KEY, JSON.stringify(weights));
  } catch {
    // Ignore storage errors
  }
}

export function loadCustomJobs() {
  try {
    const raw = localStorage.getItem(CUSTOM_JDS_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function saveCustomJobs(jobs) {
  try {
    localStorage.setItem(CUSTOM_JDS_KEY, JSON.stringify(jobs.slice(0, 50)));
  } catch {
    // Ignore storage quota errors
  }
}

export function loadThemePreference() {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === "dark" || saved === "light") return saved;
  } catch {
    // Ignore
  }
  if (typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: dark)").matches) {
    return "dark";
  }
  return "light";
}

export function saveThemePreference(theme) {
  try {
    localStorage.setItem(THEME_KEY, theme);
  } catch {
    // Ignore
  }
}

export function readAndAdvanceLastVisit() {
  let prev = null;
  try {
    prev = localStorage.getItem(LAST_VISIT_KEY);
    localStorage.setItem(LAST_VISIT_KEY, new Date().toISOString());
  } catch {
    // Ignore
  }
  return prev;
}

export function loadTriageMap() {
  try {
    const raw = localStorage.getItem(TRIAGE_KEY);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

export function saveTriageMap(map) {
  try {
    localStorage.setItem(TRIAGE_KEY, JSON.stringify(map));
  } catch {
    // Ignore storage quota errors
  }
}

export function loadLLMSettings() {
  try {
    const raw = sessionStorage.getItem(LLM_SESSION_KEY);
    return raw
      ? JSON.parse(raw)
      : { provider: "openai", model: "gpt-4.1-mini", apiKey: "", baseUrl: "" };
  } catch {
    return { provider: "openai", model: "gpt-4.1-mini", apiKey: "", baseUrl: "" };
  }
}

export function saveLLMSettings(settings) {
  try {
    sessionStorage.setItem(LLM_SESSION_KEY, JSON.stringify(settings));
  } catch {
    // Ignore storage errors
  }
}

export function escapeHtml(str) {
  return String(str ?? "").replace(/[&<>"']/g, (ch) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]
  );
}

export function downloadTextFile(filename, content, mimeType) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function isSafeHttpUrl(url) {
  return /^https?:\/\//i.test(String(url ?? "").trim());
}

export function buildCsvExport(items, triageMap) {
  const header = [
    "grade", "final_score", "status", "title", "company", "work_mode",
    "location", "salary_min", "salary_max", "salary_currency", "sources",
    "matched_skills", "missing_skills", "notes", "url",
  ];
  const csvCell = (val) => {
    let text = String(val ?? "");
    if (/^[=+\-@\t\r]/.test(text)) {
      text = `'${text}`;
    }
    return `"${text.replace(/"/g, '""')}"`;
  };
  const rows = [header.join(",")];
  for (const { job, fitment } of items) {
    const tr = triageMap[job.canonical_url] || { status: "new", notes: "" };
    rows.push(
      [
        fitment.grade,
        fitment.final_score.toFixed(1),
        tr.status,
        job.title,
        job.company,
        job.work_mode,
        job.location,
        job.salary_min ?? "",
        job.salary_max ?? "",
        job.salary_currency ?? "",
        (job.sources || [job.source_name]).join(";"),
        fitment.matched_skills.map((m) => m.skill).join(";"),
        fitment.missing_skills.join(";"),
        tr.notes,
        job.canonical_url,
      ]
        .map(csvCell)
        .join(",")
    );
  }
  return rows.join("\n");
}

export function buildProfileYaml(profile) {
  const q = (v) => JSON.stringify(String(v ?? ""));
  const listYaml = (items, indent = "  ") =>
    items?.length ? "\n" + items.map((x) => `${indent}- ${q(x)}`).join("\n") : " []";

  const skillsYaml = profile.skills?.length
    ? "\n" +
      profile.skills
        .map(
          (s) =>
            `  - name: ${q(typeof s === "string" ? s : s.name)}\n    proficiency: ${Number(typeof s === "string" ? 1 : (s.proficiency ?? 1)).toFixed(2)}\n    must_have: ${Boolean(typeof s === "object" && s.must_have)}`
        )
        .join("\n")
    : " []";

  const domainsYaml = profile.domains?.length
    ? "\n" +
      profile.domains
        .map((d) => {
          const kwBlock = listYaml(d.keywords || [], "      ");
          return (
            `  - name: ${q(d.name || "")}\n` +
            `    weight: ${Number(d.weight ?? 1.0).toFixed(2)}\n` +
            `    keywords:${kwBlock}`
          );
        })
        .join("\n")
    : " []";

  return [
    "# Exported from AI Job Crawler Web GUI",
    `name: ${q(profile.name || "Candidate")}`,
    `headline: ${q(profile.headline || "")}`,
    `summary: ${q(profile.summary || "")}`,
    `seniority: ${q(profile.seniority || "unknown")}`,
    `track: ${q(profile.track || "any")}`,
    `years_experience: ${profile.years_experience ?? "null"}`,
    `target_titles:${listYaml(profile.target_titles)}`,
    `excluded_titles:${listYaml(profile.excluded_titles)}`,
    `skills:${skillsYaml}`,
    `certifications:${listYaml(profile.certifications)}`,
    `domains:${domainsYaml}`,
    `preferred_employer_types:${listYaml(profile.preferred_employer_types)}`,
    `avoided_employer_types:${listYaml(profile.avoided_employer_types)}`,
    `preferred_work_modes:${listYaml(profile.preferred_work_modes)}`,
    `strict_remote: ${Boolean(profile.strict_remote)}`,
    `preferred_locations:${listYaml(profile.preferred_locations)}`,
    `min_salary: ${profile.min_salary ?? "null"}`,
    `salary_currency: ${q(profile.salary_currency || "USD")}`,
    `must_have_keywords:${listYaml(profile.must_have_keywords)}`,
    `soft_exclusions:${listYaml(profile.soft_exclusions)}`,
    `hard_dealbreakers:${listYaml(profile.hard_dealbreakers)}`,
    `excluded_companies:${listYaml(profile.excluded_companies)}`,
    "",
  ].join("\n");
}

export function buildStandaloneHtmlExport(items, profile, triageMap) {
  const rows = items
    .map(({ job, fitment }) => {
      const tr = triageMap[job.canonical_url] || { status: "new", notes: "" };
      const titleCell = isSafeHttpUrl(job.canonical_url)
        ? `<a href="${escapeHtml(job.canonical_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(job.title)}</a>`
        : `<span>${escapeHtml(job.title)}</span>`;
      return `<tr>
        <td><strong>${escapeHtml(fitment.grade)}</strong> (${fitment.final_score.toFixed(1)})</td>
        <td>${titleCell}</td>
        <td>${escapeHtml(job.company)}</td>
        <td>${escapeHtml(job.work_mode)} · ${escapeHtml(job.location || "Unspecified")}</td>
        <td>${escapeHtml(tr.status)}</td>
        <td>${escapeHtml(fitment.summary)}</td>
      </tr>`;
    })
    .join("");
  return `<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"/><title>AI Job Crawler Report</title>
  <style>body{font-family:system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#16181d}
  table{width:100%;border-collapse:collapse;font-size:14px}th,td{border-bottom:1px solid #e3e0d6;padding:10px;text-align:left;vertical-align:top}
  th{background:#f6f5f0}</style></head><body>
  <h1>AI Job Crawler — Fitment Report (${escapeHtml(profile.name || "Candidate")})</h1>
  <p>Exported ${new Date().toISOString().slice(0, 16).replace("T", " ")} UTC · ${items.length} roles</p>
  <table><thead><tr><th>Fit</th><th>Role</th><th>Company</th><th>Location</th><th>Status</th><th>Summary</th></tr></thead>
  <tbody>${rows}</tbody></table></body></html>`;
}

const PRESET_ALIASES = {
  ai_security: "ai_security",
  "ai-security": "ai_security",
  aisecurity: "ai_security",
  security: "ai_security",
  appsec: "ai_security",
  ml_engineer: "ml_engineer",
  "ml-engineer": "ml_engineer",
  ml: "ml_engineer",
  "ai-ml": "ml_engineer",
  ai_ml: "ml_engineer",
  cloud_devops: "cloud_devops",
  "cloud-devops": "cloud_devops",
  cloud: "cloud_devops",
  devops: "cloud_devops",
  sre: "cloud_devops",
};

const VALID_GRADES = new Set(["A", "B", "C", "D"]);
const VALID_WORK_MODES = new Set(["remote", "hybrid", "onsite"]);
const VALID_STATUSES = new Set(["new", "saved", "applied", "interviewing", "dismissed"]);
const VALID_SORTS = new Set(["score_desc", "newest", "score_asc", "company_asc"]);
const VALID_POSTED_DAYS = new Set([1, 7, 14, 30]);
const SAFE_SOURCE_RE = /^[a-zA-Z0-9_.-]{1,64}$/;
const CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]/g;

function cleanParamText(raw, maxLen = 120) {
  return String(raw ?? "")
    .replace(CONTROL_CHARS_RE, "")
    .trim()
    .slice(0, maxLen);
}

/**
 * Safely parse Discover filter overrides and optional sample preset from a URL query string.
 * Never throws on malformed query strings or invalid parameter values.
 */
export function parseUrlFilters(searchInput) {
  const result = {
    query: "",
    workMode: "",
    grade: "",
    domain: "",
    source: "",
    preset: "",
    postedDays: 0,
    status: "",
    salaryOnly: false,
    sortBy: "score_desc",
    hasParams: false,
  };

  if (searchInput == null) return result;

  let params;
  try {
    if (searchInput instanceof URLSearchParams) {
      params = searchInput;
    } else {
      const raw = String(searchInput).trim();
      if (!raw) return result;
      const queryPart = raw.startsWith("?") ? raw.slice(1) : raw;
      params = new URLSearchParams(queryPart);
    }
  } catch {
    return result;
  }

  const qVal = cleanParamText(params.get("q"), 120);
  if (qVal) {
    result.query = qVal;
    result.hasParams = true;
  }

  const remoteRaw = cleanParamText(params.get("remote"), 16).toLowerCase();
  const modeRaw = cleanParamText(params.get("mode") || params.get("work_mode"), 16).toLowerCase();
  if (remoteRaw === "true" || remoteRaw === "1" || remoteRaw === "yes") {
    result.workMode = "remote";
    result.hasParams = true;
  } else if (VALID_WORK_MODES.has(modeRaw)) {
    result.workMode = modeRaw;
    result.hasParams = true;
  }

  const gradeRaw = cleanParamText(params.get("grade"), 8).toUpperCase();
  if (VALID_GRADES.has(gradeRaw)) {
    result.grade = gradeRaw;
    result.hasParams = true;
  }

  const domainVal = cleanParamText(params.get("domain"), 100);
  if (domainVal) {
    result.domain = domainVal;
    result.hasParams = true;
  }

  const sourceRaw = cleanParamText(params.get("source"), 64);
  if (sourceRaw && SAFE_SOURCE_RE.test(sourceRaw)) {
    result.source = sourceRaw;
    result.hasParams = true;
  }

  const presetRaw = cleanParamText(params.get("preset"), 40).toLowerCase();
  if (presetRaw && Object.prototype.hasOwnProperty.call(PRESET_ALIASES, presetRaw)) {
    result.preset = PRESET_ALIASES[presetRaw];
    result.hasParams = true;
  }

  const postedRaw = Number(cleanParamText(params.get("posted") || params.get("posted_days"), 8));
  if (VALID_POSTED_DAYS.has(postedRaw)) {
    result.postedDays = postedRaw;
    result.hasParams = true;
  }

  const statusRaw = cleanParamText(params.get("status"), 20).toLowerCase();
  if (VALID_STATUSES.has(statusRaw)) {
    result.status = statusRaw;
    result.hasParams = true;
  }

  const salaryRaw = cleanParamText(params.get("salary_only") || params.get("salary"), 16).toLowerCase();
  if (salaryRaw === "true" || salaryRaw === "1") {
    result.salaryOnly = true;
    result.hasParams = true;
  }

  const sortRaw = cleanParamText(params.get("sort"), 24).toLowerCase();
  if (VALID_SORTS.has(sortRaw) && sortRaw !== "score_desc") {
    result.sortBy = sortRaw;
    result.hasParams = true;
  }

  return result;
}

/**
 * Serialize only non-default filter values into a clean query string (without leading '?').
 */
export function buildFilterQueryString(filters = {}, activePreset = "") {
  const params = new URLSearchParams();
  const q = cleanParamText(filters.query, 120);
  if (q) params.set("q", q);

  if (filters.workMode === "remote") {
    params.set("remote", "true");
  } else if (VALID_WORK_MODES.has(filters.workMode)) {
    params.set("mode", filters.workMode);
  }

  if (VALID_GRADES.has(String(filters.grade || "").toUpperCase())) {
    params.set("grade", String(filters.grade).toUpperCase());
  }

  const domain = cleanParamText(filters.domain, 100);
  if (domain) params.set("domain", domain);

  const source = cleanParamText(filters.source, 64);
  if (source && SAFE_SOURCE_RE.test(source)) params.set("source", source);

  const presetKey = cleanParamText(activePreset, 40).toLowerCase();
  if (presetKey && Object.prototype.hasOwnProperty.call(PRESET_ALIASES, presetKey)) {
    params.set("preset", PRESET_ALIASES[presetKey]);
  }

  if (VALID_POSTED_DAYS.has(Number(filters.postedDays))) {
    params.set("posted", String(Number(filters.postedDays)));
  }

  if (VALID_STATUSES.has(filters.status)) {
    params.set("status", filters.status);
  }

  if (filters.salaryOnly) {
    params.set("salary_only", "true");
  }

  if (VALID_SORTS.has(filters.sortBy) && filters.sortBy !== "score_desc") {
    params.set("sort", filters.sortBy);
  }

  return params.toString();
}

