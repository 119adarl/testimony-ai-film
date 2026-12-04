"""
Legal Compliance Reviewer — GDPR, consent, and PII gate.

Testimony films contain deeply personal information from real people.
This reviewer enforces legal compliance before any build artifact is
produced, checking:

  1. **Consent validation**        — ``consent.rights_granted`` must be
     true, license must be present, expiry must not have passed.
  2. **PII detection**             — emails, phone numbers, national IDs,
     and specific street addresses in narrations that may need redaction.
  3. **GDPR Article 9 categories** — health data, religious beliefs,
     political opinions, racial/ethnic origin, sexual orientation,
     biometric/genetic data require *explicit* consent.
  4. **Third-party names**         — names in narrations that differ from
     the speaker may require separate consent.
  5. **Minor references**          — mentions of children trigger
     additional protections under GDPR and COPPA.
  6. **Data minimization**         — flags excessive identifiers (full
     addresses, ID numbers) that aren't essential for the testimony.

The reviewer returns ``compliant`` (bool), a list of ``violations``
(hard blockers), ``warnings`` (soft issues), and a ``compliance_score``
(0.0–1.0).

Hard violations **fail the build**; warnings are logged but allow it.

Usage::

    from app.agents.legal_reviewer import LegalReviewer

    reviewer = LegalReviewer()
    result = reviewer.review(spec=spec, transcript=transcript)
    if not result["compliant"]:
        raise ConsentError(result["violations"])
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# ── Exception ─────────────────────────────────────────────────────

class ConsentError(Exception):
    """Raised when legal compliance validation fails with hard violations."""

    def __init__(self, violations: list[dict[str, Any]]) -> None:
        self.violations = violations
        details = "; ".join(v["detail"] for v in violations[:5])
        super().__init__(
            f"Legal compliance failed — {len(violations)} violation(s): {details}"
        )


# ── PII patterns ──────────────────────────────────────────────────

_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Z|a-z]{2,}\b"
)

_PHONE_RE = re.compile(
    r"(?<!\d)"
    r"(?:\+?\d{1,3}[\s\-.]?)?"
    r"(?:\(?\d{2,4}\)?[\s\-.]?)"
    r"\d{3,4}[\s\-.]?\d{3,4}"
    r"(?!\d)"
)

_NATIONAL_ID_RE = re.compile(
    r"\b\d{3}[\-\s]?\d{2}[\-\s]?\d{4}\b"  # SSN-style
    r"|\b[A-Z]{2}\d{6,8}[A-Z]?\b"          # passport-style
    r"|\b\d{9,12}\b"                         # long numeric ID
)

_ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+(?:[A-Z][a-z]+\s+){1,3}"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr"
    r"|Lane|Ln|Court|Ct|Place|Pl|Way)\b",
    re.IGNORECASE,
)

# ── GDPR Article 9 — special category keywords ───────────────────

_HEALTH_MARKERS = [
    r"\bcancer\b", r"\bdiabetes\b", r"\bHIV\b", r"\bAIDS\b",
    r"\bmental (?:health|illness)\b", r"\bdepression\b",
    r"\bdisabilit(?:y|ies)\b", r"\bdiagnos(?:is|ed)\b",
    r"\bmedication\b", r"\bsurgery\b", r"\bhospital(?:ized)?\b",
    r"\btreatment\b", r"\btherapy\b", r"\bpregnant\b",
    r"\bpregnancy\b", r"\binfert(?:ile|ility)\b",
    r"\bblind(?:ness)?\b", r"\bdeaf(?:ness)?\b",
    r"\bwheelchair\b", r"\bseizure(?:s)?\b", r"\btumor\b",
    r"\bdementia\b", r"\balzheimer\b", r"\bautism\b",
    r"\bPTSD\b", r"\btrauma(?:tic)?\b",
]

_RELIGION_MARKERS = [
    r"\bmuslim\b", r"\bchristian\b", r"\bjewish\b", r"\bhindu\b",
    r"\bbuddhist\b", r"\bsikh\b", r"\batheist\b",
    r"\bmosque\b", r"\bchurch\b", r"\bsynagogue\b", r"\btemple\b",
    r"\bprayer(?:s)?\b", r"\bworship\b", r"\bfaith\b",
    r"\breligion\b", r"\breligious\b",
    r"\bkosher\b", r"\bhalal\b", r"\bramadan\b",
    r"\bbaptis(?:m|ed)\b", r"\bcircumcis(?:ion|ed)\b",
]

_POLITICAL_MARKERS = [
    r"\bpolitical (?:party|opinion|belief|affiliation)\b",
    r"\bvoted for\b", r"\bparty member\b",
    r"\btrade union\b", r"\bunion member\b",
]

_ETHNIC_MARKERS = [
    r"\bracial\b", r"\bethnic(?:ity)?\b", r"\btribe\b", r"\btribal\b",
    r"\bcaste\b", r"\bindigenous\b", r"\baboriginal\b",
]

_SEXUAL_MARKERS = [
    r"\bsexual orientation\b", r"\bhomosexual\b", r"\bbisexual\b",
    r"\btransgender\b", r"\bLGBT\b", r"\bgay\b", r"\blesbian\b",
    r"\bqueer\b", r"\bnon-binary\b",
]

_BIOMETRIC_MARKERS = [
    r"\bDNA\b", r"\bgenetic\b", r"\bfingerprint(?:s)?\b",
    r"\bbiometric\b", r"\bretina(?:l)?\b", r"\bblood type\b",
]

_ARTICLE_9_GROUPS: dict[str, list[str]] = {
    "health_data": _HEALTH_MARKERS,
    "religious_belief": _RELIGION_MARKERS,
    "political_opinion": _POLITICAL_MARKERS,
    "racial_ethnic_origin": _ETHNIC_MARKERS,
    "sexual_orientation": _SEXUAL_MARKERS,
    "biometric_genetic": _BIOMETRIC_MARKERS,
}

# ── Minor / child references ─────────────────────────────────────

_MINOR_MARKERS = [
    r"\bchild(?:ren)?\b", r"\bminor(?:s)?\b",
    r"\binfant(?:s)?\b", r"\btoddler(?:s)?\b",
    r"\bbab(?:y|ies)\b", r"\bnewborn(?:s)?\b",
    r"\byoung (?:boy|girl|person)\b",
    r"\bteen(?:ager)?(?:s)?\b", r"\badolescent(?:s)?\b",
    r"\b(?:my|our|the) (?:son|daughter)\b",
    r"\byears? old\b",
]

# ── Name extraction (reuse hallucination guard pattern) ──────────

_NAME_RE = re.compile(
    r"(?:(?<=\s)|(?<=^))([A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{2,}"
    r"(?:\s+[A-Z\u00C0-\u024F][a-z\u00C0-\u024F]{2,})*)",
    re.UNICODE,
)

_NAME_STOPWORDS = frozenset({
    "The", "This", "That", "These", "Those", "There", "Then",
    "They", "Their", "When", "Where", "What", "Which", "While",
    "With", "Without", "Within", "Would", "Will", "Was", "Were",
    "Have", "Has", "Had", "Here", "How", "His", "Her", "Its",
    "Just", "But", "And", "For", "Not", "You", "Your", "Our",
    "Each", "Every", "Other", "Another", "Before", "After",
    "Because", "Between", "Come", "During", "Even", "First",
    "From", "Going", "Gone", "Great", "Into", "Keep", "Know",
    "Last", "Let", "Life", "Like", "Long", "Look", "Made",
    "Make", "Never", "New", "Next", "Night", "Now", "Old",
    "One", "Only", "Open", "Out", "Over", "Own", "Part",
    "Place", "Right", "Room", "Said", "Same", "See", "She",
    "Should", "Show", "Small", "Still", "Such", "Take", "Tell",
    "Than", "Them", "Think", "Time", "Under", "Until", "Very",
    "Want", "Way", "Well", "Went", "Who", "Why", "Work",
    "World", "Year", "Stand", "Notice", "Sometimes", "Perhaps",
    "Maybe", "Suddenly", "Slowly", "Quietly", "Finally",
    "Everything", "Something", "Nothing", "Everyone", "Someone",
    "Imagine", "Remember", "Today", "Tomorrow", "Yesterday",
})


class LegalReviewer:
    """Validates GDPR compliance, consent, and PII handling."""

    def review(
        self,
        *,
        spec: dict[str, Any],
        transcript: str,
    ) -> dict[str, Any]:
        """Run the full legal compliance review.

        Returns:
          - ``compliant``        (bool): False if any hard violations exist.
          - ``violations``       (list): Hard blockers that fail the build.
          - ``warnings``         (list): Soft issues logged but not blocking.
          - ``consent_status``   (dict): Detailed consent field checks.
          - ``pii_findings``     (list): PII detected in narrations.
          - ``article_9_flags``  (list): GDPR special category matches.
          - ``third_party_names``(list): Names that aren't the speaker.
          - ``minor_references`` (list): Mentions of children/minors.
          - ``compliance_score`` (float 0.0–1.0)
        """
        violations: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []

        consent_status = self._check_consent(spec, violations, warnings)
        pii_findings = self._detect_pii(spec, violations, warnings)
        article_9 = self._check_article_9(spec, transcript, violations, warnings)
        third_party = self._check_third_party_names(spec, warnings)
        minors = self._check_minors(spec, warnings)
        self._check_data_minimization(pii_findings, violations, warnings)

        compliant = len(violations) == 0
        penalty = len(violations) * 0.15 + len(warnings) * 0.05
        compliance_score = round(max(0.0, 1.0 - penalty), 3)

        result: dict[str, Any] = {
            "compliant": compliant,
            "violations": violations,
            "warnings": warnings,
            "consent_status": consent_status,
            "pii_findings": pii_findings,
            "article_9_flags": article_9,
            "third_party_names": third_party,
            "minor_references": minors,
            "compliance_score": compliance_score,
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
        }

        logger.info(
            "LegalReviewer: compliant=%s  violations=%d  warnings=%d  "
            "score=%.3f  pii=%d  art9=%d  minors=%d",
            compliant, len(violations), len(warnings),
            compliance_score, len(pii_findings), len(article_9),
            len(minors),
        )

        return result

    # ── 1. Consent validation ─────────────────────────────────────

    @staticmethod
    def _check_consent(
        spec: dict[str, Any],
        violations: list[dict[str, Any]],
        warnings: list[dict[str, Any]],
    ) -> dict[str, Any]:
        consent = spec.get("consent")
        status: dict[str, Any] = {
            "present": consent is not None,
            "rights_granted": False,
            "license_present": False,
            "expiry_valid": True,
            "terms_present": False,
        }

        if consent is None:
            violations.append({
                "type": "MISSING_CONSENT",
                "severity": "critical",
                "detail": "FilmSpec has no consent object — build cannot proceed "
                          "without explicit consent declaration.",
                "gdpr_ref": "Art. 6(1)(a), Art. 7",
            })
            return status

        rights = consent.get("rights_granted", False)
        status["rights_granted"] = rights
        if not rights:
            violations.append({
                "type": "CONSENT_NOT_GRANTED",
                "severity": "critical",
                "detail": "consent.rights_granted is false — the speaker has not "
                          "granted permission to produce this film.",
                "gdpr_ref": "Art. 6(1)(a)",
            })

        license_val = consent.get("license")
        status["license_present"] = bool(license_val)
        if not license_val:
            warnings.append({
                "type": "NO_LICENSE",
                "severity": "medium",
                "detail": "No license specified in consent — unclear under "
                          "what terms this material may be distributed.",
                "gdpr_ref": "Art. 7(1)",
            })

        expiry = consent.get("expiry")
        if expiry:
            try:
                expiry_date = date.fromisoformat(expiry)
                if expiry_date < date.today():
                    status["expiry_valid"] = False
                    violations.append({
                        "type": "CONSENT_EXPIRED",
                        "severity": "critical",
                        "detail": f"Consent expired on {expiry} — renewal "
                                  f"required before proceeding.",
                        "gdpr_ref": "Art. 7(3)",
                    })
            except ValueError:
                warnings.append({
                    "type": "INVALID_EXPIRY_FORMAT",
                    "severity": "low",
                    "detail": f"Consent expiry '{expiry}' is not a valid date.",
                })

        terms = consent.get("terms")
        status["terms_present"] = bool(terms)
        if not terms:
            warnings.append({
                "type": "NO_TERMS",
                "severity": "low",
                "detail": "No specific terms documented in consent object.",
            })

        return status

    # ── 2. PII detection ──────────────────────────────────────────

    @staticmethod
    def _detect_pii(
        spec: dict[str, Any],
        violations: list[dict[str, Any]],
        warnings: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        scenes = spec.get("scenes", [])
        findings: list[dict[str, Any]] = []

        checks: list[tuple[str, re.Pattern[str], str]] = [
            ("email", _EMAIL_RE, "high"),
            ("phone_number", _PHONE_RE, "high"),
            ("national_id", _NATIONAL_ID_RE, "critical"),
            ("street_address", _ADDRESS_RE, "medium"),
        ]

        for scene in scenes:
            idx = scene.get("index", 0)
            narration = scene.get("narration", "")
            if not narration.strip():
                continue

            for pii_type, pattern, severity in checks:
                for m in pattern.finditer(narration):
                    value = m.group(0).strip()
                    if pii_type == "phone_number" and len(re.findall(r"\d", value)) < 7:
                        continue
                    if pii_type == "national_id" and len(value) > 12:
                        continue

                    finding = {
                        "scene_index": idx,
                        "type": pii_type,
                        "value_redacted": _redact(value),
                        "severity": severity,
                        "context": _excerpt(narration, value),
                    }
                    findings.append(finding)

                    if severity == "critical":
                        violations.append({
                            "type": f"PII_{pii_type.upper()}",
                            "severity": "critical",
                            "detail": f"Scene {idx}: {pii_type} detected "
                                      f"({_redact(value)}) — must be redacted.",
                            "gdpr_ref": "Art. 5(1)(c) data minimization",
                        })
                    else:
                        warnings.append({
                            "type": f"PII_{pii_type.upper()}",
                            "severity": severity,
                            "detail": f"Scene {idx}: possible {pii_type} "
                                      f"({_redact(value)}) — review for redaction.",
                            "gdpr_ref": "Art. 5(1)(c)",
                        })

        return findings

    # ── 3. GDPR Article 9 — special categories ───────────────────

    @staticmethod
    def _check_article_9(
        spec: dict[str, Any],
        transcript: str,
        violations: list[dict[str, Any]],
        warnings: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        scenes = spec.get("scenes", [])
        flags: list[dict[str, Any]] = []
        consent = spec.get("consent", {})
        has_explicit_consent = consent.get("rights_granted", False)

        for scene in scenes:
            idx = scene.get("index", 0)
            narration = scene.get("narration", "")
            if not narration.strip():
                continue
            nar_lower = narration.lower()

            for category, patterns in _ARTICLE_9_GROUPS.items():
                for pat_str in patterns:
                    pat = re.compile(pat_str, re.I)
                    for m in pat.finditer(nar_lower):
                        flags.append({
                            "scene_index": idx,
                            "category": category,
                            "matched": m.group(0),
                            "context": _excerpt(narration, m.group(0)),
                        })

        if flags and not has_explicit_consent:
            violations.append({
                "type": "ARTICLE_9_NO_EXPLICIT_CONSENT",
                "severity": "critical",
                "detail": f"{len(flags)} GDPR Article 9 special-category "
                          f"data point(s) detected but consent.rights_granted "
                          f"is false — explicit consent required.",
                "gdpr_ref": "Art. 9(2)(a)",
                "categories": list({f["category"] for f in flags}),
            })
        elif flags:
            categories = list({f["category"] for f in flags})
            warnings.append({
                "type": "ARTICLE_9_SENSITIVE_DATA",
                "severity": "medium",
                "detail": f"{len(flags)} special-category data point(s) "
                          f"detected in categories: {', '.join(categories)}. "
                          f"Verify explicit consent covers these categories.",
                "gdpr_ref": "Art. 9(2)(a)",
                "categories": categories,
            })

        return flags

    # ── 4. Third-party names ──────────────────────────────────────

    @staticmethod
    def _check_third_party_names(
        spec: dict[str, Any],
        warnings: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        speaker = spec.get("speaker_name", "").strip()
        speaker_parts = set(speaker.lower().split()) if speaker else set()
        scenes = spec.get("scenes", [])
        third_parties: list[dict[str, Any]] = []

        for scene in scenes:
            idx = scene.get("index", 0)
            narration = scene.get("narration", "")
            if not narration.strip():
                continue

            for m in _NAME_RE.finditer(narration):
                name = m.group(1).strip()
                if name in _NAME_STOPWORDS:
                    continue
                if all(w in _NAME_STOPWORDS for w in name.split()):
                    continue
                name_parts = set(name.lower().split())
                if name_parts & speaker_parts:
                    continue
                third_parties.append({
                    "scene_index": idx,
                    "name": name,
                    "context": _excerpt(narration, name),
                })

        if third_parties:
            unique_names = list({tp["name"] for tp in third_parties})
            warnings.append({
                "type": "THIRD_PARTY_NAMES",
                "severity": "medium",
                "detail": f"{len(unique_names)} third-party name(s) detected: "
                          f"{', '.join(unique_names[:5])}. Verify consent or "
                          f"consider pseudonymization.",
                "gdpr_ref": "Art. 6(1)(a), Recital 171",
            })

        return third_parties

    # ── 5. Minor / child references ───────────────────────────────

    @staticmethod
    def _check_minors(
        spec: dict[str, Any],
        warnings: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        scenes = spec.get("scenes", [])
        refs: list[dict[str, Any]] = []

        for scene in scenes:
            idx = scene.get("index", 0)
            narration = scene.get("narration", "")
            if not narration.strip():
                continue
            nar_lower = narration.lower()

            for pat_str in _MINOR_MARKERS:
                pat = re.compile(pat_str, re.I)
                for m in pat.finditer(nar_lower):
                    age_match = re.search(r"(\d{1,2})\s*years?\s*old", nar_lower)
                    is_minor = False
                    if age_match:
                        try:
                            age = int(age_match.group(1))
                            if age < 18:
                                is_minor = True
                        except ValueError:
                            pass
                    else:
                        is_minor = m.group(0) not in ("child", "children")
                        is_minor = True

                    refs.append({
                        "scene_index": idx,
                        "matched": m.group(0),
                        "confirmed_minor": is_minor,
                        "context": _excerpt(narration, m.group(0)),
                    })

        if refs:
            confirmed = [r for r in refs if r["confirmed_minor"]]
            warnings.append({
                "type": "MINOR_REFERENCES",
                "severity": "high",
                "detail": f"{len(refs)} reference(s) to minors/children "
                          f"detected ({len(confirmed)} confirmed). "
                          f"Additional protections required under GDPR "
                          f"Art. 8 and national child protection laws.",
                "gdpr_ref": "Art. 8, Recital 38",
            })

        return refs

    # ── 6. Data minimization ──────────────────────────────────────

    @staticmethod
    def _check_data_minimization(
        pii_findings: list[dict[str, Any]],
        violations: list[dict[str, Any]],
        warnings: list[dict[str, Any]],
    ) -> None:
        critical_pii = [f for f in pii_findings if f["severity"] == "critical"]
        if len(critical_pii) > 2:
            violations.append({
                "type": "EXCESSIVE_PII",
                "severity": "critical",
                "detail": f"{len(critical_pii)} critical PII items detected — "
                          f"data minimization principle violated. "
                          f"Redact before proceeding.",
                "gdpr_ref": "Art. 5(1)(c)",
            })
        elif len(pii_findings) > 5:
            warnings.append({
                "type": "HIGH_PII_DENSITY",
                "severity": "medium",
                "detail": f"{len(pii_findings)} PII items detected across "
                          f"scenes — review whether all are necessary.",
                "gdpr_ref": "Art. 5(1)(c)",
            })

    # ── Persistence ───────────────────────────────────────────────

    @staticmethod
    def save(result: dict[str, Any], project_dir: Path) -> Path:
        """Persist the legal review to the project directory."""
        project_dir.mkdir(parents=True, exist_ok=True)
        path = project_dir / "legal_review.json"
        path.write_text(
            json.dumps(result, indent=2, default=str),
            encoding="utf-8",
        )
        logger.info("Legal review saved to %s", path)
        return path


# ── Helpers ───────────────────────────────────────────────────────

def _redact(value: str) -> str:
    """Partially redact a PII value for logging (show first/last chars)."""
    if len(value) <= 4:
        return "***"
    return value[:2] + "*" * (len(value) - 4) + value[-2:]


def _excerpt(text: str, value: str, window: int = 60) -> str:
    idx = text.lower().find(value.lower())
    if idx < 0:
        return text[:window] + "…" if len(text) > window else text
    start = max(0, idx - 25)
    end = min(len(text), idx + len(value) + 35)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{text[start:end]}{suffix}"
