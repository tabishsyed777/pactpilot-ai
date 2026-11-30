"""Deterministic evidence, clause, date, amount, duplicate, and DAG verification tools."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from difflib import SequenceMatcher

from schemas.contracts import ContractExtractionResult
from schemas.risks import RiskAnalysisResult
from schemas.tasks import CompliancePlanResult, detect_task_cycles
from schemas.verification import VerificationIssue, VerificationResult, VerificationTarget
from tools.document_processor import segment_clauses
from tools.parsers import extract_amounts, extract_dates, normalize_date

RELATIVE_EFFECTIVE_RE = re.compile(
    r"\bwithin\s+(\d+)\s+days?\s+(?:of|from|after)\s+(?:the\s+)?effective\s+date\b",
    re.IGNORECASE,
)


def _normalize_for_match(text: str) -> str:
    """Normalize whitespace and punctuation spacing for deterministic quote lookup."""
    return re.sub(r"\s+", " ", text).strip().lower()


def is_quote_grounded(quote: str, document_text: str) -> bool:
    """Check whether an evidence quote appears verbatim (up to whitespace/case) in text."""
    norm_quote = _normalize_for_match(quote)
    if len(norm_quote) < 4:
        return False
    norm_doc = _normalize_for_match(document_text)
    if norm_quote in norm_doc:
        return True
    stripped_quote = norm_quote.strip(".,;:\"'() ")
    return len(stripped_quote) >= 4 and stripped_quote in norm_doc


def _are_similar_descriptions(a: str, b: str) -> bool:
    norm_a = _normalize_for_match(a)
    norm_b = _normalize_for_match(b)
    if norm_a == norm_b:
        return True
    return SequenceMatcher(None, norm_a, norm_b).ratio() >= 0.88


def _resolve_effective_date(document_text: str, extraction: ContractExtractionResult) -> str | None:
    if extraction.effective_date:
        norm = normalize_date(extraction.effective_date)
        if norm:
            return norm
    for line in document_text.splitlines():
        if "effective" in line.lower():
            dates = extract_dates(line)
            if dates:
                return dates[0].date_iso
    return None


def _is_date_grounded_in_quote(
    date_iso: str,
    evidence_quote: str,
    effective_date: str | None,
) -> bool:
    """Verify an ISO date against explicit dates or computable Effective Date offsets in the quote."""
    norm_date = normalize_date(date_iso) or date_iso
    quote_dates = {d.date_iso for d in extract_dates(evidence_quote)}
    if quote_dates:
        return norm_date in quote_dates

    rel_match = RELATIVE_EFFECTIVE_RE.search(evidence_quote)
    if rel_match and effective_date:
        try:
            days = int(rel_match.group(1))
            base = datetime.strptime(effective_date, "%Y-%m-%d")
            computed_iso = (base + timedelta(days=days)).strftime("%Y-%m-%d")
            return norm_date == computed_iso
        except ValueError:
            return False

    return False


def _is_amount_grounded_in_quote(
    amount: float,
    currency: str | None,
    evidence_quote: str,
) -> bool:
    """Verify numeric amount (and currency if provided) appears in the cited evidence quote."""
    quote_amounts = extract_amounts(evidence_quote)
    if not quote_amounts:
        return False
    target_val = round(amount, 2)
    for parsed in quote_amounts:
        if round(parsed.amount, 2) == target_val:
            if currency and parsed.currency.upper() != currency.upper():
                continue
            return True
    return False


def verify_outputs_against_document(
    document_text: str,
    extraction: ContractExtractionResult,
    risks: RiskAnalysisResult,
    plan: CompliancePlanResult,
) -> VerificationResult:
    """Validate extraction, risk findings, and task plan against source contract clauses."""
    issues: list[VerificationIssue] = []
    checked = 0

    clauses = segment_clauses(document_text)
    clauses_map = {c.clause_ref.lower(): c.text for c in clauses}
    effective_date = _resolve_effective_date(document_text, extraction)

    def add_issue(
        target: VerificationTarget,
        field_path: str,
        item_id: str | None,
        issue_type: str,
        description: str,
        expected_evidence: str | None = None,
    ) -> None:
        issues.append(
            VerificationIssue(
                issue_id=f"VER-{len(issues) + 1}",
                target_agent=target,
                field_path=field_path,
                item_id=item_id,
                issue_type=issue_type,  # type: ignore[arg-type]
                description=description,
                expected_evidence=expected_evidence,
            )
        )

    def check_quote_and_clause(
        target: VerificationTarget,
        field_prefix: str,
        item_id: str,
        clause_ref: str,
        evidence_quote: str,
        missing_type: str,
    ) -> bool:
        if not is_quote_grounded(evidence_quote, document_text):
            add_issue(
                target,
                f"{field_prefix}.evidence_quote",
                item_id,
                missing_type,
                f"Evidence quote not found in source contract: '{evidence_quote[:60]}'",
            )
            return False

        clause_text = clauses_map.get(clause_ref.strip().lower())
        if clause_text is not None and not is_quote_grounded(evidence_quote, clause_text):
            add_issue(
                target,
                f"{field_prefix}.clause_ref",
                item_id,
                "unsupported_claim",
                f"Evidence quote does not belong to cited '{clause_ref}'.",
                expected_evidence=clause_text[:120],
            )
            return False
        return True

    # 1. Verify payments strictly against their cited clause and quote
    for payment in extraction.payments:
        checked += 1
        check_quote_and_clause(
            "extraction",
            f"payments[{payment.payment_id}]",
            payment.payment_id,
            payment.clause_ref,
            payment.evidence_quote,
            "hallucination",
        )
        if not _is_amount_grounded_in_quote(
            payment.amount, payment.currency, payment.evidence_quote
        ):
            add_issue(
                "extraction",
                f"payments[{payment.payment_id}].amount",
                payment.payment_id,
                "amount_mismatch",
                (
                    f"Payment amount {payment.amount} ({payment.currency}) is not "
                    "present in the cited evidence quote."
                ),
                expected_evidence=payment.evidence_quote,
            )
        if payment.due_date_iso and not _is_date_grounded_in_quote(
            payment.due_date_iso, payment.evidence_quote, effective_date
        ):
            add_issue(
                "extraction",
                f"payments[{payment.payment_id}].due_date_iso",
                payment.payment_id,
                "date_mismatch",
                (
                    f"Payment due date {payment.due_date_iso} is not supported by "
                    "the cited evidence quote or a known trigger date."
                ),
                expected_evidence=payment.evidence_quote,
            )

    # 2. Verify obligations & duplicate detection
    seen_obligations: list[tuple[str, str, str]] = []
    for obl in extraction.obligations:
        checked += 1
        check_quote_and_clause(
            "extraction",
            f"obligations[{obl.obligation_id}]",
            obl.obligation_id,
            obl.clause_ref,
            obl.evidence_quote,
            "hallucination",
        )
        if obl.amount is not None and not _is_amount_grounded_in_quote(
            obl.amount, obl.currency, obl.evidence_quote
        ):
            add_issue(
                "extraction",
                f"obligations[{obl.obligation_id}].amount",
                obl.obligation_id,
                "amount_mismatch",
                f"Obligation amount {obl.amount} not supported by cited evidence quote.",
                expected_evidence=obl.evidence_quote,
            )
        if obl.deadline_iso and not _is_date_grounded_in_quote(
            obl.deadline_iso, obl.evidence_quote, effective_date
        ):
            add_issue(
                "extraction",
                f"obligations[{obl.obligation_id}].deadline_iso",
                obl.obligation_id,
                "date_mismatch",
                (
                    f"Obligation deadline {obl.deadline_iso} is not supported by "
                    "the cited evidence quote or a known trigger date."
                ),
                expected_evidence=obl.evidence_quote,
            )

        party_norm = _normalize_for_match(obl.party)
        for prev_id, prev_party, prev_desc in seen_obligations:
            if party_norm == prev_party and _are_similar_descriptions(obl.description, prev_desc):
                add_issue(
                    "extraction",
                    f"obligations[{obl.obligation_id}]",
                    obl.obligation_id,
                    "duplicate_obligation",
                    f"Obligation '{obl.obligation_id}' duplicates '{prev_id}'.",
                )
                break
        seen_obligations.append((obl.obligation_id, party_norm, obl.description))

    # 3. Verify termination conditions
    for term in extraction.termination_conditions:
        checked += 1
        check_quote_and_clause(
            "extraction",
            f"termination_conditions[{term.condition_id}]",
            term.condition_id,
            term.clause_ref,
            term.evidence_quote,
            "missing_evidence",
        )

    # 4. Verify risk findings
    for finding in risks.findings:
        checked += 1
        check_quote_and_clause(
            "risk",
            f"findings[{finding.risk_id}]",
            finding.risk_id,
            finding.clause_ref,
            finding.evidence_quote,
            "unsupported_claim",
        )

    # 5. Verify task plan references and DAG acyclicity
    valid_obligation_ids = {obl.obligation_id for obl in extraction.obligations}
    cycle_ids = detect_task_cycles(plan.tasks)
    if cycle_ids:
        add_issue(
            "planning",
            "plan.tasks",
            ",".join(cycle_ids),
            "circular_dependency",
            f"Circular task dependencies detected: {cycle_ids}",
        )
    for task in plan.tasks:
        checked += 1
        if task.source_obligation_id and task.source_obligation_id not in valid_obligation_ids:
            add_issue(
                "planning",
                f"tasks[{task.task_id}].source_obligation_id",
                task.task_id,
                "unsupported_claim",
                f"Task references unknown obligation '{task.source_obligation_id}'.",
            )

    # 6. Empty extraction must be flagged as inconclusive / insufficient evidence
    has_extracted_items = bool(
        extraction.obligations or extraction.payments or extraction.termination_conditions
    )
    if checked == 0 or not has_extracted_items:
        add_issue(
            "extraction",
            "extraction",
            None,
            "insufficient_evidence",
            "Insufficient evidence: extraction produced no verifiable obligations, payments, or termination clauses.",
        )
        return VerificationResult(
            passed=False,
            inconclusive=True,
            confidence_score=0.0,
            checked_items_count=checked,
            issues=issues,
            revision_target="extraction",
            summary="Inconclusive verification: insufficient extracted evidence to verify contract compliance.",
        )

    passed = len(issues) == 0
    confidence = round(max(0.0, 1.0 - (len(issues) / max(checked, 1))), 3)

    revision_target: VerificationTarget | None = None
    if issues:
        targets = {issue.target_agent for issue in issues}
        for candidate in ("extraction", "risk", "planning"):
            if candidate in targets:
                revision_target = candidate  # type: ignore[assignment]
                break

    summary = (
        f"Verified {checked} extracted/planned items with 0 issues."
        if passed
        else f"Verification failed with {len(issues)} issue(s); routing revision to {revision_target}."
    )

    return VerificationResult(
        passed=passed,
        inconclusive=False,
        confidence_score=confidence,
        checked_items_count=checked,
        issues=issues,
        revision_target=revision_target,
        summary=summary,
    )
