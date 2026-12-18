/**
 * Deterministic 5-Dimension Fitment Scoring Engine (Browser Port — Parity with Python Engine).
 *
 * Weights (auto-normalised):
 *   skills 0.35 | title 0.20 | domain 0.15 | similarity 0.15 | constraints 0.15
 * Penalties: soft exclusions -15 each (cap -30); missing must-have -10 each
 * Disqualifications: excluded_companies, excluded_titles, hard_dealbreakers, strict_remote -> cap <= 25.0, Grade D
 */

const DEFAULT_WEIGHTS = {
  skills: 0.35,
  title: 0.2,
  domain: 0.15,
  similarity: 0.15,
  constraints: 0.15,
};

const CURRENCY_RATES_TO_USD = {
  USD: 1.0,
  GBP: 1.27,
  EUR: 1.08,
  CAD: 0.73,
  AUD: 0.65,
  INR: 0.012,
};

const SENIORITY_RANK = {
  intern: 0,
  junior: 1,
  mid: 2,
  senior: 3,
  staff: 4,
  principal: 5,
  manager: 6,
  director: 7,
  executive: 8,
};

const REGION_SYNONYMS = {
  uk: ["uk", "united kingdom", "london", "britain", "england", "emea", "europe"],
  "united kingdom": ["uk", "united kingdom", "london", "britain", "england", "emea", "europe"],
  us: ["us", "usa", "united states", "america", "north america"],
  "united states": ["us", "usa", "united states", "america", "north america"],
  europe: ["europe", "eu", "emea", "uk", "germany", "france", "netherlands", "ireland"],
  eu: ["eu", "europe", "emea", "germany", "france", "netherlands", "ireland", "spain"],
  india: ["india", "bengaluru", "bangalore", "hyderabad", "mumbai", "pune", "delhi", "apac"],
  remote: ["remote", "worldwide", "global", "anywhere", "distributed"],
};

const STOPWORDS = new Set([
  "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have",
  "in", "is", "it", "of", "on", "or", "our", "that", "the", "their", "this", "to",
  "we", "will", "with", "you", "your", "about", "all", "also", "any", "can", "into",
  "more", "not", "other", "role", "team", "work", "working", "experience", "years",
]);

const REQ_HEADING_RE =
  /^\s*(?:#{1,4}\s*)?(?:required(?:\s+qualifications|\s+skills|\s+experience)?|requirements|minimum\s+qualifications|must\s+haves?|what\s+you(?:'ll)?\s+bring|qualifications|who\s+you\s+are)\s*:?\s*$/i;
const PREF_HEADING_RE =
  /^\s*(?:#{1,4}\s*)?(?:preferred(?:\s+qualifications|\s+skills|\s+experience)?|nice\s+to\s+haves?|bonus(?:\s+points|\s+skills)?|desirable|additional\s+qualifications|plus(?:es)?)\s*:?\s*$/i;
const OTHER_HEADING_RE =
  /^\s*(?:#{1,4}\s*)?(?:about\s+(?:us|the\s+role|the\s+company)|benefits|compensation|perks|equal\s+opportunity|how\s+to\s+apply|responsibilities|what\s+you(?:'ll)?\s+do)\s*:?\s*$/i;

function escapeRe(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function containsPhrase(text, phrase) {
  const clean = String(phrase || "").trim();
  if (!clean) return false;
  return new RegExp(`(?<![A-Za-z0-9_])${escapeRe(clean)}(?![A-Za-z0-9_])`, "i").test(text);
}

function splitJobSections(text) {
  const req = [];
  const pref = [];
  const gen = [];
  let bucket = "general";
  for (const line of String(text || "").split("\n")) {
    const s = line.trim();
    if (!s) continue;
    if (s.length <= 80 && REQ_HEADING_RE.test(s)) {
      bucket = "required";
      continue;
    }
    if (s.length <= 80 && PREF_HEADING_RE.test(s)) {
      bucket = "preferred";
      continue;
    }
    if (s.length <= 80 && OTHER_HEADING_RE.test(s)) {
      bucket = "general";
      continue;
    }
    if (bucket === "required") req.push(s);
    else if (bucket === "preferred") pref.push(s);
    else gen.push(s);
  }
  return [req.join("\n"), pref.join("\n"), gen.join("\n")];
}

function matchCoverage(jdSkills, candMap) {
  if (!jdSkills.length) return [1.0, [], []];
  const matched = [];
  const missing = [];
  let earned = 0;
  for (const sk of jdSkills) {
    if (candMap.has(sk)) {
      const prof = candMap.get(sk);
      matched.push([sk, prof]);
      earned += 0.65 + 0.35 * prof;
    } else {
      missing.push(sk);
    }
  }
  return [Math.min(1.0, earned / jdSkills.length), matched, missing];
}

function scoreSkills(job, profile, taxonomy, weight) {
  const candMap = new Map();
  const mustHave = new Set();
  for (const entry of profile.skills || []) {
    const name = typeof entry === "string" ? entry : entry.name;
    const prof = typeof entry === "string" ? 1.0 : Number(entry.proficiency ?? 1.0);
    const mh = typeof entry === "object" && Boolean(entry.must_have);
    const canon = taxonomy.normalizeSkill(name);
    if (!canon) continue;
    candMap.set(canon, Math.max(candMap.get(canon) || 0, prof));
    if (mh) mustHave.add(canon);
  }

  const fullJd = `${job.title || ""}\n${(job.tags || []).join(" ")}\n${job.description_text || ""}`.trim();
  const [reqText, prefText] = splitJobSections(job.description_text || "");
  const reqSkills = reqText ? taxonomy.extractSkills(reqText) : [];
  const prefSkills = (prefText ? taxonomy.extractSkills(prefText) : []).filter(
    (s) => !reqSkills.includes(s)
  );
  const allJdSkills = taxonomy.extractSkills(fullJd);
  const allJdSet = new Set(allJdSkills);

  const matchedSkills = [];
  let missingSkills = [];
  const evidence = [];
  let baseRatio = 0.55;

  if (reqSkills.length && prefSkills.length) {
    const [rc, rm, rmiss] = matchCoverage(reqSkills, candMap);
    const [pc, pm, pmiss] = matchCoverage(prefSkills, candMap);
    baseRatio = 0.72 * rc + 0.28 * pc;
    rm.forEach(([skill, proficiency]) => matchedSkills.push({ skill, matched_in: "required", proficiency }));
    pm.forEach(([skill, proficiency]) => matchedSkills.push({ skill, matched_in: "preferred", proficiency }));
    missingSkills = [...rmiss, ...pmiss];
    evidence.push(`Required matched: ${rm.length}/${reqSkills.length}; preferred: ${pm.length}/${prefSkills.length}.`);
  } else if (reqSkills.length) {
    const [rc, rm, rmiss] = matchCoverage(reqSkills, candMap);
    const extra = allJdSkills.filter((s) => !reqSkills.includes(s));
    const [ec, em] = matchCoverage(extra, candMap);
    baseRatio = extra.length ? 0.8 * rc + 0.2 * ec : rc;
    rm.forEach(([skill, proficiency]) => matchedSkills.push({ skill, matched_in: "required", proficiency }));
    em.forEach(([skill, proficiency]) => matchedSkills.push({ skill, matched_in: "general", proficiency }));
    missingSkills = rmiss;
    evidence.push(`Required skills matched: ${rm.length}/${reqSkills.length}.`);
  } else if (allJdSkills.length) {
    const [gc, gm, gmiss] = matchCoverage(allJdSkills, candMap);
    baseRatio = gc;
    gm.forEach(([skill, proficiency]) => matchedSkills.push({ skill, matched_in: "general", proficiency }));
    missingSkills = gmiss;
    evidence.push(`Skills matched: ${gm.length}/${allJdSkills.length}.`);
  } else {
    evidence.push("No taxonomy skills detected in posting (neutral baseline).");
  }

  const jdCerts = taxonomy.extractCertifications(fullJd);
  const candCerts = (profile.certifications || []).map((c) => taxonomy.normalizeCert(c)).filter(Boolean);
  let certBonus = 0;
  const matchedCerts = jdCerts.filter((jc) => candCerts.some((cc) => taxonomy.areCertsEquivalent(cc, jc)));
  if (jdCerts.length && matchedCerts.length) {
    certBonus = Math.min(12.0, 12.0 * (matchedCerts.length / jdCerts.length));
    evidence.push(`Certifications matched: ${matchedCerts.join(", ")}.`);
  }

  const penalties = [];
  const fullLower = fullJd.toLowerCase();
  for (const mh of mustHave) {
    if (!allJdSet.has(mh) && !fullLower.includes(mh)) {
      penalties.push([10.0, `Must-have skill absent: '${mh}' (-10.0)`]);
    }
  }
  for (const kw of profile.must_have_keywords || []) {
    const clean = String(kw || "").trim().toLowerCase();
    if (clean && !fullLower.includes(clean)) {
      penalties.push([10.0, `Must-have keyword absent: '${kw}' (-10.0)`]);
    }
  }

  const score = Math.max(0, Math.min(100, Math.round((baseRatio * 100 + certBonus) * 100) / 100));
  return {
    dim: { name: "skills", score, weight, weighted_contribution: Math.round(score * weight * 100) / 100, evidence },
    matchedSkills,
    missingSkills,
    penalties,
  };
}

function titleTokens(t) {
  const stop = new Set(["of", "and", "the", "for", "in", "to"]);
  return new Set((String(t || "").toLowerCase().match(/[a-z0-9+#.]+/g) || []).filter((x) => x.length > 1 && !stop.has(x)));
}

function charBigrams(t) {
  const clean = String(t || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  if (clean.length < 2) return new Set(clean ? [clean] : []);
  const set = new Set();
  for (let i = 0; i < clean.length - 1; i++) set.add(clean.slice(i, i + 2));
  return set;
}

function pairSimilarity(a, b) {
  const ta = titleTokens(a);
  const tb = titleTokens(b);
  let interT = 0;
  for (const x of ta) if (tb.has(x)) interT++;
  const unionT = ta.size + tb.size - interT;
  const jaccard = unionT > 0 ? interT / unionT : 0;

  const ba = charBigrams(a);
  const bb = charBigrams(b);
  let interB = 0;
  for (const x of ba) if (bb.has(x)) interB++;
  const dice = ba.size + bb.size > 0 ? (2 * interB) / (ba.size + bb.size) : 0;
  return 0.65 * jaccard + 0.35 * dice;
}

function scoreTitle(job, profile, taxonomy, weight) {
  const evidence = [];
  const jobVars = taxonomy.expandTitleSynonyms(job.title || "");
  let titleRatio = 0.6;

  if ((profile.target_titles || []).length) {
    let bestSim = 0;
    let bestTarget = profile.target_titles[0];
    for (const target of profile.target_titles) {
      const tVars = taxonomy.expandTitleSynonyms(target);
      for (const tv of tVars) {
        for (const jv of jobVars.length ? jobVars : [String(job.title || "").toLowerCase()]) {
          const sim = pairSimilarity(tv, jv);
          if (sim > bestSim) {
            bestSim = sim;
            bestTarget = target;
          }
        }
      }
    }
    titleRatio = bestSim;
    evidence.push(`Best title match: '${job.title}' vs '${bestTarget}' (${Math.round(titleRatio * 100)}%).`);
  } else {
    evidence.push("No target titles configured (neutral title baseline).");
  }

  const cs = String(profile.seniority || "unknown").toLowerCase();
  const js = String(job.inferred_seniority || "unknown").toLowerCase();
  let senRatio = 0.72;
  if (cs in SENIORITY_RANK && js in SENIORITY_RANK) {
    const diff = Math.abs(SENIORITY_RANK[cs] - SENIORITY_RANK[js]);
    senRatio = diff === 0 ? 1.0 : diff === 1 ? 0.85 : diff === 2 ? 0.6 : diff === 3 ? 0.35 : 0.1;
    evidence.push(`Seniority: candidate ${cs} vs role ${js}.`);
  }

  const ct = String(profile.track || "any").toLowerCase();
  const jt = String(job.inferred_track || "unknown").toLowerCase();
  let trkRatio = 0.8;
  if (!["any", "unknown"].includes(ct) && !["any", "unknown"].includes(jt)) {
    if (ct === jt) trkRatio = 1.0;
    else if ((ct === "hybrid" || jt === "hybrid") && [ct, jt].every((x) => ["hybrid", "ic", "management"].includes(x))) trkRatio = 0.85;
    else trkRatio = 0.45;
  }

  const altitude = 0.65 * senRatio + 0.35 * trkRatio;
  let combined = 0.7 * titleRatio + 0.3 * altitude;

  if (job.min_years_required != null) {
    let yrsRatio = 0.7;
    if (profile.years_experience != null) {
      const cy = Number(profile.years_experience);
      const mr = Number(job.min_years_required);
      if (cy >= mr) yrsRatio = job.max_years_required != null && cy > job.max_years_required + 6 ? 0.7 : 1.0;
      else yrsRatio = mr - cy <= 1.5 ? 0.8 : mr - cy <= 3 ? 0.55 : 0.25;
      evidence.push(`Experience: ${cy} yrs vs ${mr}+ yrs required.`);
    }
    combined = 0.55 * titleRatio + 0.25 * altitude + 0.2 * yrsRatio;
  }

  const score = Math.max(0, Math.min(100, Math.round(combined * 10000) / 100));
  return { name: "title", score, weight, weighted_contribution: Math.round(score * weight * 100) / 100, evidence };
}

function scoreDomain(job, profile, weight) {
  const evidence = [];
  const combined = `${job.title || ""}\n${job.company || ""}\n${(job.tags || []).join(" ")}\n${job.description_text || ""}`;

  let domScore = null;
  if ((profile.domains || []).length) {
    let weightedHits = 0;
    const matched = [];
    for (const pref of profile.domains) {
      const terms = pref.keywords?.length ? pref.keywords : [pref.name];
      let hits = 0;
      for (const kw of terms) if (containsPhrase(combined, kw)) hits++;
      if (hits > 0) {
        weightedHits += hits * Number(pref.weight ?? 1.0);
        matched.push(`${pref.name} (${hits})`);
      }
    }
    domScore = 100 * (1 - Math.exp(-0.45 * weightedHits));
    evidence.push(matched.length ? `Domain matches: ${matched.join(", ")}.` : "No configured domain keywords matched.");
  }

  let empScore = null;
  const prefEmp = profile.preferred_employer_types || [];
  const avoidEmp = profile.avoided_employer_types || [];
  if (prefEmp.length || avoidEmp.length) {
    const emp = String(job.inferred_employer_type || "unknown").toLowerCase();
    if (avoidEmp.includes(emp)) {
      empScore = 15;
      evidence.push(`Avoided employer archetype: ${emp}.`);
    } else if (prefEmp.includes(emp)) {
      empScore = 98;
      evidence.push(`Preferred employer archetype: ${emp}.`);
    } else {
      empScore = 65;
    }
  }

  let raw = 60;
  if (domScore != null && empScore != null) raw = 0.7 * domScore + 0.3 * empScore;
  else if (domScore != null) raw = domScore;
  else if (empScore != null) raw = empScore;
  else evidence.push("No domain preferences configured (neutral baseline).");

  const score = Math.max(0, Math.min(100, Math.round(raw * 100) / 100));
  return { name: "domain", score, weight, weighted_contribution: Math.round(score * weight * 100) / 100, evidence };
}

function tokenizeNgrams(text) {
  const uni = (String(text || "").toLowerCase().match(/[a-z0-9][a-z0-9+#.-]+/g) || []).filter(
    (t) => !STOPWORDS.has(t)
  );
  const bi = [];
  for (let i = 0; i < uni.length - 1; i++) bi.push(`${uni[i]}_${uni[i + 1]}`);
  return [...uni, ...bi];
}

function buildCorpusIndex(jobs) {
  const docs = jobs.map((j) =>
    tokenizeNgrams(`${j.title || ""} ${j.department || ""} ${(j.tags || []).join(" ")} ${j.description_text || ""}`)
  );
  const df = new Map();
  let totalLen = 0;
  for (const toks of docs) {
    totalLen += toks.length;
    const seen = new Set(toks);
    for (const t of seen) df.set(t, (df.get(t) || 0) + 1);
  }
  const n = docs.length;
  const avgDl = n > 0 ? totalLen / n : 1;
  const idf = (term) => (n <= 1 ? (term.includes("_") ? 1.4 : 1.0) : Math.log((n + 1) / ((df.get(term) || 0) + 1)) + 1);

  return {
    score(docIndex, queryTokens, weight) {
      const dTokens = docs[docIndex] || [];
      if (!queryTokens.length || !dTokens.length) {
        return {
          name: "similarity",
          score: 50,
          weight,
          weighted_contribution: Math.round(50 * weight * 100) / 100,
          evidence: ["Insufficient text for lexical similarity (neutral)."],
        };
      }
      const qTf = new Map();
      for (const t of queryTokens) qTf.set(t, (qTf.get(t) || 0) + 1);
      const dTf = new Map();
      for (const t of dTokens) dTf.set(t, (dTf.get(t) || 0) + 1);

      let dot = 0;
      let qNormSq = 0;
      let dNormSq = 0;
      for (const [t, c] of qTf.entries()) {
        const w = (1 + Math.log(c)) * idf(t);
        qNormSq += w * w;
        if (dTf.has(t)) dot += w * ((1 + Math.log(dTf.get(t))) * idf(t));
      }
      for (const [t, c] of dTf.entries()) {
        const w = (1 + Math.log(c)) * idf(t);
        dNormSq += w * w;
      }
      const cosine = qNormSq > 0 && dNormSq > 0 ? Math.min(1, dot / (Math.sqrt(qNormSq) * Math.sqrt(dNormSq))) : 0;

      // Normalised BM25
      const k1 = 1.5;
      const b = 0.75;
      const dl = Math.max(1, dTokens.length);
      let rawBm25 = 0;
      let maxBm25 = 0;
      for (const t of qTf.keys()) {
        const iVal = idf(t);
        maxBm25 += iVal;
        const tf = dTf.get(t) || 0;
        if (tf > 0) {
          rawBm25 += (iVal * (tf * (k1 + 1))) / (tf + k1 * (1 - b + b * (dl / Math.max(1, avgDl))));
        }
      }
      const bm25 = maxBm25 > 0 ? Math.min(1, rawBm25 / maxBm25) : 0;
      const blended = Math.max(0, Math.min(1, 0.55 * cosine + 0.45 * bm25));
      const score = Math.max(0, Math.min(100, Math.round(100 * Math.pow(blended, 0.65) * 100) / 100));
      return {
        name: "similarity",
        score,
        weight,
        weighted_contribution: Math.round(score * weight * 100) / 100,
        evidence: [`TF-IDF cosine=${cosine.toFixed(2)}, BM25=${bm25.toFixed(2)} (corpus=${Math.max(1, n)}).`],
      };
    },
  };
}

function scoreConstraints(job, profile, weight) {
  const prefs = profile.preferred_work_modes?.length ? profile.preferred_work_modes : ["any"];
  const wm = String(job.work_mode || "unknown").toLowerCase();
  let wmRatio = 0.7;
  let wmNote = "Work mode unspecified (neutral).";
  const disqualifications = [];

  if (profile.strict_remote && (wm === "onsite" || wm === "hybrid")) {
    wmRatio = 0;
    wmNote = `Work mode '${wm}' violates strict_remote.`;
    disqualifications.push(`Strict remote required, but role is ${wm}.`);
  } else if (prefs.includes("any") || prefs.includes(wm)) {
    wmRatio = 1.0;
    wmNote = `Work mode '${wm}' matches preference.`;
  } else if (wm === "hybrid" && prefs.includes("remote")) {
    wmRatio = 0.45;
    wmNote = "Hybrid role vs remote preference.";
  } else if (wm !== "unknown") {
    wmRatio = 0.2;
    wmNote = `Work mode '${wm}' outside preferences.`;
  }

  // Location compatibility
  let locRatio = 0.85;
  let locNote = "No location filter set.";
  const prefLocs = (profile.preferred_locations || []).filter(Boolean);
  if (prefLocs.length) {
    const locText = `${job.location || ""} ${job.title || ""}`.toLowerCase();
    if (!String(job.location || "").trim()) {
      locRatio = wm === "remote" ? 0.9 : 0.7;
      locNote = "Location unspecified (neutral).";
    } else if (/worldwide|global|anywhere/.test(locText)) {
      locRatio = 1.0;
      locNote = `Location '${job.location}' is globally compatible.`;
    } else {
      const matched = prefLocs.find((p) => {
        const pl = p.trim().toLowerCase();
        const aliases = REGION_SYNONYMS[pl] || [pl];
        return aliases.some((a) => locText.includes(a));
      });
      if (matched) {
        locRatio = 1.0;
        locNote = `Location '${job.location}' matches '${matched}'.`;
      } else {
        locRatio = wm === "remote" ? 0.55 : 0.2;
        locNote = `Location '${job.location}' outside preferred regions.`;
      }
    }
  }

  // Salary floor with FX conversion & neutral unlisted handling
  let salRatio = 0.85;
  let salNote = "No minimum salary floor configured.";
  const floor = Number(profile.min_salary || 0);
  if (floor > 0) {
    if (job.salary_min == null && job.salary_max == null) {
      salRatio = 0.75;
      salNote = "Compensation not listed (neutral score applied).";
    } else {
      const ref = Number(job.salary_max ?? job.salary_min ?? 0);
      const jCurr = String(job.salary_currency || profile.salary_currency || "USD").toUpperCase();
      const pCurr = String(profile.salary_currency || "USD").toUpperCase();
      const rFrom = CURRENCY_RATES_TO_USD[jCurr];
      const rTo = CURRENCY_RATES_TO_USD[pCurr];
      if (!rFrom || !rTo) {
        salRatio = 0.75;
        salNote = `Unmapped currency '${jCurr}' (neutral).`;
      } else {
        const converted = (ref * rFrom) / rTo;
        if (converted >= floor) {
          salRatio = 1.0;
          salNote = `Compensation (${jCurr} ${ref.toLocaleString()}) meets floor.`;
        } else {
          salRatio = Math.max(0.1, Math.pow(Math.max(0, converted / floor), 1.5));
          salNote = `Compensation (${jCurr} ${ref.toLocaleString()}) below floor (${pCurr} ${floor.toLocaleString()}).`;
        }
      }
    }
  }

  const score = Math.max(0, Math.min(100, Math.round((0.4 * wmRatio + 0.3 * locRatio + 0.3 * salRatio) * 10000) / 100));
  const fullText = `${job.title || ""}\n${job.company || ""}\n${job.location || ""}\n${job.description_text || ""}`;
  const penalties = [];

  const compLower = String(job.company || "").trim().toLowerCase();
  for (const ec of profile.excluded_companies || []) {
    const clean = String(ec || "").trim().toLowerCase();
    if (clean && (compLower === clean || compLower.includes(clean))) {
      disqualifications.push(`Excluded company matched: '${ec}'.`);
    }
  }
  for (const db of profile.hard_dealbreakers || []) {
    if (containsPhrase(fullText, db)) {
      disqualifications.push(`Hard dealbreaker triggered: '${db}'.`);
    }
  }
  for (const et of profile.excluded_titles || []) {
    if (containsPhrase(job.title || "", et)) {
      disqualifications.push(`Excluded title matched: '${et}'.`);
      break;
    }
  }
  for (const se of profile.soft_exclusions || []) {
    if (containsPhrase(fullText, se)) {
      penalties.push([15.0, `Soft exclusion: '${se}' (-15.0)`]);
    }
  }

  return {
    dim: {
      name: "constraints",
      score,
      weight,
      weighted_contribution: Math.round(score * weight * 100) / 100,
      evidence: [wmNote, locNote, salNote],
    },
    penalties,
    disqualifications,
  };
}

function gradeFor(score, disqualified) {
  if (disqualified) return "D";
  if (score >= 80) return "A";
  if (score >= 65) return "B";
  if (score >= 45) return "C";
  return "D";
}

export function normalizeWeights(rawWeights) {
  const src = rawWeights || DEFAULT_WEIGHTS;
  const w = {
    skills: Math.max(0, Number(src.skills ?? DEFAULT_WEIGHTS.skills)),
    title: Math.max(0, Number(src.title ?? DEFAULT_WEIGHTS.title)),
    domain: Math.max(0, Number(src.domain ?? DEFAULT_WEIGHTS.domain)),
    similarity: Math.max(0, Number(src.similarity ?? DEFAULT_WEIGHTS.similarity)),
    constraints: Math.max(0, Number(src.constraints ?? DEFAULT_WEIGHTS.constraints)),
  };
  const total = w.skills + w.title + w.domain + w.similarity + w.constraints;
  if (total <= 0) return { ...DEFAULT_WEIGHTS };
  return {
    skills: w.skills / total,
    title: w.title / total,
    domain: w.domain / total,
    similarity: w.similarity / total,
    constraints: w.constraints / total,
  };
}

/**
 * Normalise a user-pasted custom job description into the catalog job shape.
 */
export function normalizeCustomJob({ title, company, location, work_mode, salary_min, salary_max, salary_currency, url, description_text }) {
  const cleanTitle = String(title || "Custom Role").trim() || "Custom Role";
  const cleanCompany = String(company || "Custom Company").trim() || "Custom Company";
  const cleanLoc = String(location || "").trim();
  const cleanDesc = String(description_text || "").trim();
  const combined = `${cleanTitle}\n${cleanCompany}\n${cleanLoc}\n${cleanDesc}`;

  let wm = String(work_mode || "unknown").toLowerCase();
  if (wm === "unknown" || !wm) {
    if (/\b(?:not remote|onsite only|on-site only|in-office only)\b/i.test(combined)) wm = "onsite";
    else if (/\bhybrid\b/i.test(combined)) wm = "hybrid";
    else if (/\bremote\b/i.test(combined)) wm = "remote";
    else if (/\bon-?site|in-office\b/i.test(combined)) wm = "onsite";
    else wm = "unknown";
  }

  let seniority = "unknown";
  if (/\b(?:ciso|cto|cio|ceo|chief\s+\w+\s+officer|vp\b|vice president|svp|evp|head of)\b/i.test(cleanTitle)) seniority = "executive";
  else if (/\b(?:senior director|director|dir\.)\b/i.test(cleanTitle)) seniority = "director";
  else if (/\b(?:engineering manager|security manager|product manager|group manager|manager)\b/i.test(cleanTitle)) seniority = "manager";
  else if (/\b(?:principal|distinguished|fellow)\b/i.test(cleanTitle)) seniority = "principal";
  else if (/\b(?:senior staff|staff)\b/i.test(cleanTitle)) seniority = "staff";
  else if (/\b(?:senior|sr\.?|lead|architect)\b/i.test(cleanTitle)) seniority = "senior";
  else if (/\b(?:intern|internship|co-op|student)\b/i.test(cleanTitle)) seniority = "intern";
  else if (/\b(?:junior|jr\.?|entry[- ]level|associate|graduate|tier\s*1|l1)\b/i.test(cleanTitle)) seniority = "junior";
  else if (/\b(?:mid[- ]level|intermediate|ii|iii)\b/i.test(cleanTitle)) seniority = "mid";

  let track = "unknown";
  if (/\bplayer-?coach|hands-on leader\b/i.test(combined)) track = "hybrid";
  else if (/\badvisor|advisory|vciso|consultant\b/i.test(cleanTitle)) track = "advisory";
  else if (/\bdirector|manager|head of|vp\b|people management\b/i.test(combined)) track = "management";
  else if (/\bengineer|architect|researcher|scientist|developer\b/i.test(combined)) track = "ic";

  let employerType = "unknown";
  if (/\bmssp|managed soc\b/i.test(combined)) employerType = "mssp";
  else if (/\banthropic|openai|cohere|mistral|perplexity|frontier ai|foundation model\b/i.test(combined)) employerType = "ai_lab";
  else if (/\bcloudflare|crowdstrike|wiz\b|snyk|datadog|okta|cybersecurity platform\b/i.test(combined)) employerType = "security_vendor";
  else if (/\bstripe|linear|vercel|figma|notion|saas|developer platform\b/i.test(combined)) employerType = "tech_saas";

  const yrsMatch = cleanDesc.match(/\b(\d{1,2})\s*(?:[-–—]|to)\s*(\d{1,2})\+?\s*years?\b/i)
    || cleanDesc.match(/\b(\d{1,2})\+?\s*years?\s+of\b/i);
  const minYrs = yrsMatch ? parseInt(yrsMatch[1], 10) : null;
  const maxYrs = yrsMatch && yrsMatch[2] ? parseInt(yrsMatch[2], 10) : null;

  const nowIso = new Date().toISOString();
  const rawUrl = String(url || "").trim();
  let safeUrl = "";
  if (rawUrl) {
    try {
      const parsed = new URL(rawUrl);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        safeUrl = parsed.toString();
      }
    } catch {
      safeUrl = "";
    }
  }
  if (!safeUrl) {
    safeUrl = `custom://jd/${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
  }

  return {
    id: `custom-${Date.now()}`,
    canonical_url: safeUrl,
    source_name: "custom_jd",
    source_type: "custom",
    sources: ["custom_jd"],
    company: cleanCompany,
    title: cleanTitle,
    location: cleanLoc,
    department: "",
    work_mode: wm,
    inferred_seniority: seniority,
    inferred_track: track,
    inferred_employer_type: employerType,
    min_years_required: minYrs,
    max_years_required: maxYrs,
    salary_min: salary_min ? Number(salary_min) : null,
    salary_max: salary_max ? Number(salary_max) : null,
    salary_currency: salary_currency || (salary_min || salary_max ? "USD" : null),
    description_text: cleanDesc,
    tags: ["Custom JD"],
    posted_at: nowIso,
    last_seen_at: nowIso,
    is_custom: true,
  };
}

/**
 * Score an entire catalog of normalised jobs against a CandidateProfile deterministically.
 */
export function scoreCatalog(jobs, profile, taxonomy, customWeights = null) {
  if (!jobs?.length) return [];
  const weights = normalizeWeights(customWeights);
  const index = buildCorpusIndex(jobs);
  const profileDoc = [
    profile.headline || "",
    profile.summary || "",
    ...(profile.target_titles || []),
    ...(profile.skills || []).map((s) => (typeof s === "string" ? s : s.name)),
    ...(profile.certifications || []),
    ...(profile.domains || []).flatMap((d) => [d.name, ...(d.keywords || [])]),
    profile.raw_resume_text || "",
  ].join("\n");
  const queryTokens = tokenizeNgrams(profileDoc);

  return jobs
    .map((job, idx) => {
      const sk = scoreSkills(job, profile, taxonomy, weights.skills);
      const ti = scoreTitle(job, profile, taxonomy, weights.title);
      const dm = scoreDomain(job, profile, weights.domain);
      const sm = index.score(idx, queryTokens, weights.similarity);
      const cn = scoreConstraints(job, profile, weights.constraints);

      const dimensions = {
        skills: sk.dim,
        title: ti,
        domain: dm,
        similarity: sm,
        constraints: cn.dim,
      };

      const weightedRaw =
        sk.dim.score * weights.skills +
        ti.score * weights.title +
        dm.score * weights.domain +
        sm.score * weights.similarity +
        cn.dim.score * weights.constraints;

      const allPenalties = [...cn.penalties, ...sk.penalties];
      const totalPenalty = Math.min(30, allPenalties.reduce((acc, [v]) => acc + v, 0));
      const disqualified = cn.disqualifications.length > 0;
      let adjusted = Math.max(0, Math.min(100, weightedRaw - totalPenalty));
      if (disqualified) adjusted = Math.min(adjusted, 25.0);

      const finalScore = Math.round(adjusted * 100) / 100;
      const grade = gradeFor(finalScore, disqualified);

      const labels = { A: "Strong Fit", B: "Good Fit", C: "Partial Fit", D: "Low Fit" };
      const summary = disqualified
        ? `Grade D (Disqualified, capped at ${finalScore.toFixed(1)}/100): ${cn.disqualifications.join("; ")}`
        : `Grade ${grade} (${labels[grade]}, ${finalScore.toFixed(1)}/100) — ` +
          (sk.matchedSkills.length
            ? `Matched ${sk.matchedSkills.slice(0, 5).map((m) => m.skill).join(", ")}.`
            : "Review dimension breakdown for details.");

      return {
        job,
        fitment: {
          deterministic_score: finalScore,
          final_score: finalScore,
          grade,
          disqualified,
          disqualification_reasons: cn.disqualifications,
          penalties_applied: allPenalties.map(([, msg]) => msg),
          dimensions,
          matched_skills: sk.matchedSkills,
          missing_skills: sk.missingSkills,
          summary,
          llm_analysis: null,
        },
      };
    })
    .sort((a, b) => b.fitment.final_score - a.fitment.final_score);
}

/**
 * Build a deterministic, evidence-backed Tailored Resume Brief for a selected job.
 * Optionally integrates Stage 2 BYOK AI Deep Review tips when fitment.llm_analysis is present.
 */
export function buildTailoredResumeBrief(job = {}, fitment = {}, profile = {}) {
  const roleTitle = String(job.title || "Target Role").trim() || "Target Role";
  const company = String(job.company || "Target Company").trim() || "Target Company";
  const grade = String(fitment.grade || "C");
  const score = Number.isFinite(Number(fitment.final_score)) ? Number(fitment.final_score) : 0;

  const matchedSkills = Array.isArray(fitment.matched_skills) ? [...fitment.matched_skills] : [];
  matchedSkills.sort((a, b) => {
    const reqRank = (m) => (m?.matched_in === "required" ? 2 : m?.matched_in === "preferred" ? 1 : 0);
    return reqRank(b) - reqRank(a) || Number(b?.proficiency ?? 0) - Number(a?.proficiency ?? 0);
  });

  const missingSkills = Array.from(
    new Set((Array.isArray(fitment.missing_skills) ? fitment.missing_skills : []).map((s) => String(s || "").trim()).filter(Boolean))
  );

  // Determine domain overlaps directly against the posting for concrete evidence
  const combinedJobText = `${job.title || ""}\n${job.company || ""}\n${(job.tags || []).join(" ")}\n${job.description_text || ""}`;
  const matchedDomains = [];
  for (const dom of profile.domains || []) {
    const terms = dom?.keywords?.length ? dom.keywords : dom?.name ? [dom.name] : [];
    const hits = terms.filter((kw) => containsPhrase(combinedJobText, kw));
    if (hits.length) {
      matchedDomains.push({
        name: String(dom.name || "Target Domain"),
        hits: hits.slice(0, 4),
        weight: Number(dom.weight ?? 1.0),
      });
    }
  }
  matchedDomains.sort((a, b) => b.hits.length * b.weight - a.hits.length * a.weight);

  const strengths = [];
  const usedLabels = new Set();
  const pushStrength = (label, evidence, bulletAngle) => {
    const key = label.toLowerCase();
    if (usedLabels.has(key) || strengths.length >= 3) return;
    usedLabels.add(key);
    strengths.push({ label, evidence, bulletAngle });
  };

  // 1. Top required / high-proficiency matched skill cluster
  const requiredMatches = matchedSkills.filter((m) => m?.matched_in === "required").map((m) => m.skill);
  const topSkillNames = matchedSkills.map((m) => m?.skill).filter(Boolean);
  if (requiredMatches.length) {
    const primary = requiredMatches.slice(0, 3);
    pushStrength(
      `Core required match: ${primary.join(", ")}`,
      `Directly matches ${requiredMatches.length} required skill${requiredMatches.length === 1 ? "" : "s"} in the posting.`,
      `Lead your top experience section with a quantified ${primary.join(" / ")} delivery outcome directly relevant to ${roleTitle} at ${company}.`
    );
  } else if (topSkillNames.length) {
    const primary = topSkillNames.slice(0, 3);
    pushStrength(
      `Matched technical stack: ${primary.join(", ")}`,
      `Overlaps with ${topSkillNames.length} skill${topSkillNames.length === 1 ? "" : "s"} extracted from the role description.`,
      `Open your most recent role with concrete architecture, scale, or impact metrics showcasing ${primary.join(", ")}.`
    );
  }

  // 2. Domain overlap strength
  if (matchedDomains.length) {
    const topDom = matchedDomains[0];
    pushStrength(
      `Domain alignment: ${topDom.name}`,
      `Matched domain terms in posting: ${topDom.hits.join(", ")}.`,
      `Mirror ${company}'s problem space by framing 1–2 bullets around ${topDom.name} outcomes (${topDom.hits.slice(0, 3).join(", ")}).`
    );
  }

  // 3. Secondary matched skills cluster or certification match
  const certEvidence = (fitment.dimensions?.skills?.evidence || []).find((e) =>
    /^Certifications matched:/i.test(String(e))
  );
  if (certEvidence) {
    pushStrength(
      "Verified certification alignment",
      certEvidence,
      `Keep ${certEvidence.replace(/^Certifications matched:\s*/i, "").replace(/\.$/, "")} prominent in your resume header for immediate recruiter triage.`
    );
  }

  if (strengths.length < 3 && topSkillNames.length > 3) {
    const secondary = topSkillNames.slice(3, 6);
    pushStrength(
      `Supporting stack depth: ${secondary.join(", ")}`,
      `Additional matched capabilities reinforcing end-to-end ownership.`,
      `Weave ${secondary.join(", ")} into cross-functional delivery bullets to demonstrate breadth alongside core depth.`
    );
  }

  // 4. Seniority / title altitude alignment if still under 3 strengths
  const titleDim = fitment.dimensions?.title;
  if (strengths.length < 3 && titleDim && Number(titleDim.score) >= 60) {
    const sen = profile.seniority && profile.seniority !== "unknown" ? profile.seniority : "target";
    const yrsNote = profile.years_experience != null ? `${profile.years_experience}+ years` : "proven";
    pushStrength(
      `Role & seniority alignment (${Math.round(Number(titleDim.score))}/100)`,
      (titleDim.evidence || []).join(" ") || `Aligned with ${roleTitle} scope.`,
      `Anchor your summary at ${sen} altitude (${yrsNote} experience), highlighting technical scope, stakeholder influence, and measurable business outcomes.`
    );
  }

  // Graceful fallback if posting had sparse extracted skills
  if (!strengths.length) {
    const fallbackSkills = (profile.skills || [])
      .slice(0, 3)
      .map((s) => (typeof s === "string" ? s : s.name))
      .filter(Boolean);
    pushStrength(
      "Transferable core background",
      fitment.summary || "Review job description keywords to align phrasing.",
      fallbackSkills.length
        ? `Highlight measurable deliverables using ${fallbackSkills.join(", ")} and mirror the exact terminology used in ${company}'s posting.`
        : `Mirror the core responsibilities of ${roleTitle} in your top 3 resume bullets with concrete, quantified outcomes.`
    );
  }

  const gaps = missingSkills.slice(0, 5).map((skill) => ({
    skill,
    action: `Surface hands-on '${skill}' evidence if possessed, or bridge with an adjacent project example in your summary/cover note.`,
  }));

  const watchouts = [
    ...(Array.isArray(fitment.disqualification_reasons) ? fitment.disqualification_reasons : []),
    ...(Array.isArray(fitment.penalties_applied) ? fitment.penalties_applied : []),
  ];

  const llm = fitment.llm_analysis || null;
  const aiTailoringTips = Array.isArray(llm?.resume_tailoring_tips)
    ? llm.resume_tailoring_tips.map((x) => String(x).trim()).filter(Boolean)
    : [];
  const aiTalkingPoints = Array.isArray(llm?.talking_points)
    ? llm.talking_points.map((x) => String(x).trim()).filter(Boolean)
    : [];
  const isAiUpgraded = Boolean(llm && (aiTailoringTips.length || aiTalkingPoints.length || llm.rationale));

  const headlineAngle = topSkillNames.length
    ? `Position as a ${profile.seniority && profile.seniority !== "unknown" ? profile.seniority : "hands-on"} candidate bringing ${topSkillNames.slice(0, 3).join(", ")}${matchedDomains.length ? ` across ${matchedDomains[0].name}` : ""} for ${roleTitle} at ${company}.`
    : `Tailor your opening summary directly to ${roleTitle} at ${company}, leading with measurable delivery outcomes.`;

  const mdLines = [
    `# Tailored Resume Brief: ${roleTitle} — ${company}`,
    "",
    `- **Fitment:** Grade ${grade} (${score.toFixed(1)}/100)`,
    job.work_mode ? `- **Work Mode / Location:** ${job.work_mode}${job.location ? ` · ${job.location}` : ""}` : "",
    /^https?:\/\//i.test(String(job.canonical_url || "")) ? `- **Role URL:** ${job.canonical_url}` : "",
    `- **Positioning Angle:** ${headlineAngle}`,
    "",
    "## Top Matched Strengths & Suggested Bullet Angles",
    ...strengths.map((s, i) => `${i + 1}. **${s.label}** — ${s.bulletAngle} _(${s.evidence})_`),
  ].filter((line) => line !== "");

  if (gaps.length) {
    mdLines.push("", "## Missing Skills / Keywords to Address");
    for (const g of gaps) {
      mdLines.push(`- **${g.skill}:** ${g.action}`);
    }
  } else {
    mdLines.push("", "## Missing Skills / Keywords to Address", "- No major taxonomy skill gaps detected for this posting.");
  }

  if (watchouts.length) {
    mdLines.push("", "## Guardrail Watch-Outs");
    for (const w of watchouts) mdLines.push(`- ${w}`);
  }

  if (isAiUpgraded) {
    mdLines.push("", `## AI Deep Review Upgrade (${llm.provider} / ${llm.model})`);
    if (llm.rationale) mdLines.push(`- **Rationale:** ${llm.rationale}`);
    for (const tip of aiTailoringTips) mdLines.push(`- **Tailoring Tip:** ${tip}`);
    for (const tp of aiTalkingPoints) mdLines.push(`- **Interview Talking Point:** ${tp}`);
  }

  return {
    roleTitle,
    company,
    grade,
    score,
    headlineAngle,
    strengths: strengths.slice(0, 3),
    gaps,
    watchouts,
    aiTailoringTips,
    aiTalkingPoints,
    isAiUpgraded,
    markdown: mdLines.join("\n") + "\n",
  };
}

