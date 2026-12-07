"""Unit tests for SkillTaxonomy boundary-aware matching, certifications, and inference."""

from __future__ import annotations

from pathlib import Path

from ai_job_crawler.models import CareerTrack, EmployerType, SeniorityLevel
from ai_job_crawler.profile.taxonomy import SkillTaxonomy


def test_symbol_bearing_and_alias_skill_extraction(taxonomy: SkillTaxonomy) -> None:
    """Tier A handles symbol-bearing skills and common aliases accurately."""
    text = (
        "Experience building C/C++, C#/.NET, Node.js, Next.js 14, and CI/CD pipelines. "
        "Deployed on k8s/Docker using TF modules, AppSec tooling, and AI/ML models."
    )
    skills = set(taxonomy.extract_skills(text))
    expected = {
        "c++",
        "c#",
        ".net",
        "node.js",
        "next.js",
        "ci/cd",
        "kubernetes",
        "docker",
        "terraform",
        "application security",
        "machine learning",
    }
    assert expected.issubset(skills)

    # Rejects embedded or malformed tokens
    noise = "Check example.net, node.jsx, abc++, C+++, ak8s, k8s2, my_appsec."
    noise_skills = set(taxonomy.extract_skills(noise))
    rejected = {".net", "node.js", "c++", "kubernetes", "application security"}
    assert not noise_skills.intersection(rejected)


def test_short_token_false_positive_gauntlet(taxonomy: SkillTaxonomy) -> None:
    """Tier B & C reject common false positives for go, c, r, ai, and tf."""
    false_positive_text = (
        "We are going to have a good goal on our Go-to-market plan. "
        "Go to market fast, Go live next week, and Go beyond expectations. "
        "See Section C, Appendix C, Grade C, Series C, Vitamin C, and C-level C-suite. "
        "Proficient in C++ and C#. Our R&D and R & D teams are hiring Dr. Smith for Series R. "
        "Email said paid maintain at company.ai using utf-8, TF-IDF similarity, and tf.keras."
    )
    extracted = set(taxonomy.extract_skills(false_positive_text))
    assert "go" not in extracted
    assert "c" not in extracted
    assert "r" not in extracted
    assert "artificial intelligence" not in extracted
    assert "terraform" not in extracted
    # Genuine C++ and C# still match
    assert "c++" in extracted
    assert "c#" in extracted


def test_positive_contextual_matches_and_direct_normalize(taxonomy: SkillTaxonomy) -> None:
    """Tier C matches real Go, C, R mentions and normalize() handles direct tokens."""
    assert taxonomy.normalize("go") == "go"
    assert taxonomy.normalize("Golang") == "go"
    assert taxonomy.normalize("c") == "c"
    assert taxonomy.normalize("r") == "r"
    assert taxonomy.normalize("K8S") == "kubernetes"
    assert taxonomy.normalize("TF") == "terraform"
    assert taxonomy.normalize("C++") == "c++"
    assert taxonomy.normalize(".NET") == ".net"
    assert taxonomy.normalize("CI/CD") == "ci/cd"

    snippet = (
        "Languages: Python, Go, Rust, C, and R. "
        "Built Embedded C drivers, RStudio analytics, and Terraform (TF) with Generative AI."
    )
    extracted = set(taxonomy.extract_skills(snippet))
    expected = {
        "python",
        "go",
        "rust",
        "c",
        "r",
        "terraform",
        "generative ai",
        "artificial intelligence",
    }
    assert expected.issubset(extracted)


def test_certification_extraction_and_symmetric_equivalencies(taxonomy: SkillTaxonomy) -> None:
    """Certifications including symbol-bearing names extract cleanly and map symmetrically."""
    text = (
        "Holds CISSP, CISM, CDPSE, TOGAF 9 Certified, AIGP, CIPP/E, CompTIA Security+, "
        "CKA, and AWS Certified Security - Specialty. Lowercase csm and pmp should not match."
    )
    certs = set(taxonomy.extract_certifications(text))
    assert {
        "CISSP",
        "CISM",
        "CDPSE",
        "TOGAF",
        "AIGP",
        "CIPP/E",
        "Security+",
        "CKA",
        "AWS Certified Security - Specialty",
    }.issubset(certs)
    assert "CSM" not in certs
    assert "PMP" not in certs

    assert taxonomy.are_certs_equivalent("CISSP", "CISM")
    assert taxonomy.are_certs_equivalent("CISM", "CISSP")
    assert taxonomy.are_certs_equivalent("CIPP/E", "CDPSE")
    assert taxonomy.are_certs_equivalent("CDPSE", "CIPP/E")
    assert not taxonomy.are_certs_equivalent("OSCP", "PRINCE2")


def test_custom_alias_merging_and_chaining() -> None:
    """Custom aliases merge cleanly, chain through existing canonicals, and extract in text."""
    tax = SkillTaxonomy.default(
        custom_aliases={
            "kube": "k8s",
            "genai sec": "ai security",
            "mytool": "mytool",
        }
    )
    assert tax.normalize("kube") == "kubernetes"
    assert tax.normalize("genai sec") == "ai security"
    assert tax.normalize("mytool") == "mytool"

    extracted = set(tax.extract_skills("We operate kube clusters with genai sec and mytool."))
    assert {"kubernetes", "ai security", "mytool"}.issubset(extracted)


def test_seniority_track_and_employer_type_inference(taxonomy: SkillTaxonomy) -> None:
    """Seniority, career track, and employer archetype rules handle compound titles accurately."""
    assert taxonomy.infer_seniority("Associate Director of Security") == SeniorityLevel.DIRECTOR
    assert taxonomy.infer_seniority("Senior Engineering Manager") == SeniorityLevel.MANAGER
    assert (
        taxonomy.infer_seniority("Chief Information Security Officer (CISO)")
        == SeniorityLevel.EXECUTIVE
    )
    assert taxonomy.infer_seniority("Principal AI Security Architect") == SeniorityLevel.PRINCIPAL
    assert taxonomy.infer_seniority("Staff Security Engineer") == SeniorityLevel.STAFF
    assert taxonomy.infer_seniority("Junior Security Analyst") == SeniorityLevel.JUNIOR

    assert taxonomy.infer_track("Field CISO") == CareerTrack.ADVISORY
    assert taxonomy.infer_track("Player-Coach Engineering Manager") == CareerTrack.HYBRID
    assert (
        taxonomy.infer_track("Director of Engineering", "Manage a team with direct reports")
        == CareerTrack.MANAGEMENT
    )
    assert (
        taxonomy.infer_track(
            "Staff Software Engineer",
            "Individual contributor shipping production code",
        )
        == CareerTrack.IC
    )

    assert (
        taxonomy.infer_employer_type("Anthropic", "Frontier AI safety research")
        == EmployerType.AI_LAB
    )
    assert (
        taxonomy.infer_employer_type(
            "Acme Cyber",
            "24/7 SOC outsourcing and managed security services MSSP",
        )
        == EmployerType.MSSP
    )
    assert (
        taxonomy.infer_employer_type("Cloudflare", "Cloud security platform")
        == EmployerType.SECURITY_VENDOR
    )


def test_taxonomy_yaml_has_zero_personal_bias() -> None:
    """Bundled skill_taxonomy.yaml contains zero personal names or handles."""
    yaml_path = (
        Path(__file__).resolve().parents[2] / "ai_job_crawler" / "data" / "skill_taxonomy.yaml"
    )
    raw = yaml_path.read_text(encoding="utf-8").lower()
    for forbidden in ("nayan", "hazra", "thenayanhazra"):
        assert forbidden not in raw
