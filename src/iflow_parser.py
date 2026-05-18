"""iFlow XML Parser - Extracts data from SAP CPI BPMN2 XML files."""
from pathlib import Path
from typing import Dict, List, Any, Optional, Set, Tuple, FrozenSet
import html
import xml.etree.ElementTree as ET
import re
import logging

logger = logging.getLogger(__name__)


class IFlowParserError(Exception):
    """Custom exception for iFlow parsing errors."""
    pass


# SAP CPI XML Namespaces
NS = {
    'bpmn2': 'http://www.omg.org/spec/BPMN/20100524/MODEL',
    'ifl': 'http:///com.sap.ifl.model/Ifl.xsd',
}


def format_key(key: str) -> str:
    """Convert camelCase/snake_case to Title Case."""
    key = key.replace("_", " ")
    key = re.sub(r"(?<!^)(?=[A-Z])", " ", key)
    return key.title()


DISPLAY_SKIP_KEYS = {
    "headertable",
    "propertytable",
    "cmdvarianturi",
    "componentversion",
    "activitytype",
    "componentns",
    "componentswcvname",
    "componentswcvid",
    "wrapcontent",
    "bodytype",
    "exprtype",
    "streaming",
    "stoponexecution",
    "splitterthreads",
    "parallelprocessing",
    "grouping",
    "splittype",
}


def should_display_property(key: str, value: Optional[str]) -> bool:
    """Return True when a property is useful for document display."""
    normalized = re.sub(r"[^a-z0-9]+", "", str(key or "").strip().lower())
    rendered = str(value or "").strip()
    if not normalized or not rendered:
        return False
    if normalized in DISPLAY_SKIP_KEYS:
        return False
    return True


def is_unavailable_metadata_value(value: str) -> bool:
    """True when a metadata value is AI filler rather than real iFlow data."""
    text = str(value or "").strip().lower()
    if not text:
        return True
    unavailable_markers = (
        "not available",
        "not found",
        "not configured",
        "not explicitly",
        "no author",
        "unknown author",
    )
    return any(marker in text for marker in unavailable_markers)


def format_property_value_for_display(key: str, value: str) -> str:
    """Transform SAP CPI internal property blobs into readable table text."""
    raw = str(value or "").strip()
    if not raw:
        return raw
    if "<row>" in raw.lower() and "<cell" in raw.lower():
        return _format_sap_ifl_table_xml(raw)
    if raw.startswith("<?xml"):
        return _format_sap_ifl_table_xml(raw)
    return raw


def _format_sap_ifl_table_xml(xml_text: str) -> str:
    """Parse SAP IFL <row><cell id='...'>...</cell> tables into readable lines."""
    parts: List[str] = []
    for match in re.finditer(
        r"<cell[^>]*\bid=['\"]([^'\"]+)['\"][^>]*>(.*?)</cell>",
        xml_text,
        flags=re.DOTALL | re.IGNORECASE,
    ):
        cell_id = str(match.group(1) or "").strip()
        inner = re.sub(r"<[^>]+>", "", match.group(2) or "")
        cell_val = html.unescape(inner).strip()
        if not cell_val:
            continue
        label = format_key(cell_id.split(".")[-1] if "." in cell_id else cell_id)
        parts.append(f"{label}: {cell_val}")
    if parts:
        return "; ".join(parts)
    return html.unescape(re.sub(r"<[^>]+>", " ", xml_text)).strip()


class IFlowParser:
    """Parser for SAP CPI iFlow BPMN2 XML files."""
    
    def __init__(self, iflow_path: Path):
        self.iflow_path = Path(iflow_path)
        
        if not self.iflow_path.exists():
            raise IFlowParserError(f"iFlow file not found: {self.iflow_path}")
        
        if not self.iflow_path.suffix.lower() == '.iflw':
            raise IFlowParserError(f"Not an iFlow file (.iflw): {self.iflow_path}")
        
        self.tree: Optional[Any] = None
        self.root: Optional[ET.Element] = None
        self.iflow_name = self.iflow_path.stem
    
    def parse(self) -> ET.Element:
        """Load and parse the iFlow XML file."""
        try:
            parsed_tree = ET.parse(str(self.iflow_path))
            parsed_root = parsed_tree.getroot()
            self.tree = parsed_tree
            self.root = parsed_root
            logger.debug(f"Parsed iFlow: {self.iflow_name}")
            return parsed_root
        except ET.ParseError as e:
            raise IFlowParserError(f"Invalid XML in iFlow file: {e}")
        except Exception as e:
            raise IFlowParserError(f"Failed to parse iFlow: {e}")
    
    def get_root(self) -> ET.Element:
        """Get parsed root, parsing if needed."""
        if self.root is None:
            self.parse()
        if self.root is None:
            raise IFlowParserError("Failed to parse iFlow root element")
        return self.root
    
    def extract_section_xml(self, xpath: str) -> str:
        """Extract XML section as string."""
        root = self.get_root()
        elems = root.findall(xpath)
        return "\n".join([ET.tostring(e, encoding="unicode") for e in elems])
    
    def extract_properties_from_extension(self, elem: ET.Element) -> List[List[str]]:
        """Extract properties from extension elements."""
        props = []
        for ext in elem.findall(".//{http:///com.sap.ifl.model/Ifl.xsd}property"):
            key = ext.findtext("key")
            value = ext.findtext("value")
            if key:
                props.append([format_key(key), value if value else ""])
        return props
    
    def build_id_name_map(self) -> Dict[str, str]:
        """Build mapping of element IDs to names."""
        root = self.get_root()
        id_name = {}
        for elem in root.iter():
            id_ = elem.attrib.get("id")
            if not id_:
                continue
            name = elem.attrib.get("name")
            id_name[id_] = name if name else id_
        return id_name
    
    def extract_collaboration_xml(self) -> str:
        """Extract collaboration section XML."""
        return self.extract_section_xml(
            ".//{http://www.omg.org/spec/BPMN/20100524/MODEL}collaboration"
        )
    
    def extract_process_xml(self) -> str:
        """Extract process section XML."""
        return self.extract_section_xml(
            ".//{http://www.omg.org/spec/BPMN/20100524/MODEL}process"
        )
    
    def extract_message_flows_xml(self) -> str:
        """Extract message flows section XML."""
        return self.extract_section_xml(
            ".//{http://www.omg.org/spec/BPMN/20100524/MODEL}messageFlow"
        )
    
    def extract_security_properties(self) -> List[List[str]]:
        """Extract security properties from collaboration."""
        root = self.get_root()
        for collab in root.findall(
            ".//{http://www.omg.org/spec/BPMN/20100524/MODEL}collaboration"
        ):
            ext_elems = collab.findall(
                "{http://www.omg.org/spec/BPMN/20100524/MODEL}extensionElements"
            )
            if ext_elems:
                return self.extract_properties_from_extension(ext_elems[0])
        return []
    
    def extract_message_flows_with_names(self) -> List[Tuple[str, str, str]]:
        """Extract message flows with resolved names."""
        root = self.get_root()
        id_name = self.build_id_name_map()
        flows = []
        for msg in root.findall(
            ".//{http://www.omg.org/spec/BPMN/20100524/MODEL}messageFlow"
        ):
            source_id = msg.attrib.get("sourceRef") or ""
            target_id = msg.attrib.get("targetRef") or ""
            source_name = id_name.get(source_id, source_id)
            target_name = id_name.get(target_id, target_id)
            name = msg.attrib.get("name") or ""
            flows.append((source_name, target_name, name))
        return flows
    
    def extract_sequence_flows_with_names(self) -> List[Tuple[str, str, str]]:
        """Extract sequence flows with resolved names."""
        root = self.get_root()
        id_name = self.build_id_name_map()
        flows = []
        for seq in root.findall(
            ".//{http://www.omg.org/spec/BPMN/20100524/MODEL}sequenceFlow"
        ):
            source_id = seq.attrib.get("sourceRef") or ""
            target_id = seq.attrib.get("targetRef") or ""
            source_name = id_name.get(source_id, source_id)
            target_name = id_name.get(target_id, target_id)
            name = seq.attrib.get("name") or ""
            flows.append((source_name, target_name, name))
        return flows

    @staticmethod
    def read_cmd_variant_uri(elem: ET.Element) -> str:
        """Return cmdVariantUri from SAP extension properties on a BPMN element."""
        for ext_elem in elem.findall(
            "{http://www.omg.org/spec/BPMN/20100524/MODEL}extensionElements"
        ):
            for prop in ext_elem.findall("{http:///com.sap.ifl.model/Ifl.xsd}property"):
                if prop.findtext("key") == "cmdVariantUri":
                    return (prop.findtext("value") or "").strip()
        return ""

    def subprocess_is_exception_template(self, sub: ET.Element) -> bool:
        """True when subProcess is SAP CPI ErrorEventSubProcessTemplate."""
        for ext_elem in sub.findall(
            "{http://www.omg.org/spec/BPMN/20100524/MODEL}extensionElements"
        ):
            for prop in ext_elem.findall("{http:///com.sap.ifl.model/Ifl.xsd}property"):
                if prop.findtext("key") == "activityType" and (
                    (prop.findtext("value") or "").strip() == "ErrorEventSubProcessTemplate"
                ):
                    return True
                # Some models stash template hints only on cmdVariantUri / other keys
                val = (prop.findtext("value") or "").strip()
                if "ErrorEventSubProcessTemplate" in val or "ErrorEventSubProcess" in val:
                    return True
        return False

    def _subprocess_has_error_start_event(self, sub: ET.Element) -> bool:
        """True if subprocess contains a BPMN error start (e.g. CPI 'Error Start')."""
        bpmn = "{http://www.omg.org/spec/BPMN/20100524/MODEL}"
        for se in sub.findall(f".//{bpmn}startEvent"):
            label = (se.attrib.get("name") or "").lower()
            if "error" in label:
                return True
            for ch in list(se):
                if ch.tag.endswith("errorEventDefinition"):
                    return True
        return False

    def subprocess_is_error_handling_subprocess(self, sub: ET.Element) -> bool:
        """
        True when this subProcess is exception / error handling, not local integration.

        Used so we never crop the Exception Subprocess for the local integration diagram.
        """
        if self.subprocess_is_exception_template(sub):
            return True
        name = (sub.attrib.get("name") or "").strip()
        if re.search(
            r"exception\s*subprocess|error\s*subprocess|error\s*handling",
            name,
            re.IGNORECASE,
        ):
            return True
        uri_l = self.read_cmd_variant_uri(sub).lower()
        for token in (
            "erroreventsubprocesstemplate",
            "erroreventsubprocess",
            "exceptionsubprocess",
        ):
            if token in uri_l.replace(" ", ""):
                return True
        if self._subprocess_has_error_start_event(sub):
            return True
        return False

    def get_main_integration_process_element(self) -> Optional[ET.Element]:
        """
        Primary top-level integration process (orchestration / routing pool).

        Prefers the pool literally named "Integration Process", then the richest
        integration process by sequence-flow count, skipping dedicated local-prep pools.
        """
        processes = self.get_all_processes()
        if not processes:
            return None

        for proc in processes:
            name = (proc.attrib.get("name") or "").strip().lower()
            if name == "integration process":
                return proc

        def _is_local_prep_pool(proc: ET.Element) -> bool:
            uri = self.read_cmd_variant_uri(proc).lower().replace(" ", "")
            name = (proc.attrib.get("name") or "").strip().lower()
            if "localintegrationprocess" in uri:
                return True
            if "prepare" in name and "invoice" in name:
                return True
            if re.search(r"local[\s_]*integration|prepare[\s_]*for[\s_]*send", name):
                return True
            return False

        candidates: List[Tuple[int, ET.Element]] = []
        for proc in processes:
            if _is_local_prep_pool(proc):
                continue
            uri = self.read_cmd_variant_uri(proc).lower()
            if "integrationprocess" not in uri.replace(" ", ""):
                continue
            flow_count = len(
                proc.findall(".//{http://www.omg.org/spec/BPMN/20100524/MODEL}sequenceFlow")
            )
            candidates.append((flow_count, proc))

        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            return candidates[0][1]

        for proc in processes:
            if not _is_local_prep_pool(proc):
                return proc
        return processes[0] if processes else None

    def get_local_integration_process_element(self) -> Optional[ET.Element]:
        """
        Secondary integration pool used for payload preparation (e.g. Prepare Invoice).

        Returns a top-level process that is not the main integration process, or the
        nested subprocess resolved by resolve_local_integration_targets().
        """
        main = self.get_main_integration_process_element()
        main_id = (main.attrib.get("id") or "") if main is not None else ""

        for proc in self.get_all_processes():
            pid = proc.attrib.get("id") or ""
            if main_id and pid == main_id:
                continue
            uri = self.read_cmd_variant_uri(proc).lower().replace(" ", "")
            name = (proc.attrib.get("name") or "").strip().lower()
            if "localintegrationprocess" in uri:
                return proc
            if "integrationprocess" in uri and name != "integration process":
                return proc

        target = self.resolve_local_integration_targets()
        if target and main is not None and target[1] is not main:
            return target[1]
        if target and main is None:
            return target[1]
        return None

    def find_participant_id_for_process(self, process_id: str) -> Optional[str]:
        """Participant id whose processRef matches the given process id."""
        if not process_id:
            return None
        root = self.get_root()
        for part in root.findall(".//bpmn2:participant", NS):
            if (part.attrib.get("processRef") or "") == process_id:
                return part.attrib.get("id") or None
        pid_norm = process_id.strip().lower()
        for part in root.findall(".//bpmn2:participant", NS):
            ref = (part.attrib.get("processRef") or "").strip().lower()
            if ref and ref == pid_norm:
                return part.attrib.get("id") or None
        return None

    def _element_belongs_to_process(self, process_elem: ET.Element, element_id: str) -> bool:
        """True when element_id is a flow node inside the given bpmn2:process."""
        if not element_id:
            return False
        for el in process_elem.iter():
            if (el.attrib.get("id") or "") == element_id:
                return True
        return False

    def _activity_type_display_label(self, activity_type: str) -> str:
        """Map SAP IFL activityType values to enterprise documentation labels."""
        at = (activity_type or "").strip()
        if not at:
            return ""
        known = {
            "EndpointSender": "SOAP Sender",
            "EndpointReceiver": "Receiver Adapter",
            "ProcessDirect": "ProcessDirect",
            "Mapping": "XSLT Mapping",
            "Script": "Groovy Script",
            "Enricher": "Content Modifier",
            "GroovyScript": "Groovy Script",
            "Router": "Router",
            "Splitter": "Splitter",
            "Aggregator": "Aggregator",
            "RequestReply": "Request-Reply",
            "CallActivity": "Call Activity",
        }
        return known.get(at, at.replace("_", " "))

    def extract_key_activities_for_process(self, process_elem: ET.Element) -> List[str]:
        """Key Activity list for section 5.x (adapters + prominent step types)."""
        found: List[str] = []
        seen: Set[str] = set()
        root = self.get_root()
        bpmn_mf = "{http://www.omg.org/spec/BPMN/20100524/MODEL}messageFlow"
        id_name = self.build_id_name_map()

        adapter_labels: List[str] = []
        for msg in root.findall(f".//{bpmn_mf}"):
            src_id = msg.attrib.get("sourceRef") or ""
            tgt_id = msg.attrib.get("targetRef") or ""
            if not (
                self._element_belongs_to_process(process_elem, src_id)
                or self._element_belongs_to_process(process_elem, tgt_id)
            ):
                continue
            label = (msg.attrib.get("name") or "Message Flow").strip()
            if "soap" in label.lower() and self._element_belongs_to_process(process_elem, tgt_id):
                label = "SOAP Sender"
            if label.lower() not in seen:
                seen.add(label.lower())
                adapter_labels.append(label)

        proc_name = (process_elem.attrib.get("name") or "").strip().lower()
        if proc_name == "integration process" and adapter_labels:
            priority = ("soap sender", "processdirect")
            adapter_labels.sort(
                key=lambda x: (
                    next((i for i, p in enumerate(priority) if p in x.lower()), len(priority)),
                    x.lower(),
                )
            )
            return adapter_labels

        found.extend(adapter_labels)
        for _step_name, atype in self.extract_ordered_activity_steps_for_scope(
            process_elem, exclude_error_subgraph=True
        ):
            label = self._activity_type_display_label(atype)
            if label and label.lower() not in seen:
                seen.add(label.lower())
                found.append(label)
        return found

    def build_process_step_descriptions(self, process_elem: ET.Element) -> List[str]:
        """Narrative steps for the Step | Description table."""
        steps: List[str] = []
        proc_name = (process_elem.attrib.get("name") or "Integration Process").strip()
        root = self.get_root()
        bpmn_mf = "{http://www.omg.org/spec/BPMN/20100524/MODEL}messageFlow"
        id_name = self.build_id_name_map()

        ingress_steps: List[str] = []
        egress_steps: List[str] = []
        local = self.get_local_integration_process_element()
        local_name = (local.attrib.get("name") or "").strip().lower() if local is not None else ""

        for msg in root.findall(f".//{bpmn_mf}"):
            src_id = msg.attrib.get("sourceRef") or ""
            tgt_id = msg.attrib.get("targetRef") or ""
            src = id_name.get(src_id, src_id)
            tgt = id_name.get(tgt_id, tgt_id)
            adapter = (msg.attrib.get("name") or "Message").strip()
            in_pool = self._element_belongs_to_process(process_elem, tgt_id)
            out_pool = self._element_belongs_to_process(process_elem, src_id)
            if in_pool and not out_pool:
                ingress_steps.append(
                    f"The process starts with a {adapter} message received from {src}."
                )
            elif out_pool and not in_pool:
                egress_steps.append(
                    f"The message is then forwarded via {adapter} to {tgt}."
                )

        def _norm_label(text: str) -> str:
            return re.sub(r"[^a-z0-9]+", "", (text or "").lower())

        preferred_egress = [
            s
            for s in egress_steps
            if local_name and _norm_label(local_name) in _norm_label(s)
        ]
        other_egress = [s for s in egress_steps if s not in preferred_egress]
        steps = ingress_steps[:1] + preferred_egress[:1]
        if len(steps) < 2:
            steps.extend(other_egress[: 2 - len(steps)])

        if not steps:
            for step_name, step_type in self.extract_ordered_activity_steps_for_scope(
                process_elem, exclude_error_subgraph=True
            )[:5]:
                label = self._activity_type_display_label(step_type) or step_type
                steps.append(
                    f"The flow executes {step_name} ({label}) within the {proc_name} scope."
                )
        return steps

    def build_default_process_description(self, process_elem: ET.Element) -> str:
        """Summary paragraph for a BPMN process pool (enterprise template style)."""
        proc_name = (process_elem.attrib.get("name") or "Integration Process").strip()
        is_main = proc_name.lower() == "integration process" or (
            self.get_main_integration_process_element() is process_elem
        )

        id_name = self.build_id_name_map()
        root = self.get_root()
        bpmn_mf = "{http://www.omg.org/spec/BPMN/20100524/MODEL}messageFlow"

        ingress = ""
        delegate = ""
        for msg in root.findall(f".//{bpmn_mf}"):
            src_id = msg.attrib.get("sourceRef") or ""
            tgt_id = msg.attrib.get("targetRef") or ""
            if self._element_belongs_to_process(process_elem, tgt_id) and not self._element_belongs_to_process(
                process_elem, src_id
            ):
                src = id_name.get(src_id, src_id)
                adapter = (msg.attrib.get("name") or "message").strip()
                ingress = f"starting with the reception of invoice data from {src} via {adapter}"
                break

        local = self.get_local_integration_process_element()
        if local is not None:
            local_name = (local.attrib.get("name") or "").strip()
            if local_name and local_name != proc_name:
                delegate = (
                    f" It primarily serves as the entry point and delegates detailed processing "
                    f"to the '{local_name}' integration process."
                )

        if is_main:
            lead = (
                f"This is the main integration process that orchestrates the overall flow"
                f"{', ' + ingress if ingress else ''}."
            )
            return (lead + delegate).strip()

        prep = (
            f"This process prepares and transforms the business payload within SAP CI "
            f"before messages continue through routing, compliance, or downstream delivery."
        )
        if ingress:
            prep = (
                f"The '{proc_name}' process handles localized orchestration in SAP CI, "
                f"{ingress}."
            )
        return prep

    def _error_subgraph_element_ids(self, scope: ET.Element) -> Set[str]:
        """All BPMN element ids contained inside error/exception subprocesses under scope."""
        owned: Set[str] = set()
        for el in scope.iter():
            if not el.tag.endswith("subProcess"):
                continue
            if not self.subprocess_is_error_handling_subprocess(el):
                continue
            for inner in el.iter():
                iid = inner.attrib.get("id")
                if iid:
                    owned.add(iid)
        return owned

    @staticmethod
    def _meaningful_activity_count(sub: ET.Element, error_ids: Set[str]) -> int:
        """Count likely flow steps under subprocess, excluding error-subgraph nodes."""
        flow_tags = {
            "callActivity",
            "serviceTask",
            "sendTask",
            "receiveTask",
            "scriptTask",
            "businessRuleTask",
            "userTask",
            "manualTask",
            "exclusiveGateway",
            "inclusiveGateway",
            "parallelGateway",
            "eventBasedGateway",
            "intermediateCatchEvent",
            "intermediateThrowEvent",
        }
        n = 0
        for el in sub.iter():
            if el is sub:
                continue
            eid = el.attrib.get("id")
            if eid and eid in error_ids:
                continue
            tag = el.tag.split("}")[-1]
            if tag in flow_tags:
                n += 1
            elif tag == "subProcess":
                if IFlowParser._static_error_handling_subprocess_guess(el):
                    continue
                n += 1
        return n

    @staticmethod
    def _static_error_handling_subprocess_guess(sub: ET.Element) -> bool:
        """Lightweight error-subprocess check without self (for counting)."""
        for ext_elem in sub.findall(
            "{http://www.omg.org/spec/BPMN/20100524/MODEL}extensionElements"
        ):
            for prop in ext_elem.findall("{http:///com.sap.ifl.model/Ifl.xsd}property"):
                if prop.findtext("key") == "activityType" and (
                    (prop.findtext("value") or "").strip() == "ErrorEventSubProcessTemplate"
                ):
                    return True
                val = (prop.findtext("value") or "").strip()
                if "ErrorEventSubProcessTemplate" in val or "ErrorEventSubProcess" in val:
                    return True
        name = (sub.attrib.get("name") or "").strip()
        if re.search(r"exception\s*subprocess|error\s*subprocess|error\s*handling", name, re.IGNORECASE):
            return True
        return False

    def _score_local_subprocess_candidate(self, sub: ET.Element, error_ids: Set[str]) -> int:
        """Higher score = more likely SAP local / event integration subprocess."""
        name = (sub.attrib.get("name") or "").strip()
        uri_l = self.read_cmd_variant_uri(sub).lower()
        uri_compact = uri_l.replace(" ", "").replace("_", "")
        score = 0
        if "localintegrationprocess" in uri_compact:
            score = 120
        elif re.search(r"sap[\s_]*event|event[\s_]*process", name, re.IGNORECASE):
            score = 40
        elif re.search(r"local[\s_]*integration", name, re.IGNORECASE):
            score = 35
        elif "localeventprocess" in uri_compact or "sap.event" in uri_l:
            score = 28
        elif "eventprocess" in uri_compact and "error" not in uri_compact:
            score = 25
        # Prefer rich subprocesses (invoice prep, mappings, etc.) when naming is generic.
        score += min(45, self._meaningful_activity_count(sub, error_ids))
        return score

    def _iter_non_error_subprocesses(
        self, process_elem: ET.Element, max_depth: int = 8, _depth: int = 0
    ):
        """Depth-first non-error subprocesses under a process (SAP may nest local work)."""
        if _depth > max_depth:
            return
        bpmn_sub = "{http://www.omg.org/spec/BPMN/20100524/MODEL}subProcess"
        for child in list(process_elem):
            if child.tag != bpmn_sub:
                continue
            if self.subprocess_is_error_handling_subprocess(child):
                continue
            yield child
            yield from self._iter_non_error_subprocesses(child, max_depth, _depth + 1)

    def resolve_local_integration_targets(
        self,
    ) -> Optional[Tuple[Optional[str], ET.Element, FrozenSet[str]]]:
        """
        Resolve BPMN DI crop id, XML scope for local integration, and optional flow omission set.

        Returns:
            (bpmnElement_id_for_BPMNShape_crop, scope_element_for_sequence_flows,
             frozenset of element ids: when both ends of a sequence flow lie in this set, omit it)
            or None when no integration process exists.

        The omission set is non-empty only for the fallback where scope is the main integration
        process but sequence flows inside attached error subprocesses are excluded so section 5.2
        documents the primary path while section 5.8 keeps exception detail.

        Detection order:
            1) Separate participant pool: process cmdVariantUri contains LocalIntegrationProcess
            2) Nested subprocess under main integration: uri/name heuristics + activity richness
            3) Fallback: main integration process scope, omitting flows fully inside error subgraphs
        """
        omit_none: FrozenSet[str] = frozenset()

        for process in self.get_all_processes():
            uri = self.read_cmd_variant_uri(process).lower()
            if "localintegrationprocess" not in uri.replace(" ", ""):
                continue
            pid = process.attrib.get("id") or ""
            part_id = self.find_participant_id_for_process(pid)
            crop_id = part_id or pid or None
            if crop_id or pid:
                return (crop_id, process, omit_none)

        main = self.get_main_integration_process_element()
        if main is not None:
            for process in self.get_all_processes():
                if process is main:
                    continue
                pid = process.attrib.get("id") or ""
                pname = (process.attrib.get("name") or "").strip().lower()
                uri = self.read_cmd_variant_uri(process).lower().replace(" ", "")
                if pname == "integration process":
                    continue
                if "integrationprocess" in uri or "localintegrationprocess" in uri:
                    part_id = self.find_participant_id_for_process(pid)
                    crop_id = part_id or pid or None
                    if crop_id or pid:
                        return (crop_id, process, omit_none)
        if main is None:
            return None

        error_ids = self._error_subgraph_element_ids(main)

        candidates: List[Tuple[int, ET.Element]] = []
        for child in self._iter_non_error_subprocesses(main):
            score = self._score_local_subprocess_candidate(child, error_ids)
            if score > 0:
                candidates.append((score, child))

        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            best = candidates[0][1]
            eid = best.attrib.get("id") or ""
            if eid:
                return (eid, best, omit_none)
            return (None, best, omit_none)

        # No dedicated local pool/subprocess: document primary integration path vs exception SP.
        mid = main.attrib.get("id") or ""
        part_id = self.find_participant_id_for_process(mid)
        crop_id = part_id or mid or None
        return (crop_id, main, frozenset(error_ids))

    def extract_sequence_flows_for_process(self, process_elem: ET.Element) -> List[Tuple[str, str, str]]:
        """Extract sequence flows scoped to a specific bpmn2:process element."""
        return self.extract_sequence_flows_for_scope(process_elem)

    def extract_sequence_flows_for_scope(
        self,
        scope: ET.Element,
        omit_if_both_endpoints_in: Optional[Set[str]] = None,
    ) -> List[Tuple[str, str, str]]:
        """
        Sequence flows whose source and target are both inside the given scope subtree.

        When omit_if_both_endpoints_in is provided, drops flows whose source and target ids are
        both in that set (used to strip attached error subprocess internals from a process scope).
        """
        owned: set = set()
        for el in scope.iter():
            eid = el.attrib.get("id")
            if eid:
                owned.add(eid)
        if not owned:
            return []

        omit = omit_if_both_endpoints_in or set()

        id_name = self.build_id_name_map()
        flows: List[Tuple[str, str, str]] = []
        for seq in scope.findall(".//{http://www.omg.org/spec/BPMN/20100524/MODEL}sequenceFlow"):
            source_id = seq.attrib.get("sourceRef") or ""
            target_id = seq.attrib.get("targetRef") or ""
            if source_id not in owned or target_id not in owned:
                continue
            if omit and source_id in omit and target_id in omit:
                continue
            source_name = id_name.get(source_id, source_id)
            target_name = id_name.get(target_id, target_id)
            name = seq.attrib.get("name") or ""
            flows.append((source_name, target_name, name))
        return flows

    def collect_activity_types_for_scope(self, scope: ET.Element) -> Dict[str, str]:
        """Map activity display name -> activityType for elements under scope."""
        out: Dict[str, str] = {}
        bpmn_ext = "{http://www.omg.org/spec/BPMN/20100524/MODEL}extensionElements"
        ifl_prop = "{http:///com.sap.ifl.model/Ifl.xsd}property"
        for el in scope.iter():
            cname = el.attrib.get("name", "")
            if not cname:
                continue
            tag = el.tag.split("}")[-1]
            if tag == "sequenceFlow":
                continue
            # SAP nests extensionElements under errorEventDefinition etc.; search under this element only.
            for ext in el.findall(f".//{bpmn_ext}"):
                for prop in ext.findall(ifl_prop):
                    if prop.findtext("key") == "activityType":
                        atype = prop.findtext("value") or ""
                        if atype:
                            out[cname] = atype
        return out

    def get_all_processes(self) -> List[ET.Element]:
        """Get all process elements dynamically."""
        root = self.get_root()
        return root.findall(".//{http://www.omg.org/spec/BPMN/20100524/MODEL}process")
    
    def get_process_info(self, process: ET.Element) -> Dict[str, Any]:
        """Get process information including ID, name, and XML."""
        return {
            'id': process.attrib.get('id', ''),
            'name': process.attrib.get('name', process.attrib.get('id', 'Unknown')),
            'xml': ET.tostring(process, encoding="unicode"),
            'element': process
        }
    
    def get_integration_processes(self) -> List[Dict[str, Any]]:
        """Get all integration processes with their info."""
        processes = self.get_all_processes()
        return [self.get_process_info(p) for p in processes]
    
    def extract_all_processes_xml(self) -> List[Dict[str, str]]:
        """Extract all processes as list with name and XML."""
        result = []
        for process in self.get_all_processes():
            result.append({
                'id': process.attrib.get('id', ''),
                'name': process.attrib.get('name', process.attrib.get('id', 'Unknown')),
                'xml': ET.tostring(process, encoding="unicode")
            })
        return result
    
    def extract_components_from_process(self, process: ET.Element) -> List[List[str]]:
        """Extract component properties from a process element."""
        components = []
        proc_name = process.attrib.get("name", "Unknown")
        for ext_elem in process.findall(
            "{http://www.omg.org/spec/BPMN/20100524/MODEL}extensionElements"
        ):
            props = self.extract_properties_from_extension(ext_elem)
            for key, value in props:
                components.append([proc_name, key, value])
        if not components:
            components.append([proc_name, "", ""])
        return components
    
    def extract_child_properties(self, process_elem: ET.Element) -> List[Dict[str, Any]]:
        """Extract properties from child elements of a process."""
        results = []
        for child in list(process_elem):
            tag_name = child.tag.split("}")[-1]
            if tag_name in ("startEvent", "endEvent"):
                continue
            child_name = child.attrib.get("name", "")
            heading = f"{tag_name} {child_name}".strip()
            props = []
            for ext_elem in child:
                if ext_elem.tag.endswith("extensionElements"):
                    for prop in ext_elem:
                        if prop.tag.endswith("property"):
                            key = prop.findtext("key")
                            value = prop.findtext("value")
                            if key:
                                props.append([format_key(key), value if value else ""])
            results.append({"heading": heading, "properties": props})
        return results
    
    def extract_sender_properties(self) -> List[List[str]]:
        """Extract sender adapter properties."""
        root = self.get_root()
        sender_props = []
        for msg in root.findall(".//bpmn2:messageFlow", NS):
            for ext_elem in msg.findall("bpmn2:extensionElements", NS):
                is_sender = False
                for prop in ext_elem.findall("ifl:property", NS):
                    key = prop.findtext("key")
                    value = prop.findtext("value")
                    if key and key.strip().lower() == "direction" and value and value.strip().lower() == "sender":
                        is_sender = True
                        break
                if is_sender:
                    for prop in ext_elem.findall("ifl:property", NS):
                        key = prop.findtext("key")
                        value = prop.findtext("value")
                        if key:
                            sender_props.append([format_key(key), value if value else ""])
        return sender_props
    
    def extract_receiver_properties(self) -> List[List[str]]:
        """Extract receiver adapter properties."""
        root = self.get_root()
        receiver_props = []
        for msg in root.findall(".//bpmn2:messageFlow", NS):
            for ext_elem in msg.findall("bpmn2:extensionElements", NS):
                is_receiver = False
                for prop in ext_elem.findall("ifl:property", NS):
                    key = prop.findtext("key")
                    value = prop.findtext("value")
                    if key and key.strip().lower() == "direction" and value and value.strip().lower() == "receiver":
                        is_receiver = True
                        break
                if is_receiver:
                    for prop in ext_elem.findall("ifl:property", NS):
                        key = prop.findtext("key")
                        value = prop.findtext("value")
                        if key:
                            receiver_props.append([format_key(key), value if value else ""])
        return receiver_props
    
    def extract_mapping_properties(self) -> List[List[List[str]]]:
        """Extract mapping activity properties."""
        root = self.get_root()
        mappings = []
        for process in root.findall(".//bpmn2:process", NS):
            for call_activity in process.findall("bpmn2:callActivity", NS):
                for ext_elem in call_activity.findall("bpmn2:extensionElements", NS):
                    for prop in ext_elem.findall("ifl:property", NS):
                        key = prop.findtext("key")
                        value = prop.findtext("value")
                        if key and value and key.strip() == "activityType" and value.strip() == "Mapping":
                            mapping_props = []
                            for p in ext_elem.findall("ifl:property", NS):
                                k = p.findtext("key")
                                v = p.findtext("value")
                                if k:
                                    mapping_props.append([k, v if v else ""])
                            mappings.append(mapping_props)
        return mappings
    
    def extract_direct_ifl_properties(self, elem: ET.Element) -> List[List[str]]:
        """IFL properties on direct extensionElements children only (not nested flow elements)."""
        merged: Dict[str, str] = {}
        bpmn_ext = "{http://www.omg.org/spec/BPMN/20100524/MODEL}extensionElements"
        ifl_prop = "{http:///com.sap.ifl.model/Ifl.xsd}property"
        for ext in elem.findall(bpmn_ext):
            for prop in ext.findall(ifl_prop):
                k = prop.findtext("key")
                v = prop.findtext("value")
                if k:
                    merged[str(k)] = v if v else ""
        return [[format_key(k), merged[k]] for k in sorted(merged.keys(), key=lambda x: str(x).lower())]

    def extract_deep_ifl_properties(self, elem: ET.Element) -> List[List[str]]:
        """Collect SAP IFL properties under a BPMN element, including nested extensionElements."""
        merged: Dict[str, str] = {}
        bpmn_ext = "{http://www.omg.org/spec/BPMN/20100524/MODEL}extensionElements"
        ifl_prop = "{http:///com.sap.ifl.model/Ifl.xsd}property"
        for ext in elem.findall(f".//{bpmn_ext}"):
            for prop in ext.findall(ifl_prop):
                k = prop.findtext("key")
                v = prop.findtext("value")
                if k:
                    merged[str(k)] = v if v else ""
        return [[format_key(k), merged[k]] for k in sorted(merged.keys(), key=lambda x: str(x).lower())]

    def find_exception_subprocess_elements(self) -> List[ET.Element]:
        """
        All BPMN subprocess elements used for CPI error/exception handling.

        Matches SAP ErrorEventSubProcessTemplate, error-start events, and
        named/URI patterns such as "Exception Subprocess".
        """
        root = self.get_root()
        found: List[ET.Element] = []
        seen_ids: Set[str] = set()
        for process in root.findall(".//bpmn2:process", NS):
            for sub_proc in process.findall(".//bpmn2:subProcess", NS):
                if not self.subprocess_is_error_handling_subprocess(sub_proc):
                    continue
                sid = sub_proc.attrib.get("id") or ""
                if sid and sid in seen_ids:
                    continue
                if sid:
                    seen_ids.add(sid)
                found.append(sub_proc)
        return found

    def find_parent_process_for_element(self, element: ET.Element) -> Optional[ET.Element]:
        """Return the BPMN process that directly or indirectly contains element."""
        target_id = element.attrib.get("id") or ""
        bpmn_proc = "{http://www.omg.org/spec/BPMN/20100524/MODEL}process"
        for process in self.get_all_processes():
            if element is process:
                return process
            if target_id:
                for el in process.iter():
                    if el is element or el.attrib.get("id") == target_id:
                        return process
        return None

    def exception_subprocess_display_title(self, sub: ET.Element) -> str:
        """Human-readable title for an exception subprocess diagram."""
        base = (sub.attrib.get("name") or "").strip() or "Exception Subprocess"
        parent = self.find_parent_process_for_element(sub)
        parent_name = ""
        if parent is not None:
            parent_name = (parent.attrib.get("name") or parent.attrib.get("id") or "").strip()
        if parent_name:
            return f"{base} ({parent_name})"
        sub_id = (sub.attrib.get("id") or "").strip()
        if sub_id:
            return f"{base} [{sub_id}]"
        return base

    def exception_subprocess_flow_label(self, sub: ET.Element) -> str:
        """Label for exception-flow tables, e.g. 'Integration Process - Exception Subprocess'."""
        base = (sub.attrib.get("name") or "").strip() or "Exception Subprocess"
        parent = self.find_parent_process_for_element(sub)
        if parent is not None:
            parent_name = (parent.attrib.get("name") or parent.attrib.get("id") or "").strip()
            if parent_name:
                return f"{parent_name} - {base}"
        return base

    def exception_subprocess_figure_caption(self, sub: ET.Element) -> str:
        """Figure caption for Word diagrams, e.g. 'Figure: Integration Process - Exception Subprocess Diagram'."""
        parent = self.find_parent_process_for_element(sub)
        if parent is not None:
            parent_name = (parent.attrib.get("name") or parent.attrib.get("id") or "").strip()
            if parent_name:
                return f"{parent_name} - Exception Subprocess Diagram"
        return "Exception Subprocess Diagram"

    def _extract_error_header_names_from_subprocess(self, sub: ET.Element) -> List[str]:
        """Header names written in exception subprocess enricher steps (e.g. ErrorCode, ErrorText)."""
        found: List[str] = []
        ifl_prop = "{http:///com.sap.ifl.model/Ifl.xsd}property"
        for prop in sub.iter(ifl_prop):
            if prop.findtext("key") != "headerTable":
                continue
            raw = prop.findtext("value") or ""
            for name in ("ErrorCode", "ErrorText", "ErrorMessage", "ErrorDescription"):
                if name in raw and name not in found:
                    found.append(name)
        return found

    def extract_exception_flow_catalog(self) -> List[Dict[str, Any]]:
        """
        Structured exception subprocess metadata for technical-spec section 5.8.

        Each entry includes parent process, flow label, ordered activity steps, and
        error headers configured in enricher steps.
        """
        catalog: List[Dict[str, Any]] = []
        for sub in self.find_exception_subprocess_elements():
            parent = self.find_parent_process_for_element(sub)
            parent_name = ""
            if parent is not None:
                parent_name = (parent.attrib.get("name") or parent.attrib.get("id") or "").strip()

            activity_types = self.collect_activity_types_for_scope(sub)
            steps: List[Dict[str, str]] = []
            for node in self._order_flow_nodes_in_container(sub):
                tag = node.tag.split("}")[-1]
                if tag in ("startEvent", "endEvent"):
                    continue
                name = (node.attrib.get("name") or "").strip()
                if not name:
                    continue
                steps.append(
                    {
                        "name": name,
                        "type": activity_types.get(name, tag),
                    }
                )

            catalog.append(
                {
                    "element_id": sub.attrib.get("id") or "",
                    "parent_process": parent_name,
                    "subprocess_name": (sub.attrib.get("name") or "Exception Subprocess").strip(),
                    "flow_label": self.exception_subprocess_flow_label(sub),
                    "diagram_title": self.exception_subprocess_display_title(sub),
                    "figure_caption": self.exception_subprocess_figure_caption(sub),
                    "steps": steps,
                    "error_headers": self._extract_error_header_names_from_subprocess(sub),
                }
            )

        catalog.sort(key=lambda e: (e.get("parent_process") or "", e.get("flow_label") or ""))
        return catalog

    def _order_flow_nodes_in_container(self, container: ET.Element) -> List[ET.Element]:
        """Order BPMN flow nodes inside container using sequenceFlow graph (best-effort DFS)."""
        flow_node_tags = {
            "startEvent",
            "endEvent",
            "callActivity",
            "serviceTask",
            "scriptTask",
            "sendTask",
            "receiveTask",
            "userTask",
            "manualTask",
            "exclusiveGateway",
            "inclusiveGateway",
            "parallelGateway",
            "intermediateCatchEvent",
            "intermediateThrowEvent",
        }
        ns_flow = "{http://www.omg.org/spec/BPMN/20100524/MODEL}sequenceFlow"
        owned: Dict[str, ET.Element] = {}
        for el in container.iter():
            eid = el.attrib.get("id")
            if not eid:
                continue
            tag = el.tag.split("}")[-1]
            if tag in flow_node_tags:
                owned[eid] = el

        edges: List[Tuple[str, str]] = []
        for seq in container.findall(f".//{ns_flow}"):
            s = seq.attrib.get("sourceRef") or ""
            t = seq.attrib.get("targetRef") or ""
            if s in owned and t in owned:
                edges.append((s, t))

        adj: Dict[str, List[str]] = {}
        for s, t in edges:
            adj.setdefault(s, []).append(t)

        starts = [
            el.attrib.get("id")
            for el in owned.values()
            if el.tag.split("}")[-1] == "startEvent" and el.attrib.get("id")
        ]
        if not starts:
            starts = sorted(owned.keys(), key=str.lower)[:1]

        ordered: List[ET.Element] = []
        visited: Set[str] = set()

        def dfs(nid: str) -> None:
            if nid in visited or nid not in owned:
                return
            visited.add(nid)
            ordered.append(owned[nid])
            for nxt in adj.get(nid, []):
                dfs(nxt)

        for sid in starts:
            if sid:
                dfs(sid)
        for nid in sorted(owned.keys(), key=str.lower):
            if nid not in visited:
                dfs(nid)
        return ordered

    def extract_ordered_activity_steps_for_scope(
        self,
        scope: ET.Element,
        *,
        exclude_error_subgraph: bool = True,
    ) -> List[Tuple[str, str]]:
        """
        Return (activity_name, activity_type) for flow nodes in BPMN execution order.

        Uses sequenceFlow graph traversal from start events; excludes start/end events.
        When exclude_error_subgraph is True, skips nodes inside exception subprocesses.
        """
        error_ids = (
            self._error_subgraph_element_ids(scope) if exclude_error_subgraph else set()
        )
        activity_types = self.collect_activity_types_for_scope(scope)
        steps: List[Tuple[str, str]] = []
        for node in self._order_flow_nodes_in_container(scope):
            tag = node.tag.split("}")[-1]
            if tag in {"startEvent", "endEvent"}:
                continue
            nid = node.attrib.get("id") or ""
            if error_ids and nid in error_ids:
                continue
            name = (node.attrib.get("name") or "").strip()
            if not name:
                continue
            atype = activity_types.get(name, tag)
            steps.append((name, atype))
        return steps

    def extract_exception_activity_steps_for_scope(
        self,
        scope: ET.Element,
    ) -> List[Dict[str, Any]]:
        """Ordered exception subprocess steps under the given scope."""
        results: List[Dict[str, Any]] = []
        bpmn_sub = "{http://www.omg.org/spec/BPMN/20100524/MODEL}subProcess"
        for sub in scope.findall(f".//{bpmn_sub}"):
            if not self.subprocess_is_error_handling_subprocess(sub):
                continue
            activity_types = self.collect_activity_types_for_scope(sub)
            steps: List[Tuple[str, str]] = []
            for node in self._order_flow_nodes_in_container(sub):
                tag = node.tag.split("}")[-1]
                name = (node.attrib.get("name") or "").strip()
                if tag == "startEvent":
                    continue
                if tag == "endEvent" and not name:
                    continue
                if not name:
                    continue
                atype = activity_types.get(name, tag)
                steps.append((name, atype))
            results.append(
                {
                    "name": sub.attrib.get("name", "Exception Subprocess"),
                    "steps": steps,
                }
            )
        return results

    def extract_exception_properties(self) -> List[Dict[str, Any]]:
        """Extract exception subprocess properties and ordered child activity details."""
        exceptions: List[Dict[str, Any]] = []
        root = self.get_root()
        for process in root.findall(".//bpmn2:process", NS):
            for sub_proc in process.findall(".//bpmn2:subProcess", NS):
                if not self.subprocess_is_error_handling_subprocess(sub_proc):
                    continue
                subproc_props = self.extract_direct_ifl_properties(sub_proc)
                exc_data = {"subproc_props": subproc_props, "children": []}
                for child in self._order_flow_nodes_in_container(sub_proc):
                    tag = child.tag.split("}")[-1]
                    child_props = self.extract_deep_ifl_properties(child)
                    if not child_props:
                        eid = child.attrib.get("id") or ""
                        if eid or tag:
                            child_props = [
                                [format_key("Element Id"), eid],
                                [format_key("Bpmn Type"), tag],
                            ]
                    exc_data["children"].append(
                        {
                            "tag": tag,
                            "name": child.attrib.get("name", ""),
                            "props": child_props,
                        }
                    )
                exceptions.append(exc_data)
        return exceptions
    
    def extract_metadata(self) -> Dict[str, str]:
        """Extract metadata properties from iFlow XML (case-insensitive keys)."""
        root = self.get_root()
        canonical_keys = {
            "componentversion": "Componentversion",
            "author": "Author",
            "description": "Description",
            "componentns": "Componentns",
            "componentswcvname": "Componentswcvname",
            "componentswcvid": "Componentswcvid",
        }
        metadata: Dict[str, str] = {}
        ifl_prop = "{http:///com.sap.ifl.model/Ifl.xsd}property"
        bpmn_ext = "{http://www.omg.org/spec/BPMN/20100524/MODEL}extensionElements"
        scopes: List[ET.Element] = []
        collab = root.find(".//{http://www.omg.org/spec/BPMN/20100524/MODEL}collaboration")
        if collab is not None:
            scopes.append(collab)
        scopes.append(root)

        for scope in scopes:
            for prop in scope.findall(f".//{ifl_prop}"):
                key = prop.findtext("key")
                value = (prop.findtext("value") or "").strip()
                if not key or not value:
                    continue
                nk = key.lower()
                if nk in canonical_keys:
                    label = canonical_keys[nk]
                    if label not in metadata:
                        metadata[label] = value
        return metadata
    
    def sender_props_to_xml(self) -> str:
        """Convert sender properties to XML string."""
        sender_props = self.extract_sender_properties()
        xml = "<SenderProperties>\n"
        for key, value in sender_props:
            xml += f"  <Property>\n    <Key>{key}</Key>\n    <Value>{value}</Value>\n  </Property>\n"
        xml += "</SenderProperties>"
        return xml
    
    def receiver_props_to_xml(self) -> str:
        """Convert receiver properties to XML string."""
        receiver_props = self.extract_receiver_properties()
        xml = "<ReceiverProperties>\n"
        for key, value in receiver_props:
            xml += f"  <Property>\n    <Key>{key}</Key>\n    <Value>{value}</Value>\n  </Property>\n"
        xml += "</ReceiverProperties>"
        return xml
    
    def mapping_props_to_xml(self) -> str:
        """Convert mapping properties to XML string."""
        mapping_props_list = self.extract_mapping_properties()
        xml = "<Mappings>\n"
        for idx, mapping_props in enumerate(mapping_props_list, 1):
            xml += f'  <MappingActivity id="{idx}">\n'
            for key, value in mapping_props:
                xml += f"    <Property>\n      <Key>{key}</Key>\n      <Value>{value}</Value>\n    </Property>\n"
            xml += "  </MappingActivity>\n"
        xml += "</Mappings>"
        return xml
    
    def exception_props_to_xml(self) -> str:
        """Convert exception properties to XML string."""
        exceptions = self.extract_exception_properties()
        xml = "<Exceptions>\n"
        for idx, exc in enumerate(exceptions, 1):
            xml += f'  <ExceptionSubProcess id="{idx}">\n'
            xml += "    <Properties>\n"
            for key, value in exc["subproc_props"]:
                xml += f"      <Property>\n        <Key>{key}</Key>\n        <Value>{value}</Value>\n      </Property>\n"
            xml += "    </Properties>\n"
            for child in exc["children"]:
                xml += f'    <ChildElement type="{child["tag"]}" name="{child["name"]}">\n'
                for key, value in child["props"]:
                    xml += f"      <Property>\n        <Key>{key}</Key>\n        <Value>{value}</Value>\n      </Property>\n"
                xml += "    </ChildElement>\n"
            xml += "  </ExceptionSubProcess>\n"
        xml += "</Exceptions>"
        return xml
    
    def metadata_to_xml(self) -> str:
        """Convert metadata to XML string."""
        metadata = self.extract_metadata()
        xml = "<Metadata>\n"
        for k, v in metadata.items():
            xml += f"<{k}>{v}</{k}>\n"
        xml += "</Metadata>"
        return xml