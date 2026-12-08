import { runBrowserLLMReview } from "./llm.js";
import { buildTaxonomyMatcher, parseUploadedFile } from "./resume_parser.js";
import { scoreCatalog } from "./scorer.js";
import {
  buildCsvExport,
  buildProfileYaml,
  buildStandaloneHtmlExport,
  downloadTextFile,
  escapeHtml,
  loadLLMSettings,
  loadSavedProfile,
  loadTriageMap,
  saveLLMSettings,
  saveProfileLocal,
  saveTriageMap,
} from "./storage.js";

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

const state = {
  taxonomy: null,
  catalog: { generated_at: "", total_jobs: 0, sources: {}, jobs: [] },
  profile: loadSavedProfile() || structuredClone(SAMPLE_PROFILES.ai_security),
  triage: loadTriageMap(),
  llmSettings: loadLLMSettings(),
  llmCache: {},
  scored: [],
  filtered: [],
  selectedUrl: null,
  filters: {
    query: "",
    grade: "",
    workMode: "",
    source: "",
    status: "",
    minScore: 0,
    includeDismissed: false,
    sortBy: "score_desc",
  },
};

const $ = (id) => document.getElementById(id);

function getTriage(url) {
  return state.triage[url] || { status: "new", notes: "" };
}

function setTriage(url, patch) {
  const prev = getTriage(url);
  state.triage[url] = { ...prev, ...patch };
  saveTriageMap(state.triage);
}

function showParseStatus(message, kind = "ok") {
  const el = $("parseStatus");
  el.textContent = message;
  el.className = `parse-status visible ${kind}`;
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
}

function onProfileMutated() {
  saveProfileLocal(state.profile);
  syncProfileFormFromState();
  recomputeAndRender();
}

function recomputeAndRender() {
  if (!state.taxonomy) return;
  const scored = scoreCatalog(state.catalog.jobs || [], state.profile, state.taxonomy);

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

function applyFiltersAndRender() {
  const f = state.filters;
  const q = f.query.trim().toLowerCase();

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
      applyFiltersAndRender();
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
    if (f.minScore > 0 && fitment.final_score < f.minScore) return false;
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
  $("catalogMeta").innerHTML = `Showing <strong>${filtered.length}</strong> of <strong>${state.scored.length}</strong> roles across ${srcCount} sources · Updated ${escapeHtml(updatedStr)}`;

  if (filtered.length && !filtered.some((x) => x.job.canonical_url === state.selectedUrl)) {
    state.selectedUrl = filtered[0].job.canonical_url;
  }

  renderJobFeed();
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
  if (!state.filtered.length) {
    el.innerHTML = `<div class="panel empty-state">
      <h3>No matching roles</h3>
      <p>Try widening your filters, lowering the minimum score, or adjusting dealbreakers.</p>
    </div>`;
    return;
  }

  el.innerHTML = state.filtered
    .map(({ job, fitment }) => {
      const tr = getTriage(job.canonical_url);
      const isSelected = job.canonical_url === state.selectedUrl;
      const sal = formatSalary(job);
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
            <h3 class="job-card-title">${escapeHtml(job.title)}</h3>
            <div class="job-card-sub">
              <strong>${escapeHtml(job.company)}</strong>
              ${job.location ? ` · ${escapeHtml(job.location)}` : ""}
              · ${escapeHtml(job.work_mode)}
              ${sal ? ` · ${escapeHtml(sal)}` : ""}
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

function renderDetailPane() {
  const pane = $("detailPane");
  const entry = state.filtered.find((x) => x.job.canonical_url === state.selectedUrl);
  if (!entry) {
    pane.innerHTML = `<div class="empty-state">
      <h3>Select a role</h3>
      <p>Click any role in the list to inspect its 5-dimension fitment breakdown, skill gaps, and triage controls.</p>
    </div>`;
    return;
  }

  const { job, fitment } = entry;
  const tr = getTriage(job.canonical_url);
  const sal = formatSalary(job);
  const statuses = ["new", "saved", "applied", "interviewing", "dismissed"];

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
        </div>
      </div>
      <span class="score-pill score-${fitment.grade}">${fitment.grade} · ${fitment.final_score.toFixed(1)}</span>
    </div>

    <div class="detail-cta">
      <a class="btn btn-accent btn-sm" href="${escapeHtml(job.canonical_url)}" target="_blank" rel="noopener noreferrer">Apply on Company Site ↗</a>
      <button id="runLlmBtn" type="button" class="btn btn-sm">Run AI Deep Review</button>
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

  $("runLlmBtn").addEventListener("click", async () => {
    const btn = $("runLlmBtn");
    const errBox = $("llmErrorBox");
    errBox.style.display = "none";

    if (state.llmSettings.provider !== "ollama" && !state.llmSettings.apiKey) {
      openLlmModal();
      return;
    }

    btn.disabled = true;
    btn.textContent = "Analysing...";
    try {
      const reviewed = await runBrowserLLMReview(job, state.profile, fitment, state.llmSettings);
      state.llmCache[job.canonical_url] = reviewed;
      recomputeAndRender();
    } catch (err) {
      errBox.textContent = String(err.message || err);
      errBox.style.display = "block";
    } finally {
      btn.disabled = false;
      btn.textContent = "Run AI Deep Review";
    }
  });
}

function openLlmModal() {
  $("llmProvider").value = state.llmSettings.provider || "openai";
  $("llmModel").value = state.llmSettings.model || "gpt-4.1-mini";
  $("llmApiKey").value = state.llmSettings.apiKey || "";
  $("llmBaseUrl").value = state.llmSettings.baseUrl || "";
  $("llmModal").classList.add("open");
}

function closeLlmModal() {
  $("llmModal").classList.remove("open");
}

function wireEvents() {
  // Resume file upload & drag-drop
  const dropzone = $("resumeDropzone");
  const fileInput = $("resumeFileInput");

  const handleFile = async (file) => {
    if (!file) return;
    showParseStatus(`Parsing ${file.name} locally in your browser...`, "ok");
    try {
      const parsed = await parseUploadedFile(file, state.taxonomy);
      state.profile = { ...state.profile, ...parsed };
      state.selectedUrl = null;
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
      state.selectedUrl = null;
      onProfileMutated();
      showParseStatus(`Loaded sample profile: ${preset.name} (${preset.headline}).`, "ok");
    });
  });

  // Profile fields
  $("profileName").addEventListener("input", (e) => {
    state.profile.name = e.target.value;
    saveProfileLocal(state.profile);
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

  // Feed filters
  $("searchInput").addEventListener("input", (e) => {
    state.filters.query = e.target.value;
    applyFiltersAndRender();
  });
  $("filterGrade").addEventListener("change", (e) => {
    state.filters.grade = e.target.value;
    applyFiltersAndRender();
  });
  $("filterMode").addEventListener("change", (e) => {
    state.filters.workMode = e.target.value;
    applyFiltersAndRender();
  });
  $("filterSource").addEventListener("change", (e) => {
    state.filters.source = e.target.value;
    applyFiltersAndRender();
  });
  $("filterStatus").addEventListener("change", (e) => {
    state.filters.status = e.target.value;
    applyFiltersAndRender();
  });
  $("sortSelect").addEventListener("change", (e) => {
    state.filters.sortBy = e.target.value;
    applyFiltersAndRender();
  });
  $("includeDismissed").addEventListener("change", (e) => {
    state.filters.includeDismissed = e.target.checked;
    applyFiltersAndRender();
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
  $("closeLlmModalBtn").addEventListener("click", closeLlmModal);
  $("llmModal").addEventListener("click", (e) => {
    if (e.target === $("llmModal")) closeLlmModal();
  });
  $("llmProvider").addEventListener("change", (e) => {
    const defaults = {
      openai: "gpt-4.1-mini",
      gemini: "gemini-2.5-flash",
      anthropic: "claude-sonnet-4-5",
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
    closeLlmModal();
  });
}

async function init() {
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

    // Populate source dropdown
    const sourceNames = Object.keys(catData.sources || {}).sort();
    $("filterSource").innerHTML =
      `<option value="">All Sources</option>` +
      sourceNames.map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("");

    syncProfileFormFromState();
    recomputeAndRender();
  } catch (err) {
    $("jobFeed").innerHTML = `<div class="panel empty-state">
      <h3>Catalog unavailable</h3>
      <p>${escapeHtml(err.message || err)}</p>
    </div>`;
  }
}

init();
