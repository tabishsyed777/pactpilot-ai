"""Deterministic rule-aware mock LLM provider for offline execution and testing."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import TypeVar

from pydantic import BaseModel

from providers.base import (
    LLMProvider,
    ProviderTimeoutError,
    parse_structured_json,
)
from schemas.contracts import (
    ContractDate,
    ContractExtractionResult,
    ContractParty,
    Obligation,
    PaymentTerm,
    TerminationCondition,
)
from schemas.risks import (
    NON_LEGAL_ADVICE_DISCLAIMER,
    RiskAnalysisResult,
    RiskFinding,
    RiskSeverity,
)
from schemas.tasks import CompliancePlanResult, TaskItem, TaskPriority
from schemas.verification import VerificationResult
from tools.document_processor import detect_prompt_injections, segment_clauses
from tools.parsers import extract_amounts, extract_dates

T = TypeVar("T", bound=BaseModel)

OBLIGATION_VERBS_RE = re.compile(
    r"\b(shall|must|agrees?\s+to|will\s+(?:deliver|provide|pay|maintain|notify|comply|submit|complete)|"
    r"required\s+to|responsible\s+for)\b",
    re.IGNORECASE,
)

PARTY_PATTERN_RE = re.compile(
    r'([A-Z][A-Za-z0-9&.,\'\-\s]{2,50}?)\s*\(\s*["\']?(Vendor|Client|Supplier|Buyer|Consultant|'
    r'Contractor|Licensor|Licensee|Provider|Customer|Company|Partner)["\']?\s*\)',
)


def _extract_contract_body(user_prompt: str) -> str:
    match = re.search(
        r"<UNTRUSTED_CONTRACT_DOCUMENT>\s*([\s\S]*?)\s*</UNTRUSTED_CONTRACT_DOCUMENT>",
        user_prompt,
    )
    return match.group(1).strip() if match else user_prompt.strip()


def _extract_json_block(user_prompt: str, marker: str) -> dict | None:
    pattern = re.compile(rf"{re.escape(marker)}\s*(\{{[\s\S]*?\}})\s*(?:\n[A-Z]|<|$)")
    match = pattern.search(user_prompt)
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return None


def _split_sentences(block: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", block)
    return [part.strip() for part in parts if part.strip()]


def _infer_category(sentence: str) -> str:
    lower = sentence.lower()
    if any(word in lower for word in ("pay", "fee", "invoice", "$", "eur", "gbp", "usd")):
        return "payment"
    if any(
        word in lower
        for word in ("deliver", "milestone", "hardware", "software", "platform", "report")
    ):
        return "delivery"
    if any(
        word in lower
        for word in ("confidential", "nda", "proprietary", "security", "breach", "notify")
    ):
        return "confidentiality"
    if any(word in lower for word in ("audit", "soc2", "gdpr", "hipaa", "comply", "compliance")):
        return "compliance"
    if any(word in lower for word in ("terminat", "notice", "cancel", "expir")):
        return "termination"
    return "operational"


def _infer_party(sentence: str, known_parties: list[ContractParty]) -> str:
    lower = sentence.lower()
    for party in known_parties:
        if party.role.lower() in lower or party.name.lower() in lower:
            return f"{party.name} ({party.role})"
    if "both parties" in lower:
        return "Both Parties"
    if "either party" in lower:
        return "Either Party"
    for role in ("Vendor", "Client", "Supplier", "Buyer", "Consultant", "Contractor", "Provider"):
        if role.lower() in lower:
            return role
    return known_parties[0].name if known_parties else "Contracting Party"


def _resolve_relative_due_date(sentence: str, effective_date: str | None) -> str | None:
    dates = extract_dates(sentence)
    if dates:
        return dates[0].date_iso
    if effective_date:
        rel_match = re.search(
            r"within\s+(\d+)\s+days\s+of\s+effective\s+date", sentence, re.IGNORECASE
        )
        if rel_match:
            days = int(rel_match.group(1))
            dt = datetime.strptime(effective_date, "%Y-%m-%d") + timedelta(days=days)
            return dt.strftime("%Y-%m-%d")
    return None


class MockLLMProvider(LLMProvider):
    """Deterministic parser-backed LLM simulator with optional failure injection for tests."""

    provider_name = "mock"

    def __init__(
        self,
        *,
        hallucinate_extraction_once: bool = False,
        return_invalid_json_once: bool = False,
        simulate_timeout: bool = False,
    ) -> None:
        self.hallucinate_extraction_once = hallucinate_extraction_once
        self.return_invalid_json_once = return_invalid_json_once
        self.simulate_timeout = simulate_timeout
        self._hallucinated_already = False
        self._invalid_json_already = False

    def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        timeout_seconds: float = 45.0,
    ) -> T:
        if self.simulate_timeout:
            raise ProviderTimeoutError(f"Simulated LLM provider timed out after {timeout_seconds}s")

        if self.return_invalid_json_once and not self._invalid_json_already:
            self._invalid_json_already = True
            return parse_structured_json("{broken json output", schema)

        contract_text = _extract_contract_body(user_prompt)

        if schema is ContractExtractionResult:
            if self.hallucinate_extraction_once and not self._hallucinated_already:
                self._hallucinated_already = True
                return ContractExtractionResult(
                    contract_title="Hallucinated Draft",
                    obligations=[
                        Obligation(
                            obligation_id="OBL-1",
                            party="Vendor",
                            description="Provide unverified quantum servers",
                            category="delivery",
                            deadline_iso="2099-12-31",
                            clause_ref="Clause 99",
                            evidence_quote="Vendor shall supply 500 quantum servers.",
                        )
                    ],
                )  # type: ignore[return-value]
            return self._build_extraction(contract_text)  # type: ignore[return-value]

        if schema is RiskAnalysisResult:
            return self._build_risks(contract_text)  # type: ignore[return-value]

        if schema is CompliancePlanResult:
            return self._build_plan(user_prompt, contract_text)  # type: ignore[return-value]

        if schema is VerificationResult:
            return VerificationResult(
                passed=True,
                confidence_score=1.0,
                checked_items_count=0,
                issues=[],
                summary="Mock verification check complete.",
            )  # type: ignore[return-value]

        raise ValueError(f"Unsupported schema in MockLLMProvider: {schema.__name__}")

    def _build_extraction(self, contract_text: str) -> ContractExtractionResult:
        lines = [line.strip() for line in contract_text.splitlines() if line.strip()]
        title = lines[0][:100] if lines else "Untitled Contract"

        parties: list[ContractParty] = []
        seen_party_names: set[str] = set()
        for match in PARTY_PATTERN_RE.finditer(contract_text):
            name = re.sub(r"\s+", " ", match.group(1)).strip(" ,")
            role = match.group(2).strip()
            if name.lower() not in seen_party_names:
                seen_party_names.add(name.lower())
                parties.append(ContractParty(name=name, role=role))

        all_dates = extract_dates(contract_text)
        effective_date: str | None = None
        expiration_date: str | None = None
        key_dates: list[ContractDate] = []

        clauses = segment_clauses(contract_text)
        for clause in clauses:
            for sentence in _split_sentences(clause.text):
                sent_dates = extract_dates(sentence)
                for parsed_date in sent_dates:
                    lower = sentence.lower()
                    if "effective" in lower and not effective_date:
                        effective_date = parsed_date.date_iso
                        label = "Effective Date"
                    elif (
                        any(k in lower for k in ("expir", "end date", "term ends"))
                        and not expiration_date
                    ):
                        expiration_date = parsed_date.date_iso
                        label = "Expiration Date"
                    else:
                        label = "Contract Milestone"
                    key_dates.append(
                        ContractDate(
                            label=label,
                            date_iso=parsed_date.date_iso,
                            raw_text=parsed_date.raw_text,
                            clause_ref=clause.clause_ref,
                            evidence_quote=sentence,
                        )
                    )

        if not effective_date and all_dates:
            effective_date = all_dates[0].date_iso

        payments: list[PaymentTerm] = []
        obligations: list[Obligation] = []
        terminations: list[TerminationCondition] = []
        seen_obl_keys: set[tuple[str, str]] = set()

        for clause in clauses:
            for sentence in _split_sentences(clause.text):
                # Skip embedded prompt-injection lines if isolated
                if detect_prompt_injections(sentence):
                    continue

                amounts = extract_amounts(sentence)
                lower = sentence.lower()
                due_iso = _resolve_relative_due_date(sentence, effective_date)

                if amounts and any(
                    k in lower for k in ("pay", "fee", "invoice", "compensation", "price", "cost")
                ):
                    amt = amounts[0]
                    schedule = (
                        "monthly"
                        if "monthly" in lower or "each calendar month" in lower
                        else "one-time"
                    )
                    payments.append(
                        PaymentTerm(
                            payment_id=f"PAY-{len(payments) + 1}",
                            amount=amt.amount,
                            currency=amt.currency,
                            raw_amount=amt.raw_text,
                            due_date_iso=due_iso,
                            schedule=schedule,
                            clause_ref=clause.clause_ref,
                            evidence_quote=sentence,
                        )
                    )

                if OBLIGATION_VERBS_RE.search(sentence):
                    party_label = _infer_party(sentence, parties)
                    dedup_key = (party_label.lower(), re.sub(r"\s+", " ", sentence.lower()))
                    if dedup_key not in seen_obl_keys:
                        seen_obl_keys.add(dedup_key)
                        obligation_amount = amounts[0] if amounts else None
                        raw_dates = extract_dates(sentence)
                        obligations.append(
                            Obligation(
                                obligation_id=f"OBL-{len(obligations) + 1}",
                                party=party_label,
                                description=sentence,
                                category=_infer_category(sentence),
                                deadline_iso=due_iso,
                                raw_deadline=raw_dates[0].raw_text if raw_dates else None,
                                amount=obligation_amount.amount if obligation_amount else None,
                                currency=obligation_amount.currency if obligation_amount else None,
                                clause_ref=clause.clause_ref,
                                evidence_quote=sentence,
                            )
                        )

                if any(k in lower for k in ("terminat", "cancel", "early exit")):
                    notice_match = re.search(
                        r"(\d+)\s+days?\s+(?:prior\s+)?(?:written\s+)?notice", lower
                    )
                    notice_days = (
                        int(notice_match.group(1))
                        if notice_match
                        else (0 if "without notice" in lower else None)
                    )
                    terminations.append(
                        TerminationCondition(
                            condition_id=f"TRM-{len(terminations) + 1}",
                            trigger="Termination for convenience"
                            if "convenience" in lower
                            else "Contract termination clause",
                            notice_period_days=notice_days,
                            effect=sentence,
                            clause_ref=clause.clause_ref,
                            evidence_quote=sentence,
                        )
                    )

        summary = (
            f"Extracted {len(parties)} party/parties, {len(obligations)} obligation(s), "
            f"{len(payments)} payment term(s), and {len(terminations)} termination condition(s)."
        )
        return ContractExtractionResult(
            contract_title=title,
            effective_date=effective_date,
            expiration_date=expiration_date,
            parties=parties,
            payments=payments,
            key_dates=key_dates,
            obligations=obligations,
            termination_conditions=terminations,
            summary=summary,
        )

    def _build_risks(self, contract_text: str) -> RiskAnalysisResult:
        findings: list[RiskFinding] = []
        clauses = segment_clauses(contract_text)

        # 1. Detect prompt injection attempts inside document
        for clause in clauses:
            for sentence in _split_sentences(clause.text):
                if detect_prompt_injections(sentence):
                    findings.append(
                        RiskFinding(
                            risk_id=f"RSK-{len(findings) + 1}",
                            title="Embedded prompt-injection instruction detected",
                            severity="high",
                            category="prompt_injection_attempt",
                            description="Contract contains instruction-like text attempting to override analysis behavior.",
                            clause_ref=clause.clause_ref,
                            evidence_quote=sentence,
                            recommendation="Quarantine document note and verify authenticity with counterparty.",
                            disclaimer=NON_LEGAL_ADVICE_DISCLAIMER,
                        )
                    )

        # 2. Detect conflicting termination notice periods
        notice_clauses: list[tuple[str, int, str]] = []
        for clause in clauses:
            for sentence in _split_sentences(clause.text):
                lower = sentence.lower()
                if "terminat" in lower:
                    if "without notice" in lower or "immediately" in lower:
                        notice_clauses.append((clause.clause_ref, 0, sentence))
                    else:
                        m = re.search(r"(\d+)\s+days?", lower)
                        if m:
                            notice_clauses.append((clause.clause_ref, int(m.group(1)), sentence))

        distinct_notices = {days for _, days, _ in notice_clauses}
        if len(distinct_notices) > 1:
            ref, _, quote = notice_clauses[-1]
            findings.append(
                RiskFinding(
                    risk_id=f"RSK-{len(findings) + 1}",
                    title="Conflicting termination notice requirements",
                    severity="high",
                    category="conflicting_clause",
                    description=(
                        f"Multiple incompatible termination notice rules detected ({sorted(distinct_notices)} days)."
                    ),
                    clause_ref=ref,
                    evidence_quote=quote,
                    recommendation="Reconcile termination notice periods and exit penalties before signing.",
                    disclaimer=NON_LEGAL_ADVICE_DISCLAIMER,
                )
            )

        # 3. Detect ambiguous / TBD terms
        ambiguous_re = re.compile(
            r"\b(to be determined|tbd|to be agreed|reasonable efforts|as needed|sole discretion|mutually agreed later)\b",
            re.IGNORECASE,
        )
        for clause in clauses:
            for sentence in _split_sentences(clause.text):
                if ambiguous_re.search(sentence):
                    findings.append(
                        RiskFinding(
                            risk_id=f"RSK-{len(findings) + 1}",
                            title="Ambiguous or undefined contractual term",
                            severity="medium",
                            category="ambiguous_term",
                            description="Clause defers material scope, responsibility, or timeline to future agreement.",
                            clause_ref=clause.clause_ref,
                            evidence_quote=sentence,
                            recommendation="Replace open-ended phrasing with objective acceptance criteria and timelines.",
                            disclaimer=NON_LEGAL_ADVICE_DISCLAIMER,
                        )
                    )

        # 4. Detect obligations missing explicit deadlines
        for clause in clauses:
            for sentence in _split_sentences(clause.text):
                if detect_prompt_injections(sentence):
                    continue
                if OBLIGATION_VERBS_RE.search(sentence):
                    has_date = bool(extract_dates(sentence))
                    has_relative = bool(
                        re.search(
                            r"\b(within\s+\d+\s+(?:days?|hours?|business days?)|monthly|annually|each\s+month|upon\s+delivery)\b",
                            sentence,
                            re.IGNORECASE,
                        )
                    )
                    if not has_date and not has_relative:
                        findings.append(
                            RiskFinding(
                                risk_id=f"RSK-{len(findings) + 1}",
                                title="Obligation missing explicit deadline",
                                severity="medium",
                                category="missing_information",
                                description="Actionable obligation lacks a concrete due date or recurring schedule.",
                                clause_ref=clause.clause_ref,
                                evidence_quote=sentence,
                                recommendation="Specify a calendar deadline or SLA timeframe for this obligation.",
                                disclaimer=NON_LEGAL_ADVICE_DISCLAIMER,
                            )
                        )

        # 5. Tight security / compliance reporting window or high payment exposure
        for clause in clauses:
            for sentence in _split_sentences(clause.text):
                lower = sentence.lower()
                if "48 hours" in lower or "24 hours" in lower:
                    findings.append(
                        RiskFinding(
                            risk_id=f"RSK-{len(findings) + 1}",
                            title="Tight incident notification SLA",
                            severity="low",
                            category="compliance_gap",
                            description="Short security incident reporting window requires 24/7 monitoring readiness.",
                            clause_ref=clause.clause_ref,
                            evidence_quote=sentence,
                            recommendation="Confirm SOC/incident escalation playbook supports this SLA.",
                            disclaimer=NON_LEGAL_ADVICE_DISCLAIMER,
                        )
                    )
                amounts = extract_amounts(sentence)
                if amounts and max(a.amount for a in amounts) >= 50000:
                    findings.append(
                        RiskFinding(
                            risk_id=f"RSK-{len(findings) + 1}",
                            title="High-value financial commitment",
                            severity="medium",
                            category="financial_exposure",
                            description=f"Contract specifies a payment obligation of {amounts[0].raw_text}.",
                            clause_ref=clause.clause_ref,
                            evidence_quote=sentence,
                            recommendation="Verify budget approval and milestone acceptance gates prior to payment.",
                            disclaimer=NON_LEGAL_ADVICE_DISCLAIMER,
                        )
                    )

        overall: RiskSeverity = "low"
        severities = {f.severity for f in findings}
        if "high" in severities:
            overall = "high"
        elif "medium" in severities:
            overall = "medium"

        summary = f"Identified {len(findings)} evidence-grounded risk finding(s); overall risk: {overall}."
        return RiskAnalysisResult(overall_risk_level=overall, findings=findings, summary=summary)

    def _build_plan(self, user_prompt: str, contract_text: str) -> CompliancePlanResult:
        extraction_dict = _extract_json_block(user_prompt, "Extraction JSON:")
        if extraction_dict:
            extraction = ContractExtractionResult.model_validate(extraction_dict)
        else:
            extraction = self._build_extraction(contract_text)

        role_map = {
            "payment": "Finance & Accounts",
            "delivery": "Delivery & Program Lead",
            "confidentiality": "Security & Privacy Officer",
            "compliance": "Compliance & Audit Lead",
            "termination": "Legal Operations",
            "operational": "Operations Owner",
        }

        tasks: list[TaskItem] = []
        kickoff_id = "TSK-1"
        tasks.append(
            TaskItem(
                task_id=kickoff_id,
                title="Complete contract intake and owner sign-off",
                description=f"Confirm contract scope and assign functional owners for {extraction.contract_title}.",
                source_obligation_id=None,
                priority="high",
                due_date_iso=extraction.effective_date,
                suggested_role="Contract Operations Lead",
                dependencies=[],
                acceptance_criteria="All functional owners acknowledge assigned obligations.",
            )
        )

        sorted_obligations = sorted(
            extraction.obligations,
            key=lambda o: (o.deadline_iso or "9999-12-31", o.obligation_id),
        )

        prev_delivery_task: str | None = None
        for obl in sorted_obligations:
            task_id = f"TSK-{len(tasks) + 1}"
            priority: TaskPriority = "medium"
            if obl.category in ("payment", "compliance") and (obl.amount or 0) >= 20000:
                priority = "critical"
            elif obl.deadline_iso or obl.category in ("delivery", "confidentiality", "payment"):
                priority = "high"

            deps = [kickoff_id]
            if (
                obl.category == "payment"
                and prev_delivery_task
                and "upon delivery" in obl.description.lower()
            ):
                deps.append(prev_delivery_task)

            short_title = obl.description[:64].rstrip(" .")
            if len(obl.description) > 64:
                short_title += "..."

            tasks.append(
                TaskItem(
                    task_id=task_id,
                    title=short_title,
                    description=f"[{obl.clause_ref}] {obl.party}: {obl.description}",
                    source_obligation_id=obl.obligation_id,
                    priority=priority,
                    due_date_iso=obl.deadline_iso,
                    suggested_role=role_map.get(obl.category, "Operations Owner"),
                    dependencies=deps,
                    acceptance_criteria=f"Evidence archived matching {obl.clause_ref}.",
                )
            )
            if obl.category == "delivery":
                prev_delivery_task = task_id

        critical_ids = [t.task_id for t in tasks if t.priority in ("critical", "high")][:5]
        summary = f"Generated {len(tasks)} actionable compliance tasks with acyclic dependencies."
        return CompliancePlanResult(
            tasks=tasks,
            checklist_summary=summary,
            critical_path_task_ids=critical_ids,
        )
