import { isLLMConfigured, runBrowserLLMReview } from "./llm.js";
import {
  buildTaxonomyMatcher,
  extractProfileFromResumeText,
  parseUploadedFile,
} from "./resume_parser.js";
import {
  buildTailoredResumeBrief,
  normalizeCustomJob,
  normalizeWeights,
  scoreCatalog,
} from "./scorer.js";
import {
  DEFAULT_WEIGHTS,
  buildCsvExport,
  buildFilterQueryString,
  buildProfileYaml,
  buildStandaloneHtmlExport,
  downloadTextFile,
  escapeHtml,
  loadCustomJobs,
  loadLLMSettings,
  loadSavedProfile,
  loadSavedProfilesMap,
  loadScoringWeights,
  loadThemePreference,
  loadTriageMap,
  parseUrlFilters,
  readAndAdvanceLastVisit,
  saveCustomJobs,
  saveLLMSettings,
  saveProfileLocal,
  saveProfilesMap,
  saveScoringWeights,
  saveThemePreference,
  saveTriageMap,
} from "./storage.js";

const PAGE_SIZE = 50;

const SAMPLE_PROFILES = {
  ai_security: {
    name: "Alex Morgan",
    headline: "Principal AI Security Architect & Security Leader",
    summary:
      "Hands-on security architect and leader specialising in AI & agent security, threat modelling, enterprise AI governance, Python, AWS, and Kubernetes.",
    raw_resume_text: "",
    target_titles: [
      "Principal AI Security Architect",
      "Head of AI Security",
      "Staff Security Architect",
      "Director of AI Security",
    ],
    excluded_titles: ["Junior Security Analyst", "SOC Analyst Tier 1", "Intern"],
    seniority: "principal",
    track: "hybrid",
    years_experience: 12,
    skills: [
      { name: "ai security", proficiency: 1.0, must_have: true },
      { name: "threat modelling", proficiency: 1.0, must_have: false },
      { name: "security architecture", proficiency: 1.0, must_have: false },
      { name: "ai governance", proficiency: 0.95, must_have: false },
      { name: "python", proficiency: 0.95, must_have: false },
      { name: "kubernetes", proficiency: 0.85, must_have: false },
      { name: "aws", proficiency: 0.85, must_have: false },
      { name: "terraform", proficiency: 0.85, must_have: false },
      { name: "application security", proficiency: 0.9, must_have: false },
    ],
    certifications: ["CISM", "CDPSE", "TOGAF"],
    domains: [
      {
        name: "AI & Agent Security",
        keywords: ["ai security", "llm", "prompt injection", "agent security", "ai governance", "mcp"],
        weight: 1.5,
      },
      {
        name: "Cloud & Security Architecture",
        keywords: ["security architecture", "threat modelling", "zero trust", "kubernetes", "aws"],
        weight: 1.1,
      },
    ],
    preferred_employer_types: ["ai_lab", "security_vendor", "tech_saas"],
    avoided_employer_types: ["mssp"],
    preferred_work_modes: ["remote", "hybrid"],
    strict_remote: false,
    preferred_locations: ["UK", "London", "Europe", "US", "Remote"],
    min_salary: 180000,
    salary_currency: "USD",
    must_have_keywords: [],
    soft_exclusions: ["24/7 on-call", "shift rotation"],
    hard_dealbreakers: ["top secret clearance", "active polygraph"],
    excluded_companies: ["NightShift MSSP"],
  },
  ml_engineer: {
    name: "Priya Nair",
    headline: "Staff AI & Distributed Systems Engineer",
    summary:
      "Staff backend and ML platform engineer building low-latency LLM inference, RAG pipelines, Python, Rust, PyTorch, and Kubernetes infrastructure.",
    raw_resume_text: "",
    target_titles: [
      "Staff AI Engineer",
      "Senior Machine Learning Engineer",
      "Principal Software Engineer",
      "Staff Backend Engineer",
    ],
    excluded_titles: ["Intern", "SOC Analyst Tier 1"],
    seniority: "staff",
    track: "ic",
    years_experience: 9,
    skills: [
      { name: "python", proficiency: 1.0, must_have: true },
      { name: "pytorch", proficiency: 0.95, must_have: false },
      { name: "llm", proficiency: 0.95, must_have: false },
      { name: "rust", proficiency: 0.85, must_have: false },
      { name: "kubernetes", proficiency: 0.9, must_have: false },
      { name: "docker", proficiency: 0.9, must_have: false },
      { name: "postgresql", proficiency: 0.85, must_have: false },
      { name: "aws", proficiency: 0.85, must_have: false },
      { name: "vllm", proficiency: 0.85, must_have: false },
    ],
    certifications: [],
    domains: [
      {
        name: "AI & Inference Platforms",
        keywords: ["llm", "inference", "pytorch", "rag", "agents", "distributed systems", "mlops"],
        weight: 1.5,
      },
    ],
    preferred_employer_types: ["ai_lab", "tech_saas", "startup"],
    avoided_employer_types: [],
    preferred_work_modes: ["remote", "hybrid"],
    strict_remote: false,
    preferred_locations: ["US", "UK", "Europe", "Remote"],
    min_salary: 170000,
    salary_currency: "USD",
    must_have_keywords: [],
    soft_exclusions: [],
    hard_dealbreakers: ["top secret clearance"],
    excluded_companies: [],
  },
  cloud_devops: {
    name: "Jordan Brooks",
    headline: "Senior Cloud Platform & SRE Lead",
    summary:
      "Platform engineering and cloud infrastructure lead specialising in AWS, GCP, Kubernetes, Terraform, CI/CD automation, observability, and Go/Python.",
    raw_resume_text: "",
    target_titles: [
      "Staff Platform Engineer",
      "Senior Cloud Infrastructure Engineer",
      "Site Reliability Engineer",
      "DevOps Lead",
    ],
    excluded_titles: ["Intern", "Junior"],
    seniority: "senior",
    track: "ic",
    years_experience: 8,
    skills: [
      { name: "kubernetes", proficiency: 1.0, must_have: true },
      { name: "terraform", proficiency: 1.0, must_have: false },
      { name: "aws", proficiency: 0.95, must_have: false },
      { name: "docker", proficiency: 0.95, must_have: false },
      { name: "ci/cd", proficiency: 0.9, must_have: false },
      { name: "python", proficiency: 0.85, must_have: false },
      { name: "go", proficiency: 0.85, must_have: false },
      { name: "linux", proficiency: 0.9, must_have: false },
    ],
    certifications: ["CKA"],
    domains: [
      {
        name: "Cloud & Platform Infrastructure",
        keywords: ["kubernetes", "terraform", "aws", "sre", "platform", "observability", "devops"],
        weight: 1.4,
      },
    ],
    preferred_employer_types: ["tech_saas", "ai_lab", "security_vendor"],
    avoided_employer_types: [],
    preferred_work_modes: ["remote"],
    strict_remote: false,
    preferred_locations: ["Remote", "US", "Europe", "UK"],
    min_salary: 150000,
    salary_currency: "USD",
    must_have_keywords: [],
    soft_exclusions: ["shift rotation"],
    hard_dealbreakers: ["top secret clearance"],
    excluded_companies: [],
  },
};

function initProfilesStore() {
  const store = loadSavedProfilesMap();
  const keys = Object.keys(store.profiles || {});
  if (!keys.length) {
    const initial = loadSavedProfile() || structuredClone(SAMPLE_PROFILES.ai_security);
    const seeded = {
      activeId: "default",
      profiles: {
        default: {
          label: initial.name ? `${initial.name} (Default)` : "Default Profile",
          profile: initial,
        },
      },
    };
    saveProfilesMap(seeded);
    return seeded;
  }
  if (!store.profiles[store.activeId]) {
    store.activeId = keys[0];
  }
  return store;
}

const initialStore = initProfilesStore();

const state = {
  taxonomy: null,
  catalog: { generated_at: "", total_jobs: 0, sources: {}, jobs: [] },
  profilesStore: initialStore,
  profile: structuredClone(initialStore.profiles[initialStore.activeId].profile),
  weights: loadScoringWeights(),
  customJobs: loadCustomJobs(),
  triage: loadTriageMap(),
  llmSettings: loadLLMSettings(),
  llmCache: {},
  theme: loadThemePreference(),
  previousVisitAt: readAndAdvanceLastVisit(),
  viewMode: "discover",
  visibleCount: PAGE_SIZE,
  scored: [],
  filtered: [],
  selectedUrl: null,
  activePreset: "",
  filters: {
    query: "",
    grade: "",
    workMode: "",
    domain: "",
    source: "",
    postedDays: 0,
    status: "",
    salaryOnly: false,
    newOnly: false,
    minScore: 0,
    includeDismissed: false,
    sortBy: "score_desc",
  },
};

const $ = (id) => document.getElementById(id);

async function copyTextToClipboard(text) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fallback below
    }
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return Boolean(ok);
  } catch {
    return false;
  }
}

function getShareableFilterUrl() {
  const qs = buildFilterQueryString(state.filters, state.activePreset);
  const base = `${window.location.origin}${window.location.pathname}`;
  return qs ? `${base}?${qs}` : base;
}

function syncUrlFromFilters() {
  if (typeof window === "undefined" || !window.history?.replaceState) return;
  try {
    const qs = buildFilterQueryString(state.filters, state.activePreset);
    const nextPath = qs ? `${window.location.pathname}?${qs}` : window.location.pathname;
    const currentPath = `${window.location.pathname}${window.location.search}`;
    if (nextPath !== currentPath) {
      window.history.replaceState(null, "", nextPath);
    }
  } catch {
    // Ignore history API restrictions in opaque origins
  }
}

function syncFilterInputsFromState() {
  const f = state.filters;
  $("searchInput").value = f.query || "";
  $("filterGrade").value = f.grade || "";
  $("filterMode").value = f.workMode || "";
  $("filterPosted").value = f.postedDays ? String(f.postedDays) : "";
  $("filterStatus").value = f.status || "";
  $("filterSalaryOnly").checked = Boolean(f.salaryOnly);
  $("filterNewOnly").checked = Boolean(f.newOnly);
  $("includeDismissed").checked = Boolean(f.includeDismissed);
  $("sortSelect").value = f.sortBy || "score_desc";

  const srcEl = $("filterSource");
  if (f.source) {
    const hasOpt = Array.from(srcEl.options).some((opt) => opt.value === f.source);
    if (!hasOpt) {
      const opt = document.createElement("option");
      opt.value = f.source;
      opt.textContent = f.source;
      srcEl.appendChild(opt);
    }
    srcEl.value = f.source;
  } else {
    srcEl.value = "";
  }

  const domainChip = $("activeDomainChip");
  if (domainChip) {
    if (f.domain) {
      domainChip.hidden = false;
      domainChip.innerHTML = `<span>Domain filter: <strong>${escapeHtml(f.domain)}</strong></span><button type="button" id="clearDomainFilterBtn" aria-label="Clear domain filter">×</button>`;
      $("clearDomainFilterBtn")?.addEventListener("click", () => {
        state.filters.domain = "";
        syncFilterInputsFromState();
        applyFiltersAndRender({ resetPagination: true });
      });
    } else {
      domainChip.hidden = true;
      domainChip.innerHTML = "";
    }
  }

  const hasActiveFilters = Boolean(
    f.query ||
      f.grade ||
      f.workMode ||
      f.domain ||
      f.source ||
      f.postedDays > 0 ||
      f.status ||
      f.salaryOnly ||
      f.newOnly ||
      f.includeDismissed ||
      f.sortBy !== "score_desc"
  );
  const resetBtn = $("resetFiltersBtn");
  if (resetBtn) resetBtn.hidden = !hasActiveFilters;
}

function hydrateFiltersFromUrl() {
  const parsed = parseUrlFilters(window.location.search);
  if (!parsed.hasParams) return;

  if (parsed.preset && SAMPLE_PROFILES[parsed.preset]) {
    state.profile = structuredClone(SAMPLE_PROFILES[parsed.preset]);
    state.activePreset = parsed.preset;
    showParseStatus(
      `Loaded preset from link: ${state.profile.name} (${state.profile.headline}).`,
      "ok"
    );
  }
  if (parsed.query) state.filters.query = parsed.query;
  if (parsed.workMode) state.filters.workMode = parsed.workMode;
  if (parsed.grade) state.filters.grade = parsed.grade;
  if (parsed.domain) state.filters.domain = parsed.domain;
  if (parsed.source) state.filters.source = parsed.source;
  if (parsed.postedDays) state.filters.postedDays = parsed.postedDays;
  if (parsed.status) state.filters.status = parsed.status;
  if (parsed.salaryOnly) state.filters.salaryOnly = true;
  if (parsed.sortBy) state.filters.sortBy = parsed.sortBy;
}

function getTriage(url) {
  return state.triage[url] || { status: "new", notes: "", updatedAt: null };
}

function setTriage(url, patch) {
  const prev = getTriage(url);
  state.triage[url] = { ...prev, ...patch, updatedAt: new Date().toISOString() };
  saveTriageMap(state.triage);
}

function showParseStatus(message, kind = "ok") {
  const el = $("parseStatus");
  el.textContent = message;
  el.className = `parse-status visible ${kind}`;
}

function applyTheme(theme) {
  const resolved = theme === "dark" ? "dark" : "light";
  state.theme = resolved;
  document.documentElement.setAttribute("data-theme", resolved);
  saveThemePreference(resolved);
  const btn = $("themeToggleBtn");
  if (btn) {
    btn.textContent = resolved === "dark" ? "☀ Light" : "☾ Dark";
    btn.setAttribute("aria-pressed", String(resolved === "dark"));
  }
}

function getJobTimestamp(job) {
  const raw = job.posted_at || job.last_seen_at || "";
  if (!raw) return 0;
  const ts = Date.parse(raw);
  return Number.isNaN(ts) ? 0 : ts;
}

function isNewSinceLastVisit(job) {
  if (job.is_custom) return true;
  if (!state.previousVisitAt) return false;
  const prevMs = Date.parse(state.previousVisitAt);
  const jobMs = getJobTimestamp(job);
  if (Number.isNaN(prevMs) || !jobMs) return false;
  return jobMs > prevMs;
}

function formatRelativeDate(isoStr) {
  if (!isoStr) return "";
  const ms = Date.parse(isoStr);
  if (Number.isNaN(ms)) return "";
  const diffHours = Math.max(0, (Date.now() - ms) / 3600000);
  if (diffHours < 1) return "just now";
  if (diffHours < 24) return `${Math.round(diffHours)}h ago`;
  const days = Math.round(diffHours / 24);
  if (days < 30) return `${days}d ago`;
  return new Date(ms).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function renderProfileSwitcher() {
  const sel = $("profileSelect");
  const entries = Object.entries(state.profilesStore.profiles);
  sel.innerHTML = entries
    .map(
      ([id, item]) =>
        `<option value="${escapeHtml(id)}" ${id === state.profilesStore.activeId ? "selected" : ""}>${escapeHtml(item.label)}</option>`
    )
    .join("");
  const delBtn = $("deleteProfileBtn");
  if (delBtn) {
    delBtn.disabled = entries.length <= 1;
    delBtn.style.opacity = entries.length <= 1 ? "0.45" : "1";
  }
}

function syncWeightsFormFromState() {
  const norm = normalizeWeights(state.weights);
  const map = [
    ["weightSkills", "weightSkillsPct", "skills"],
    ["weightTitle", "weightTitlePct", "title"],
    ["weightDomain", "weightDomainPct", "domain"],
    ["weightSimilarity", "weightSimilarityPct", "similarity"],
    ["weightConstraints", "weightConstraintsPct", "constraints"],
  ];
  for (const [sliderId, pctId, key] of map) {
    $(sliderId).value = String(state.weights[key] ?? DEFAULT_WEIGHTS[key]);
    $(pctId).textContent = `${Math.round(norm[key] * 100)}%`;
  }
}

function renderTagList(containerId, items, onRemove, { isSkill = false, onToggleMustHave = null } = {}) {
  const el = $(containerId);
  if (!items.length) {
    el.innerHTML = `<span style="font-size:0.78rem;color:var(--ink-muted)">None added yet</span>`;
    return;
  }
  el.innerHTML = items
    .map((item, idx) => {
      const label = isSkill ? item.name : item;
      const isMh = isSkill && item.must_have;
      const starBtn = isSkill
        ? `<button type="button" data-star="${idx}" title="Toggle Must-Have">${isMh ? "★" : "☆"}</button>`
        : "";
      return `<span class="tag ${isMh ? "must-have" : ""}">
        ${starBtn}
        <span>${escapeHtml(label)}</span>
        <button type="button" data-rm="${idx}" aria-label="Remove ${escapeHtml(label)}">×</button>
      </span>`;
    })
    .join("");

  el.querySelectorAll("[data-rm]").forEach((btn) =>
    btn.addEventListener("click", () => onRemove(Number(btn.dataset.rm)))
  );
  if (isSkill && onToggleMustHave) {
    el.querySelectorAll("[data-star]").forEach((btn) =>
      btn.addEventListener("click", () => onToggleMustHave(Number(btn.dataset.star)))
    );
  }
}

function syncProfileFormFromState() {
  const p = state.profile;
  $("profileName").value = p.name || "";
  $("profileSeniority").value = p.seniority || "senior";
  $("profileTrack").value = p.track || "any";
  $("profileYears").value = p.years_experience ?? "";
  $("profileMinSalary").value = p.min_salary ?? "";
  $("profileCurrency").value = p.salary_currency || "USD";
  $("profileStrictRemote").checked = Boolean(p.strict_remote);

  const modes = new Set(p.preferred_work_modes || []);
  $("wmRemote").checked = modes.has("remote");
  $("wmHybrid").checked = modes.has("hybrid");
  $("wmOnsite").checked = modes.has("onsite");

  renderTagList("targetTitlesList", p.target_titles || [], (i) => {
    p.target_titles.splice(i, 1);
    onProfileMutated();
  });

  renderTagList(
    "skillsList",
    p.skills || [],
    (i) => {
      p.skills.splice(i, 1);
      onProfileMutated();
    },
    {
      isSkill: true,
      onToggleMustHave: (i) => {
        p.skills[i].must_have = !p.skills[i].must_have;
        onProfileMutated();
      },
    }
  );

  renderTagList("locationsList", p.preferred_locations || [], (i) => {
    p.preferred_locations.splice(i, 1);
    onProfileMutated();
  });

  renderTagList("dealbreakersList", p.hard_dealbreakers || [], (i) => {
    p.hard_dealbreakers.splice(i, 1);
    onProfileMutated();
  });

  renderTagList("softExclusionsList", p.soft_exclusions || [], (i) => {
    p.soft_exclusions.splice(i, 1);
    onProfileMutated();
  });

  renderTagList("excludedCompaniesList", p.excluded_companies || [], (i) => {
    p.excluded_companies.splice(i, 1);
    onProfileMutated();
  });

  renderProfileSwitcher();
  syncWeightsFormFromState();
}

function persistActiveProfile() {
  saveProfileLocal(state.profile);
  const activeEntry = state.profilesStore.profiles[state.profilesStore.activeId];
  if (activeEntry) {
    activeEntry.profile = structuredClone(state.profile);
    saveProfilesMap(state.profilesStore);
  }
}

function onProfileMutated({ keepPreset = false } = {}) {
  if (!keepPreset) state.activePreset = "";
  state.llmCache = {};
  persistActiveProfile();
  syncProfileFormFromState();
  recomputeAndRender();
}

function refreshSourceDropdown() {
  const prev = $("filterSource").value;
  const sourceSet = new Set(Object.keys(state.catalog.sources || {}));
  if (state.customJobs.length) sourceSet.add("custom_jd");
  const sourceNames = Array.from(sourceSet).sort();
  $("filterSource").innerHTML =
    `<option value="">All Sources</option>` +
    sourceNames
      .map((s) => `<option value="${escapeHtml(s)}" ${s === prev ? "selected" : ""}>${escapeHtml(s)}</option>`)
      .join("");
}

function recomputeAndRender() {
  if (!state.taxonomy) return;
  const combinedJobs = [...state.customJobs, ...(state.catalog.jobs || [])];
  const scored = scoreCatalog(combinedJobs, state.profile, state.taxonomy, state.weights);

  // Merge any cached BYOK LLM reviews for this session
  for (const item of scored) {
    const cached = state.llmCache[item.job.canonical_url];
    if (cached) {
      item.fitment.final_score = cached.final_score;
      item.fitment.grade = cached.grade;
      item.fitment.llm_analysis = cached.llm_analysis;
    }
  }
  scored.sort((a, b) => b.fitment.final_score - a.fitment.final_score);
  state.scored = scored;

  applyFiltersAndRender();
}

function updatePipelineCount() {
  let count = 0;
  for (const { job } of state.scored) {
    const st = getTriage(job.canonical_url).status;
    if (st === "saved" || st === "applied" || st === "interviewing") count += 1;
  }
  $("pipelineCount").textContent = String(count);
}

function setViewMode(mode) {
  state.viewMode = mode === "pipeline" ? "pipeline" : "discover";
  const isPipeline = state.viewMode === "pipeline";

  $("tabDiscover").classList.toggle("active", !isPipeline);
  $("tabDiscover").setAttribute("aria-selected", String(!isPipeline));
  $("tabPipeline").classList.toggle("active", isPipeline);
  $("tabPipeline").setAttribute("aria-selected", String(isPipeline));

  $("discoverView").hidden = isPipeline;
  $("pipelineView").hidden = !isPipeline;
  $("workspaceMain").classList.toggle("pipeline-mode", isPipeline);
  $("profileRail").hidden = isPipeline;

  if (isPipeline) {
    renderPipelineBoard();
  } else {
    renderJobFeed();
  }
  renderDetailPane();
}

function applyFiltersAndRender({ resetPagination = false } = {}) {
  if (resetPagination) state.visibleCount = PAGE_SIZE;

  const f = state.filters;
  const q = f.query.trim().toLowerCase();
  const domainQ = (f.domain || "").trim().toLowerCase();
  const nowMs = Date.now();

  updatePipelineCount();
  syncFilterInputsFromState();
  syncUrlFromFilters();

  // Compute grade distribution over non-dismissed roles (unless dismissed included)
  const counts = { A: 0, B: 0, C: 0, D: 0 };
  for (const item of state.scored) {
    const tr = getTriage(item.job.canonical_url);
    if (!f.includeDismissed && f.status !== "dismissed" && tr.status === "dismissed") continue;
    counts[item.fitment.grade] = (counts[item.fitment.grade] || 0) + 1;
  }

  $("gradePills").innerHTML = ["A", "B", "C", "D"]
    .map(
      (g) => `<button type="button" class="grade-pill ${f.grade === g ? "active" : ""}" data-grade="${g}">
        <span class="dot dot-${g}"></span>Grade ${g} · ${counts[g]}
      </button>`
    )
    .join("");

  $("gradePills").querySelectorAll("[data-grade]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const clicked = btn.dataset.grade;
      state.filters.grade = state.filters.grade === clicked ? "" : clicked;
      $("filterGrade").value = state.filters.grade;
      applyFiltersAndRender({ resetPagination: true });
    });
  });

  const filtered = state.scored.filter(({ job, fitment }) => {
    const tr = getTriage(job.canonical_url);
    if (f.status) {
      if (tr.status !== f.status) return false;
    } else if (!f.includeDismissed && tr.status === "dismissed") {
      return false;
    }
    if (f.grade && fitment.grade !== f.grade) return false;
    if (f.workMode && job.work_mode !== f.workMode) return false;
    if (f.source && !(job.sources || [job.source_name]).includes(f.source)) return false;
    if (f.salaryOnly && job.salary_min == null && job.salary_max == null) return false;
    if (f.newOnly && !isNewSinceLastVisit(job)) return false;
    if (f.postedDays > 0) {
      const ts = getJobTimestamp(job);
      if (!ts || nowMs - ts > f.postedDays * 86400 * 1000) return false;
    }
    if (f.minScore > 0 && fitment.final_score < f.minScore) return false;
    if (domainQ) {
      const domEvidence = (fitment.dimensions?.domain?.evidence || []).join(" ");
      const domHay = `${job.title} ${job.department || ""} ${(job.tags || []).join(" ")} ${job.description_text} ${domEvidence}`.toLowerCase();
      if (!domHay.includes(domainQ)) return false;
    }
    if (q) {
      const hay = `${job.title} ${job.company} ${job.location} ${job.description_text} ${(job.tags || []).join(" ")}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (f.sortBy === "score_asc") {
    filtered.sort((a, b) => a.fitment.final_score - b.fitment.final_score);
  } else if (f.sortBy === "company_asc") {
    filtered.sort((a, b) => a.job.company.localeCompare(b.job.company));
  } else if (f.sortBy === "newest") {
    filtered.sort(
      (a, b) =>
        getJobTimestamp(b.job) - getJobTimestamp(a.job) ||
        b.fitment.final_score - a.fitment.final_score
    );
  } else {
    filtered.sort((a, b) => b.fitment.final_score - a.fitment.final_score);
  }

  state.filtered = filtered;

  const updatedStr = state.catalog.generated_at
    ? new Date(state.catalog.generated_at).toLocaleString(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
      })
    : "bundled seed";
  const srcCount = Object.keys(state.catalog.sources || {}).length;
  const customNote = state.customJobs.length ? ` + ${state.customJobs.length} custom` : "";
  $("catalogMeta").innerHTML = `Showing <strong>${filtered.length}</strong> of <strong>${state.scored.length}</strong> roles across ${srcCount} boards${customNote} · Updated ${escapeHtml(updatedStr)}`;

  if (state.viewMode === "discover") {
    if (filtered.length && !filtered.some((x) => x.job.canonical_url === state.selectedUrl)) {
      state.selectedUrl = filtered[0].job.canonical_url;
    }
    renderJobFeed();
  } else {
    renderPipelineBoard();
  }
  renderDetailPane();
}

function formatSalary(job) {
  if (job.salary_min == null && job.salary_max == null) return "";
  const curr = job.salary_currency || "USD";
  const fmt = (n) => (n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));
  if (job.salary_min != null && job.salary_max != null) {
    return `${curr} ${fmt(job.salary_min)}–${fmt(job.salary_max)}`;
  }
  return `${curr} ${fmt(job.salary_min ?? job.salary_max)}`;
}

function renderJobFeed() {
  const el = $("jobFeed");
  const loadMoreWrap = $("loadMoreWrap");
  if (!state.filtered.length) {
    el.innerHTML = `<div class="panel empty-state">
      <h3>No matching roles</h3>
      <p>Try widening your filters, resetting posted-date limits, or adding a Custom JD.</p>
    </div>`;
    loadMoreWrap.hidden = true;
    return;
  }

  const pageItems = state.filtered.slice(0, state.visibleCount);
  el.innerHTML = pageItems
    .map(({ job, fitment }) => {
      const tr = getTriage(job.canonical_url);
      const isSelected = job.canonical_url === state.selectedUrl;
      const sal = formatSalary(job);
      const relDate = formatRelativeDate(job.posted_at || job.last_seen_at);
      const showNew = isNewSinceLastVisit(job) && !job.is_custom;
      const matchedChips = fitment.matched_skills
        .slice(0, 4)
        .map((m) => `<span class="mini-chip match">${escapeHtml(m.skill)}</span>`)
        .join("");
      const gapChips = fitment.missing_skills
        .slice(0, 2)
        .map((m) => `<span class="mini-chip gap">− ${escapeHtml(m)}</span>`)
        .join("");

      return `<article class="job-card ${isSelected ? "selected" : ""}" data-url="${escapeHtml(job.canonical_url)}" tabindex="0">
        <div class="job-card-head">
          <div>
            <h3 class="job-card-title">
              <span>${escapeHtml(job.title)}</span>
              ${job.is_custom ? `<span class="custom-tag">Custom</span>` : ""}
              ${showNew ? `<span class="new-tag">New</span>` : ""}
            </h3>
            <div class="job-card-sub">
              <strong>${escapeHtml(job.company)}</strong>
              ${job.location ? ` · ${escapeHtml(job.location)}` : ""}
              · ${escapeHtml(job.work_mode)}
              ${sal ? ` · ${escapeHtml(sal)}` : ""}
              ${relDate ? ` · ${escapeHtml(relDate)}` : ""}
            </div>
          </div>
          <span class="score-pill score-${fitment.grade}">${fitment.grade} · ${fitment.final_score.toFixed(1)}</span>
        </div>
        <p class="job-card-summary">${escapeHtml(fitment.summary)}</p>
        <div class="job-card-footer">
          <div class="mini-chips">${matchedChips}${gapChips}</div>
          <span class="status-badge status-${tr.status}">${escapeHtml(tr.status)}</span>
        </div>
      </article>`;
    })
    .join("");

  const remaining = state.filtered.length - pageItems.length;
  if (remaining > 0) {
    loadMoreWrap.hidden = false;
    $("loadMoreBtn").textContent = `Load more roles (${remaining} remaining)`;
  } else {
    loadMoreWrap.hidden = true;
  }

  el.querySelectorAll(".job-card").forEach((card) => {
    const select = () => {
      state.selectedUrl = card.dataset.url;
      renderJobFeed();
      renderDetailPane();
    };
    card.addEventListener("click", select);
    card.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        select();
      }
    });
  });
}

function renderPipelineBoard() {
  const board = $("kanbanBoard");
  const columns = [
    { key: "saved", label: "Saved", next: "applied", nextLabel: "→ Applied", prev: null },
    { key: "applied", label: "Applied", next: "interviewing", nextLabel: "→ Interviewing", prev: "saved", prevLabel: "← Saved" },
    { key: "interviewing", label: "Interviewing", next: null, prev: "applied", prevLabel: "← Applied" },
  ];

  const grouped = { saved: [], applied: [], interviewing: [] };
  for (const entry of state.scored) {
    const st = getTriage(entry.job.canonical_url).status;
    if (grouped[st]) grouped[st].push(entry);
  }

  const totalPipeline = grouped.saved.length + grouped.applied.length + grouped.interviewing.length;
  $("pipelineMeta").innerHTML = `Application Pipeline — <strong>${totalPipeline}</strong> tracked role${totalPipeline === 1 ? "" : "s"} (${grouped.saved.length} saved · ${grouped.applied.length} applied · ${grouped.interviewing.length} interviewing)`;

  board.innerHTML = columns
    .map((col) => {
      const items = grouped[col.key];
      const cardsHtml = items.length
        ? items
            .map(({ job, fitment }) => {
              const tr = getTriage(job.canonical_url);
              const isSelected = job.canonical_url === state.selectedUrl;
              const updated = formatRelativeDate(tr.updatedAt);
              return `<article class="kanban-card ${isSelected ? "selected" : ""}" data-url="${escapeHtml(job.canonical_url)}" tabindex="0">
                <div class="job-card-head" style="gap:0.45rem">
                  <div>
                    <div style="font-weight:700;font-size:0.87rem;line-height:1.25">${escapeHtml(job.title)}</div>
                    <div style="font-size:0.77rem;color:var(--ink-secondary);margin-top:0.15rem">
                      <strong>${escapeHtml(job.company)}</strong>${updated ? ` · ${escapeHtml(updated)}` : ""}
                    </div>
                  </div>
                  <span class="score-pill score-${fitment.grade}" style="font-size:0.72rem;padding:0.16rem 0.44rem">${fitment.grade} · ${fitment.final_score.toFixed(0)}</span>
                </div>
                ${tr.notes ? `<div class="kanban-note">${escapeHtml(tr.notes.slice(0, 110))}</div>` : ""}
                <div class="kanban-actions">
                  ${col.prev ? `<button type="button" class="btn btn-sm" data-move="${col.prev}" data-url="${escapeHtml(job.canonical_url)}">${col.prevLabel}</button>` : ""}
                  ${col.next ? `<button type="button" class="btn btn-accent btn-sm" data-move="${col.next}" data-url="${escapeHtml(job.canonical_url)}">${col.nextLabel}</button>` : ""}
                  <button type="button" class="btn btn-ghost btn-sm" data-move="dismissed" data-url="${escapeHtml(job.canonical_url)}">Dismiss</button>
                </div>
              </article>`;
            })
            .join("")
        : `<div class="empty-state" style="padding:1.5rem 0.75rem"><p style="margin:0;font-size:0.8rem">No roles in ${col.label} yet.</p></div>`;

      return `<div class="kanban-col" data-col="${col.key}">
        <div class="kanban-col-head">
          <h3>${col.label}</h3>
          <span class="kanban-count">${items.length}</span>
        </div>
        <div class="kanban-cards">${cardsHtml}</div>
      </div>`;
    })
    .join("");

  board.querySelectorAll(".kanban-card").forEach((card) => {
    const select = () => {
      state.selectedUrl = card.dataset.url;
      renderPipelineBoard();
      renderDetailPane();
    };
    card.addEventListener("click", (e) => {
      if (e.target.closest("[data-move]")) return;
      select();
    });
    card.addEventListener("keydown", (e) => {
      if (e.target.closest("[data-move]")) return;
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        select();
      }
    });
  });

  board.querySelectorAll("[data-move]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      setTriage(btn.dataset.url, { status: btn.dataset.move });
      applyFiltersAndRender();
    });
  });
}

function renderDetailPane() {
  const pane = $("detailPane");
  const entry =
    state.filtered.find((x) => x.job.canonical_url === state.selectedUrl) ||
    state.scored.find((x) => x.job.canonical_url === state.selectedUrl);

  if (!entry) {
    pane.innerHTML = `<div class="empty-state">
      <h3>Select a role</h3>
      <p>Click any role in the feed or pipeline to inspect its 5-dimension fitment breakdown, skill gaps, and triage controls.</p>
    </div>`;
    return;
  }

  const { job, fitment } = entry;
  const tr = getTriage(job.canonical_url);
  const sal = formatSalary(job);
  const relDate = formatRelativeDate(job.posted_at || job.last_seen_at);
  const statuses = ["new", "saved", "applied", "interviewing", "dismissed"];
  const hasExternalUrl = /^https?:\/\//i.test(job.canonical_url || "");

  const dimsHtml = Object.values(fitment.dimensions)
    .map(
      (d) => `<div class="dim-row">
        <div class="dim-row-head">
          <span>${escapeHtml(d.name.charAt(0).toUpperCase() + d.name.slice(1))} (${Math.round(d.weight * 100)}%)</span>
          <span style="font-family:var(--font-mono)">${d.score.toFixed(1)}/100</span>
        </div>
        <div class="dim-bar"><div class="dim-fill" style="width:${d.score}%"></div></div>
        <p class="dim-evidence">${escapeHtml((d.evidence || []).join(" "))}</p>
      </div>`
    )
    .join("");

  const disqHtml = fitment.disqualification_reasons?.length
    ? `<div class="alert-box alert-danger"><strong>Disqualified:</strong> ${escapeHtml(fitment.disqualification_reasons.join("; "))}</div>`
    : "";

  const penHtml = fitment.penalties_applied?.length
    ? `<div class="alert-box alert-danger"><strong>Penalties applied:</strong> ${escapeHtml(fitment.penalties_applied.join("; "))}</div>`
    : "";

  const llmHtml = fitment.llm_analysis
    ? `<div class="alert-box alert-info">
        <strong>Stage 2 AI Review (${escapeHtml(fitment.llm_analysis.provider)} / ${escapeHtml(fitment.llm_analysis.model)}) — ${fitment.llm_analysis.llm_score.toFixed(1)}/100</strong>
        <p style="margin:0.35rem 0">${escapeHtml(fitment.llm_analysis.rationale)}</p>
        ${fitment.llm_analysis.talking_points.length ? `<div style="margin-top:0.3rem"><strong>Talking points:</strong> ${escapeHtml(fitment.llm_analysis.talking_points.join(" • "))}</div>` : ""}
        ${fitment.llm_analysis.resume_tailoring_tips.length ? `<div style="margin-top:0.3rem"><strong>Tailoring tips:</strong> ${escapeHtml(fitment.llm_analysis.resume_tailoring_tips.join(" • "))}</div>` : ""}
        ${fitment.llm_analysis.red_flags.length ? `<div style="margin-top:0.3rem"><strong>Red flags:</strong> ${escapeHtml(fitment.llm_analysis.red_flags.join(" • "))}</div>` : ""}
      </div>`
    : "";

  pane.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:0.75rem">
      <div>
        <h2 class="detail-title">${escapeHtml(job.title)}</h2>
        <div class="detail-meta">
          <strong>${escapeHtml(job.company)}</strong>
          ${job.location ? ` · ${escapeHtml(job.location)}` : ""}
          · ${escapeHtml(job.work_mode)}
          ${sal ? ` · ${escapeHtml(sal)}` : ""}
          ${relDate ? ` · ${escapeHtml(relDate)}` : ""}
        </div>
      </div>
      <span class="score-pill score-${fitment.grade}">${fitment.grade} · ${fitment.final_score.toFixed(1)}</span>
    </div>

    <div class="detail-cta">
      ${
        hasExternalUrl
          ? `<a class="btn btn-accent btn-sm" href="${escapeHtml(job.canonical_url)}" target="_blank" rel="noopener noreferrer">Apply on Company Site ↗</a>`
          : `<span class="custom-tag" style="align-self:center;padding:0.26rem 0.55rem">Custom Local JD</span>`
      }
      <button id="runLlmBtn" type="button" class="btn btn-sm">Run AI Deep Review</button>
      ${
        job.is_custom
          ? `<button id="deleteCustomJdBtn" type="button" class="btn btn-ghost btn-sm" title="Remove this custom JD">Delete JD</button>`
          : ""
      }
    </div>

    <div class="triage-bar" role="group" aria-label="Triage status">
      ${statuses
        .map(
          (st) => `<button type="button" class="triage-btn ${tr.status === st ? "active" : ""}" data-status="${st}">${st}</button>`
        )
        .join("")}
    </div>

    <div style="margin-top:0.65rem">
      <label class="field-label" for="detailNotes">Personal Notes (saved locally)</label>
      <textarea id="detailNotes" class="textarea" rows="2" placeholder="Interview prep, referral contact, salary expectations...">${escapeHtml(tr.notes || "")}</textarea>
    </div>

    ${disqHtml}
    ${penHtml}
    ${llmHtml}
    <div id="llmErrorBox" class="alert-box alert-danger" style="display:none"></div>

    <div class="dim-list">${dimsHtml}</div>

    ${
      fitment.matched_skills.length
        ? `<div style="margin-top:0.8rem"><span class="field-label">Matched Skills</span><div class="mini-chips">${fitment.matched_skills
            .map((m) => `<span class="mini-chip match">${escapeHtml(m.skill)}</span>`)
            .join("")}</div></div>`
        : ""
    }
    ${
      fitment.missing_skills.length
        ? `<div style="margin-top:0.6rem"><span class="field-label">Skill Gaps</span><div class="mini-chips">${fitment.missing_skills
            .map((m) => `<span class="mini-chip gap">${escapeHtml(m)}</span>`)
            .join("")}</div></div>`
        : ""
    }

    ${(() => {
      const brief = buildTailoredResumeBrief(job, fitment, state.profile);
      const llmReady = isLLMConfigured(state.llmSettings);
      const strengthsHtml = brief.strengths
        .map(
          (s) =>
            `<li><strong>${escapeHtml(s.label)}:</strong> ${escapeHtml(s.bulletAngle)}<span class="brief-evidence">${escapeHtml(s.evidence)}</span></li>`
        )
        .join("");
      const gapsHtml = brief.gaps.length
        ? brief.gaps
            .map(
              (g) =>
                `<li><strong>${escapeHtml(g.skill)}:</strong> ${escapeHtml(g.action)}</li>`
            )
            .join("")
        : `<li>No major taxonomy skill gaps detected — focus on quantifying impact.</li>`;
      const aiUpgradeHtml =
        brief.isAiUpgraded && brief.aiTailoringTips.length
          ? `<div class="brief-subhead">AI Deep Review Tailoring Tips</div>
             <ul class="brief-list">${brief.aiTailoringTips
               .map((tip) => `<li>${escapeHtml(tip)}</li>`)
               .join("")}</ul>`
          : "";
      const upgradeBtnHtml = !brief.isAiUpgraded
        ? `<button id="upgradeBriefAiBtn" type="button" class="btn btn-ghost btn-sm" title="${
            llmReady
              ? "Enhance this brief with your configured BYOK LLM"
              : "Configure BYOK AI settings to upgrade this brief"
          }">${llmReady ? "✨ Upgrade with AI" : "✨ AI Upgrade"}</button>`
        : "";
      return `<section id="tailoredResumeBrief" class="resume-brief-card" aria-label="Tailored Resume Brief">
        <div class="resume-brief-head">
          <h3>
            <span>Tailored Resume Brief</span>
            <span class="brief-badge ${brief.isAiUpgraded ? "ai" : ""}">${
              brief.isAiUpgraded ? "AI-Upgraded" : "Deterministic"
            }</span>
          </h3>
          <div class="resume-brief-actions">
            ${upgradeBtnHtml}
            <button id="copyResumeBriefBtn" type="button" class="btn btn-sm">Copy Brief (Markdown)</button>
          </div>
        </div>
        <p class="brief-angle">${escapeHtml(brief.headlineAngle)}</p>
        <div class="brief-subhead">Top Matched Strengths &amp; Bullet Angles</div>
        <ol class="brief-list">${strengthsHtml}</ol>
        <div class="brief-subhead">Missing Skills / Keywords to Address</div>
        <ul class="brief-list">${gapsHtml}</ul>
        ${aiUpgradeHtml}
      </section>`;
    })()}

    <details style="margin-top:0.9rem" open>
      <summary style="cursor:pointer;font-weight:700;font-size:0.84rem">Job Description</summary>
      <div class="jd-box">${escapeHtml(job.description_text || "No description provided.")}</div>
    </details>
  `;

  pane.querySelectorAll(".triage-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      setTriage(job.canonical_url, {
        status: btn.dataset.status,
        notes: $("detailNotes").value,
      });
      applyFiltersAndRender();
    });
  });

  $("detailNotes").addEventListener("input", (e) => {
    setTriage(job.canonical_url, { notes: e.target.value });
  });

  const delCustomBtn = $("deleteCustomJdBtn");
  if (delCustomBtn) {
    delCustomBtn.addEventListener("click", () => {
      state.customJobs = state.customJobs.filter((j) => j.canonical_url !== job.canonical_url);
      saveCustomJobs(state.customJobs);
      state.selectedUrl = null;
      refreshSourceDropdown();
      recomputeAndRender();
    });
  }

  const copyBriefBtn = $("copyResumeBriefBtn");
  if (copyBriefBtn) {
    copyBriefBtn.addEventListener("click", async () => {
      const brief = buildTailoredResumeBrief(job, fitment, state.profile);
      const ok = await copyTextToClipboard(brief.markdown);
      copyBriefBtn.textContent = ok ? "Copied ✓" : "Copy failed";
      setTimeout(() => {
        if ($("copyResumeBriefBtn") === copyBriefBtn) {
          copyBriefBtn.textContent = "Copy Brief (Markdown)";
        }
      }, 1800);
    });
  }

  const runLlmAction = async (triggerBtn) => {
    const btn = $("runLlmBtn");
    const errBox = $("llmErrorBox");
    errBox.style.display = "none";

    if (!isLLMConfigured(state.llmSettings)) {
      openLlmModal();
      return;
    }

    if (btn) {
      btn.disabled = true;
      btn.textContent = "Analysing...";
    }
    if (triggerBtn && triggerBtn !== btn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = "Upgrading...";
    }
    try {
      const reviewed = await runBrowserLLMReview(job, state.profile, fitment, state.llmSettings);
      state.llmCache[job.canonical_url] = reviewed;
      recomputeAndRender();
    } catch (err) {
      errBox.textContent = String(err.message || err);
      errBox.style.display = "block";
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Run AI Deep Review";
      }
      if (triggerBtn && triggerBtn !== btn) {
        triggerBtn.disabled = false;
        triggerBtn.textContent = "✨ Upgrade with AI";
      }
    }
  };

  $("runLlmBtn").addEventListener("click", () => runLlmAction($("runLlmBtn")));
  $("upgradeBriefAiBtn")?.addEventListener("click", () => runLlmAction($("upgradeBriefAiBtn")));
}

function closeAllModals() {
  ["llmModal", "customJdModal", "saveProfileModal", "shortcutsModal"].forEach((id) => {
    $(id)?.classList.remove("open");
  });
}

function isAnyModalOpen() {
  return ["llmModal", "customJdModal", "saveProfileModal", "shortcutsModal"].some((id) =>
    $(id)?.classList.contains("open")
  );
}

function openLlmModal() {
  $("llmProvider").value = state.llmSettings.provider || "openai";
  $("llmModel").value = state.llmSettings.model || "gpt-4.1-mini";
  $("llmApiKey").value = state.llmSettings.apiKey || "";
  $("llmBaseUrl").value = state.llmSettings.baseUrl || "";
  $("llmModal").classList.add("open");
}

function openCustomJdModal() {
  $("customJdError").style.display = "none";
  $("customJdModal").classList.add("open");
  $("customJdTitle").focus();
}

function openSaveProfileModal() {
  const defaultLabel = `${state.profile.name || "Custom"} — ${state.profile.seniority || "Profile"}`;
  $("newProfileLabelInput").value = defaultLabel;
  $("saveProfileModal").classList.add("open");
  $("newProfileLabelInput").focus();
  $("newProfileLabelInput").select();
}

function wireEvents() {
  // Theme toggle
  $("themeToggleBtn").addEventListener("click", () => {
    applyTheme(state.theme === "dark" ? "light" : "dark");
  });

  // View switcher (Discover vs Pipeline)
  $("tabDiscover").addEventListener("click", () => setViewMode("discover"));
  $("tabPipeline").addEventListener("click", () => setViewMode("pipeline"));
  $("backToDiscoverBtn").addEventListener("click", () => setViewMode("discover"));

  // Mobile profile drawer toggle
  $("mobileProfileToggleBtn").addEventListener("click", () => {
    const rail = $("profileRail");
    const collapsed = rail.classList.toggle("mobile-collapsed");
    $("mobileProfileToggleBtn").setAttribute("aria-expanded", String(!collapsed));
  });
  $("mobileCustomJdBtn").addEventListener("click", openCustomJdModal);

  // Multi-profile switcher
  $("profileSelect").addEventListener("change", (e) => {
    const id = e.target.value;
    const target = state.profilesStore.profiles[id];
    if (!target) return;
    state.profilesStore.activeId = id;
    saveProfilesMap(state.profilesStore);
    state.profile = structuredClone(target.profile);
    saveProfileLocal(state.profile);
    state.activePreset = "";
    state.llmCache = {};
    state.selectedUrl = null;
    state.visibleCount = PAGE_SIZE;
    syncProfileFormFromState();
    recomputeAndRender();
    showParseStatus(`Switched to profile: ${target.label}`, "ok");
  });

  $("saveNewProfileBtn").addEventListener("click", openSaveProfileModal);
  $("closeSaveProfileModalBtn").addEventListener("click", closeAllModals);
  $("saveProfileModal").addEventListener("click", (e) => {
    if (e.target === $("saveProfileModal")) closeAllModals();
  });
  $("confirmSaveProfileBtn").addEventListener("click", () => {
    const label = $("newProfileLabelInput").value.trim();
    if (!label) return;
    const newId = `profile-${Date.now()}`;
    state.profilesStore.profiles[newId] = {
      label,
      profile: structuredClone(state.profile),
    };
    state.profilesStore.activeId = newId;
    saveProfilesMap(state.profilesStore);
    renderProfileSwitcher();
    closeAllModals();
    showParseStatus(`Saved profile "${label}" locally.`, "ok");
  });

  $("deleteProfileBtn").addEventListener("click", () => {
    const keys = Object.keys(state.profilesStore.profiles);
    if (keys.length <= 1) return;
    const removedLabel = state.profilesStore.profiles[state.profilesStore.activeId]?.label || "profile";
    delete state.profilesStore.profiles[state.profilesStore.activeId];
    const nextId = Object.keys(state.profilesStore.profiles)[0];
    state.profilesStore.activeId = nextId;
    saveProfilesMap(state.profilesStore);
    state.profile = structuredClone(state.profilesStore.profiles[nextId].profile);
    saveProfileLocal(state.profile);
    state.activePreset = "";
    state.llmCache = {};
    state.selectedUrl = null;
    syncProfileFormFromState();
    recomputeAndRender();
    showParseStatus(`Deleted "${removedLabel}". Active: ${state.profilesStore.profiles[nextId].label}`, "ok");
  });

  // Upload vs Paste Resume mini-tabs
  const setResumeTab = (tab) => {
    const isPaste = tab === "paste";
    $("tabUploadResume").classList.toggle("active", !isPaste);
    $("tabUploadResume").setAttribute("aria-selected", String(!isPaste));
    $("tabPasteResume").classList.toggle("active", isPaste);
    $("tabPasteResume").setAttribute("aria-selected", String(isPaste));
    $("uploadResumePane").hidden = isPaste;
    $("pasteResumePane").hidden = !isPaste;
  };
  $("tabUploadResume").addEventListener("click", () => setResumeTab("upload"));
  $("tabPasteResume").addEventListener("click", () => setResumeTab("paste"));

  $("parsePasteBtn").addEventListener("click", () => {
    const text = $("pasteResumeInput").value.trim();
    if (!text) {
      showParseStatus("Paste your resume or LinkedIn summary text first.", "err");
      return;
    }
    const parsed = extractProfileFromResumeText(text, state.taxonomy);
    state.profile = { ...state.profile, ...parsed };
    state.llmCache = {};
    state.selectedUrl = null;
    state.visibleCount = PAGE_SIZE;
    onProfileMutated();
    showParseStatus(
      `Extracted ${(state.profile.skills || []).length} skills & ${(state.profile.target_titles || []).length} target titles locally from pasted text.`,
      "ok"
    );
  });

  // Resume file upload & drag-drop
  const dropzone = $("resumeDropzone");
  const fileInput = $("resumeFileInput");

  const handleFile = async (file) => {
    if (!file) return;
    showParseStatus(`Parsing ${file.name} locally in your browser...`, "ok");
    try {
      const parsed = await parseUploadedFile(file, state.taxonomy);
      state.profile = { ...state.profile, ...parsed };
      state.llmCache = {};
      state.selectedUrl = null;
      state.visibleCount = PAGE_SIZE;
      onProfileMutated();
      showParseStatus(
        `Parsed ${file.name} locally — extracted ${(state.profile.skills || []).length} skills. Your file never left your device.`,
        "ok"
      );
    } catch (err) {
      showParseStatus(String(err.message || err), "err");
    }
  };

  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  fileInput.addEventListener("change", (e) => handleFile(e.target.files?.[0]));
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    handleFile(e.dataTransfer?.files?.[0]);
  });

  // Sample profile quick-loaders
  document.querySelectorAll("[data-sample]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const preset = SAMPLE_PROFILES[btn.dataset.sample];
      if (!preset) return;
      state.profile = structuredClone(preset);
      state.activePreset = btn.dataset.sample;
      state.llmCache = {};
      state.selectedUrl = null;
      state.visibleCount = PAGE_SIZE;
      onProfileMutated({ keepPreset: true });
      showParseStatus(`Loaded sample profile: ${preset.name} (${preset.headline}).`, "ok");
    });
  });

  // Profile fields
  $("profileName").addEventListener("input", (e) => {
    state.profile.name = e.target.value;
    persistActiveProfile();
  });
  $("profileSeniority").addEventListener("change", (e) => {
    state.profile.seniority = e.target.value;
    onProfileMutated();
  });
  $("profileTrack").addEventListener("change", (e) => {
    state.profile.track = e.target.value;
    onProfileMutated();
  });
  $("profileYears").addEventListener("input", (e) => {
    state.profile.years_experience = e.target.value ? Number(e.target.value) : null;
    onProfileMutated();
  });
  $("profileMinSalary").addEventListener("input", (e) => {
    state.profile.min_salary = e.target.value ? Number(e.target.value) : null;
    onProfileMutated();
  });
  $("profileCurrency").addEventListener("change", (e) => {
    state.profile.salary_currency = e.target.value;
    onProfileMutated();
  });
  $("profileStrictRemote").addEventListener("change", (e) => {
    state.profile.strict_remote = e.target.checked;
    onProfileMutated();
  });

  const syncWorkModes = () => {
    const modes = [];
    if ($("wmRemote").checked) modes.push("remote");
    if ($("wmHybrid").checked) modes.push("hybrid");
    if ($("wmOnsite").checked) modes.push("onsite");
    state.profile.preferred_work_modes = modes.length ? modes : ["any"];
    onProfileMutated();
  };
  ["wmRemote", "wmHybrid", "wmOnsite"].forEach((id) => $(id).addEventListener("change", syncWorkModes));

  // Tag-list adders
  const bindAdder = (inputId, btnId, handler) => {
    const submit = () => {
      const val = $(inputId).value.trim();
      if (!val) return;
      handler(val);
      $(inputId).value = "";
      onProfileMutated();
    };
    $(btnId).addEventListener("click", submit);
    $(inputId).addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        submit();
      }
    });
  };

  bindAdder("addTitleInput", "addTitleBtn", (val) => {
    state.profile.target_titles = [...(state.profile.target_titles || []), val];
  });
  bindAdder("addSkillInput", "addSkillBtn", (val) => {
    const canon = state.taxonomy.normalizeSkill(val);
    if (!(state.profile.skills || []).some((s) => s.name === canon)) {
      state.profile.skills = [...(state.profile.skills || []), { name: canon, proficiency: 0.95, must_have: false }];
    }
  });
  bindAdder("addLocationInput", "addLocationBtn", (val) => {
    state.profile.preferred_locations = [...(state.profile.preferred_locations || []), val];
  });
  bindAdder("addDealbreakerInput", "addDealbreakerBtn", (val) => {
    state.profile.hard_dealbreakers = [...(state.profile.hard_dealbreakers || []), val];
  });
  bindAdder("addSoftExclusionInput", "addSoftExclusionBtn", (val) => {
    state.profile.soft_exclusions = [...(state.profile.soft_exclusions || []), val];
  });
  bindAdder("addExcludedCompanyInput", "addExcludedCompanyBtn", (val) => {
    state.profile.excluded_companies = [...(state.profile.excluded_companies || []), val];
  });

  // Live 5-dimension weight sliders
  const weightBindings = [
    ["weightSkills", "skills"],
    ["weightTitle", "title"],
    ["weightDomain", "domain"],
    ["weightSimilarity", "similarity"],
    ["weightConstraints", "constraints"],
  ];
  for (const [sliderId, key] of weightBindings) {
    $(sliderId).addEventListener("input", (e) => {
      state.weights[key] = Number(e.target.value);
      state.llmCache = {};
      saveScoringWeights(state.weights);
      syncWeightsFormFromState();
      recomputeAndRender();
    });
  }
  $("resetWeightsBtn").addEventListener("click", () => {
    state.weights = { ...DEFAULT_WEIGHTS };
    state.llmCache = {};
    saveScoringWeights(state.weights);
    syncWeightsFormFromState();
    recomputeAndRender();
  });

  // Feed filters & pagination
  $("searchInput").addEventListener("input", (e) => {
    state.filters.query = e.target.value;
    applyFiltersAndRender({ resetPagination: true });
  });
  $("filterGrade").addEventListener("change", (e) => {
    state.filters.grade = e.target.value;
    applyFiltersAndRender({ resetPagination: true });
  });
  $("filterMode").addEventListener("change", (e) => {
    state.filters.workMode = e.target.value;
    applyFiltersAndRender({ resetPagination: true });
  });
  $("filterSource").addEventListener("change", (e) => {
    state.filters.source = e.target.value;
    applyFiltersAndRender({ resetPagination: true });
  });
  $("filterPosted").addEventListener("change", (e) => {
    state.filters.postedDays = Number(e.target.value || 0);
    applyFiltersAndRender({ resetPagination: true });
  });
  $("filterStatus").addEventListener("change", (e) => {
    state.filters.status = e.target.value;
    applyFiltersAndRender({ resetPagination: true });
  });
  $("sortSelect").addEventListener("change", (e) => {
    state.filters.sortBy = e.target.value;
    applyFiltersAndRender({ resetPagination: true });
  });
  $("filterSalaryOnly").addEventListener("change", (e) => {
    state.filters.salaryOnly = e.target.checked;
    applyFiltersAndRender({ resetPagination: true });
  });
  $("filterNewOnly").addEventListener("change", (e) => {
    state.filters.newOnly = e.target.checked;
    applyFiltersAndRender({ resetPagination: true });
  });
  $("includeDismissed").addEventListener("change", (e) => {
    state.filters.includeDismissed = e.target.checked;
    applyFiltersAndRender({ resetPagination: true });
  });
  $("loadMoreBtn").addEventListener("click", () => {
    state.visibleCount += PAGE_SIZE;
    renderJobFeed();
  });
  $("copyFilterLinkBtn")?.addEventListener("click", async () => {
    const btn = $("copyFilterLinkBtn");
    const url = getShareableFilterUrl();
    const ok = await copyTextToClipboard(url);
    btn.textContent = ok ? "Link copied ✓" : "Copy failed";
    setTimeout(() => {
      btn.textContent = "Copy filter link";
    }, 1800);
  });
  $("resetFiltersBtn")?.addEventListener("click", () => {
    state.filters = {
      query: "",
      grade: "",
      workMode: "",
      domain: "",
      source: "",
      postedDays: 0,
      status: "",
      salaryOnly: false,
      newOnly: false,
      minScore: 0,
      includeDismissed: false,
      sortBy: "score_desc",
    };
    state.activePreset = "";
    applyFiltersAndRender({ resetPagination: true });
  });

  // Custom JD modal
  $("openCustomJdBtn").addEventListener("click", openCustomJdModal);
  $("closeCustomJdModalBtn").addEventListener("click", closeAllModals);
  $("customJdModal").addEventListener("click", (e) => {
    if (e.target === $("customJdModal")) closeAllModals();
  });
  $("submitCustomJdBtn").addEventListener("click", () => {
    const title = $("customJdTitle").value.trim();
    const company = $("customJdCompany").value.trim();
    const desc = $("customJdDescription").value.trim();
    const errEl = $("customJdError");
    if (!title || !desc) {
      errEl.textContent = "Please provide at least a Role Title and Job Description.";
      errEl.style.display = "block";
      return;
    }
    errEl.style.display = "none";

    const job = normalizeCustomJob({
      title,
      company: company || "Custom Company",
      location: $("customJdLocation").value.trim(),
      work_mode: $("customJdWorkMode").value,
      salary_min: $("customJdSalaryMin").value ? Number($("customJdSalaryMin").value) : null,
      salary_max: $("customJdSalaryMax").value ? Number($("customJdSalaryMax").value) : null,
      salary_currency: $("customJdCurrency").value,
      url: $("customJdUrl").value.trim(),
      description_text: desc,
    });

    // Avoid duplicate canonical_url collisions against existing custom JDs or live catalog entries
    const existingUrls = new Set([
      ...state.customJobs.map((j) => j.canonical_url),
      ...(state.catalog.jobs || []).map((j) => j.canonical_url),
    ]);
    if (existingUrls.has(job.canonical_url)) {
      const suffix = `custom-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
      job.canonical_url = /^https?:\/\//i.test(job.canonical_url)
        ? `${job.canonical_url.split("#")[0]}#${suffix}`
        : `custom://jd/${suffix}`;
    }

    state.customJobs = [job, ...state.customJobs];
    saveCustomJobs(state.customJobs);
    state.selectedUrl = job.canonical_url;

    // Reset form fields for next paste
    ["customJdTitle", "customJdCompany", "customJdLocation", "customJdSalaryMin", "customJdSalaryMax", "customJdUrl", "customJdDescription"].forEach(
      (id) => ($(id).value = "")
    );
    $("customJdWorkMode").value = "unknown";

    closeAllModals();
    refreshSourceDropdown();
    setViewMode("discover");
    recomputeAndRender();
    showParseStatus(`Scored custom role: ${job.title} at ${job.company}.`, "ok");
  });

  // Exports & Profile YAML download
  $("exportCsvBtn").addEventListener("click", () => {
    downloadTextFile("ai-job-crawler-matches.csv", buildCsvExport(state.filtered, state.triage), "text/csv;charset=utf-8");
  });
  $("exportHtmlBtn").addEventListener("click", () => {
    downloadTextFile(
      "ai-job-crawler-report.html",
      buildStandaloneHtmlExport(state.filtered, state.profile, state.triage),
      "text/html;charset=utf-8"
    );
  });
  $("exportProfileBtn").addEventListener("click", () => {
    downloadTextFile("profile.yaml", buildProfileYaml(state.profile), "text/yaml;charset=utf-8");
  });

  // BYOK LLM modal
  $("openLlmSettingsBtn").addEventListener("click", openLlmModal);
  $("closeLlmModalBtn").addEventListener("click", closeAllModals);
  $("llmModal").addEventListener("click", (e) => {
    if (e.target === $("llmModal")) closeAllModals();
  });
  $("llmProvider").addEventListener("change", (e) => {
    const defaults = {
      openai: "gpt-4.1-mini",
      gemini: "gemini-2.5-flash",
      anthropic: "claude-sonnet-5-5",
      ollama: "llama3.1",
    };
    $("llmModel").value = defaults[e.target.value] || "gpt-4.1-mini";
  });
  $("saveLlmSettingsBtn").addEventListener("click", () => {
    state.llmSettings = {
      provider: $("llmProvider").value,
      model: $("llmModel").value.trim() || "gpt-4.1-mini",
      apiKey: $("llmApiKey").value.trim(),
      baseUrl: $("llmBaseUrl").value.trim(),
    };
    saveLLMSettings(state.llmSettings);
    closeAllModals();
    renderDetailPane();
  });

  // Keyboard shortcuts modal
  $("openShortcutsBtn").addEventListener("click", () => $("shortcutsModal").classList.add("open"));
  $("closeShortcutsModalBtn").addEventListener("click", closeAllModals);
  $("shortcutsModal").addEventListener("click", (e) => {
    if (e.target === $("shortcutsModal")) closeAllModals();
  });

  // Global keyboard triage shortcuts
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (isAnyModalOpen()) {
        e.preventDefault();
        closeAllModals();
      }
      return;
    }

    const tag = (e.target?.tagName || "").toUpperCase();
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.target?.isContentEditable) {
      return;
    }
    if (e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === "?") {
      e.preventDefault();
      $("shortcutsModal").classList.toggle("open");
      return;
    }
    if (isAnyModalOpen()) return;

    const k = e.key.toLowerCase();
    if (k === "d") {
      e.preventDefault();
      applyTheme(state.theme === "dark" ? "light" : "dark");
      return;
    }
    if (e.key === "/") {
      e.preventDefault();
      if (state.viewMode !== "discover") setViewMode("discover");
      $("searchInput").focus();
      $("searchInput").select();
      return;
    }

    if (k === "j" || k === "k") {
      if (!state.filtered.length) return;
      e.preventDefault();
      if (state.viewMode !== "discover") setViewMode("discover");
      const idx = state.filtered.findIndex((x) => x.job.canonical_url === state.selectedUrl);
      const nextIdx = k === "j"
        ? Math.min(state.filtered.length - 1, idx < 0 ? 0 : idx + 1)
        : Math.max(0, idx <= 0 ? 0 : idx - 1);
      if (nextIdx >= state.visibleCount) {
        state.visibleCount = nextIdx + PAGE_SIZE;
      }
      state.selectedUrl = state.filtered[nextIdx].job.canonical_url;
      renderJobFeed();
      renderDetailPane();
      document.querySelector(".job-card.selected")?.scrollIntoView({ block: "nearest" });
      return;
    }

    const idx = state.filtered.findIndex((x) => x.job.canonical_url === state.selectedUrl);

    if (!state.selectedUrl) return;

    if (k === "s") {
      e.preventDefault();
      setTriage(state.selectedUrl, { status: "saved" });
      applyFiltersAndRender();
    } else if (k === "a") {
      e.preventDefault();
      setTriage(state.selectedUrl, { status: "applied" });
      applyFiltersAndRender();
    } else if (k === "i") {
      e.preventDefault();
      setTriage(state.selectedUrl, { status: "interviewing" });
      applyFiltersAndRender();
    } else if (k === "x") {
      e.preventDefault();
      const nextCandidate =
        idx >= 0 && idx + 1 < state.filtered.length
          ? state.filtered[idx + 1].job.canonical_url
          : idx > 0
            ? state.filtered[idx - 1].job.canonical_url
            : null;
      setTriage(state.selectedUrl, { status: "dismissed" });
      if (!state.filters.includeDismissed && state.filters.status !== "dismissed") {
        state.selectedUrl = nextCandidate;
      }
      applyFiltersAndRender();
    } else if (k === "o") {
      if (/^https?:\/\//i.test(state.selectedUrl)) {
        e.preventDefault();
        window.open(state.selectedUrl, "_blank", "noopener,noreferrer");
      }
    }
  });
}

async function init() {
  applyTheme(state.theme);
  wireEvents();
  try {
    const [taxRes, catRes] = await Promise.all([
      fetch("./data/taxonomy.json"),
      fetch("./data/catalog.json"),
    ]);
    if (!taxRes.ok || !catRes.ok) {
      throw new Error("Could not load static job catalog or skill taxonomy.");
    }
    const [taxData, catData] = await Promise.all([taxRes.json(), catRes.json()]);
    state.taxonomy = buildTaxonomyMatcher(taxData);
    state.catalog = catData;

    refreshSourceDropdown();
    hydrateFiltersFromUrl();
    syncProfileFormFromState();
    syncFilterInputsFromState();
    recomputeAndRender();
  } catch (err) {
    $("jobFeed").innerHTML = `<div class="panel empty-state">
      <h3>Catalog unavailable</h3>
      <p>${escapeHtml(err.message || err)}</p>
    </div>`;
  }
}

init();
