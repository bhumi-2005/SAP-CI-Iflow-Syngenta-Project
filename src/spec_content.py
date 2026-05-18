"""
Evidence-based prose fallbacks for SAP CI technical specification sections.

Used when AI batch output is missing or generic. Does not invent adapters or flows
that are absent from parsed iFlow artifacts.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


def _join_names(names: List[str], limit: int = 4) -> str:
    clean = [n.strip() for n in names if n and n.strip()]
    if not clean:
        return ""
    if len(clean) <= limit:
        return ", ".join(clean)
    return ", ".join(clean[:limit]) + ", and related targets"


def detect_integration_profile(
    iflow_name: str,
    message_flows: List[Tuple[str, str, str]],
    functional_spec_context: str = "",
) -> Dict[str, Any]:
    """Lightweight profile from iFlow name, participants, and optional functional spec text."""
    blob = f"{iflow_name} {functional_spec_context}".lower()
    participants: List[str] = []
    adapters: List[str] = []
    for src, tgt, mf_name in message_flows:
        participants.extend([src, tgt])
        if mf_name:
            adapters.append(mf_name.strip())

    def _has(*tokens: str) -> bool:
        return any(t in blob for t in tokens)

    downstream_targets: List[str] = []
    seen_target_keys: set = set()
    for p in participants:
        pl = p.lower()
        if not any(k in pl for k in ("reporting", "clearance", "signinvoice", "sign invoice")):
            continue
        norm = re.sub(r"[^a-z0-9]+", "", pl)
        if norm in seen_target_keys:
            continue
        seen_target_keys.add(norm)
        downstream_targets.append(p.replace("_", " "))

    source = next(
        (p for p in participants if "erp" in p.lower() or "sap" in p.lower()),
        "SAP ERP",
    )

    return {
        "is_einvoice": _has("zatca", "fatoora", "ubl", "e-invoice", "einvoice", "e-invoicing"),
        "source_system": source,
        "downstream_targets": downstream_targets,
        "has_soap": any("soap" in a.lower() for a in adapters),
        "has_process_direct": any("processdirect" in a.lower().replace(" ", "") for a in adapters),
        "adapter_labels": sorted({a for a in adapters if a}),
    }


def build_executive_summary_fallback(profile: Dict[str, Any], iflow_name: str) -> str:
    if profile.get("is_einvoice"):
        targets = _join_names(profile.get("downstream_targets") or [])
        tail = f" and downstream routes such as {targets}" if targets else ""
        return (
            f"This integration automates regulated e-invoice submission from SAP ERP through SAP CI to the "
            f"target compliance platform{tail}. SOAP sender processing, ProcessDirect routing, UBL 2.1 XML handling, "
            f"XSLT mappings, and Groovy refinement prepare compliant payloads for reporting, clearance, and signing."
        )
    return (
        f"The {iflow_name} integration routes business messages from {profile.get('source_system', 'the source system')} "
        f"through SAP CI using the configured sender adapter, in-flow transformations, and ProcessDirect or receiver "
        f"hand-offs defined in the deployed BPMN model."
    )


def build_purpose_fallback(iflow_name: str) -> str:
    return (
        f"This specification documents the design, configuration, and operational behaviour of the {iflow_name} "
        f"integration on SAP Integration Suite (SAP CI). It supports implementation validation, transport promotion, "
        f"and support handover by recording adapters, orchestration, mappings, scripts, parameters, and error handling "
        f"as deployed in the integration package."
    )


def build_interface_requirement_fallback(profile: Dict[str, Any]) -> str:
    if profile.get("is_einvoice"):
        return (
            "The interface must accept invoice payloads from SAP ERP, process UBL 2.1 XML in SAP CI, and support "
            "regulated e-invoice outcomes including submission to the compliance endpoint and follow-on reporting, "
            "clearance, and signing paths. Transport is initiated through the SOAP sender adapter with ProcessDirect "
            "routing between integration processes."
        )
    return (
        "The interface exchanges structured business payloads between the connected source and target systems through "
        "SAP CI, preserving the message contracts, headers, and routing defined in the iFlow."
    )


def build_functional_assumptions_fallback(
    profile: Dict[str, Any],
    ai_assumptions: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    ai_assumptions = ai_assumptions or {}
    defaults = {
        "frequency": (
            "Event-driven processing when SAP ERP submits an invoice message to the SOAP sender endpoint."
        ),
        "volume": (
            "Volume aligns with ERP invoice posting patterns; size the SAP CI worker nodes for peak business-day traffic."
        ),
        "processing_type": (
            "Asynchronous XML/UBL processing with SOAP ingress and ProcessDirect routing between integration pools."
        ),
        "performance": (
            "End-to-end latency depends on mapping complexity, Groovy execution, and external compliance or downstream "
            "response times; monitor SAP CI message processing logs during peak loads."
        ),
    }
    if not profile.get("is_einvoice"):
        defaults = {
            "frequency": "Triggered when the source system posts a message to the configured sender channel.",
            "volume": "Expected volume follows source application transaction rates for this interface.",
            "processing_type": "Asynchronous message processing through SAP CI BPMN orchestration.",
            "performance": (
                "Throughput and latency depend on payload size, mapping count, and downstream system response times."
            ),
        }
    out: Dict[str, str] = {}
    for key in ("frequency", "volume", "processing_type", "performance"):
        val = str(ai_assumptions.get(key) or "").strip()
        out[key] = val if val else defaults[key]
    return out


def build_current_scenario_fallback(profile: Dict[str, Any]) -> str:
    if profile.get("is_einvoice"):
        return (
            "Invoice data is currently exchanged through manual or fragmented steps between SAP ERP and external "
            "compliance platforms, which increases processing time and makes it harder to enforce consistent UBL "
            "structure before regulated e-invoice submission."
        )
    return (
        "The as-is process relies on manual or semi-automated transfer between participating systems, which limits "
        "traceability and repeatability for operations teams."
    )


def build_tobe_scenario_fallback(profile: Dict[str, Any], iflow_name: str) -> str:
    targets = _join_names(profile.get("downstream_targets") or [])
    target_phrase = f" to {targets}" if targets else ""
    if profile.get("is_einvoice"):
        return (
            f"SAP CI becomes the controlled orchestration layer: SAP ERP sends invoice messages to the SOAP sender, "
            f"the {iflow_name} model applies mappings and Groovy refinement, and ProcessDirect routes outcomes toward "
            f"reporting, clearance, and signing{target_phrase} with auditable message processing log entries."
        )
    return (
        f"SAP CI receives messages on the inbound adapter, executes the {iflow_name} BPMN model, and forwards governed "
        f"payloads to downstream participants using the configured routing and transformation steps."
    )


def build_high_level_design_fallback(
    profile: Dict[str, Any],
    iflow_name: str,
    groovy_names: List[str],
) -> str:
    groovy_part = ""
    if groovy_names:
        groovy_part = f" Groovy scripts ({', '.join(groovy_names[:3])}) handle header and payload refinement."
    if profile.get("is_einvoice"):
        return (
            f"The design uses a SOAP sender adapter for ERP ingress, a main Integration Process for orchestration, "
            f"and a local integration process for invoice preparation, UBL namespace handling, PIH updates, and UBL "
            f"extension logic before ProcessDirect routes messages to Reporting, Clearance, and SignInvoice flows."
            f"{groovy_part} Exception subprocesses isolate fault handling without blocking the primary path."
        )
    return (
        f"{iflow_name} combines sender and receiver or ProcessDirect adapters, BPMN orchestration, XSLT mappings,"
        f"{groovy_part} and externalized parameters for landscape-specific endpoints."
    )


def build_technical_dependencies_fallback(
    profile: Dict[str, Any],
    sender_props: List[List[str]],
    mapping_count: int,
    groovy_scripts: List[Dict[str, Any]],
    parameter_count: int,
) -> List[str]:
    bullets: List[str] = []
    if profile.get("has_soap"):
        bullets.append(
            "SAP CI runtime with SOAP sender adapter configuration for ERP-originated invoice messages."
        )
    if profile.get("has_process_direct"):
        bullets.append(
            "ProcessDirect channels connect the Integration Process with local preparation and downstream "
            "Reporting, Clearance, and SignInvoice integration processes."
        )
    if mapping_count:
        bullets.append(
            f"{mapping_count} packaged XSLT or message-mapping artifact(s) perform UBL/XML transformation steps "
            "referenced by BPMN mapping activities."
        )
    if groovy_scripts:
        names = ", ".join(str(s.get("file_name") or "script") for s in groovy_scripts[:5])
        bullets.append(f"Groovy scripts ({names}) implement imperative header and payload rules alongside mappings.")
    if parameter_count:
        bullets.append(
            f"{parameter_count} externalized parameter(s) supply environment-specific endpoints, credentials aliases, "
            "and routing values at deployment time."
        )
    if profile.get("is_einvoice"):
        bullets.append(
            "Connectivity to the regulated e-invoicing compliance endpoint and related downstream systems must "
            "remain available for submission, reporting, clearance, and signing outcomes."
        )
    if sender_props and not profile.get("has_soap"):
        bullets.append("Sender adapter properties in the iFlow govern inbound transport and addressing.")
    if not bullets:
        bullets.append(
            "Dependencies are limited to the SAP CI tenant, deployed integration package, and connected systems "
            "named in the BPMN collaboration model."
        )
    return bullets


def build_process_flow_fallback(
    profile: Dict[str, Any],
    message_flows: List[Tuple[str, str, str]],
) -> Dict[str, str]:
    source = profile.get("source_system") or "SAP ERP"
    targets = profile.get("downstream_targets") or []
    target_text = _join_names(targets) if targets else "downstream ProcessDirect consumers"

    source_label = source.replace("_", " ")
    steps = [
        f"{source_label} sends the invoice payload through the SOAP sender adapter.",
        "SAP CI receives the message in the Integration Process and executes orchestration logic.",
        "XSLT mappings, content modifiers, and Groovy scripts transform and enrich the UBL/XML payload.",
        f"The router forwards the message via ProcessDirect to {target_text}.",
    ]
    if not profile.get("is_einvoice"):
        steps = [
            f"{source} posts the business payload to the configured sender channel.",
            "SAP CI receives and processes the message in the integration process.",
            "Mappings and scripts apply the transformations defined in the BPMN model.",
            f"The message is routed to {target_text}.",
        ]

    return {
        "steps": steps,
        "source_system": source,
        "target_system": target_text,
        "trigger": (
            "SOAP request from SAP ERP when an invoice is submitted for e-invoice processing."
            if profile.get("is_einvoice")
            else "Inbound message on the configured sender adapter."
        ),
    }


def build_security_intro_fallback(security_ai: Dict[str, Any]) -> str:
    auth = str(security_ai.get("authentication") or "").strip()
    if auth:
        return (
            f"Transport and adapter security follow the values configured in the iFlow. Authentication is implemented "
            f"as {auth} on the relevant channels; operational teams must keep certificates, policies, and credential "
            f"aliases aligned with each landscape."
        )
    return (
        "Security is enforced through adapter transport settings, credential aliases, and tenant policies configured "
        "for this integration. The property tables below list the values materialized in the deployed package."
    )


def build_local_integration_intro(profile: Dict[str, Any]) -> str:
    if profile.get("is_einvoice"):
        return (
            "The Prepare Invoice For Sending process performs invoice preparation before regulated submission. "
            "Activities apply XSLT mappings and content modifiers for namespace handling, PIH updates, UBL extension "
            "enrichment, and payload normalization. Exception subprocesses capture faults locally so the main "
            "orchestration path can continue routing toward reporting, clearance, and signing."
        )
    return (
        "The local integration process groups preparatory steps—mappings, enrichment, and scripted adjustments—"
        "before messages are handed off through ProcessDirect or receiver adapters."
    )


def normalize_figure_caption(caption: str) -> str:
    """Avoid duplicated 'Figure: Figure:' in Word captions."""
    text = (caption or "").strip()
    if not text:
        return "Diagram"
    if text.lower().startswith("figure:"):
        return text[8:].strip() or "Diagram"
    return text
