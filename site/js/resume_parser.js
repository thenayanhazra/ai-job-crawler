/**
 * 100% Local In-Browser Resume & Profile Parser (.pdf, .docx, .md, .txt, .json, .yaml)
 * Zero server uploads — every file is parsed strictly inside the user's browser.
 */

const PDFJS_CDN = "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.8.69/build/pdf.min.mjs";
const PDFJS_WORKER_CDN = "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.8.69/build/pdf.worker.min.mjs";

const CONTEXTUAL_ONLY = new Set(["go", "c", "r"]);

function escapeRegExp(str) {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * Compile boundary-aware skill regex matching Python SkillTaxonomy semantics.
 */
export function buildTaxonomyMatcher(taxonomyData) {
  const skillsRaw = taxonomyData?.skills || {};
  const certsRaw = taxonomyData?.certifications || {};
  const roleGroupsRaw = taxonomyData?.role_synonyms || {};

  const aliasToCanonical = new Map();
  const skillPatterns = new Map();
  const skillCategories = new Map();

  for (const [canonRaw, entry] of Object.entries(skillsRaw)) {
    const canon = String(canonRaw).trim().toLowerCase();
    if (!canon) continue;
    const cat = String(entry?.category || "other").trim().toLowerCase();
    skillCategories.set(canon, cat);
    aliasToCanonical.set(canon, canon);

    const patterns = [];
    const tokens = [canon, ...((entry?.aliases || []).map((a) => String(a).trim().toLowerCase()))];
    for (const tok of tokens) {
      if (!tok) continue;
      aliasToCanonical.set(tok, canon);
      if (CONTEXTUAL_ONLY.has(tok)) continue;
      const esc = escapeRegExp(tok);
      const isShortAlpha = tok.length <= 2 && /^[a-z]+$/.test(tok);
      const pat = isShortAlpha
        ? new RegExp(`(?<![A-Za-z0-9_.\\-])${esc}(?![A-Za-z0-9_+#.\\-])`, "i")
        : new RegExp(`(?<![A-Za-z0-9_])${esc}(?![A-Za-z0-9_+#])`, "i");
      patterns.push(pat);
    }
    skillPatterns.set(canon, patterns);
  }

  const certAliasToCanonical = new Map();
  const certEquivalents = new Map();
  const certPatterns = new Map();

  for (const [canonRaw, entry] of Object.entries(certsRaw)) {
    const canon = String(canonRaw).trim();
    if (!canon) continue;
    certAliasToCanonical.set(canon.toLowerCase(), canon);
    certEquivalents.set(canon, new Set());
    const pats = [];
    for (const tok of [canon, ...((entry?.aliases || []).map((a) => String(a).trim()))]) {
      if (!tok) continue;
      certAliasToCanonical.set(tok.toLowerCase(), canon);
      const esc = escapeRegExp(tok);
      const flags = tok.length <= 5 && /^[A-Z]+$/.test(tok) ? "" : "i";
      pats.push(new RegExp(`(?<![A-Za-z0-9_])${esc}(?![A-Za-z0-9_+#])`, flags));
    }
    certPatterns.set(canon, pats);
  }

  for (const [canonRaw, entry] of Object.entries(certsRaw)) {
    const canon = String(canonRaw).trim();
    for (const eqRaw of entry?.equivalents || []) {
      const eq = certAliasToCanonical.get(String(eqRaw).trim().toLowerCase()) || String(eqRaw).trim();
      if (eq && eq !== canon) {
        if (!certEquivalents.has(canon)) certEquivalents.set(canon, new Set());
        if (!certEquivalents.has(eq)) certEquivalents.set(eq, new Set());
        certEquivalents.get(canon).add(eq);
        certEquivalents.get(eq).add(canon);
      }
    }
  }

  const roleGroups = [];
  for (const [canonRole, syns] of Object.entries(roleGroupsRaw)) {
    const group = [String(canonRole).trim().toLowerCase()];
    for (const s of syns || []) {
      const norm = String(s).trim().toLowerCase();
      if (norm && !group.includes(norm)) group.push(norm);
    }
    if (group.length) roleGroups.push(group);
  }

  const goContextRe =
    /(?<![A-Za-z0-9_\-])Go(?![A-Za-z0-9_\-])(?!\s+(?:to|live|beyond|forward|through|deep|from|further|fast|ahead|back|into|over|out|up|down|with\s+us|get|on|for|at|in|by|all)\b)/;
  const cExplicitRe =
    /(?<![A-Za-z0-9_])(?:ANSI\s+C|Embedded\s+C|C99|C11|C17|C\s+programming|C\s*\/\s*C\+\+|C,\s*C\+\+|C\s+and\s+C\+\+)(?![A-Za-z0-9_])/i;
  const rExplicitRe =
    /(?<![A-Za-z0-9_])(?:RStudio|R\s+programming|R-lang|tidyverse|ggplot2|R\s*\/\s*Python|Python\s*\/\s*R|Python,\s*R\b)/i;

  return {
    normalizeSkill(raw) {
      const cleaned = String(raw || "").trim().toLowerCase().replace(/\s+/g, " ");
      return aliasToCanonical.get(cleaned) || cleaned;
    },
    extractSkills(text) {
      if (!text || !text.trim()) return [];
      const found = new Set();
      for (const [canon, patterns] of skillPatterns.entries()) {
        if (patterns.some((p) => p.test(text))) found.add(canon);
      }
      if (aliasToCanonical.has("go") && goContextRe.test(text)) found.add("go");
      if (aliasToCanonical.has("c") && cExplicitRe.test(text)) found.add("c");
      if (aliasToCanonical.has("r") && rExplicitRe.test(text)) found.add("r");
      return Array.from(found).sort();
    },
    normalizeCert(raw) {
      const cleaned = String(raw || "").trim().replace(/\s+/g, " ");
      return certAliasToCanonical.get(cleaned.toLowerCase()) || cleaned;
    },
    extractCertifications(text) {
      if (!text || !text.trim()) return [];
      const found = new Set();
      for (const [canon, patterns] of certPatterns.entries()) {
        if (patterns.some((p) => p.test(text))) found.add(canon);
      }
      return Array.from(found).sort();
    },
    areCertsEquivalent(a, b) {
      const ca = this.normalizeCert(a);
      const cb = this.normalizeCert(b);
      if (!ca || !cb) return false;
      if (ca.toLowerCase() === cb.toLowerCase()) return true;
      return Boolean(certEquivalents.get(ca)?.has(cb));
    },
    expandTitleSynonyms(title) {
      const norm = String(title || "").trim().toLowerCase().replace(/\s+/g, " ");
      if (!norm) return [];
      const out = [norm];
      for (const group of roleGroups) {
        if (group.some((term) => norm.includes(term) || term.includes(norm))) {
          for (const term of group) {
            if (!out.includes(term)) out.push(term);
          }
        }
      }
      return out;
    },
    getSkillCategory(skill) {
      return skillCategories.get(this.normalizeSkill(skill)) || "other";
    },
  };
}

/**
 * Pure-browser DOCX parser using native DecompressionStream('deflate-raw') — zero dependencies!
 */
export async function extractTextFromDocxArrayBuffer(buffer) {
  const bytes = new Uint8Array(buffer);
  const view = new DataView(buffer);

  // Locate End of Central Directory (EOCD) signature 0x06054b50
  let eocdOffset = -1;
  for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 65557); i--) {
    if (view.getUint32(i, true) === 0x06054b50) {
      eocdOffset = i;
      break;
    }
  }
  if (eocdOffset === -1) {
    throw new Error("Invalid DOCX archive: ZIP End of Central Directory not found.");
  }

  const cdEntries = view.getUint16(eocdOffset + 10, true);
  let cdOffset = view.getUint32(eocdOffset + 16, true);
  const decoder = new TextDecoder("utf-8");
  const xmlChunks = [];

  for (let idx = 0; idx < cdEntries; idx++) {
    if (view.getUint32(cdOffset, true) !== 0x02014b50) break;
    const compressionMethod = view.getUint16(cdOffset + 10, true);
    const compressedSize = view.getUint32(cdOffset + 20, true);
    const nameLen = view.getUint16(cdOffset + 28, true);
    const extraLen = view.getUint16(cdOffset + 30, true);
    const commentLen = view.getUint16(cdOffset + 32, true);
    const localHeaderOffset = view.getUint32(cdOffset + 42, true);
    const filename = decoder.decode(bytes.subarray(cdOffset + 46, cdOffset + 46 + nameLen));

    cdOffset += 46 + nameLen + extraLen + commentLen;

    if (filename !== "word/document.xml" && !/^word\/header\d*\.xml$/i.test(filename)) {
      continue;
    }

    const lhNameLen = view.getUint16(localHeaderOffset + 26, true);
    const lhExtraLen = view.getUint16(localHeaderOffset + 28, true);
    const dataStart = localHeaderOffset + 30 + lhNameLen + lhExtraLen;
    const compressed = bytes.subarray(dataStart, dataStart + compressedSize);

    let xmlBytes;
    if (compressionMethod === 0) {
      xmlBytes = compressed;
    } else if (compressionMethod === 8 && typeof DecompressionStream !== "undefined") {
      const ds = new DecompressionStream("deflate-raw");
      const writer = ds.writable.getWriter();
      writer.write(compressed);
      writer.close();
      const resp = new Response(ds.readable);
      xmlBytes = new Uint8Array(await resp.arrayBuffer());
    } else {
      throw new Error(`Unsupported DOCX compression method ${compressionMethod}.`);
    }

    xmlChunks.push(decoder.decode(xmlBytes));
  }

  if (!xmlChunks.length) {
    throw new Error("DOCX file did not contain word/document.xml.");
  }

  const lines = [];
  for (const xml of xmlChunks) {
    // Strip tags while preserving paragraph breaks cleanly (works in both browser & Node!)
    const withBreaks = xml
      .replace(/<\/w:p>/gi, "\n")
      .replace(/<w:br[^>]*\/>/gi, "\n")
      .replace(/<w:tab[^>]*\/>/gi, " ")
      .replace(/<\/w:tc>/gi, " | ")
      .replace(/<[^>]+>/g, "")
      .replace(/&amp;/g, "&")
      .replace(/&lt;/g, "<")
      .replace(/&gt;/g, ">")
      .replace(/&quot;/g, '"')
      .replace(/&apos;/g, "'");
    for (const ln of withBreaks.split("\n")) {
      const clean = ln.replace(/\s+/g, " ").trim();
      if (clean) lines.push(clean);
    }
  }
  return lines.join("\n");
}

/**
 * Pure-JS fallback PDF text extractor for uncompressed/simple PDFs when PDF.js CDN is unavailable.
 */
export function fallbackExtractTextFromPdfBytes(bytes) {
  const raw = new TextDecoder("latin1").decode(bytes);
  const pieces = [];
  const tjRe = /\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj/g;
  let m;
  while ((m = tjRe.exec(raw)) !== null) {
    const unesc = m[1]
      .replace(/\\n/g, "\n")
      .replace(/\\r/g, "")
      .replace(/\\\(/g, "(")
      .replace(/\\\)/g, ")")
      .replace(/\\\\/g, "\\");
    if (unesc.trim()) pieces.push(unesc.trim());
  }
  return pieces.join("\n");
}

/**
 * Extract text from a PDF File using PDF.js in-browser (falling back to pure-JS stream parser).
 */
export async function extractTextFromPdfArrayBuffer(buffer) {
  try {
    const pdfjs = await import(/* @vite-ignore */ PDFJS_CDN);
    if (pdfjs?.GlobalWorkerOptions) {
      pdfjs.GlobalWorkerOptions.workerSrc = PDFJS_WORKER_CDN;
    }
    const doc = await pdfjs.getDocument({ data: new Uint8Array(buffer) }).promise;
    const pages = [];
    for (let p = 1; p <= doc.numPages; p++) {
      const page = await doc.getPage(p);
      const content = await page.getTextContent();
      const strings = content.items.map((it) => it.str || "").filter(Boolean);
      pages.push(strings.join(" "));
    }
    const text = pages.join("\n").trim();
    if (text.length > 20) return text;
  } catch {
    // Fall through to pure-JS fallback
  }

  const fallback = fallbackExtractTextFromPdfBytes(new Uint8Array(buffer));
  if (fallback.trim().length < 15) {
    throw new Error(
      "Could not extract text from this PDF (it may be scanned/image-only or encrypted). " +
        "Try exporting your resume as .docx, .md, or .txt."
    );
  }
  return fallback;
}

/**
 * Extract a structured CandidateProfile from raw resume text using the canonical taxonomy.
 */
export function extractProfileFromResumeText(rawText, taxonomy) {
  const text = String(rawText || "").replace(/\r\n/g, "\n").trim();
  const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);

  // Infer name & headline from top lines
  const cleanLine = (l) => l.replace(/^#+\s*/, "").replace(/\*\*/g, "").trim();
  let name = "Candidate";
  let headline = "";
  if (lines.length > 0) {
    const first = cleanLine(lines[0]);
    if (first.length <= 60 && !first.includes("@") && !/http/i.test(first)) {
      name = first;
    }
  }
  if (lines.length > 1) {
    const second = cleanLine(lines[1]);
    if (second.length <= 120 && !/^summary|^experience|^skills/i.test(second)) {
      headline = second.split("|")[0].trim();
    }
  }

  // Extract skills & certifications
  const extractedSkills = taxonomy.extractSkills(text);
  const extractedCerts = taxonomy.extractCertifications(text);

  // Infer years of experience from explicit statement or year intervals
  let yearsExperience = null;
  const explicitYrs = text.match(/\b(\d{1,2})\+?\s*years?\s+of\b/i);
  if (explicitYrs) {
    yearsExperience = Math.min(40, parseFloat(explicitYrs[1]));
  } else {
    const currentYear = new Date().getFullYear();
    const ranges = [...text.matchAll(/\b(19[9]\d|20[0-2]\d)\s*(?:[-–—]|to)\s*(20[0-2]\d|present|current)\b/gi)];
    if (ranges.length) {
      let minStart = currentYear;
      let maxEnd = 0;
      for (const r of ranges) {
        const s = parseInt(r[1], 10);
        const e = /present|current/i.test(r[2]) ? currentYear : parseInt(r[2], 10);
        if (s >= 1995 && e >= s && e <= currentYear + 1) {
          minStart = Math.min(minStart, s);
          maxEnd = Math.max(maxEnd, e);
        }
      }
      if (maxEnd > minStart) yearsExperience = Math.min(35, maxEnd - minStart);
    }
  }

  // Infer seniority & career track (aligned with normalizer.py and scorer.js precedence)
  const topText = `${headline}\n${lines.slice(0, 12).join("\n")}`;
  let seniority = "senior";
  if (/\b(?:ciso|cto|cio|ceo|chief\s+\w+\s+officer|vp\b|vice president|svp|evp|head of)\b/i.test(topText)) seniority = "executive";
  else if (/\b(?:senior director|director|dir\.)\b/i.test(topText)) seniority = "director";
  else if (/\b(?:engineering manager|security manager|product manager|group manager|manager)\b/i.test(topText)) seniority = "manager";
  else if (/\b(?:principal|distinguished|fellow)\b/i.test(topText)) seniority = "principal";
  else if (/\b(?:senior staff|staff)\b/i.test(topText)) seniority = "staff";
  else if (/\b(?:senior|sr\.?|lead|architect)\b/i.test(topText)) seniority = "senior";
  else if (/\b(?:intern|internship|co-op|student)\b/i.test(topText)) seniority = "intern";
  else if (/\b(?:junior|jr\.?|entry[- ]level|associate|graduate|tier\s*1|l1)\b/i.test(topText)) seniority = "junior";
  else if (/\b(?:mid[- ]level|intermediate|ii|iii)\b/i.test(topText)) seniority = "mid";

  let track = "any";
  const hasMgmt = /\b(?:director|manager|head of|vp\b|ciso|direct reports|people management)\b/i.test(topText);
  const hasIc = /\b(?:architect|engineer|developer|researcher|scientist|staff|principal)\b/i.test(topText);
  if (hasMgmt && hasIc) track = "hybrid";
  else if (/\b(?:advisor|advisory|vciso|consultant|fractional)\b/i.test(topText)) track = "advisory";
  else if (hasMgmt) track = "management";
  else if (hasIc) track = "ic";

  // Derive target titles from headline and role-like headings
  const targetTitles = [];
  if (headline && headline.length <= 75) {
    for (const part of headline.split(/[&/|•]/)) {
      const cleaned = part.trim();
      if (cleaned.length >= 4 && cleaned.length <= 65 && !targetTitles.includes(cleaned)) {
        targetTitles.push(cleaned);
      }
    }
  }

  // Derive domain clusters from top extracted skill categories
  const catBuckets = new Map();
  for (const sk of extractedSkills) {
    const cat = taxonomy.getSkillCategory(sk);
    if (!catBuckets.has(cat)) catBuckets.set(cat, []);
    catBuckets.get(cat).push(sk);
  }
  const domains = Array.from(catBuckets.entries())
    .sort((a, b) => b[1].length - a[1].length)
    .slice(0, 3)
    .map(([cat, kws]) => ({
      name: cat.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()),
      keywords: kws.slice(0, 8),
      weight: 1.2,
    }));

  return {
    name,
    headline,
    summary: lines.slice(0, 6).join(" ").slice(0, 500),
    raw_resume_text: text.slice(0, 12000),
    target_titles: targetTitles.slice(0, 5),
    excluded_titles: [],
    seniority,
    track,
    years_experience: yearsExperience,
    skills: extractedSkills.slice(0, 30).map((s, i) => ({
      name: s,
      proficiency: i < 8 ? 0.95 : 0.8,
      must_have: false,
    })),
    certifications: extractedCerts,
    domains,
    preferred_employer_types: [],
    avoided_employer_types: [],
    preferred_work_modes: ["remote", "hybrid"],
    strict_remote: false,
    preferred_locations: ["Remote"],
    min_salary: null,
    salary_currency: "USD",
    must_have_keywords: [],
    soft_exclusions: [],
    hard_dealbreakers: [],
    excluded_companies: [],
  };
}

function stripYamlInlineComment(raw) {
  let inSingle = false;
  let inDouble = false;
  let escaped = false;
  for (let i = 0; i < raw.length; i++) {
    const ch = raw[i];
    if (escaped) {
      escaped = false;
      continue;
    }
    if (inDouble && ch === "\\") {
      escaped = true;
      continue;
    }
    if (!inSingle && ch === '"') {
      inDouble = !inDouble;
    } else if (!inDouble && ch === "'") {
      inSingle = !inSingle;
    } else if (!inSingle && !inDouble && ch === "#" && (i === 0 || /\s/.test(raw[i - 1]))) {
      return raw.slice(0, i).trimEnd();
    }
  }
  return raw.trimEnd();
}

function parseYamlScalar(raw) {
  const s = stripYamlInlineComment(String(raw ?? "")).trim();
  if (!s || s === "null" || s === "~") return null;
  if (s === "true") return true;
  if (s === "false") return false;
  if (s === "[]") return [];
  if (s === "{}") return {};
  if (s.startsWith('"') && s.endsWith('"')) {
    try {
      return JSON.parse(s);
    } catch {
      return s.slice(1, -1);
    }
  }
  if (s.startsWith("'") && s.endsWith("'")) {
    return s.slice(1, -1).replace(/''/g, "'");
  }
  if (s.startsWith("[") && s.endsWith("]")) {
    try {
      return JSON.parse(s);
    } catch {
      const inner = s.slice(1, -1).trim();
      return inner ? inner.split(",").map((part) => parseYamlScalar(part)) : [];
    }
  }
  if (/^-?\d+(?:\.\d+)?$/.test(s)) {
    return Number(s);
  }
  return s;
}

/**
 * Pure-JS indentation-aware YAML parser for exported CandidateProfile YAML files.
 */
export function parseProfileYaml(yamlText) {
  const rawLines = String(yamlText || "").replace(/\r\n/g, "\n").split("\n");
  const lines = [];
  for (const raw of rawLines) {
    const trimmed = raw.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const indent = raw.length - raw.trimStart().length;
    lines.push({ indent, raw, text: trimmed });
  }

  let idx = 0;

  function consumeBlockScalar(parentIndent, style) {
    const blockLines = [];
    while (idx < lines.length && lines[idx].indent > parentIndent) {
      blockLines.push(lines[idx].text);
      idx += 1;
    }
    return style.startsWith(">") ? blockLines.join(" ").trim() : blockLines.join("\n").trim();
  }

  function parseBlock(minIndent) {
    if (idx >= lines.length || lines[idx].indent < minIndent) return null;
    if (lines[idx].text.startsWith("- ") || lines[idx].text === "-") {
      return parseSeq(lines[idx].indent);
    }
    return parseMap(lines[idx].indent);
  }

  function parseMap(baseIndent) {
    const obj = {};
    while (idx < lines.length && lines[idx].indent === baseIndent) {
      const { text } = lines[idx];
      if (text.startsWith("- ") || text === "-") break;
      const m = text.match(/^([A-Za-z0-9_-]+)\s*:(.*)$/);
      if (!m) {
        idx += 1;
        continue;
      }
      const key = m[1];
      const rest = stripYamlInlineComment(m[2]).trim();
      idx += 1;
      if (rest === "|" || rest === "|-" || rest === ">" || rest === ">-") {
        obj[key] = consumeBlockScalar(baseIndent, rest);
      } else if (rest === "") {
        if (idx < lines.length && lines[idx].indent > baseIndent) {
          obj[key] = parseBlock(lines[idx].indent);
        } else {
          obj[key] = null;
        }
      } else {
        obj[key] = parseYamlScalar(rest);
      }
    }
    return obj;
  }

  function parseSeq(baseIndent) {
    const arr = [];
    while (idx < lines.length && lines[idx].indent === baseIndent) {
      const { text } = lines[idx];
      if (!(text.startsWith("- ") || text === "-")) break;
      const afterDash = text === "-" ? "" : text.slice(2).trim();
      idx += 1;

      if (afterDash === "|" || afterDash === "|-" || afterDash === ">" || afterDash === ">-") {
        arr.push(consumeBlockScalar(baseIndent, afterDash));
        continue;
      }

      const kvMatch = afterDash.match(/^([A-Za-z0-9_-]+)\s*:(.*)$/);
      if (kvMatch) {
        const itemObj = {};
        const firstKey = kvMatch[1];
        const firstRest = stripYamlInlineComment(kvMatch[2]).trim();
        const itemIndent = baseIndent + 2;
        if (firstRest === "") {
          if (idx < lines.length && lines[idx].indent > itemIndent) {
            itemObj[firstKey] = parseBlock(lines[idx].indent);
          } else {
            itemObj[firstKey] = null;
          }
        } else {
          itemObj[firstKey] = parseYamlScalar(firstRest);
        }
        while (idx < lines.length && lines[idx].indent >= itemIndent) {
          const nestedIndent = lines[idx].indent;
          const nestedText = lines[idx].text;
          const nm = nestedText.match(/^([A-Za-z0-9_-]+)\s*:(.*)$/);
          if (!nm) break;
          const nk = nm[1];
          const nrest = stripYamlInlineComment(nm[2]).trim();
          idx += 1;
          if (nrest === "|" || nrest === "|-" || nrest === ">" || nrest === ">-") {
            itemObj[nk] = consumeBlockScalar(nestedIndent, nrest);
          } else if (nrest === "") {
            if (idx < lines.length && lines[idx].indent > nestedIndent) {
              itemObj[nk] = parseBlock(lines[idx].indent);
            } else {
              itemObj[nk] = null;
            }
          } else {
            itemObj[nk] = parseYamlScalar(nrest);
          }
        }
        arr.push(itemObj);
      } else if (afterDash === "") {
        if (idx < lines.length && lines[idx].indent > baseIndent) {
          arr.push(parseBlock(lines[idx].indent));
        } else {
          arr.push(null);
        }
      } else {
        arr.push(parseYamlScalar(afterDash));
      }
    }
    return arr;
  }

  const parsed = parseBlock(0);
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("Profile YAML must contain a top-level mapping.");
  }
  return parsed;
}

/**
 * Parse a browser File (.pdf, .docx, .md, .txt, .json, .yaml, .yml) completely locally.
 */
export async function parseUploadedFile(file, taxonomy) {
  const ext = (file.name.split(".").pop() || "").toLowerCase();
  if (ext === "json") {
    const parsed = JSON.parse(await file.text());
    if (typeof parsed !== "object" || parsed === null) {
      throw new Error("Profile JSON must be an object.");
    }
    return parsed;
  }
  if (ext === "yaml" || ext === "yml") {
    return parseProfileYaml(await file.text());
  }
  if (ext === "docx") {
    const text = await extractTextFromDocxArrayBuffer(await file.arrayBuffer());
    return extractProfileFromResumeText(text, taxonomy);
  }
  if (ext === "pdf") {
    const text = await extractTextFromPdfArrayBuffer(await file.arrayBuffer());
    return extractProfileFromResumeText(text, taxonomy);
  }
  if (["md", "markdown", "txt"].includes(ext)) {
    const text = await file.text();
    return extractProfileFromResumeText(text, taxonomy);
  }
  throw new Error(
    `Unsupported file format '.${ext}'. Upload .pdf, .docx, .md, .txt, .json, .yaml, or .yml.`
  );
}
