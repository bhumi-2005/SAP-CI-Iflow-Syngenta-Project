"""
AI Generator - Optimized version with batch processing, streaming, and improved prompts.

Key Improvements:
- Batch API calls: 14 calls to 1-2 calls
- Streaming responses for better UX
- Structured JSON output
- Gemini 2.0 Flash Thinking support
- Enhanced prompt engineering
- Smart caching with semantic keys
- Syngenta-standard document structure support

STRICT RULES enforced in all prompts:
- Always use "SAP CI", never "SAP CPI"
- Groovy script summaries: exactly 1 line, under 15 words
- Overview: exactly 2 sentences
- Message flow: exactly 2-3 sentences, direction GSAP -> SAP CI -> MIC
- Section 3.4: 3-4 bullet points of real technical dependencies
- Local process: structured step table
"""

import hashlib
import json
import time
import re
from pathlib import Path
from typing import Optional, Dict, Any, Generator, List
import sys
import logging

sys.path.insert(0, str(Path(__file__).parent.parent))

from google import genai
from google.genai import errors
from google.genai import types
from config.settings import (
    GEMINI_API_KEY,
    AI_MODEL,
    AI_MODEL_THINKING,
    AI_MODEL_FALLBACK,
    AI_TIMEOUT_SECONDS,
    TEMP_DIR,
    ENABLE_AI_CACHING,
    AI_MAX_RETRIES,
    AI_SENTENCE_LIMIT,
    ENABLE_BATCH_MODE,
    ENABLE_STREAMING,
    USE_THINKING_MODEL,
)

logger = logging.getLogger(__name__)


def _retry_after_seconds(exc: BaseException) -> float:
    """Honor Retry-After from API error response when present."""
    if not isinstance(exc, errors.ClientError):
        return 0.0
    resp = getattr(exc, "response", None)
    if resp is None:
        return 0.0
    headers = getattr(resp, "headers", None) or {}
    ra = headers.get("retry-after") or headers.get("Retry-After")
    if ra is None:
        return 0.0
    try:
        return float(ra)
    except (TypeError, ValueError):
        return 0.0


def _is_quota_or_transient(exc: BaseException) -> bool:
    """429 / quota / overloaded — worth longer backoff or alternate model."""
    if isinstance(exc, errors.ServerError):
        return True
    if isinstance(exc, errors.ClientError):
        code = getattr(exc, "code", None)
        if code in (408, 429):
            return True
        status = str(getattr(exc, "status", "") or "").upper()
        if status in ("RESOURCE_EXHAUSTED", "UNAVAILABLE", "DEADLINE_EXCEEDED"):
            return True
    text = str(exc).upper()
    if "RESOURCE_EXHAUSTED" in text or "TOO MANY REQUESTS" in text:
        return True
    if " 429 " in f" {text} " or text.startswith("429 ") or " 429." in text:
        return True
    if "UNAVAILABLE" in text or "DEADLINE_EXCEEDED" in text:
        return True
    return False


class AIGeneratorError(Exception):
    """Custom exception for AI generation failures."""
    pass


# ============================================================================
# OPTIMIZED BATCH PROMPT - SINGLE API CALL FOR ENTIRE DOCUMENT
# ============================================================================

COMPREHENSIVE_BATCH_PROMPT = """You are an expert SAP CI (SAP Cloud Integration) technical writer creating enterprise-grade documentation.

MANDATORY TERMINOLOGY: Always write "SAP CI" — NEVER write "SAP CPI" anywhere in your output.

## iFlow Name: {iflow_name}

## Complete iFlow XML:
```xml
{xml_content}
```

## Groovy Scripts:
{groovy_scripts_info}

## Functional Specification Source Context:
{functional_spec_info}

## Functional Specification Structured Analysis:
{functional_spec_analysis_info}

## Project File Analysis Context (all discovered files):
{artifact_analysis_info}

## Your Task:
Generate a COMPLETE technical specification following enterprise standards. Analyze the iFlow XML, all supplied artifacts, and functional-spec evidence thoroughly.

## MANDATORY CONTENT DERIVATION RULES:
You have been given a functional specification and the iFlow XML data above.
You MUST derive every sentence from that source material.
Do NOT write sentences that describe what this section is for, what it will contain, or how a reader should use it.
Do NOT use phrases like "This section describes...", "This document provides...", "summarizing scope, participants, and business intent", "for executive readers", "complements the deployed iFlow", or any other meta-commentary.
Write the actual content — names, systems, platforms, standards, data flows — not a description of content.
If the functional spec or iFlow data contains domain-specific terms (e.g. ZATCA, FATOORA, PIH, UBL, EGS, clearance, reporting, signing), you MUST use those exact terms.
A response that contains no proper nouns from the source material will be rejected.

Return a JSON object with these EXACT keys (analyze XML carefully for each):

{{
  "executive_summary": "EXACTLY 2 sentences in polished business language. Sentence 1: State what the iFlow does in business terms — name the source system, the destination platform or service, and the business outcome. Sentence 2: Name the key technical mechanisms used (e.g. XSLT transformations, Groovy scripts, ProcessDirect routing) and what they achieve. Use specific names from the iFlow data and functional spec. Do not use the word 'summarizing', 'scope', 'participants', or 'business intent'.",

  "purpose": "EXACTLY 2 sentences: why this specification exists and which stakeholders it supports. Name the business capability and deployed iFlow — no meta-commentary.",

  "current_scenario": "EXACTLY 2-3 sentences on the as-is problem from the functional spec. If the current state is not documented, state that in one sentence and name what must be confirmed. Do not invent pain points.",

  "tobe_scenario": "EXACTLY 2-3 sentences on the automated outcome: source systems, SAP CI role, targets, and business/regulatory result. Use names from XML and functional spec only.",

  "interface_requirement": "EXACTLY 2 sentences: business mandate, payload/document type, and source → destination systems. Use domain terms (ZATCA, PIH, UBL, etc.) only when present in source material.",

  "functional_description": "EXACTLY 2-3 sentences on what data is processed and how.",

  "process_flow": {{
    "steps": [
      "Step 1: Business trigger and source hand-off (use concrete system and adapter names from XML).",
      "Step 2: SAP CI ingress, validation, or routing (reference ProcessDirect, SOAP sender, or other evidence).",
      "Step 3: Transformation and enrichment (XSLT mappings, content modifiers, Groovy, local subprocesses — cite actual activity names).",
      "Step 4: Downstream delivery, reporting, clearance, signing, or acknowledgement as shown in BPMN."
    ],
    "source_system": "Name of source system extracted from XML",
    "target_system": "Name of target system extracted from XML",
    "trigger": "What triggers this flow (schedule/event/manual)"
  }},

  "functional_assumptions": {{
    "frequency": "One concise sentence: how often the interface runs (event-driven SOAP from ERP, schedule, etc.) — use evidence only.",
    "volume": "One concise sentence on expected message volume or sizing guidance for operations.",
    "processing_type": "One concise sentence: async/sync and payload type (e.g. XML/UBL 2.1) from iFlow evidence.",
    "performance": "One concise sentence on latency/throughput expectations or monitoring approach — no invented SLAs."
  }},

  "functional_spec_alignment": {{
    "requirement_traceability": ["Requirement signals from functional spec and where they appear in iFlow/artifacts"],
    "assumptions_used": ["Assumptions inferred from functional spec and supported by technical artifacts"],
    "open_questions": ["Gaps or ambiguities that are not explicit in artifacts"]
  }},

  "high_level_design": "EXACTLY 2-3 sentences. Include inbound adapter and source, main/local process names, key mapping or script steps by name, and downstream targets. Every sentence must name a concrete artifact, system, or step from the iFlow data.",

  "technical_dependencies": "Multi-line string formatted as one bullet per line (use a leading '- '). Each bullet MUST be a full sentence (not a label). Cover: SAP CI runtime, sender/receiver interfaces and authentication model, ProcessDirect or adapter dependencies, each mapping artifact by name and role, each Groovy script by filename and responsibility, externalized parameters or credential aliases, and third-party endpoints taken from XML. Base ONLY on evidence; if unknown, say what is missing instead of guessing.",

  "security_config": {{
    "authentication": "OAuth2/Basic Auth/Certificate/API Key/etc",
    "authorization": "How access is controlled",
    "encryption": "TLS/SSL details if any"
  }},

  "technical_flow_description": "EXACTLY 2 sentences only. Sentence 1: source system and sender adapter → SAP CI ingress. Sentence 2: transformations inside SAP CI (name mappings/scripts if present) → receiver or ProcessDirect target. Use actual adapter and participant names — no filler.",

  "integration_processes": [
    {{
      "name": "Process name from XML — use the exact bpmn2:process name attribute",
      "description": "EXACTLY 2 sentences on business intent and technical orchestration for this pool.",
      "steps": ["Each step: active voice, concrete activity names from BPMN, no generic 'data is processed' phrasing"],
      "key_activities": ["List actual activity types found: Content Modifier, XSLT Mapping, Groovy Script, Router, etc"]
    }}
  ],

  "local_process_steps": [
    {{
      "step_name": "Exact name of the step/activity from XML",
      "step_type": "Script / XSLT Mapping / Content Modifier / Router / Request-Reply / etc",
      "description": "One clear sentence: what this step does in the local integration process."
    }}
  ],

  "sender_details": {{
    "system": "Source system name",
    "adapter_type": "SOAP/HTTP/SFTP/etc",
    "address": "Endpoint address pattern",
    "protocol": "Protocol used",
    "authentication": "Auth method",
    "description": "EXACTLY 1-2 sentences about sender configuration"
  }},

  "receiver_details": {{
    "system": "Target system name",
    "adapter_type": "HTTP/HTTPS/SFTP/etc",
    "address": "Target endpoint pattern",
    "protocol": "Protocol used",
    "authentication": "Auth method",
    "description": "EXACTLY 1-2 sentences about receiver configuration"
  }},

  "mapping_details": {{
    "description": "Optional 1-2 sentence overview of mapping strategy for the whole iFlow only — do NOT repeat per-mapping text here.",
    "source_format": "XML/JSON/CSV/etc",
    "target_format": "XML/JSON/CSV/etc",
    "transformations": ["List of key transformations"],
    "mappings": [
      {{
        "name": "EXACT mapping activity name from XML mappingName (character-for-character)",
        "summary": "EXACTLY 2 distinct sentences for THIS mapping only. Describe what this specific step does — never reuse the same wording for another mapping."
      }}
    ]
  }},

  "artifact_coverage": {{
    "analyzed_file_types": ["Key file types analyzed across the provided folder"],
    "critical_non_iflow_artifacts": ["Important files beyond .iflw and why they matter"],
    "observations": ["Technical observations grounded in those files"]
  }},

  "groovy_scripts": {{
    "overview": "EXACTLY 2 sentences: why Groovy is used in this iFlow and how it complements mappings. Use 'SAP CI' only.",
    "scripts": [
      {{
        "name": "EXACT script filename as provided in the Groovy Scripts section above (e.g. callHeaders.groovy). Must match character-for-character.",
        "summary": "EXACTLY 1 sentence: what this script does — name each function and the headers/properties it touches. No generic payload boilerplate.",
        "purpose": "EXACTLY 1-2 sentences with implementation detail only when the summary is insufficient.",
        "key_operations": ["Operation 1 extracted from script code", "Operation 2", "etc"]
      }}
    ]
  }},

  "error_handling": {{
    "description": "EXACTLY 2-3 sentences: exception subprocess behavior, error capture, and operator troubleshooting — name BPMN activities when present.",
    "exception_handling": "Detail BPMN ErrorEvent subprocess activities by name when present.",
    "alerting": "Describe notification or escalation mechanisms evidenced in XML or say what is not configured.",
    "retry_logic": "Describe datastore/retry gateways or say not present."
  }},

  "validation_and_checks": {{
    "input_validation": "How input data is validated",
    "business_rules": "Any business rules applied",
    "data_quality": "Data quality checks if any"
  }},

  "metadata": {{
    "version": "Version from XML or '1.0'",
    "package": "Package name if found",
    "author": "Author if found",
    "description": "Description from XML metadata"
  }},

  "appendix": {{
    "artifacts": ["List all artifacts: scripts, schemas, mappings"],
    "glossary": ["Key terms used in this document"],
    "references": "Any reference documentation"
  }}
}}

CRITICAL INSTRUCTIONS:
1. Return ONLY valid JSON — no markdown, no code blocks, no explanations
2. ALWAYS write "SAP CI" — NEVER write "SAP CPI" anywhere in any field
3. Analyze XML and supplied artifact context THOROUGHLY — extract real values, do not invent data
4. If a field has no data in XML, write a concise professional sentence explaining what is not evidenced and what requires business confirmation — avoid the phrases "Not configured", "Not found in iFlow", and "Not explicitly configured"
5. Be SPECIFIC — use actual names, values, and configurations from the XML
6. executive_summary: EXACTLY 2 sentences — no more, no less
7. technical_flow_description: EXACTLY 2 sentences — source → SAP CI → target with concrete adapter/process names
8. groovy_scripts.scripts[].summary: EXACTLY one sentence per script — unique wording for each file; name functions and headers/properties touched; never generic payload boilerplate
9. technical_dependencies: each line must be a complete sentence; prefer 6–12 bullets when evidence supports it
10. local_process_steps: extract every activity from the local subprocess in order
11. For scripts, describe what they ACTUALLY do based on the code provided
12. Use functional-spec context to improve business understanding, but do not contradict iFlow XML
13. Ensure all JSON keys use double quotes and strings are properly escaped
14. Include meaningful requirement traceability and artifact coverage grounded in provided evidence
15. BANNED robotic phrases (never output them): "Configured mapping activity", "Processes the message as part of the integration flow", "Processes the message", "Processes message payload using Message.", "Not explicitly configured in the iFlow". Replace with precise SAP integration language tied to the artifact.
16. mapping_details.mappings: one entry per mapping activity in XML; each summary must be unique — never copy the same 2 sentences across mappings.
17. groovy_scripts.scripts[].summary: accuracy-first, one sentence, active verb; infer from script code and functional spec when present (e.g. whitespace cleanup for CSID/PIH headers).
"""


SECTION_PROMPT_TEMPLATE = """You are an SAP CI technical writer. Analyze this {section_name} and provide enterprise-grade documentation.

MANDATORY: Always write "SAP CI" — never "SAP CPI".

## iFlow: {iflow_name}

## XML Content:
```xml
{xml_fragment}
```

## Provide:
1. **Overview**: What is this section about? (1-2 sentences)
2. **Details**: Key configurations and settings (bullet points)
3. **Technical Notes**: Important technical considerations

Be SPECIFIC — use actual values from the XML. Limit to {sentence_limit} sentences.
Focus areas: {focus_areas}
"""


GROOVY_ANALYSIS_PROMPT = """Analyze this SAP CI Groovy script and explain its purpose.

MANDATORY: Always write "SAP CI" — never "SAP CPI".

## Script: {script_name}

```groovy
{script_content}
```

## Provide:
1. **One-line summary**: Maximum 15 words. Active verb. What the script does technically.
2. **Purpose**: What does this script do? (2-3 sentences)
3. **Key Logic**:
   - Main function/entry point
   - Key variables used
   - Data transformations performed
4. **Integration Context**: How does this fit in the iFlow?
5. **Input/Output**: What data does it receive and return?

Be technical and specific. Limit to {sentence_limit} sentences.
"""


class AIGenerator:
    """Optimized AI Generator with batch processing and improved accuracy."""

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None):
        self.api_key = api_key or GEMINI_API_KEY
        self.model = model or (AI_MODEL_THINKING if USE_THINKING_MODEL else AI_MODEL)

        if not self.api_key:
            raise AIGeneratorError(
                "Gemini API key not configured. "
                "Set GEMINI_API_KEY in .env file or environment variable."
            )

        try:
            self.client = genai.Client(api_key=self.api_key)
        except Exception as e:
            raise AIGeneratorError(f"Failed to initialize Gemini client: {e}")

        self.cache_dir = TEMP_DIR / "ai_cache"
        self.cache_dir.mkdir(exist_ok=True)
        self.stats: Dict[str, Any] = {
            "cache_hits": 0,
            "api_calls": 0,
            "failures": 0,
            "batch_calls": 0,
            "tokens_saved": 0,
        }

        logger.info(f"AI Generator initialized with model: {self.model}")

    # ========================================================================
    # CACHING SYSTEM
    # ========================================================================

    def _get_cache_key(self, prompt: str, prefix: str = "", model: Optional[str] = None) -> str:
        """Generate semantic cache key from prompt."""
        m = model if model is not None else self.model
        key_content = f"{prefix}_{m}_{prompt}"
        return hashlib.sha256(key_content.encode()).hexdigest()[:16]

    def _get_cached_response(self, cache_key: str) -> Optional[str]:
        """Get cached response if available."""
        if not ENABLE_AI_CACHING:
            return None

        cache_file = self.cache_dir / f"{cache_key}.json"

        if cache_file.exists():
            try:
                data = json.loads(cache_file.read_text(encoding="utf-8"))
                self.stats["cache_hits"] += 1
                logger.debug(f"Cache hit: {cache_key}")
                return data.get("response")
            except Exception as e:
                logger.warning(f"Cache read error: {e}")
                return None
        return None

    def _cache_response(
        self,
        cache_key: str,
        response: str,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        """Cache AI response with metadata."""
        if not ENABLE_AI_CACHING:
            return

        cache_file = self.cache_dir / f"{cache_key}.json"

        try:
            cache_data = {
                "response": response,
                "model": self.model,
                "timestamp": time.time(),
                "metadata": metadata or {},
            }
            cache_file.write_text(json.dumps(cache_data, indent=2), encoding="utf-8")
            logger.debug(f"Cached response: {cache_key}")
        except Exception as e:
            logger.warning(f"Failed to cache response: {e}")

    # ========================================================================
    # CORE GENERATION METHODS
    # ========================================================================

    def _generate_content_once(self, model: str, prompt: str):
        """Single Gemini generate_content call (raises on empty body)."""
        timeout_ms = max(1, int(AI_TIMEOUT_SECONDS)) * 1000
        return self.client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                max_output_tokens=8192,
                http_options=types.HttpOptions(timeout=timeout_ms),
            ),
        )

    def _sleep_before_retry(self, attempt: int, exc: BaseException) -> None:
        ra = _retry_after_seconds(exc)
        if ra > 0:
            delay = min(120.0, max(1.0, ra))
        elif _is_quota_or_transient(exc):
            delay = min(90.0, 5.0 * (2**attempt))
        else:
            delay = min(30.0, float(2**attempt))
        time.sleep(delay)

    def generate(self, prompt: str, max_retries: Optional[int] = None, cache_prefix: str = "") -> str:
        """Generate content using AI with retry logic and optional fallback model on quota errors."""
        retry_limit = max_retries if max_retries is not None else AI_MAX_RETRIES

        model_candidates: List[str] = [self.model]
        fb = AI_MODEL_FALLBACK.strip() if AI_MODEL_FALLBACK else ""
        if fb and fb not in model_candidates:
            model_candidates.append(fb)

        for m in model_candidates:
            ck = self._get_cache_key(prompt, cache_prefix, m)
            cached = self._get_cached_response(ck)
            if cached:
                return cached

        last_error: Optional[Exception] = None

        def run_phase(model_name: str, phase_label: str) -> Optional[str]:
            nonlocal last_error
            for attempt in range(retry_limit):
                try:
                    self.stats["api_calls"] += 1
                    logger.debug(
                        "%s API attempt %s/%s model=%s",
                        phase_label,
                        attempt + 1,
                        retry_limit,
                        model_name,
                    )
                    response = self._generate_content_once(model_name, prompt)
                    result = response.text or ""
                    if not result.strip():
                        raise ValueError("AI response was empty")
                    cache_key = self._get_cache_key(prompt, cache_prefix, model_name)
                    self._cache_response(
                        cache_key,
                        result,
                        {"prompt_length": len(prompt), "model": model_name},
                    )
                    return result
                except Exception as e:
                    last_error = e
                    logger.warning(
                        "%s generation attempt %s/%s failed (%s): %s",
                        phase_label,
                        attempt + 1,
                        retry_limit,
                        model_name,
                        e,
                    )
                    if attempt < retry_limit - 1:
                        self._sleep_before_retry(attempt, e)
            return None

        out = run_phase(self.model, "Primary")
        if out is not None:
            return out

        if (
            fb
            and fb != self.model
            and last_error is not None
            and _is_quota_or_transient(last_error)
        ):
            logger.warning(
                "Primary model %s hit quota or transient error; trying AI_MODEL_FALLBACK=%s",
                self.model,
                fb,
            )
            out_fb = run_phase(fb, "Fallback")
            if out_fb is not None:
                return out_fb

        self.stats["failures"] += 1
        err = last_error
        error_msg = f"AI generation failed after {retry_limit} attempt(s) on primary"
        if fb and fb != self.model:
            error_msg += f" (and fallback where applicable): {err}"
        else:
            error_msg += f": {err}"
        logger.error(error_msg)
        return f"[AI Generation Failed: {str(err)[:100] if err else 'Unknown error'}]"

    def generate_streaming(self, prompt: str) -> Generator[str, None, None]:
        """Stream AI response for better UX."""
        if not ENABLE_STREAMING:
            yield self.generate(prompt)
            return

        try:
            self.stats["api_calls"] += 1
            timeout_ms = max(1, int(AI_TIMEOUT_SECONDS)) * 1000
            response_stream = self.client.models.generate_content_stream(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.2,
                    max_output_tokens=8192,
                    http_options=types.HttpOptions(timeout=timeout_ms),
                ),
            )

            accumulated = ""
            for chunk in response_stream:
                chunk_text = getattr(chunk, "text", None) or ""
                if chunk_text:
                    accumulated += chunk_text
                    yield accumulated

            if not accumulated:
                yield "[AI Generation Returned Empty Response]"

        except Exception as e:
            logger.error(f"Streaming generation failed: {e}")
            yield f"[AI Generation Failed: {str(e)[:100]}]"

    # ========================================================================
    # BATCH GENERATION - SINGLE API CALL FOR ENTIRE DOCUMENT
    # ========================================================================

    def generate_all_sections_batch(
        self,
        iflow_name: str,
        xml_content: str,
        groovy_scripts: Optional[List[Dict[str, Any]]] = None,
        functional_spec_context: str = "",
        functional_spec_analysis: Optional[Dict[str, Any]] = None,
        artifact_analysis_context: str = "",
    ) -> Optional[Dict[str, Any]]:
        """
        Generate ALL specification sections in a SINGLE API call.

        This is the KEY OPTIMIZATION — reduces 14+ API calls to 1 call.
        Returns comprehensive structured data for the entire document.
        """
        if not ENABLE_BATCH_MODE:
            logger.info("Batch mode disabled, falling back to individual calls")
            return None

        # Prepare groovy scripts info
        groovy_info = "No Groovy scripts found in this iFlow."
        if groovy_scripts:
            groovy_list = []
            for script in groovy_scripts:
                name = script.get("file_name", "Unknown")
                content = script.get("content", "")
                truncated = content[:2000] if len(content) > 2000 else content
                groovy_list.append(f"### {name}\n```groovy\n{truncated}\n```")
            groovy_info = "\n\n".join(groovy_list)

        # Truncate XML if too large but keep as much as possible
        max_xml_chars = 40000
        if len(xml_content) > max_xml_chars:
            xml_content = xml_content[:max_xml_chars] + "\n<!-- XML truncated for processing -->"
            logger.warning(f"XML truncated to {max_xml_chars} chars")

        functional_spec_info = "Not provided."
        if functional_spec_context.strip():
            max_functional_chars = 15000
            functional_spec_info = functional_spec_context.strip()
            if len(functional_spec_info) > max_functional_chars:
                functional_spec_info = (
                    functional_spec_info[:max_functional_chars]
                    + "\n[Functional specification context truncated for processing]"
                )
                logger.warning(f"Functional spec context truncated to {max_functional_chars} chars")

        functional_spec_analysis_info = "Not provided."
        if functional_spec_analysis:
            try:
                rendered_analysis = json.dumps(
                    functional_spec_analysis,
                    ensure_ascii=True,
                    indent=2,
                )
            except Exception:
                rendered_analysis = str(functional_spec_analysis)

            max_analysis_chars = 8000
            functional_spec_analysis_info = rendered_analysis.strip()
            if len(functional_spec_analysis_info) > max_analysis_chars:
                functional_spec_analysis_info = (
                    functional_spec_analysis_info[:max_analysis_chars]
                    + "\n[Functional specification analysis truncated for processing]"
                )
                logger.warning(f"Functional spec analysis truncated to {max_analysis_chars} chars")

        artifact_analysis_info = "Not provided."
        if artifact_analysis_context.strip():
            max_artifact_chars = 12000
            artifact_analysis_info = artifact_analysis_context.strip()
            if len(artifact_analysis_info) > max_artifact_chars:
                artifact_analysis_info = (
                    artifact_analysis_info[:max_artifact_chars]
                    + "\n[Artifact analysis context truncated for processing]"
                )
                logger.warning(f"Artifact analysis context truncated to {max_artifact_chars} chars")

        # Build comprehensive batch prompt
        prompt = COMPREHENSIVE_BATCH_PROMPT.format(
            iflow_name=iflow_name,
            xml_content=xml_content,
            groovy_scripts_info=groovy_info,
            functional_spec_info=functional_spec_info,
            functional_spec_analysis_info=functional_spec_analysis_info,
            artifact_analysis_info=artifact_analysis_info,
        )

        # Check cache
        cache_key = self._get_cache_key(prompt, "batch")
        cached = self._get_cached_response(cache_key)
        cache_prefix_for_generate = "batch"
        if cached:
            try:
                cached_data = json.loads(cached)
                if isinstance(cached_data, dict):
                    return cached_data
                logger.warning("Cached batch response is not a dict, regenerating")
                cache_prefix_for_generate = "batch_regen"
            except json.JSONDecodeError:
                logger.warning("Cached batch response invalid, regenerating")
                cache_prefix_for_generate = "batch_regen"

        # Generate batch response
        logger.info("Generating complete specification in SINGLE API call...")
        self.stats["batch_calls"] += 1

        response_text = self.generate(prompt, cache_prefix=cache_prefix_for_generate)

        if "[AI Generation Failed:" in response_text:
            logger.error(
                "Batch AI returned no usable text (quota, network, or empty response). "
                "Set AI_MODEL / AI_MODEL_FALLBACK in .env, raise AI_MAX_RETRIES, or enable billing. Snippet: %s",
                response_text[:220],
            )
            self.stats["failures"] += 1
            return None

        # Parse JSON response
        try:
            def _extract_json_payload(text: str) -> str:
                cleaned_local = text.strip()

                # Remove markdown code blocks
                if "```json" in cleaned_local:
                    start = cleaned_local.find("```json") + 7
                    end = cleaned_local.rfind("```")
                    if end > start:
                        cleaned_local = cleaned_local[start:end].strip()
                elif "```" in cleaned_local:
                    start = cleaned_local.find("```") + 3
                    end = cleaned_local.rfind("```")
                    if end > start:
                        cleaned_local = cleaned_local[start:end].strip()

                # Find JSON object boundaries
                json_start = cleaned_local.find("{")
                json_end = cleaned_local.rfind("}") + 1
                if json_start >= 0 and json_end > json_start:
                    cleaned_local = cleaned_local[json_start:json_end]
                return cleaned_local

            cleaned = _extract_json_payload(response_text)

            try:
                result = json.loads(cleaned)
            except json.JSONDecodeError:
                # Lightweight repair: trailing commas, BOM, invisible chars
                repaired = cleaned.lstrip("\ufeff").strip()
                repaired = re.sub(r",\s*([}\]])", r"\1", repaired)
                result = json.loads(repaired)

            if not isinstance(result, dict):
                logger.error("Batch response JSON is not an object")
                self.stats["failures"] += 1
                return None

            # Post-process: enforce "SAP CI" terminology in text fields
            result = self._enforce_sap_ci_terminology(result)

            # Validate content derivation from spec (Rule 7)
            self._validate_content_derivation(result)
            result = self._sanitize_boilerplate_in_result(result)
            result = self._apply_narrative_length_limits(result)

            # Cache the parsed JSON
            self._cache_response(cache_key, json.dumps(result), {
                "type": "batch",
                "iflow": iflow_name,
                "sections": len(result),
            })

            logger.info(f"Batch generation successful — {len(result)} sections generated")
            return result

        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse batch JSON: {e}")
            logger.debug(f"Raw response (first 1000 chars): {response_text[:1000]}")

            # Final safety net: ask model to repair malformed JSON only
            try:
                repair_source = cleaned if isinstance(cleaned, str) and cleaned.strip() else response_text
                repair_prompt = (
                    "Fix this malformed JSON and return ONLY a valid JSON object. "
                    "Do not add explanations, markdown, or extra keys.\n\n"
                    f"{repair_source}"
                )
                repaired_text = self.generate(
                    repair_prompt,
                    max_retries=1,
                    cache_prefix="batch_repair",
                )
                repaired_clean = repaired_text.strip()
                if "```json" in repaired_clean:
                    start = repaired_clean.find("```json") + 7
                    end = repaired_clean.rfind("```")
                    if end > start:
                        repaired_clean = repaired_clean[start:end].strip()
                elif "```" in repaired_clean:
                    start = repaired_clean.find("```") + 3
                    end = repaired_clean.rfind("```")
                    if end > start:
                        repaired_clean = repaired_clean[start:end].strip()

                repaired_clean = repaired_clean.lstrip("\ufeff").strip()
                repaired_clean = re.sub(r",\s*([}\]])", r"\1", repaired_clean)
                json_start = repaired_clean.find("{")
                json_end = repaired_clean.rfind("}") + 1
                if json_start >= 0 and json_end > json_start:
                    repaired_clean = repaired_clean[json_start:json_end]

                repaired_result = json.loads(repaired_clean)
                if isinstance(repaired_result, dict):
                    repaired_result = self._enforce_sap_ci_terminology(repaired_result)
                    self._validate_content_derivation(repaired_result)
                    repaired_result = self._sanitize_boilerplate_in_result(repaired_result)
                    self._cache_response(cache_key, json.dumps(repaired_result), {
                        "type": "batch",
                        "iflow": iflow_name,
                        "sections": len(repaired_result),
                        "repaired": True,
                    })
                    logger.info(
                        f"Batch generation recovered via JSON repair — {len(repaired_result)} sections generated"
                    )
                    return repaired_result
            except Exception as repair_exc:
                logger.warning(f"Batch JSON repair failed: {repair_exc}")

            self.stats["failures"] += 1
            return None

    # ========================================================================
    # POST-PROCESSING HELPERS
    # ========================================================================

    def _enforce_sap_ci_terminology(self, data: Any) -> Any:
        """
        Recursively replace any occurrence of 'SAP CPI' with 'SAP CI'
        in all string values of the result dict/list.
        """
        if isinstance(data, str):
            return data.replace("SAP CPI", "SAP CI")
        if isinstance(data, dict):
            return {k: self._enforce_sap_ci_terminology(v) for k, v in data.items()}
        if isinstance(data, list):
            return [self._enforce_sap_ci_terminology(item) for item in data]
        return data

    GENERIC_PHRASES = (
        "summarizing scope, participants, and business intent",
        "complements the deployed iFlow",
        "Applies custom Groovy logic to the SAP CI message payload",
        "equivalent work typically relies on manual or semi-automated steps",
        "SAP CI mediates the conversation",
        "reduces manual touchpoints",
        "for executive readers",
        "The interface automates structured message exchange",
        "This section describes",
        "This document provides",
        "Not configured",
        "Not found in iFlow",
        "Not explicitly configured",
        "Configured mapping activity",
        "Processes the message as part of the integration flow",
        "Processes message payload using Message",
        "Architecturally, SAP CI exposes sender and receiver adapters",
        "repeatable automation with clearer ownership",
    )

    @staticmethod
    def _cap_sentences(text: str, max_sentences: int = 2) -> str:
        """Return at most *max_sentences* sentences from prose text."""
        if not text or max_sentences < 1:
            return text
        parts = re.split(r'(?<=[.!?])\s+', str(text).strip())
        return " ".join(parts[:max_sentences])

    def _apply_narrative_length_limits(self, result: Dict[str, Any]) -> Dict[str, Any]:
        """Enforce reference-doc brevity on top-level narrative fields."""
        top_limits = {
            "executive_summary": 2,
            "purpose": 2,
            "current_scenario": 3,
            "tobe_scenario": 3,
            "interface_requirement": 2,
            "functional_description": 3,
            "high_level_design": 3,
            "technical_flow_description": 2,
        }
        for key, limit in top_limits.items():
            if isinstance(result.get(key), str):
                result[key] = self._cap_sentences(result[key], limit)

        for proc in result.get("integration_processes") or []:
            if isinstance(proc, dict) and isinstance(proc.get("description"), str):
                proc["description"] = self._cap_sentences(proc["description"], 2)

        for side in ("sender_details", "receiver_details"):
            block = result.get(side)
            if isinstance(block, dict) and isinstance(block.get("description"), str):
                block["description"] = self._cap_sentences(block["description"], 2)

        groovy = result.get("groovy_scripts")
        if isinstance(groovy, dict):
            if isinstance(groovy.get("overview"), str):
                groovy["overview"] = self._cap_sentences(groovy["overview"], 2)
            for script in groovy.get("scripts") or []:
                if not isinstance(script, dict):
                    continue
                if isinstance(script.get("summary"), str):
                    script["summary"] = self._cap_sentences(script["summary"], 1)
                if isinstance(script.get("purpose"), str):
                    script["purpose"] = self._cap_sentences(script["purpose"], 2)

        err = result.get("error_handling")
        if isinstance(err, dict) and isinstance(err.get("description"), str):
            err["description"] = self._cap_sentences(err["description"], 3)

        mapping = result.get("mapping_details")
        if isinstance(mapping, dict):
            if isinstance(mapping.get("description"), str):
                mapping["description"] = self._cap_sentences(mapping["description"], 2)
            for entry in mapping.get("mappings") or []:
                if isinstance(entry, dict) and isinstance(entry.get("summary"), str):
                    entry["summary"] = self._cap_sentences(entry["summary"], 2)

        return result

    def _sanitize_boilerplate_in_result(self, data: Any) -> Any:
        """Remove narrative strings that contain known generic boilerplate."""
        if isinstance(data, str):
            lowered = data.lower()
            for phrase in self.GENERIC_PHRASES:
                if phrase.lower() in lowered:
                    return ""
            return data
        if isinstance(data, dict):
            return {k: self._sanitize_boilerplate_in_result(v) for k, v in data.items()}
        if isinstance(data, list):
            return [self._sanitize_boilerplate_in_result(item) for item in data]
        return data

    def _validate_content_derivation(self, result: Dict[str, Any]) -> None:
        """
        Check for generic boilerplate phrases that indicate the functional spec
        context was not properly used. Logs warnings for each detected phrase.
        """
        generic_phrases = list(self.GENERIC_PHRASES)

        def check_content(section_name: str, content: Any, path: str = "") -> None:
            """Recursively check content for generic phrases."""
            if isinstance(content, str):
                content_lower = content.lower()
                for phrase in generic_phrases:
                    if phrase.lower() in content_lower:
                        full_path = f"{section_name}{path}"
                        logger.warning(
                            f"[ai_generator] Section '{full_path}' contains generic boilerplate: "
                            f"'{phrase}'. Functional spec context may not have been fully used. "
                            f"Consider reviewing or re-running."
                        )
            elif isinstance(content, dict):
                for key, value in content.items():
                    check_content(section_name, value, f".{key}" if not path else f"{path}.{key}")
            elif isinstance(content, list):
                for idx, item in enumerate(content):
                    check_content(section_name, item, f"{path}[{idx}]")

        # Check all narrative sections
        narrative_sections = [
            "executive_summary",
            "purpose",
            "current_scenario",
            "tobe_scenario",
            "interface_requirement",
            "functional_description",
            "high_level_design",
            "technical_flow_description",
            "error_handling",
        ]

        for section in narrative_sections:
            if section in result:
                check_content(section, result[section])

        # Special check for groovy_scripts - check both overview and individual script summaries
        if "groovy_scripts" in result and isinstance(result["groovy_scripts"], dict):
            groovy = result["groovy_scripts"]
            if "overview" in groovy:
                check_content("groovy_scripts.overview", groovy["overview"])
            if "scripts" in groovy and isinstance(groovy["scripts"], list):
                for idx, script in enumerate(groovy["scripts"]):
                    if isinstance(script, dict) and "summary" in script:
                        check_content(f"groovy_scripts.scripts[{idx}]", script["summary"], ".summary")

    # ========================================================================
    # INDIVIDUAL SECTION GENERATORS (fallback/supplementary)
    # ========================================================================

    def summarize_section(
        self,
        section_name: str,
        xml_fragment: str,
        extra_context: str = "",
        iflow_name: str = "",
    ) -> str:
        """Generate AI summary for a single section (used as fallback)."""
        max_xml_chars = 10000
        if len(xml_fragment) > max_xml_chars:
            xml_fragment = xml_fragment[:max_xml_chars] + "\n<!-- XML truncated -->"

        prompt = SECTION_PROMPT_TEMPLATE.format(
            section_name=section_name,
            iflow_name=iflow_name,
            xml_fragment=xml_fragment,
            sentence_limit=AI_SENTENCE_LIMIT,
            focus_areas=extra_context or "technical accuracy and completeness",
        )

        result = self.generate(prompt, cache_prefix=f"section_{section_name}")
        return self._enforce_sap_ci_terminology(result)

    def generate_groovy_explanation(self, script_name: str, script_content: str) -> str:
        """Generate detailed explanation for a Groovy script."""
        max_script_chars = 5000
        if len(script_content) > max_script_chars:
            script_content = script_content[:max_script_chars] + "\n// ... script truncated ..."

        prompt = GROOVY_ANALYSIS_PROMPT.format(
            script_name=script_name,
            script_content=script_content,
            sentence_limit=AI_SENTENCE_LIMIT + 2,
        )

        result = self.generate(prompt, cache_prefix=f"groovy_{script_name}")
        return self._enforce_sap_ci_terminology(result)

    # ========================================================================
    # LEGACY COMPATIBILITY METHODS
    # ========================================================================

    def generate_overview(self, iflow_name: str, overview_xml: str) -> str:
        return self.summarize_section(
            "Overview", overview_xml,
            f"Purpose of this technical specification for iFlow: {iflow_name}. "
            f"Write exactly 2 sentences. Use 'SAP CI' not 'SAP CPI'.",
            iflow_name,
        )

    def generate_high_level_design(self, iflow_name: str, design_xml: str) -> str:
        return self.summarize_section(
            "High Level Design", design_xml,
            "Main components and message flow from Sender to Receiver. Use 'SAP CI' not 'SAP CPI'.",
            iflow_name,
        )

    def generate_message_flow(self, message_flows_xml: str) -> str:
        return self.summarize_section(
            "Message Flow", message_flows_xml,
            "Exactly 2-3 sentences. Mention flow direction source -> SAP CI -> target, "
            "transformations applied, and delivery protocol.",
        )

    def generate_sender(self, sender_xml: str) -> str:
        return self.summarize_section(
            "Sender", sender_xml,
            "Sender system, protocol, authentication, and configuration",
        )

    def generate_receiver(self, receiver_xml: str) -> str:
        return self.summarize_section(
            "Receiver", receiver_xml,
            "Receiver system, protocol, and endpoint configuration",
        )

    def generate_mappings(self, mapping_xml: str) -> str:
        return self.summarize_section(
            "Mappings", mapping_xml,
            "Data transformation and mapping logic",
        )

    def generate_security(self, security_xml: str) -> str:
        return self.summarize_section("Security", security_xml)

    def generate_groovy_overview(self, iflow_name: str, components_xml: str) -> str:
        return self.summarize_section(
            "Groovy Scripts", components_xml,
            f"How Groovy scripts are used in {iflow_name}. Use 'SAP CI' not 'SAP CPI'.",
            iflow_name,
        )

    def generate_error_handling(self, exceptions_xml: str) -> str:
        return self.summarize_section(
            "Error Handling", exceptions_xml,
            "Error handling mechanisms and exception subprocesses",
        )

    def generate_metadata_summary(self, metadata_xml: str) -> str:
        return self.summarize_section("Metadata", metadata_xml)

    def generate_appendix(self, process_xml: str) -> str:
        return self.summarize_section(
            "Appendix", process_xml,
            "Technical artifacts, mappings, and scripts",
        )

    # ========================================================================
    # UTILITY METHODS
    # ========================================================================

    def clear_cache(self) -> int:
        """Clear AI response cache."""
        count = 0
        for cache_file in self.cache_dir.glob("*.json"):
            cache_file.unlink()
            count += 1
        logger.info(f"Cleared {count} cached responses")
        return count

    def get_stats(self) -> Dict[str, Any]:
        """Get generation statistics."""
        stats: Dict[str, Any] = self.stats.copy()

        total_operations = stats["api_calls"] + stats["cache_hits"]
        if total_operations > 0:
            stats["cache_hit_rate"] = round(stats["cache_hits"] / total_operations * 100, 1)
        else:
            stats["cache_hit_rate"] = 0

        if stats["batch_calls"] > 0:
            stats["estimated_calls_saved"] = stats["batch_calls"] * 13

        return stats

    def get_model_info(self) -> Dict[str, Any]:
        """Get current model configuration."""
        return {
            "model": self.model,
            "model_fallback": AI_MODEL_FALLBACK or None,
            "is_thinking_model": USE_THINKING_MODEL,
            "batch_mode": ENABLE_BATCH_MODE,
            "streaming": ENABLE_STREAMING,
            "caching": ENABLE_AI_CACHING,
        }


# Backward compatibility for older imports
AIGeneratorLatest = AIGenerator