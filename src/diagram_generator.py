"""
BPMN Diagram Generator for SAP CPI iFlow Technical Specifications.

Generates clean, professional diagrams from SAP CPI iFlow data:
  - Full Integration Flow Diagram  (BPMN-DI coordinates)
  - Local Integration Process Diagram
  - Exception Handling Subprocess Diagram
  - Sender / Receiver Adapter Configuration Cards

Uses matplotlib for vector-graphics PNG output.
"""

import io
import logging
import re
from collections import deque
from pathlib import Path
import textwrap
from typing import Dict, List, Any, Optional, Tuple
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

import matplotlib
matplotlib.use('Agg')  # Non-GUI backend — must come before pyplot import
import matplotlib.pyplot as plt
import matplotlib.patches as patches
from matplotlib.patches import FancyBboxPatch, Circle, FancyArrowPatch, Rectangle
from matplotlib.transforms import Bbox

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────────────────
# BPMNDiagramGenerator
# ──────────────────────────────────────────────────────────────────────────────

class BPMNDiagramGenerator:
    """Generates clean BPMN-style diagrams for SAP CPI iFlows."""

    # ── Colour palette ────────────────────────────────────────────────────────
    BLUE        = '#0052A2'
    LIGHT_BLUE  = '#E3F2FD'
    GREEN       = '#2E7D32'
    LIGHT_GREEN = '#E8F5E9'
    ORANGE      = '#E65100'
    LIGHT_ORANGE= '#FFF3E0'
    GRAY        = '#616161'
    LIGHT_GRAY  = '#F5F5F5'
    WHITE       = '#FFFFFF'

    # SAP CPI–style tokens (shared across all diagram types)
    SAP_TASK_FILL = '#EAF5FF'
    SAP_TASK_EDGE = '#87B1D8'
    SAP_TEXT      = '#2F4D69'
    SAP_POOL_BG   = '#F8FAFC'
    SAP_POOL_EDGE = '#C1CAD4'
    SAP_LANE_BG   = '#EFF3F7'
    SAP_SEQ_FLOW  = '#6087AD'
    SAP_MSG_FLOW  = '#92A8BD'

    BPMN_NS = {
        'bpmn2':  'http://www.omg.org/spec/BPMN/20100524/MODEL',
        'bpmndi': 'http://www.omg.org/spec/BPMN/20100524/DI',
        'di':     'http://www.omg.org/spec/DD/20100524/DI',
        'dc':     'http://www.omg.org/spec/DD/20100524/DC',
        'ifl':    'http:///com.sap.ifl.model/Ifl.xsd',
    }

    def __init__(self, iflow_name: str, dpi: int = 220):
        self.iflow_name = iflow_name
        self.dpi = dpi
        self._runtime_parameters: Dict[str, str] = {}

    # ── Label helpers ─────────────────────────────────────────────────────────

    @staticmethod
    def _truncate_label(value: str, max_len: int = 22) -> str:
        return value if len(value) <= max_len else f"{value[:max_len - 3]}..."

    def _wrap_label(self, value: str, width: int = 14, max_lines: int = 2) -> str:
        trimmed = self._truncate_label(value, max_len=(width * max_lines) + 3)
        lines = textwrap.wrap(trimmed, width=width) or [trimmed]
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] = self._truncate_label(lines[-1], max_len=width)
        return "\n".join(lines)

    # ── Topological ordering ──────────────────────────────────────────────────

    def _order_nodes(
        self,
        sequence_flows: List[Tuple[str, str, str]],
        nodes: List[str],
    ) -> List[str]:
        if not sequence_flows or not nodes:
            return nodes

        adjacency  = {n: [] for n in nodes}
        indegree   = {n: 0  for n in nodes}
        order_hint = {n: i  for i, n in enumerate(nodes)}

        for src, tgt, _ in sequence_flows:
            adjacency.setdefault(src, [])
            adjacency.setdefault(tgt, [])
            indegree.setdefault(src, 0)
            indegree.setdefault(tgt, 0)
            if tgt not in adjacency[src]:
                adjacency[src].append(tgt)
                indegree[tgt] += 1

        queue = deque(sorted(
            [n for n, d in indegree.items() if d == 0],
            key=lambda n: order_hint.get(n, 10_000),
        ))
        ordered: List[str] = []
        while queue:
            node = queue.popleft()
            ordered.append(node)
            for nb in adjacency.get(node, []):
                indegree[nb] -= 1
                if indegree[nb] == 0:
                    queue.append(nb)

        return ordered if len(ordered) == len(indegree) else nodes

    # ── XML helpers ───────────────────────────────────────────────────────────

    @staticmethod
    def _local_name(tag: str) -> str:
        return tag.split('}', 1)[1] if '}' in tag else tag

    @staticmethod
    def _get_attr_by_suffix(attributes: Dict[str, str], suffix: str) -> str:
        for k, v in attributes.items():
            if k.endswith(suffix):
                return v
        return ""

    # ── BPMN marker drawing helpers ───────────────────────────────────────────

    @staticmethod
    def _draw_collapsed_marker(ax, center_x: float, bottom_y: float, width: float):
        mw = min(12.0, max(8.0, width * 0.1))
        mh = mw * 0.75
        mx = center_x - mw / 2
        my = bottom_y - mh
        ax.add_patch(Rectangle(
            (mx, my), mw, mh,
            facecolor='#FFFFFF', edgecolor='#73889D', linewidth=0.75, zorder=7,
        ))
        ax.plot([center_x - mw * 0.2, center_x + mw * 0.2], [my + mh / 2] * 2,
                color='#73889D', linewidth=0.8, zorder=8)
        ax.plot([center_x, center_x], [my + mh * 0.3, my + mh * 0.7],
                color='#73889D', linewidth=0.8, zorder=8)

    @staticmethod
    def _draw_task_activity_marker(ax, center_x: float, bottom_y: float, width: float):
        mw = min(7.2, max(5.0, width * 0.055))
        mh = mw * 0.78
        mx = center_x - mw / 2
        my = bottom_y - mh
        ax.add_patch(Rectangle(
            (mx, my), mw, mh,
            facecolor='#FFFFFF', edgecolor='#97B2CB', linewidth=0.65, zorder=7,
        ))
        ax.plot(
            [mx + mw * 0.18, mx + mw * 0.82],
            [my + mh * 0.52] * 2,
            color='#8CA9C3', linewidth=0.6, zorder=8,
        )

    @staticmethod
    def _draw_task_corner_icon(ax, x: float, y: float):
        iw, ih = 4.4, 4.0
        left, top = x + 3.0, y + 3.0
        ax.add_patch(Rectangle(
            (left, top), iw, ih,
            facecolor='#FFFFFF', edgecolor='#8EAED0', linewidth=0.6, zorder=8,
        ))
        ax.plot(
            [left + iw * 0.68, left + iw * 0.95, left + iw * 0.95],
            [top, top, top + ih * 0.28],
            color='#8EAED0', linewidth=0.55, zorder=9,
        )

    @staticmethod
    def _draw_gateway_marker(ax, cx: float, cy: float, element_type: str):
        marker = element_type.lower()
        size   = 2.9
        color  = '#4D6F90'
        if 'parallel' in marker:
            ax.plot([cx - size, cx + size], [cy, cy], color=color, linewidth=1.3, zorder=7)
            ax.plot([cx, cx], [cy - size, cy + size], color=color, linewidth=1.3, zorder=7)
        elif 'inclusive' in marker:
            ax.add_patch(Circle((cx, cy), 2.7, facecolor='none', edgecolor=color, linewidth=1.2, zorder=7))
        else:  # exclusive / default
            ax.plot([cx - size, cx + size], [cy - size, cy + size], color=color, linewidth=1.1, zorder=7)
            ax.plot([cx - size, cx + size], [cy + size, cy - size], color=color, linewidth=1.1, zorder=7)

    @staticmethod
    def _draw_message_envelope(ax, x: float, y: float, color: str):
        w, h = 4.6, 3.2
        left, top = x - w / 2, y - h / 2
        ax.add_patch(Rectangle((left, top), w, h,
                                facecolor='#FFFFFF', edgecolor=color, linewidth=0.72, zorder=6))
        ax.plot([left, left + w / 2, left + w], [top, top + h * 0.58, top],
                color=color, linewidth=0.7, zorder=7)
        ax.plot([left, left + w / 2], [top + h, top + h * 0.54],
                color=color, linewidth=0.55, zorder=7)
        ax.plot([left + w, left + w / 2], [top + h, top + h * 0.54],
                color=color, linewidth=0.55, zorder=7)

    # ── BPMN-DI data collectors ───────────────────────────────────────────────

    def _collect_element_metadata(self, root: ET.Element) -> Dict[str, Dict[str, str]]:
        meta: Dict[str, Dict[str, str]] = {}
        for elem in root.iter():
            eid = elem.attrib.get('id')
            if not eid:
                continue
            meta[eid] = {
                'type': self._local_name(elem.tag),
                'name': elem.attrib.get('name', ''),
            }
        return meta

    def _collect_participants(self, root: ET.Element) -> Dict[str, Dict[str, str]]:
        participants: Dict[str, Dict[str, str]] = {}
        for p in root.findall('.//bpmn2:participant', self.BPMN_NS):
            pid = p.attrib.get('id')
            if not pid:
                continue
            participants[pid] = {
                'name': p.attrib.get('name', pid),
                'process_ref': p.attrib.get('processRef', ''),
                'participant_type': self._get_attr_by_suffix(p.attrib, 'type'),
            }
        return participants

    def _collect_bpmndi_shapes(self, root: ET.Element) -> Dict[str, Dict[str, float]]:
        shapes: Dict[str, Dict[str, float]] = {}
        for shape in root.findall('.//bpmndi:BPMNShape', self.BPMN_NS):
            eid    = shape.attrib.get('bpmnElement')
            bounds = shape.find('dc:Bounds', self.BPMN_NS)
            if not eid or bounds is None:
                continue
            try:
                shapes[eid] = {
                    'x': float(bounds.attrib.get('x', '0')),
                    'y': float(bounds.attrib.get('y', '0')),
                    'w': float(bounds.attrib.get('width', '0')),
                    'h': float(bounds.attrib.get('height', '0')),
                }
            except ValueError:
                continue
        return shapes

    def _collect_bpmndi_edges(self, root: ET.Element) -> Dict[str, List[Tuple[float, float]]]:
        edges: Dict[str, List[Tuple[float, float]]] = {}
        for edge in root.findall('.//bpmndi:BPMNEdge', self.BPMN_NS):
            fid = edge.attrib.get('bpmnElement')
            if not fid:
                continue
            pts: List[Tuple[float, float]] = []
            for wp in edge.findall('di:waypoint', self.BPMN_NS):
                try:
                    pts.append((float(wp.attrib.get('x', '0')),
                                float(wp.attrib.get('y', '0'))))
                except ValueError:
                    continue
            if len(pts) >= 2:
                edges[fid] = pts
        return edges

    # ── Runtime parameter helpers ─────────────────────────────────────────────

    @staticmethod
    def _normalize_lookup_key(value: str) -> str:
        return re.sub(r'[^a-z0-9]+', '', str(value or '').strip().lower())

    def _resolve_runtime_placeholders(self, value: str) -> str:
        raw = str(value or '').strip()
        if not raw:
            return ""
        pattern = re.compile(r'\$\{([^}]+)\}|\{\{([^}]+)\}\}')

        def replacer(m: re.Match) -> str:
            key = (m.group(1) or m.group(2) or '').replace('\\ ', ' ').strip()
            if not key:
                return m.group(0)
            resolved = self._runtime_parameters.get(self._normalize_lookup_key(key), '')
            return resolved if resolved else m.group(0)

        return pattern.sub(replacer, raw)

    @staticmethod
    def _still_has_placeholder(text: str) -> bool:
        s = str(text or "").strip()
        return bool(s) and ("{{" in s or "${" in s)

    def _infer_soap_operation_from_address(self, address: str) -> str:
        addr = str(address or "").replace("\\:", ":").strip()
        if not addr or "://" not in addr:
            return ""
        try:
            path = urlparse(addr).path.strip("/")
        except Exception:
            return ""
        if not path:
            return ""
        parts = [p for p in path.split("/") if p]
        if not parts:
            return ""
        lowered = [p.lower() for p in parts]
        if "services" in lowered:
            idx = lowered.index("services")
            if idx + 1 < len(parts):
                return parts[idx + 1]
        last = parts[-1]
        if last.lower() in {"services", "ws", "v1", "v2"} and len(parts) >= 2:
            return parts[-2]
        return last

    def _resolve_operation_display_value(self, prop_map: Dict[str, str], current: str) -> str:
        cur = str(current or "").strip()
        if cur and not self._still_has_placeholder(cur):
            return cur
        for lk, v in sorted(self._runtime_parameters.items()):
            if not v or self._still_has_placeholder(v):
                continue
            if lk.endswith("operationname") or lk.endswith("operation_name"):
                return v.strip()
        op = str(self._runtime_parameters.get("operation", "") or "").strip()
        if op and not self._still_has_placeholder(op):
            return op
        for key in ("operationname", "operation", "s3receiveroperation"):
            v = prop_map.get(key, "").strip()
            if v and not self._still_has_placeholder(v):
                return v
        addr = self._pick_property(prop_map,
                                   ["address", "url path", "urlpath", "endpoint address"])
        inferred = self._infer_soap_operation_from_address(addr)
        return inferred if inferred else cur

    def _apply_operation_fallbacks_to_rows(
        self,
        rows: List[Tuple[str, str]],
        prop_map: Dict[str, str],
    ) -> List[Tuple[str, str]]:
        out: List[Tuple[str, str]] = []
        for label, value in rows:
            lab_compact = self._normalize_lookup_key(str(label or "").strip())
            if lab_compact in ("operation", "operationname", "s3receiveroperation",
                               "receiveroperation") or lab_compact.endswith("operationname"):
                value = self._resolve_operation_display_value(prop_map, value)
            out.append((label, value))
        return out

    def _load_runtime_parameters(self, parser) -> None:
        self._runtime_parameters = {}
        iflow_path = getattr(parser, 'iflow_path', None)
        if not iflow_path:
            return
        try:
            flow_path = Path(iflow_path)
        except Exception:
            return
        if not flow_path.exists():
            return
        candidates: List[Path] = []
        max_depth = min(7, len(flow_path.parents))
        for idx in range(max_depth):
            parent = flow_path.parents[idx]
            candidates.append(parent / 'parameters.prop')
            candidates.append(parent / 'parameters.propdef')
        for candidate in candidates:
            if not candidate.exists():
                continue
            try:
                content = candidate.read_text(encoding='utf-8')
            except Exception:
                continue
            for line in content.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith('#') or '=' not in stripped:
                    continue
                key, value = stripped.split('=', 1)
                key    = key.replace('\\ ', ' ').strip()
                lookup = self._normalize_lookup_key(key)
                if lookup and lookup not in self._runtime_parameters:
                    self._runtime_parameters[lookup] = value.strip()

    def merge_runtime_parameters(self, extra: Optional[Dict[str, Any]]) -> None:
        if not extra:
            return
        for raw_key, raw_val in extra.items():
            key_str = str(raw_key).strip()
            if not key_str or key_str.startswith("_"):
                continue
            lookup = self._normalize_lookup_key(key_str.replace("\\ ", " "))
            if lookup:
                self._runtime_parameters[lookup] = str(raw_val).strip()

    def _properties_to_map(self, properties: List[List[str]]) -> Dict[str, str]:
        normalized: Dict[str, str] = {}
        for key, value in properties:
            lookup  = self._normalize_lookup_key(str(key or '').strip())
            if not lookup:
                continue
            rendered = self._resolve_runtime_placeholders(str(value or '').strip())
            if lookup not in normalized:
                normalized[lookup] = rendered
            elif not normalized[lookup] and rendered:
                normalized[lookup] = rendered
        return normalized

    def _pick_property(self, prop_map: Dict[str, str], keys: List[str]) -> str:
        for key in keys:
            lookup = self._normalize_lookup_key(key)
            if not lookup:
                continue
            value = prop_map.get(lookup, '').strip()
            if value:
                return value
        return ""

    def _pick_property_with_key(
        self, prop_map: Dict[str, str], keys: List[str]
    ) -> Tuple[str, str]:
        for key in keys:
            lookup = self._normalize_lookup_key(key)
            if not lookup:
                continue
            value = prop_map.get(lookup, '').strip()
            if value:
                return lookup, value
        return '', ''

    def _enrich_variant_properties(self, prop_map: Dict[str, str]) -> None:
        variant_uri = self._pick_property(prop_map, ['cmd variant uri', 'cmdvarianturi'])
        if not variant_uri:
            return
        parts: Dict[str, str] = {}
        for segment in variant_uri.split('/'):
            if '::' not in segment:
                continue
            seg_key, seg_value = segment.split('::', 1)
            key_norm = self._normalize_lookup_key(seg_key)
            if key_norm and seg_value:
                parts[key_norm] = seg_value.strip()
        if parts.get('cname') and 'componenttype' not in prop_map:
            prop_map['componenttype'] = parts['cname'].split(':')[-1]
        for field, target in [
            ('tp', 'transportprotocol'),
            ('mp', 'messageprotocol'),
            ('vendor', 'vendor'),
            ('version', 'adapterversion'),
            ('direction', 'direction'),
        ]:
            v = parts.get(field, '').strip()
            if v and target not in prop_map:
                prop_map[target] = v

    # ── Adapter side-panel helpers ────────────────────────────────────────────

    def _build_adapter_panel(
        self, properties: List[List[str]], direction: str
    ) -> Dict[str, Any]:
        """Build title + row data for a sender/receiver configuration card."""
        prop_map = self._properties_to_map(properties)
        self._enrich_variant_properties(prop_map)

        adapter_name = self._pick_property(prop_map,
                                           ['component type', 'adapter type', 'name',
                                            'message protocol'])
        system_name  = self._pick_property(prop_map, ['system'])
        direction_key = direction.lower()
        rows: List[Tuple[str, str]] = []
        used_keys: set = set()

        def add_row(label: str, keys: List[str]) -> None:
            pk, pv = self._pick_property_with_key(prop_map, keys)
            if pk and pv:
                rows.append((label, pv))
                used_keys.add(pk)

        if direction_key == 'sender':
            title          = f"Sender Adapter ({adapter_name})" if adapter_name else "Sender Adapter"
            subtitle       = system_name if system_name else "Not configured"
            subtitle_label = 'System'
            add_row('Adapter Type',             ['component type', 'adapter type', 'name'])
            add_row('Address',                  ['address', 'url path', 'urlpath',
                                                 'endpoint address', 'path'])
            add_row('Service Definition',       ['service definition', 'service interface',
                                                 'service'])
            add_row('Transport Protocol',       ['transport protocol', 'protocol'])
            add_row('Use WS-Addressing',        ['use ws-addressing', 'use ws addressing',
                                                 'usewsaddressing', 'use w s addressing'])
            add_row('Message Exchange Pattern', ['message exchange pattern', 'message exchange'])
            add_row('Authorization',            ['sender auth type', 'authorization',
                                                 'authentication'])
            add_row('User Role',                ['user role'])
            add_row('Quality Of Service',       ['quality of service', 'qos'])
        else:
            receiver_name  = self._pick_property(prop_map, ['name']) or self.iflow_name
            receiver_id    = self._pick_property(prop_map, ['id'])   or self.iflow_name
            title          = f"Receiver Adapter ({adapter_name})" if adapter_name else "Receiver Configuration"
            subtitle       = system_name if system_name else "Integration Flow"
            subtitle_label = 'Context'
            rows.append(('Name', receiver_name))
            rows.append(('ID',   receiver_id))
            add_row('Description',      ['description'])
            add_row('Adapter Type',     ['component type', 'adapter type', 'name'])
            add_row('Address',          ['address', 'url path', 'urlpath', 'endpoint address'])
            add_row('Authentication',   ['authentication'])
            add_row('Message Protocol', ['message protocol'])
            add_row('Transport Protocol', ['transport protocol', 'protocol'])
            add_row('Operation',        ['operation name', 'operation', 's3 receiver operation'])
            add_row('Bucket Name',      ['s3 receiver bucket name', 'bucket name', 'bucketname'])

        skip_keys = {self._normalize_lookup_key(n) for n in [
            'direction', 'cmd variant uri', 'component version',
            'message protocol version', 'transport protocol version',
            'component swcv id', 'component swcv name',
            'component ns', 'component id', 'vendor',
        ]}

        if len(rows) < 9:
            for key, value in properties:
                if len(rows) >= 9:
                    break
                lookup = self._normalize_lookup_key(str(key or '').strip())
                if not lookup or lookup in used_keys or lookup in skip_keys:
                    continue
                rendered = self._resolve_runtime_placeholders(str(value or '').strip())
                if rendered:
                    rows.append((self._truncate_label(str(key), max_len=20), rendered))
                    used_keys.add(lookup)

        if not rows:
            rows = [('Status', 'No adapter details found')]

        rows = self._apply_operation_fallbacks_to_rows(rows, prop_map)
        return {
            'title':          title,
            'subtitle':       subtitle,
            'subtitle_label': subtitle_label,
            'rows':           rows[:9],
        }

    def _wrap_panel_text(self, value: str, width: int, max_lines: int) -> List[str]:
        normalized = str(value or '').replace('\n', ' ').strip()
        if not normalized:
            return [""]
        lines = textwrap.wrap(
            normalized, width=max(6, width),
            break_long_words=True, break_on_hyphens=False,
        ) or [normalized]
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] = self._truncate_label(lines[-1], max_len=max(6, width))
        return lines

    def _layout_adapter_panel(
        self,
        panel_data: Dict[str, Any],
        width: float,
    ) -> Tuple[float, List[Dict[str, Any]], Dict[str, Any]]:
        rows        = panel_data.get('rows', [])
        title_h     = 18.0
        subtitle_label = str(panel_data.get('subtitle_label', 'System'))
        subtitle       = str(panel_data.get('subtitle', ''))
        subtitle_lines = self._wrap_panel_text(
            f"{subtitle_label}: {subtitle}",
            width=max(18, int((width - 10.0) / 4.2)),
            max_lines=2,
        )
        subtitle_h       = max(16.0, len(subtitle_lines) * 10.2 + 6.0)
        row_line_h       = 11.2
        row_padding      = 6.5
        label_value_gap  = 5.5
        content_width_chars = max(14, int((width - 12.0) / 4.9))
        approx_label_chars  = max(10, content_width_chars)
        approx_value_chars  = max(10, content_width_chars - 2)

        prepared_rows: List[Dict[str, Any]] = []
        for label, value in rows:
            ll  = self._wrap_panel_text(str(label), width=approx_label_chars, max_lines=3)
            vl  = self._wrap_panel_text(str(value), width=approx_value_chars, max_lines=3)
            rbh = (len(ll) * row_line_h + label_value_gap +
                   len(vl) * row_line_h + row_padding)
            prepared_rows.append({'label_lines': ll, 'value_lines': vl, 'row_body_h': rbh})

        body_h  = sum(r['row_body_h'] for r in prepared_rows)
        panel_h = max(168.0, title_h + subtitle_h + 10.0 + body_h + 10.0)
        layout_meta = {
            'row_line_h': row_line_h, 'row_padding': row_padding,
            'label_value_gap': label_value_gap,
            'title_h': title_h, 'subtitle_h': subtitle_h,
            'subtitle_lines': subtitle_lines,
        }
        return panel_h, prepared_rows, layout_meta

    def _draw_adapter_side_panel(
        self, ax, x: float, y: float, width: float, panel_data: Dict[str, Any]
    ):
        """Render an adapter info panel at (x, y) with given width."""
        title   = str(panel_data.get('title', 'Adapter'))
        y_lims  = ax.get_ylim()
        axis_top    = min(y_lims)
        axis_bottom = max(y_lims)
        content_x   = x + 4

        panel_h, prepared_rows, layout = self._layout_adapter_panel(panel_data, width)
        title_h         = float(layout['title_h'])
        subtitle_h      = float(layout['subtitle_h'])
        row_line_h      = float(layout['row_line_h'])
        label_value_gap = float(layout['label_value_gap'])
        subtitle_lines  = layout['subtitle_lines']

        y = min(max(y, axis_top + 4.0), axis_bottom - panel_h - 4.0)

        panel = FancyBboxPatch(
            (x, y), width, panel_h,
            boxstyle='round,pad=0.02,rounding_size=4',
            facecolor='#FFFFFF', edgecolor='#8C9FB5', linewidth=1.1, zorder=9,
        )
        ax.add_patch(panel)
        ax.add_patch(Rectangle(
            (x, y), width, title_h,
            facecolor='#E8F2FC', edgecolor='#8C9FB5', linewidth=0.8, zorder=10,
        ))
        t = ax.text(x + 4, y + title_h / 2,
                    self._truncate_label(title, max_len=42),
                    ha='left', va='center', fontsize=8.5, fontweight='bold',
                    color='#2A4A70', zorder=11)
        t.set_clip_path(panel)

        st = ax.text(x + 4, y + title_h + 2.6, "\n".join(subtitle_lines),
                     ha='left', va='top', fontsize=7.2, color='#3F4E5D',
                     linespacing=1.22, zorder=11)
        st.set_clip_path(panel)

        row_cursor_y = y + title_h + subtitle_h + 5.0
        for idx, row in enumerate(prepared_rows):
            if idx > 0:
                sep_y = row_cursor_y - 2.2
                ax.plot([x + 3.0, x + width - 3.0], [sep_y, sep_y],
                        color='#EAF0F6', linewidth=0.6, zorder=10)
            lbl = ax.text(content_x, row_cursor_y, "\n".join(row['label_lines']),
                          ha='left', va='top', fontsize=7.0, fontweight='bold',
                          color='#334455', linespacing=1.22, clip_on=True, zorder=11)
            val_y = row_cursor_y + len(row['label_lines']) * row_line_h + label_value_gap
            val = ax.text(content_x + 8.0, val_y, "\n".join(row['value_lines']),
                          ha='left', va='top', fontsize=7.0, color='#334455',
                          linespacing=1.22, clip_on=True, zorder=11)
            lbl.set_clip_path(panel)
            val.set_clip_path(panel)
            row_cursor_y += float(row['row_body_h'])

    # ── Geometry helpers ──────────────────────────────────────────────────────

    @staticmethod
    def _to_float(value: Any) -> Optional[float]:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _draw_open_arrow_head(
        ax, tail: Tuple[float, float], tip: Tuple[float, float],
        color: str, size: float = 8.0, width: float = 1.1,
    ):
        dx, dy = tip[0] - tail[0], tip[1] - tail[1]
        length = (dx**2 + dy**2) ** 0.5
        if length <= 0:
            return
        ux, uy = dx / length, dy / length
        px, py = -uy, ux
        base_x = tip[0] - ux * size
        base_y = tip[1] - uy * size
        wing   = size * 0.55
        ax.plot([tip[0], base_x + px * wing], [tip[1], base_y + py * wing],
                color=color, linewidth=width, zorder=5)
        ax.plot([tip[0], base_x - px * wing], [tip[1], base_y - py * wing],
                color=color, linewidth=width, zorder=5)

    def _draw_sequence_flow(self, ax, points: List[Tuple[float, float]], color: str):
        if len(points) < 2:
            return
        ax.plot([p[0] for p in points], [p[1] for p in points],
                color=color, linewidth=1.05, linestyle='-',
                solid_capstyle='round', solid_joinstyle='round', zorder=3)
        ax.add_patch(FancyArrowPatch(
            points[-2], points[-1],
            arrowstyle='-|>', mutation_scale=8.8,
            linewidth=1.05, color=color, zorder=5,
        ))

    def _draw_message_flow(self, ax, points: List[Tuple[float, float]], color: str):
        if len(points) < 2:
            return
        ax.plot([p[0] for p in points], [p[1] for p in points],
                color=color, linewidth=0.95, linestyle=(0, (4.2, 3.6)),
                solid_capstyle='round', zorder=3)
        ax.add_patch(Circle(points[0], radius=2.4,
                            facecolor=self.WHITE, edgecolor=color, linewidth=0.9, zorder=5))
        self._draw_message_envelope(ax, points[0][0] + 4.6, points[0][1] - 3.0, color=color)
        self._draw_open_arrow_head(ax, points[-2], points[-1], color=color, size=6.7, width=0.95)

    @staticmethod
    def _point_inside_bounds(point: Tuple[float, float], b: Dict[str, float]) -> bool:
        x, y = point
        return (b['x'] <= x <= b['x'] + b['w']) and (b['y'] <= y <= b['y'] + b['h'])

    @staticmethod
    def _project_center_to_bounds_edge(
        b: Dict[str, float], toward: Tuple[float, float]
    ) -> Tuple[float, float]:
        cx, cy = b['x'] + b['w'] / 2, b['y'] + b['h'] / 2
        vx, vy = toward[0] - cx, toward[1] - cy
        if abs(vx) < 1e-9 and abs(vy) < 1e-9:
            return cx, cy
        sx = float('inf') if abs(vx) < 1e-9 else (b['w'] / 2) / abs(vx)
        sy = float('inf') if abs(vy) < 1e-9 else (b['h'] / 2) / abs(vy)
        scale = min(sx, sy)
        return cx + vx * scale, cy + vy * scale

    def _normalize_flow_points(
        self,
        points: List[Tuple[float, float]],
        source_bounds: Optional[Dict[str, float]],
        target_bounds: Optional[Dict[str, float]],
    ) -> List[Tuple[float, float]]:
        if len(points) < 2:
            return points
        normalized = list(points)
        if source_bounds and self._point_inside_bounds(normalized[0], source_bounds):
            normalized[0] = self._project_center_to_bounds_edge(source_bounds, normalized[1])
        if target_bounds and self._point_inside_bounds(normalized[-1], target_bounds):
            normalized[-1] = self._project_center_to_bounds_edge(target_bounds, normalized[-2])
        return normalized

    # ── Geometry preparation (shared by full & cropped diagrams) ──────────────

    def _prepare_integration_diagram_geometry(
        self,
        parser,
        parameter_overrides: Optional[Dict[str, Any]],
    ) -> Optional[Tuple]:
        root = parser.get_root()
        self._load_runtime_parameters(parser)
        self.merge_runtime_parameters(parameter_overrides)
        element_meta = self._collect_element_metadata(root)
        participants = self._collect_participants(root)
        shapes       = self._collect_bpmndi_shapes(root)
        edges        = self._collect_bpmndi_edges(root)

        if not shapes:
            return None

        flow_meta: Dict[str, Dict[str, str]] = {}
        for flow in root.findall('.//bpmn2:sequenceFlow', self.BPMN_NS):
            fid = flow.attrib.get('id')
            if fid:
                flow_meta[fid] = {
                    'type':       'sequence',
                    'name':       flow.attrib.get('name', ''),
                    'source_ref': flow.attrib.get('sourceRef', ''),
                    'target_ref': flow.attrib.get('targetRef', ''),
                }
        for flow in root.findall('.//bpmn2:messageFlow', self.BPMN_NS):
            fid = flow.attrib.get('id')
            if fid:
                flow_meta[fid] = {
                    'type':       'message',
                    'name':       flow.attrib.get('name', ''),
                    'source_ref': flow.attrib.get('sourceRef', ''),
                    'target_ref': flow.attrib.get('targetRef', ''),
                }

        # ── Apply JDBC secondary-pool alignment shift (preserves reference layout) ──
        participant_ids = sorted(
            [pid for pid in participants if pid in shapes],
            key=lambda pid: shapes[pid]['w'] * shapes[pid]['h'],
            reverse=True,
        )
        process_pool_id: Optional[str] = None
        process_pool_bounds: Optional[Dict[str, float]] = None
        for pid in participant_ids:
            if participants.get(pid, {}).get('process_ref'):
                b = shapes[pid]
                area = b['w'] * b['h']
                if process_pool_bounds is None or area > process_pool_bounds['w'] * process_pool_bounds['h']:
                    process_pool_bounds = b
                    process_pool_id = pid

        if process_pool_id:
            secondary_process_id: Optional[str] = None
            for pid in participant_ids:
                if pid == process_pool_id:
                    continue
                info = participants.get(pid, {})
                if not info.get('process_ref'):
                    continue
                pb = shapes.get(pid)
                if not pb:
                    continue
                pname = str(info.get('name', '')).lower()
                contains_jdbc = 'jdbc' in pname
                if not contains_jdbc:
                    for eid, eb in shapes.items():
                        if eid in participants:
                            continue
                        cp = (eb['x'] + eb['w'] / 2, eb['y'] + eb['h'] / 2)
                        if not self._point_inside_bounds(cp, pb):
                            continue
                        if 'jdbc' in str(element_meta.get(eid, {}).get('name', '')).lower():
                            contains_jdbc = True
                            break
                if contains_jdbc:
                    secondary_process_id = pid
                    break

            if secondary_process_id:
                sb = dict(shapes[secondary_process_id])
                cluster_ids = [secondary_process_id]
                for eid, eb in shapes.items():
                    if eid == secondary_process_id:
                        continue
                    cp = (eb['x'] + eb['w'] / 2, eb['y'] + eb['h'] / 2)
                    if self._point_inside_bounds(cp, sb):
                        cluster_ids.append(eid)
                shift_x = -46.0
                for eid in cluster_ids:
                    if eid in shapes:
                        shapes[eid]['x'] += shift_x
                for fid, pts in list(edges.items()):
                    if not pts:
                        continue
                    fi       = flow_meta.get(fid, {})
                    src_in   = fi.get('source_ref', '') in cluster_ids
                    tgt_in   = fi.get('target_ref', '') in cluster_ids
                    if src_in and tgt_in:
                        edges[fid] = [(x + shift_x, y) for x, y in pts]
                    elif src_in:
                        edges[fid] = [(x + shift_x if i < len(pts) - 1 else x, y)
                                      for i, (x, y) in enumerate(pts)]
                    elif tgt_in:
                        edges[fid] = [(x if i == 0 else x + shift_x, y)
                                      for i, (x, y) in enumerate(pts)]
                    elif any(self._point_inside_bounds(p, sb) for p in pts):
                        edges[fid] = [(x + shift_x if self._point_inside_bounds((x, y), sb) else x, y)
                                      for x, y in pts]

        return root, element_meta, participants, shapes, edges, flow_meta

    @staticmethod
    def _content_bounds_for_process(
        shapes: Dict[str, Dict[str, float]],
        edges: Dict[str, List[Tuple[float, float]]],
        participants: Dict[str, Dict[str, str]],
        flow_meta: Dict[str, Dict[str, str]],
        allowed_node_ids: Optional[set],
    ) -> Optional[Dict[str, float]]:
        """Return compact bounds for process nodes and sequence flows only."""
        all_x: List[float] = []
        all_y: List[float] = []

        for element_id, bounds in shapes.items():
            if element_id in participants:
                continue
            if allowed_node_ids is not None and element_id not in allowed_node_ids:
                continue
            all_x.extend([bounds['x'], bounds['x'] + bounds['w']])
            all_y.extend([bounds['y'], bounds['y'] + bounds['h']])

        for flow_id, points in edges.items():
            info = flow_meta.get(flow_id, {})
            if info.get('type') == 'message':
                continue
            if allowed_node_ids is not None:
                source_id = str(info.get('source_ref', ''))
                target_id = str(info.get('target_ref', ''))
                if source_id not in allowed_node_ids or target_id not in allowed_node_ids:
                    continue
            if not points:
                continue
            all_x.extend(pt[0] for pt in points)
            all_y.extend(pt[1] for pt in points)

        if not all_x or not all_y:
            return None

        return {
            'left': min(all_x),
            'right': max(all_x),
            'top': min(all_y),
            'bottom': max(all_y),
        }

    def _node_ids_inside_bounds(
        self,
        shapes: Dict[str, Dict[str, float]],
        participants: Dict[str, Dict[str, str]],
        container_bounds: Optional[Dict[str, float]],
    ) -> Optional[set]:
        """Find BPMN node ids whose centers sit inside a process container."""
        if not container_bounds:
            return None

        node_ids: set = set()
        for element_id, bounds in shapes.items():
            if element_id in participants:
                continue
            center = (
                bounds['x'] + (bounds['w'] / 2.0),
                bounds['y'] + (bounds['h'] / 2.0),
            )
            if self._point_inside_bounds(center, container_bounds):
                node_ids.add(element_id)

        return node_ids or None

    @staticmethod
    def _cpi_canvas_bounds(content_bounds: Dict[str, float]) -> Dict[str, float]:
        """Add padding and header space around scoped process content."""
        content_w = max(content_bounds['right'] - content_bounds['left'], 1.0)
        content_h = max(content_bounds['bottom'] - content_bounds['top'], 1.0)
        header_h = max(22.0, min(28.0, content_h * 0.12))
        pad_x = max(34.0, min(70.0, content_w * 0.06))
        content_gap_top = max(18.0, min(30.0, content_h * 0.08))
        pad_bottom = max(30.0, min(48.0, content_h * 0.12))

        return {
            'left': content_bounds['left'] - pad_x,
            'right': content_bounds['right'] + pad_x,
            'top': content_bounds['top'] - header_h - content_gap_top,
            'bottom': content_bounds['bottom'] + pad_bottom,
            'header_h': header_h,
        }

    # ══════════════════════════════════════════════════════════════════════════
    # 1. FULL INTEGRATION FLOW DIAGRAM  (BPMN-DI)
    # ══════════════════════════════════════════════════════════════════════════

    def generate_integration_flow_diagram_from_bpmndi(
        self,
        parser,
        *,
        process_id: Optional[str] = None,
        include_adapter_panels: bool = True,
        parameter_overrides: Optional[Dict[str, Any]] = None,
    ) -> Optional[bytes]:
        """
        Render the full SAP CPI integration flow from BPMN-DI coordinates.
        Produces a pixel-perfect PNG matching the SAP Cloud Integration canvas.
        """
        try:
            prepared = self._prepare_integration_diagram_geometry(parser, parameter_overrides)
            if not prepared:
                logger.warning("No BPMN-DI shape data found; falling back to legacy layout")
                return None

            root, element_meta, participants, shapes, edges, flow_meta = prepared

            participant_ids = sorted(
                [pid for pid in participants if pid in shapes],
                key=lambda pid: shapes[pid]['w'] * shapes[pid]['h'],
                reverse=True,
            )
            process_pool_id: Optional[str] = None
            process_pool_bounds: Optional[Dict[str, float]] = None
            requested_process_id = str(process_id or '').strip()
            if requested_process_id:
                for pid in participant_ids:
                    info = participants.get(pid, {})
                    if str(info.get('process_ref', '')).strip() == requested_process_id:
                        process_pool_bounds = shapes[pid]
                        process_pool_id = pid
                        break

            if process_pool_bounds is None:
                for pid in participant_ids:
                    if participants.get(pid, {}).get('process_ref'):
                        b = shapes[pid]
                        area = b['w'] * b['h']
                        if process_pool_bounds is None or area > process_pool_bounds['w'] * process_pool_bounds['h']:
                            process_pool_bounds = b
                            process_pool_id = pid

            allowed_node_ids: Optional[set] = None
            if requested_process_id and process_pool_bounds:
                allowed_node_ids = self._node_ids_inside_bounds(
                    shapes, participants, process_pool_bounds,
                )

            if allowed_node_ids:
                content_bounds = self._content_bounds_for_process(
                    shapes, edges, participants, flow_meta, allowed_node_ids,
                )
                if not content_bounds:
                    return None
                canvas = self._cpi_canvas_bounds(content_bounds)
                min_x = canvas['left']
                max_x = canvas['right']
                min_y = canvas['top']
                max_y = canvas['bottom']
            else:
                all_x: List[float] = []
                all_y: List[float] = []
                for b in shapes.values():
                    all_x.extend([b['x'], b['x'] + b['w']])
                    all_y.extend([b['y'], b['y'] + b['h']])
                for pts in edges.values():
                    all_x.extend(p[0] for p in pts)
                    all_y.extend(p[1] for p in pts)

                if not all_x or not all_y:
                    return None

                min_x, max_x = min(all_x), max(all_x)
                min_y, max_y = min(all_y), max(all_y)

            diagram_w = max(max_x - min_x, 1.0)
            diagram_h = max(max_y - min_y, 1.0)

            fig_w = min(20.0, max(14.0, diagram_w / 95.0))
            fig_h = min(12.5, max(8.0,  diagram_h / 95.0))
            fig, ax = plt.subplots(1, 1, figsize=(fig_w, fig_h))
            ax.set_facecolor(self.WHITE)
            fig.patch.set_facecolor(self.WHITE)

            if include_adapter_panels:
                left_gutter  = max(220.0, min(360.0, diagram_w * 0.24))
                right_gutter = max(220.0, min(380.0, diagram_w * 0.24))
            else:
                left_gutter = right_gutter = 0.0

            pad          = max(20.0, min(32.0, max(diagram_w, diagram_h) * 0.03))
            canvas_left  = min_x - pad - left_gutter
            canvas_right = max_x + pad + right_gutter
            ax.set_xlim(canvas_left, canvas_right)
            ax.set_ylim(max_y + pad, min_y - pad)   # inverted y-axis (BPMN convention)
            ax.axis('off')

            # ── Pools / participants ───────────────────────────────────────────
            for pid in participant_ids:
                if allowed_node_ids is not None and pid != process_pool_id:
                    continue
                info = participants.get(pid, {})
                b    = shapes[pid]
                x, y, w, h = b['x'], b['y'], b['w'], b['h']
                name = str(info.get('name', pid)).replace('_', ' ')
                is_process_pool = bool(info.get('process_ref')) or w > 300

                if is_process_pool:
                    ax.add_patch(Rectangle(
                        (x, y), w, h,
                        facecolor=self.SAP_POOL_BG, edgecolor=self.SAP_POOL_EDGE,
                        linewidth=0.92, zorder=1,
                    ))
                    lane_w = max(22.0, min(34.0, w * 0.05))
                    ax.add_patch(Rectangle(
                        (x, y), lane_w, h,
                        facecolor=self.SAP_LANE_BG, edgecolor=self.SAP_POOL_EDGE,
                        linewidth=0.88, zorder=2,
                    ))
                    ax.text(x + lane_w / 2, y + h / 2,
                            self._wrap_label(name, width=14, max_lines=3),
                            rotation=90, ha='center', va='center',
                            fontsize=7.4, color='#4D5A66', zorder=3)
                else:
                    ax.add_patch(Rectangle(
                        (x, y), w, h,
                        facecolor='#FFFFFF', edgecolor='#C5CED8', linewidth=0.85, zorder=2,
                    ))
                    ax.text(x + w / 2, y + h / 2,
                            self._wrap_label(name, width=14, max_lines=3),
                            ha='center', va='center', fontsize=7.2, color='#4C5968', zorder=3)

            # ── BPMN nodes ────────────────────────────────────────────────────
            for eid, b in shapes.items():
                if eid in participants:
                    continue
                if allowed_node_ids is not None and eid not in allowed_node_ids:
                    continue
                meta         = element_meta.get(eid, {})
                element_type = str(meta.get('type', '')).lower()
                label        = str(meta.get('name') or eid).replace('_', ' ')
                x, y, w, h   = b['x'], b['y'], b['w'], b['h']
                cx, cy       = x + w / 2, y + h / 2

                if 'event' in element_type:
                    radius = min(w, h) * 0.46
                    lw     = 1.6 if 'endevent' in element_type else 1.1
                    ax.add_patch(Circle(
                        (cx, cy), radius,
                        facecolor='#FFFFFF', edgecolor='#5D7F9F', linewidth=lw, zorder=6,
                    ))
                    if 'endevent' in element_type:
                        ax.add_patch(Circle((cx, cy), radius * 0.74, facecolor='none',
                                            edgecolor='#5D7F9F', linewidth=0.9, zorder=6))
                    elif 'startevent' in element_type:
                        ax.add_patch(Circle((cx, cy), radius * 0.18, facecolor='#5D7F9F',
                                            edgecolor='none', zorder=7))
                    ax.text(cx, y + h + 10,
                            self._wrap_label(label, width=12, max_lines=2),
                            ha='center', va='top', fontsize=7.1, color='#49657F', zorder=7)
                    continue

                if 'gateway' in element_type:
                    ax.add_patch(patches.Polygon(
                        [(cx, y), (x + w, cy), (cx, y + h), (x, cy)],
                        closed=True,
                        facecolor='#FFFFFF', edgecolor='#6A8CAF', linewidth=1.0, zorder=5,
                    ))
                    self._draw_gateway_marker(ax, cx, cy, element_type)
                    ax.text(cx, y + h + 10,
                            self._truncate_label(label, 22),
                            fontsize=6.9, ha='center', va='top', color='#4A6781', zorder=7)
                    continue

                if 'subprocess' in element_type:
                    ax.add_patch(FancyBboxPatch(
                        (x, y), w, h,
                        boxstyle='round,pad=0.01,rounding_size=6',
                        facecolor='#FAFCFE', edgecolor='#B4C3D1', linewidth=0.95, zorder=4,
                    ))
                    label_y = y + min(18.0, max(12.0, h * 0.18))
                    ax.text(cx, label_y,
                            self._wrap_label(label, width=max(10, int(w / 7)), max_lines=2),
                            ha='center', va='top', fontsize=7.1, color='#3B556D', zorder=6)
                    self._draw_collapsed_marker(ax, cx, y + h - 5, w)
                    continue

                # Default task / callActivity / serviceTask
                line_w = 1.25 if 'callactivity' in element_type else 1.0
                ax.add_patch(FancyBboxPatch(
                    (x, y), w, h,
                    boxstyle='round,pad=0.01,rounding_size=4.6',
                    facecolor=self.SAP_TASK_FILL, edgecolor=self.SAP_TASK_EDGE,
                    linewidth=line_w, zorder=5,
                ))
                self._draw_task_corner_icon(ax, x, y)
                ax.text(cx, cy,
                        self._wrap_label(label, width=max(10, int(w / 7)), max_lines=2),
                        ha='center', va='center', fontsize=7.1, color=self.SAP_TEXT, zorder=6)
                self._draw_task_activity_marker(ax, cx, y + h - 3.4, w)
                if 'callactivity' in element_type:
                    self._draw_collapsed_marker(ax, cx, y + h - 5, w)

            # ── Sequence / message flows ───────────────────────────────────────
            for fid, pts in edges.items():
                info       = flow_meta.get(fid, {'type': 'sequence', 'name': ''})
                if allowed_node_ids is not None:
                    source_id = str(info.get('source_ref', ''))
                    target_id = str(info.get('target_ref', ''))
                    if source_id not in allowed_node_ids or target_id not in allowed_node_ids:
                        continue
                is_message = info.get('type') == 'message'
                color      = self.SAP_MSG_FLOW if is_message else self.SAP_SEQ_FLOW
                src_b      = shapes.get(str(info.get('source_ref', '')))
                tgt_b      = shapes.get(str(info.get('target_ref', '')))
                norm_pts   = self._normalize_flow_points(pts, src_b, tgt_b)

                if is_message:
                    self._draw_message_flow(ax, norm_pts, color=color)
                else:
                    self._draw_sequence_flow(ax, norm_pts, color=color)

                flow_name = str(info.get('name', '')).strip()
                if flow_name:
                    mid = max(0, len(norm_pts) // 2 - 1)
                    x1, y1 = norm_pts[mid]
                    x2, y2 = norm_pts[mid + 1]
                    ax.text((x1 + x2) / 2, (y1 + y2) / 2 - 10,
                            self._truncate_label(flow_name, max_len=34),
                            fontsize=6.8, color='#5A738B', ha='center', va='center', zorder=8)

            # ── Optional sender/receiver side panels ──────────────────────────
            if include_adapter_panels and process_pool_bounds:
                try:
                    sender_props   = parser.extract_sender_properties()
                    receiver_props = parser.extract_receiver_properties()
                except Exception as exc:
                    logger.debug(f"Panel extraction failed: {exc}")
                    sender_props = receiver_props = []

                sender_panel   = self._build_adapter_panel(sender_props,   'Sender')
                receiver_panel = self._build_adapter_panel(receiver_props, 'Receiver')

                lower_threshold = process_pool_bounds['y'] + process_pool_bounds['h'] * 0.55
                process_bottom  = process_pool_bounds['y'] + process_pool_bounds['h']
                side_anchors    = [shapes[pid] for pid in participant_ids
                                   if pid != process_pool_id and pid in shapes
                                   and (shapes[pid]['y'] >= lower_threshold
                                        or shapes[pid]['y'] + shapes[pid]['h'] >= process_bottom)]

                if side_anchors:
                    left_anchor = min(b['x'] for b in side_anchors)
                    right_anchor = max(b['x'] + b['w'] for b in side_anchors)
                    panel_y = min(b['y'] for b in side_anchors) + 4.0
                else:
                    left_anchor  = process_pool_bounds['x']
                    right_anchor = process_pool_bounds['x'] + process_pool_bounds['w']
                    panel_y      = process_pool_bounds['y'] + process_pool_bounds['h'] * 0.56

                left_space  = left_anchor - canvas_left
                right_space = canvas_right - right_anchor

                if left_space >= 180:
                    left_width = min(350.0, max(240.0, left_space - 14.0))
                    self._draw_adapter_side_panel(
                        ax, x=canvas_left + 12.0, y=panel_y,
                        width=left_width, panel_data=sender_panel,
                    )
                if right_space >= 180:
                    right_width = min(420.0, max(280.0, right_space - 16.0))
                    self._draw_adapter_side_panel(
                        ax, x=canvas_right - right_width - 12.0, y=panel_y,
                        width=right_width, panel_data=receiver_panel,
                    )

            plt.tight_layout()
            buf = io.BytesIO()
            fig.savefig(buf, format='png', dpi=self.dpi, bbox_inches='tight',
                        facecolor=self.WHITE, edgecolor='none')
            buf.seek(0)
            plt.close(fig)
            return buf.getvalue()

        except Exception as e:
            logger.error(f"BPMN-DI diagram generation error: {e}")
            return None

    # ══════════════════════════════════════════════════════════════════════════
    # 2. SENDER / RECEIVER ADAPTER CONFIGURATION CARDS
    # ══════════════════════════════════════════════════════════════════════════

    def generate_adapter_panel_diagram(
        self,
        properties: List[List[str]],
        direction: str,
    ) -> Optional[bytes]:
        """Generate a standalone sender/receiver configuration table (syngentaiflow style)."""
        try:
            panel_data = self._build_adapter_panel(properties, direction)
            rows: List[Tuple[str, str]] = panel_data.get('rows', [])
            wrapped_rows: List[List[str]] = []
            for label, value in rows:
                wrapped_rows.append([
                    textwrap.fill(str(label), width=22, break_long_words=False, break_on_hyphens=False),
                    textwrap.fill(str(value), width=30, break_long_words=True, break_on_hyphens=True),
                ])

            row_count = max(1, len(wrapped_rows))
            fig_h = min(8.0, max(3.6, 1.6 + (row_count * 0.55)))
            fig, ax = plt.subplots(1, 1, figsize=(8.1, fig_h))
            ax.set_facecolor(self.WHITE)
            fig.patch.set_facecolor(self.WHITE)
            ax.axis('off')

            title = str(panel_data.get('title', f'{direction} Configuration'))
            subtitle = str(panel_data.get('subtitle', 'Not configured'))
            subtitle_label = str(panel_data.get('subtitle_label', 'Context'))

            ax.text(
                0.05, 0.95, title,
                transform=ax.transAxes, ha='left', va='top',
                fontsize=16, fontweight='bold', color='#2A4A70',
            )
            ax.text(
                0.05, 0.87, f"{subtitle_label}: {subtitle}",
                transform=ax.transAxes, ha='left', va='top',
                fontsize=10.5, color='#43576C',
            )

            table = ax.table(
                cellText=wrapped_rows if wrapped_rows else [["Status", "No adapter details found"]],
                colLabels=["Property", "Value"],
                cellLoc='left',
                colLoc='left',
                bbox=Bbox.from_bounds(0.05, 0.06, 0.90, 0.72),
                colWidths=[0.34, 0.58],
            )
            table.auto_set_font_size(False)
            table.set_fontsize(10)
            table.scale(1, 1.35)

            for (row_idx, col_idx), cell in table.get_celld().items():
                cell.set_edgecolor('#D7E1EB')
                cell.set_linewidth(0.8)
                if row_idx == 0:
                    cell.set_facecolor('#E8F2FC')
                    cell.set_text_props(weight='bold', color='#2A4A70')
                else:
                    if col_idx == 0:
                        cell.set_text_props(weight='bold', color='#334455')
                    else:
                        cell.set_text_props(color='#334455')
                    cell.set_facecolor('#FFFFFF' if row_idx % 2 == 1 else '#F8FBFE')

            plt.tight_layout()
            buf = io.BytesIO()
            fig.savefig(
                buf, format='png', dpi=self.dpi, bbox_inches='tight',
                pad_inches=0.12, facecolor=self.WHITE, edgecolor='none',
            )
            buf.seek(0)
            plt.close(fig)
            return buf.getvalue()
        except Exception as exc:
            logger.error(f"{direction} adapter panel diagram error: {exc}")
            return None

    def generate_adapter_configuration_diagram(
        self,
        parser,
        direction: str,
        *,
        parameter_overrides: Optional[Dict[str, Any]] = None,
    ) -> Optional[bytes]:
        """
        Render a standalone adapter configuration card for the Sender or Receiver section.

        NOTE: The visual layout of this card is intentionally preserved exactly as
        designed.  Content within the card rows is populated by the parser and
        the runtime parameter resolution pipeline — no structural changes are made here.
        """
        try:
            self._load_runtime_parameters(parser)
            self.merge_runtime_parameters(parameter_overrides)

            direction_key = str(direction or "").strip().lower()
            if direction_key == "sender":
                props = parser.extract_sender_properties()
            elif direction_key == "receiver":
                props = parser.extract_receiver_properties()
            else:
                logger.warning(f"Unknown adapter direction: {direction}")
                return None

            if not props:
                return None

            panel   = self._build_adapter_panel(props, direction)
            width   = min(380.0, max(260.0, 288.0))
            panel_h, _, _ = self._layout_adapter_panel(panel, width)

            margin       = 32.0
            heading_band = 40.0
            canvas_w     = width + 2.0 * margin
            canvas_h     = heading_band + panel_h + margin * 1.35
            panel_y      = heading_band + 10.0

            fig_w = min(6.8, max(4.4, canvas_w / 96.0))
            fig_h = min(6.8, max(3.4, canvas_h / 96.0))
            fig, ax = plt.subplots(1, 1, figsize=(fig_w, fig_h))
            ax.set_facecolor(self.WHITE)
            fig.patch.set_facecolor(self.WHITE)
            ax.set_xlim(0.0, canvas_w)
            ax.set_ylim(canvas_h, 0.0)   # inverted y
            ax.axis("off")

            section_title = "Sender" if direction_key == "sender" else "Receiver"
            ax.text(canvas_w / 2.0, heading_band * 0.48,
                    section_title,
                    ha="center", va="center", fontsize=13.0, fontweight="bold",
                    color=self.BLUE, zorder=12)

            self._draw_adapter_side_panel(ax, margin, panel_y, width, panel)

            plt.tight_layout()
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=self.dpi, bbox_inches="tight",
                        facecolor=self.WHITE, edgecolor="none")
            buf.seek(0)
            plt.close(fig)
            return buf.getvalue()

        except Exception as e:
            logger.error(f"Adapter configuration diagram error ({direction}): {e}")
            return None

    # ══════════════════════════════════════════════════════════════════════════
    # 3. LOCAL / EXCEPTION SUBPROCESS DIAGRAM  (shared layout engine)
    # ══════════════════════════════════════════════════════════════════════════

    def generate_local_process_diagram(
        self,
        sequence_flows: List[Tuple[str, str, str]],
        activity_types: Optional[Dict[str, str]] = None,
        container_title: Optional[str] = None,
    ) -> Optional[bytes]:
        """
        Render a BPMN-style diagram for either:
          • the Local Integration Process pool, or
          • an Exception Subprocess scope.

        Visual style matches the full integration flow canvas:
          – All task nodes use blue/white (SAP_TASK_FILL / SAP_TASK_EDGE).
          – Nodes are wrapped in a thin pool container rectangle with a
            small square icon and centered title, exactly like Image 2.

        Args:
            sequence_flows:  List of (source_name, target_name, label) tuples.
            activity_types:  Optional dict mapping step name → activityType string.
            container_title: Optional override for the pool title bar text.
                             Defaults to self.iflow_name.

        Returns:
            PNG bytes or None on failure.
        """
        try:
            if activity_types is None:
                activity_types = {}

            # ── 1. Collect unique node names in appearance order ───────────────
            all_names: List[str] = []
            seen: set = set()
            for src, tgt, _ in sequence_flows:
                for name in (src, tgt):
                    if name and name not in seen:
                        all_names.append(name)
                        seen.add(name)

            if not all_names:
                return None

            ordered_nodes = self._order_nodes(sequence_flows, all_names)

            # ── 2. Classify each node (start / end / task only) ───────────────
            def _classify(name: str) -> str:
                nl = name.lower()
                if 'start' in nl: return 'start'
                if 'end'   in nl: return 'end'
                return 'task'

            # ── 3. Grid layout constants ──────────────────────────────────────
            MAX_PER_ROW  = 4
            NODE_W       = 110.0
            NODE_H       =  60.0
            EVENT_R      =  22.0
            CELL_W       = NODE_W
            CELL_H       = NODE_H
            H_GAP        =  40.0   # horizontal gap between nodes
            V_GAP        =  80.0   # vertical gap between rows

            # Pool chrome dimensions
            POOL_TITLE_H = 26.0    # title bar height
            POOL_PAD_X   = 28.0    # horizontal padding inside pool
            POOL_PAD_Y   = 20.0    # vertical padding inside pool (top & bottom)
            OUTER_PAD    = 20.0    # white space around the whole pool
            LEGEND_H     = 44.0    # space below pool for legend

            # ── 4. Compute node grid dimensions ──────────────────────────────
            num_cols_used = min(len(ordered_nodes), MAX_PER_ROW)
            num_rows_used = (len(ordered_nodes) + MAX_PER_ROW - 1) // MAX_PER_ROW

            inner_w = num_cols_used * CELL_W + (num_cols_used - 1) * H_GAP
            inner_h = num_rows_used * CELL_H + (num_rows_used - 1) * V_GAP

            pool_w = inner_w + 2 * POOL_PAD_X
            pool_h = POOL_TITLE_H + POOL_PAD_Y + inner_h + POOL_PAD_Y

            canvas_w = pool_w  + 2 * OUTER_PAD
            canvas_h = pool_h  + 2 * OUTER_PAD + LEGEND_H

            # Origin of the pool rectangle in canvas space
            pool_x = OUTER_PAD
            pool_y = OUTER_PAD

            # Origin of the node grid inside the pool
            grid_origin_x = pool_x + POOL_PAD_X
            grid_origin_y = pool_y + POOL_TITLE_H + POOL_PAD_Y

            # ── 5. Position every node ────────────────────────────────────────
            node_rows:    Dict[str, int]                  = {}
            node_cols:    Dict[str, int]                  = {}
            node_centers: Dict[str, Tuple[float, float]]  = {}
            positions:    Dict[str, Tuple[float, float]]  = {}

            for idx, name in enumerate(ordered_nodes):
                col = idx % MAX_PER_ROW
                row = idx // MAX_PER_ROW
                node_rows[name] = row
                node_cols[name] = col
                cell_x = grid_origin_x + col * (CELL_W + H_GAP)
                cell_y = grid_origin_y + row * (CELL_H + V_GAP)
                positions[name]    = (cell_x, cell_y)
                node_centers[name] = (cell_x + CELL_W / 2, cell_y + CELL_H / 2)

            # ── 6. Set up figure ──────────────────────────────────────────────
            fig_w = min(22.0, max(10.0, canvas_w / 90.0))
            fig_h = min(14.0, max(4.0,  canvas_h / 90.0))
            fig, ax = plt.subplots(1, 1, figsize=(fig_w, fig_h))
            ax.set_facecolor(self.WHITE)
            fig.patch.set_facecolor(self.WHITE)
            ax.set_xlim(0, canvas_w)
            ax.set_ylim(canvas_h, 0)   # inverted y-axis
            ax.axis('off')

            # ── 7. Draw pool container ────────────────────────────────────────
            # Outer rectangle (light background, thin border – matches Image 2)
            ax.add_patch(Rectangle(
                (pool_x, pool_y), pool_w, pool_h,
                facecolor='#F8FBFF', edgecolor='#B0BEC5',
                linewidth=0.9, zorder=1,
            ))

            # Title bar (same background, just separated by thin bottom border)
            ax.add_patch(Rectangle(
                (pool_x, pool_y), pool_w, POOL_TITLE_H,
                facecolor='#F8FBFF', edgecolor='none',
                linewidth=0, zorder=2,
            ))
            # Thin line under title bar
            ax.plot(
                [pool_x, pool_x + pool_w],
                [pool_y + POOL_TITLE_H, pool_y + POOL_TITLE_H],
                color='#B0BEC5', linewidth=0.7, zorder=3,
            )

            # Small square icon (top-left of title bar, like Image 2's ▪ marker)
            icon_sq = 7.0
            icon_x  = pool_x + 7.0
            icon_y  = pool_y + (POOL_TITLE_H - icon_sq) / 2
            ax.add_patch(Rectangle(
                (icon_x, icon_y), icon_sq, icon_sq,
                facecolor='#78909C', edgecolor='none', linewidth=0, zorder=4,
            ))

            # Pool title text – centred in the title bar
            title_text = container_title if container_title else (
                self.iflow_name if self.iflow_name else "Integration Process"
            )
            ax.text(
                pool_x + pool_w / 2,
                pool_y + POOL_TITLE_H / 2,
                title_text,
                ha='center', va='center',
                fontsize=8.0, color='#37474F',
                fontweight='normal', zorder=4,
            )

            # ── 8. Draw nodes (blue / white only – no activity-type colours) ──
            for name in ordered_nodes:
                kind   = _classify(name)
                cx, cy = node_centers[name]
                px, py = positions[name]

                if kind in ('start', 'end'):
                    lw = 1.8 if kind == 'end' else 1.1
                    ax.add_patch(Circle(
                        (cx, cy), EVENT_R,
                        facecolor=self.WHITE, edgecolor='#5D7F9F', linewidth=lw, zorder=5,
                    ))
                    if kind == 'start':
                        ax.add_patch(Circle(
                            (cx, cy), EVENT_R * 0.22,
                            facecolor='#5D7F9F', edgecolor='none', zorder=6,
                        ))
                    else:
                        ax.add_patch(Circle(
                            (cx, cy), EVENT_R * 0.74,
                            facecolor='none', edgecolor='#5D7F9F', linewidth=0.9, zorder=6,
                        ))
                    ax.text(
                        cx, cy + EVENT_R + 7,
                        self._wrap_label(name, width=12, max_lines=2),
                        ha='center', va='top', fontsize=7.0, color='#49657F', zorder=7,
                    )
                else:
                    # All tasks: blue/white (SAP palette, no activity-type colour)
                    ax.add_patch(FancyBboxPatch(
                        (px, py), NODE_W, NODE_H,
                        boxstyle='round,pad=0.01,rounding_size=4',
                        facecolor=self.SAP_TASK_FILL,
                        edgecolor=self.SAP_TASK_EDGE,
                        linewidth=1.0, zorder=5,
                    ))
                    # Small corner icon (top-left, like full-flow tasks)
                    self._draw_task_corner_icon(ax, px, py)
                    ax.text(
                        cx, cy,
                        self._wrap_label(
                            name.replace('_', ' '),
                            width=max(10, int(NODE_W / 7)), max_lines=2,
                        ),
                        ha='center', va='center', fontsize=7.0,
                        color=self.SAP_TEXT, zorder=6,
                    )
                    # Bottom activity marker
                    self._draw_task_activity_marker(ax, cx, py + NODE_H - 3.4, NODE_W)

            # ── 9. Draw sequence-flow arrows (orthogonal routing) ─────────────
            for src, tgt, _lbl in sequence_flows:
                if src not in node_centers or tgt not in node_centers:
                    continue

                src_kind = _classify(src)
                tgt_kind = _classify(tgt)
                src_row  = node_rows[src]
                tgt_row  = node_rows[tgt]
                scx, scy = node_centers[src]
                tcx, tcy = node_centers[tgt]

                src_hw = EVENT_R if src_kind in ('start', 'end') else NODE_W / 2
                tgt_hw = EVENT_R if tgt_kind in ('start', 'end') else NODE_W / 2

                if src_row == tgt_row:
                    # Same row → straight horizontal arrow
                    if tcx > scx:
                        sx, sy = scx + src_hw, scy
                        ex, ey = tcx - tgt_hw, tcy
                    else:
                        sx, sy = scx - src_hw, scy
                        ex, ey = tcx + tgt_hw, tcy
                    self._draw_sequence_flow(
                        ax, [(sx, sy), (ex, ey)], color=self.SAP_SEQ_FLOW,
                    )
                else:
                    # Different rows → orthogonal elbow
                    if tcx >= scx:
                        # Forward: exit right of source, enter left of target
                        sx, sy = scx + src_hw, scy
                        ex, ey = tcx - tgt_hw, tcy
                        mid_x  = sx + (ex - sx) * 0.5
                        self._draw_sequence_flow(
                            ax, [(sx, sy), (mid_x, sy), (mid_x, ey), (ex, ey)],
                            color=self.SAP_SEQ_FLOW,
                        )
                    else:
                        # Backward (wrap): exit left of source, enter right of target
                        sx, sy = scx - src_hw, scy
                        ex, ey = tcx + tgt_hw, tcy
                        # Route: left → down → right
                        turn_x = min(sx, ex) - H_GAP * 0.5
                        self._draw_sequence_flow(
                            ax, [(sx, sy), (turn_x, sy), (turn_x, ey), (ex, ey)],
                            color=self.SAP_SEQ_FLOW,
                        )

            # ── 10. Legend (below the pool) ───────────────────────────────────
            legend_y = pool_y + pool_h + 16.0
            legend_items = [
                ('Start / End', 'event'),
                ('Mapping',     'mapping'),
                ('Script',      'script'),
                ('Enricher',    'enricher'),
                ('Task',        'task'),
            ]
            # Colours kept for legend even though all nodes are blue/white
            LEGEND_FILL = {
                'mapping':  '#E8F5E9', 'script': '#FFF8E1',
                'enricher': '#EDE7F6', 'task':   self.SAP_TASK_FILL,
            }
            LEGEND_EDGE = {
                'mapping':  '#4CAF50', 'script': '#F9A825',
                'enricher': '#7E57C2', 'task':   self.SAP_TASK_EDGE,
            }
            lx = pool_x + 4.0
            for lbl, kind in legend_items:
                if kind == 'event':
                    ax.add_patch(Circle(
                        (lx + 6, legend_y), 5.5,
                        facecolor=self.WHITE, edgecolor='#5D7F9F', linewidth=1.0, zorder=8,
                    ))
                else:
                    ax.add_patch(FancyBboxPatch(
                        (lx, legend_y - 5), 14, 10,
                        boxstyle='round,pad=0.01,rounding_size=2',
                        facecolor=LEGEND_FILL.get(kind, self.SAP_TASK_FILL),
                        edgecolor=LEGEND_EDGE.get(kind, self.SAP_TASK_EDGE),
                        linewidth=0.8, zorder=8,
                    ))
                ax.text(lx + 17, legend_y, lbl, fontsize=6.5, va='center',
                        color='#334455', zorder=9)
                lx += 82.0

            plt.tight_layout()
            buf = io.BytesIO()
            fig.savefig(buf, format='png', dpi=self.dpi, bbox_inches='tight',
                        facecolor=self.WHITE, edgecolor='none')
            buf.seek(0)
            plt.close(fig)
            return buf.getvalue()

        except Exception as exc:
            logger.error(f"Local process diagram generation error: {exc}")
            return None

    # ══════════════════════════════════════════════════════════════════════════
    # 4. LEGACY FALLBACK: Integration Flow Diagram (no BPMN-DI data)
    # ══════════════════════════════════════════════════════════════════════════

    def generate_integration_flow_diagram(
        self,
        processes: List[Dict[str, Any]],
        sequence_flows: List[Tuple[str, str, str]],
    ) -> bytes:
        """
        Legacy layout: generate an integration flow diagram without BPMN-DI coordinates.
        Used only when the iFlow does not contain BPMNShape/BPMNEdge data.
        """
        try:
            fig, ax = plt.subplots(1, 1, figsize=(14, 8))
            ax.set_xlim(0, 100)
            ax.set_ylim(0, 70)
            ax.axis('off')
            ax.set_facecolor(self.WHITE)
            fig.patch.set_facecolor(self.WHITE)

            ax.text(50, 67, f"Integration Flow: {self.iflow_name}",
                    fontsize=14, ha='center', weight='bold', color=self.BLUE)

            ax.add_patch(FancyBboxPatch(
                (5, 10), 90, 50,
                boxstyle="round,pad=0.01,rounding_size=0.3",
                facecolor=self.LIGHT_GRAY, edgecolor=self.GRAY, linewidth=1.5,
            ))
            ax.text(50, 57, "Integration Process", fontsize=11, ha='center', weight='bold')

            nodes: List[str] = []
            for src, tgt, _ in sequence_flows:
                if src not in nodes:
                    nodes.append(src)
                if tgt not in nodes:
                    nodes.append(tgt)
            if not nodes:
                nodes = [p.get('name', f'Step {i+1}') for i, p in enumerate(processes)]
            if not nodes:
                nodes = ['Start', 'Process', 'End']
            nodes = self._order_nodes(sequence_flows, nodes)

            num_nodes   = len(nodes)
            max_per_row = 6
            row_count   = max(1, (num_nodes + max_per_row - 1) // max_per_row)
            row_ys      = [35] if row_count == 1 else [
                42 - idx * (20 / max(row_count - 1, 1)) for idx in range(row_count)
            ]

            node_positions: Dict[str, Tuple[float, float]] = {}
            for row_idx, y in enumerate(row_ys):
                row_nodes = nodes[row_idx * max_per_row:(row_idx + 1) * max_per_row]
                count     = len(row_nodes)
                xs        = [50.0] if count == 1 else [
                    12 + i * (76 / (count - 1)) for i in range(count)
                ]
                for node, x in zip(row_nodes, xs):
                    node_positions[node] = (x, y)

            sources    = {src for src, _, _ in sequence_flows}
            targets    = {tgt for _, tgt, _ in sequence_flows}
            start_nodes = sources - targets or {n for n in nodes if 'start' in n.lower()}
            end_nodes   = targets - sources or {n for n in nodes if 'end'   in n.lower()}
            event_nodes = start_nodes | end_nodes

            box_w = 11 if num_nodes <= 8 else 9.5
            box_h = 6.5
            er    = 2.5
            fs    = 8 if num_nodes <= 8 else 7

            for node, (x, y) in node_positions.items():
                display = self._truncate_label(node, max_len=20)
                if node in start_nodes or 'start' in node.lower():
                    ax.add_patch(Circle((x, y), er, facecolor=self.GREEN,
                                        edgecolor=self.GREEN, linewidth=2, zorder=2))
                    ax.text(x, y - 5.5, display, fontsize=fs, ha='center', zorder=3)
                elif node in end_nodes or 'end' in node.lower():
                    ax.add_patch(Circle((x, y), er, facecolor=self.ORANGE,
                                        edgecolor=self.ORANGE, linewidth=2, zorder=2))
                    ax.text(x, y - 5.5, display, fontsize=fs, ha='center', zorder=3)
                else:
                    ax.add_patch(FancyBboxPatch(
                        (x - box_w / 2, y - box_h / 2), box_w, box_h,
                        boxstyle="round,pad=0.02,rounding_size=0.3",
                        facecolor=self.LIGHT_BLUE, edgecolor=self.BLUE, linewidth=1.5, zorder=2,
                    ))
                    ax.text(x, y,
                            self._wrap_label(display, width=14 if box_w >= 10 else 12, max_lines=2),
                            fontsize=fs, ha='center', va='center', zorder=3)

            for src, tgt, _ in sequence_flows:
                if src not in node_positions or tgt not in node_positions:
                    continue
                x1, y1 = node_positions[src]
                x2, y2 = node_positions[tgt]
                dx, dy  = x2 - x1, y2 - y1
                dist    = (dx**2 + dy**2) ** 0.5
                if dist == 0:
                    continue
                ux, uy  = dx / dist, dy / dist
                so      = er if src in event_nodes else box_w / 2
                to_     = er if tgt in event_nodes else box_w / 2
                ax.annotate('',
                            xy=(x2 - ux * to_, y2 - uy * to_),
                            xytext=(x1 + ux * so, y1 + uy * so),
                            arrowprops=dict(arrowstyle='->', color=self.GRAY, lw=1.5), zorder=1)

            # Legend
            ax.add_patch(Circle((15, 5), 1.5, facecolor=self.GREEN,  edgecolor=self.GREEN))
            ax.text(18, 5, "Start", fontsize=8, va='center')
            ax.add_patch(FancyBboxPatch((30, 3.5), 5, 3,
                                        boxstyle="round,pad=0.02,rounding_size=0.2",
                                        facecolor=self.LIGHT_BLUE, edgecolor=self.BLUE))
            ax.text(38, 5, "Task", fontsize=8, va='center')
            ax.add_patch(Circle((55, 5), 1.5, facecolor=self.ORANGE, edgecolor=self.ORANGE))
            ax.text(58, 5, "End", fontsize=8, va='center')

            plt.tight_layout()
            buf = io.BytesIO()
            fig.savefig(buf, format='png', dpi=self.dpi, bbox_inches='tight',
                        facecolor=self.WHITE, edgecolor='none')
            buf.seek(0)
            plt.close(fig)
            return buf.getvalue()

        except Exception as e:
            logger.error(f"Integration flow diagram error: {e}")
            raise


# ──────────────────────────────────────────────────────────────────────────────
# Module-level helper: resolve {{...}} / ${...} in document table rows
# ──────────────────────────────────────────────────────────────────────────────

def resolve_document_key_value_rows(
    rows: Optional[List[List[str]]],
    parser: Any,
    iflow_name: str,
    parameter_overrides: Optional[Dict[str, Any]] = None,
) -> List[List[str]]:
    """Resolve runtime placeholders in document table value cells."""
    if not rows:
        return []
    from src.iflow_parser import (
        format_property_value_for_display,
        should_display_property,
    )

    gen = BPMNDiagramGenerator(iflow_name)
    gen._load_runtime_parameters(parser)
    gen.merge_runtime_parameters(parameter_overrides or {})

    work: List[List[str]] = []
    for row in rows:
        if not row:
            continue
        k = str(row[0] or "")
        v = str(row[1] if len(row) > 1 else "")
        work.append([k, gen._resolve_runtime_placeholders(v)])

    prop_map: Dict[str, str] = {}
    for k, v in work:
        nk = BPMNDiagramGenerator._normalize_lookup_key(k)
        if nk:
            prop_map[nk] = v

    tail_placeholder = re.compile(r"\$\{[^}]+\}|\{\{[^}]+\}\}")
    out: List[List[str]] = []
    for k, v in work:
        if not should_display_property(k, v):
            continue
        nk = BPMNDiagramGenerator._normalize_lookup_key(k)
        if nk in ("operation", "operationname") or nk.endswith("operationname"):
            v = gen._resolve_operation_display_value(prop_map, v)
        v = tail_placeholder.sub("", str(v)).strip()
        v = format_property_value_for_display(k, v)
        if not str(v).strip():
            continue
        out.append([k, v])
    return out


# ──────────────────────────────────────────────────────────────────────────────
# Public API: generate_diagram_bytes
# ──────────────────────────────────────────────────────────────────────────────

def generate_diagram_bytes(
    parser,
    diagram_type: str = "integration_flow",
    *,
    parameters: Optional[Dict[str, Any]] = None,
) -> Optional[bytes]:
    """
    Generate a diagram and return PNG bytes ready for embedding in documents.

    Args:
        parser:       IFlowParser instance with get_root(), iflow_name, etc.
        diagram_type: One of:
                        'integration_flow'  – full BPMN-DI integration canvas
                        'sender_adapter'    – sender configuration card
                        'receiver_adapter'  – receiver configuration card
        parameters:   Optional dict of runtime values to resolve {{...}} / ${...}
                      placeholders (merged with parameters.prop files on disk).

    Returns:
        PNG image bytes or None on failure.
    """
    try:
        generator = BPMNDiagramGenerator(parser.iflow_name)

        if diagram_type == "integration_flow":
            bpmn_diagram = generator.generate_integration_flow_diagram_from_bpmndi(
                parser,
                include_adapter_panels=False,
                parameter_overrides=parameters,
            )
            if bpmn_diagram:
                return bpmn_diagram
            logger.warning("Falling back to legacy integration flow layout")
            processes      = parser.get_integration_processes()
            sequence_flows = parser.extract_sequence_flows_with_names()
            return generator.generate_integration_flow_diagram(processes, sequence_flows)

        if diagram_type in ("sender_adapter", "sender"):
            generator._load_runtime_parameters(parser)
            generator.merge_runtime_parameters(parameters or {})
            return generator.generate_adapter_panel_diagram(
                parser.extract_sender_properties(), "Sender",
            )

        if diagram_type in ("receiver_adapter", "receiver"):
            generator._load_runtime_parameters(parser)
            generator.merge_runtime_parameters(parameters or {})
            return generator.generate_adapter_panel_diagram(
                parser.extract_receiver_properties(), "Receiver",
            )

        logger.warning(f"Unknown diagram type: {diagram_type}")
        return None

    except Exception as e:
        logger.error(f"Error generating {diagram_type} diagram: {e}")
        return None


# ──────────────────────────────────────────────────────────────────────────────
# Internal: pixel-crop a region from a rendered integration diagram PNG
# ──────────────────────────────────────────────────────────────────────────────

def _crop_integration_diagram_region_bytes(
    integration_diagram_bytes: bytes,
    shapes: Dict[str, Dict[str, float]],
    edges: Dict[str, List[Tuple[float, float]]],
    sub_bounds: Dict[str, float],
    *,
    left_panel_gutter: float = 0.0,
    right_panel_gutter: float = 0.0,
    margin_scale: float = 1.0,
) -> Optional[bytes]:
    """Map BPMN-DI bounds into a pixel crop of an integration diagram PNG."""
    if not integration_diagram_bytes or not shapes or not sub_bounds:
        return None

    try:
        all_x: List[float] = []
        all_y: List[float] = []
        for b in shapes.values():
            all_x.extend([b['x'], b['x'] + b['w']])
            all_y.extend([b['y'], b['y'] + b['h']])
        for pts in edges.values():
            all_x.extend(p[0] for p in pts)
            all_y.extend(p[1] for p in pts)

        if not all_x or not all_y:
            return None

        min_x, max_x = min(all_x), max(all_x)
        min_y, max_y = min(all_y), max(all_y)
        diagram_w    = max(max_x - min_x, 1.0)
        diagram_h    = max(max_y - min_y, 1.0)
        pad          = max(20.0, min(32.0, max(diagram_w, diagram_h) * 0.03))

        canvas_left   = min_x - pad - left_panel_gutter
        canvas_right  = max_x + pad + right_panel_gutter
        canvas_top    = min_y - pad
        canvas_bottom = max_y + pad

        margin_x = max(24.0, sub_bounds["w"] * 0.11) * float(margin_scale or 1.0)
        margin_y = max(22.0, sub_bounds["h"] * 0.18) * float(margin_scale or 1.0)

        x_left   = max(canvas_left,  sub_bounds['x'] - margin_x)
        x_right  = min(canvas_right, sub_bounds['x'] + sub_bounds['w'] + margin_x)
        y_top    = max(canvas_top,   sub_bounds['y'] - margin_y)
        y_bottom = min(canvas_bottom,sub_bounds['y'] + sub_bounds['h'] + margin_y)

        if x_right <= x_left or y_bottom <= y_top:
            return None

        image = plt.imread(io.BytesIO(integration_diagram_bytes), format='png')
        if image is None or len(getattr(image, 'shape', ())) < 2:
            return None

        img_h, img_w = int(image.shape[0]), int(image.shape[1])
        if img_h <= 0 or img_w <= 0:
            return None

        span_x = max(canvas_right - canvas_left, 1.0)
        span_y = max(canvas_bottom - canvas_top,  1.0)

        px_left   = int((x_left  - canvas_left) / span_x * img_w)
        px_right  = int((x_right - canvas_left) / span_x * img_w)
        py_top_a  = int((y_top    - canvas_top) / span_y * img_h)
        py_bot_a  = int((y_bottom - canvas_top) / span_y * img_h)
        py_top_b  = int((canvas_bottom - y_bottom) / span_y * img_h)
        py_bot_b  = int((canvas_bottom - y_top)    / span_y * img_h)

        def _clamp(v: int, lo: int, hi: int) -> int:
            return max(lo, min(v, hi))

        px_left  = _clamp(px_left,  0, img_w - 1)
        px_right = _clamp(px_right, 1, img_w)
        if px_right <= px_left:
            return None

        def _crop(y0: int, y1: int):
            y0 = _clamp(y0, 0, img_h - 1)
            y1 = _clamp(y1, 1, img_h)
            return image[y0:y1, px_left:px_right] if y1 > y0 else None

        def _coverage(crop) -> float:
            if crop is None or crop.size == 0:
                return 0.0
            rgb = crop[..., :3]
            mask = (rgb < 247).any(axis=2) if str(rgb.dtype).startswith('uint') \
                   else (rgb < 0.97).any(axis=2)
            return float(mask.mean())

        crop_a   = _crop(py_top_a, py_bot_a)
        crop_b   = _crop(py_top_b, py_bot_b)
        selected = crop_a if _coverage(crop_a) >= _coverage(crop_b) else crop_b
        if selected is None or int(selected.shape[0]) < 20 or int(selected.shape[1]) < 20:
            return None

        buf = io.BytesIO()
        plt.imsave(buf, selected, format='png')
        buf.seek(0)
        return buf.getvalue()

    except Exception as exc:
        logger.debug(f"Failed to crop integration diagram region: {exc}")
        return None


# ──────────────────────────────────────────────────────────────────────────────
# Public API: Exception Subprocess diagrams
# ──────────────────────────────────────────────────────────────────────────────

def _unique_exception_subprocess_titles(
    parser,
    subs: List[Any],
) -> List[str]:
    """Assign display titles; suffix duplicates with subprocess id."""
    titles: List[str] = []
    counts: Dict[str, int] = {}
    for sub in subs:
        base = parser.exception_subprocess_display_title(sub)
        counts[base] = counts.get(base, 0) + 1
        titles.append(base)
    if max(counts.values(), default=0) <= 1:
        return titles
    out: List[str] = []
    seen: Dict[str, int] = {}
    for sub, base in zip(subs, titles):
        if counts.get(base, 0) <= 1:
            out.append(base)
            continue
        seen[base] = seen.get(base, 0) + 1
        sub_id = (sub.attrib.get("id") or "").strip()
        suffix = sub_id or str(seen[base])
        out.append(f"{base} — {suffix}")
    return out


def _crop_exception_subprocess_from_integration(
    parser,
    sub_el: Any,
    integration_diagram_bytes: bytes,
    parameter_overrides: Optional[Dict[str, Any]] = None,
) -> Optional[bytes]:
    """Crop one exception subprocess region from the main integration diagram PNG."""
    if not integration_diagram_bytes:
        return None
    try:
        generator = BPMNDiagramGenerator(parser.iflow_name)
        prepared = generator._prepare_integration_diagram_geometry(parser, parameter_overrides)
        if not prepared:
            return None

        _root, element_meta, participants, shapes, edges, _flow_meta = prepared
        sid = sub_el.attrib.get("id") or ""
        bounds: Optional[Dict[str, float]] = None

        if sid and sid in shapes:
            bounds = shapes[sid]
        else:
            candidate: Optional[Dict[str, Any]] = None
            for eid, b in shapes.items():
                if eid in participants:
                    continue
                etype = str(element_meta.get(eid, {}).get("type", "")).lower()
                if "subprocess" not in etype:
                    continue
                name = str(element_meta.get(eid, {}).get("name", "")).strip()
                sub_name = (sub_el.attrib.get("name") or "").strip()
                if sub_name and name != sub_name:
                    continue
                priority = 2 if re.search(r"exception|error", name, re.IGNORECASE) else 1
                area = float(b.get("w", 0.0)) * float(b.get("h", 0.0))
                sk = (priority, area)
                if candidate is None or sk > candidate["sort_key"]:
                    candidate = {"bounds": b, "sort_key": sk}
            if candidate is not None:
                bounds = candidate["bounds"]

        if bounds is None:
            return None

        return _crop_integration_diagram_region_bytes(
            integration_diagram_bytes,
            shapes,
            edges,
            bounds,
            left_panel_gutter=0.0,
            right_panel_gutter=0.0,
            margin_scale=1.35,
        )
    except Exception as exc:
        logger.debug("Exception subprocess crop failed for %s: %s", sid, exc)
        return None


def extract_exception_subdiagrams_bytes(
    parser,
    integration_diagram_bytes: bytes,
    parameter_overrides: Optional[Dict[str, Any]] = None,
) -> List[Tuple[str, bytes]]:
    """Crop each exception subprocess from the integration diagram (fallback)."""
    results: List[Tuple[str, bytes]] = []
    subs = parser.find_exception_subprocess_elements()
    if not subs or not integration_diagram_bytes:
        return results

    titles = _unique_exception_subprocess_titles(parser, subs)
    for sub, title in zip(subs, titles):
        cropped = _crop_exception_subprocess_from_integration(
            parser, sub, integration_diagram_bytes, parameter_overrides,
        )
        if cropped:
            results.append((title, cropped))
    return results


def extract_exception_subdiagram_bytes(
    parser,
    integration_diagram_bytes: bytes,
    parameter_overrides: Optional[Dict[str, Any]] = None,
) -> Optional[bytes]:
    """Crop the first exception subprocess from an integration diagram (legacy API)."""
    diagrams = extract_exception_subdiagrams_bytes(
        parser, integration_diagram_bytes, parameter_overrides,
    )
    return diagrams[0][1] if diagrams else None


def generate_exception_subprocess_diagrams(
    parser,
    parameter_overrides: Optional[Dict[str, Any]] = None,
    integration_diagram_bytes: Optional[bytes] = None,
) -> List[Tuple[str, bytes]]:
    """
    Render one diagram per exception/error subprocess in the iFlow.

    Uses standalone BPMN layout when sequence flows exist; otherwise crops from
    the integration diagram when available.
    """
    results: List[Tuple[str, bytes]] = []
    try:
        subs = parser.find_exception_subprocess_elements()
        if not subs:
            return results

        titles = _unique_exception_subprocess_titles(parser, subs)
        generator = BPMNDiagramGenerator(parser.iflow_name)

        for sub, title in zip(subs, titles):
            img: Optional[bytes] = None
            flows = parser.extract_sequence_flows_for_scope(sub)
            if flows:
                activity_types = parser.collect_activity_types_for_scope(sub)
                img = generator.generate_local_process_diagram(
                    flows,
                    activity_types=activity_types,
                    container_title=title,
                )
            if not img and integration_diagram_bytes:
                img = _crop_exception_subprocess_from_integration(
                    parser,
                    sub,
                    integration_diagram_bytes,
                    parameter_overrides,
                )
            if img:
                results.append((title, img))

    except Exception as exc:
        logger.debug("Exception subprocess diagram generation failed: %s", exc)
    return results


def generate_exception_subprocess_diagram_bytes(
    parser,
    parameter_overrides: Optional[Dict[str, Any]] = None,
) -> Optional[bytes]:
    """Legacy: first exception subprocess diagram only."""
    diagrams = generate_exception_subprocess_diagrams(parser, parameter_overrides)
    return diagrams[0][1] if diagrams else None


# ──────────────────────────────────────────────────────────────────────────────
# Public API: Local Integration Process diagram
# ──────────────────────────────────────────────────────────────────────────────

def generate_local_integration_diagram_bytes(
    parser,
    _parameter_overrides: Optional[Dict[str, Any]] = None,
) -> Optional[bytes]:
    """
    Render a BPMN-compliant diagram for the local integration process.
    
    Preserves subprocess hierarchy and exception subprocess structure.
    Exception subprocesses render as separate bordered boxes within the pool.
    """
    try:
        scope = None
        omit_set = None
        container_title = None

        local_proc = parser.get_local_integration_process_element()
        if local_proc is None:
            # No dedicated local pool/subprocess — do not fall back to main integration
            # process (that belongs in section 5.1, not 5.2).
            return None

        scope = local_proc
        container_title = local_proc.attrib.get("name") or parser.iflow_name
        omit_set = None

        if scope is None:
            return None

        process_id = str(scope.attrib.get("id", "")).strip()
        generator = BPMNDiagramGenerator(parser.iflow_name)
        if process_id:
            bpmn_diagram = generator.generate_integration_flow_diagram_from_bpmndi(
                parser,
                process_id=process_id,
                include_adapter_panels=False,
                parameter_overrides=_parameter_overrides,
            )
            if bpmn_diagram:
                return bpmn_diagram

        # Fallback: scoped sequence-flow layout with pool container and legend
        flows = parser.extract_sequence_flows_for_scope(
            scope,
            omit_if_both_endpoints_in=omit_set,
        )
        if not flows:
            return None

        activity_types = parser.collect_activity_types_for_scope(scope)
        return generator.generate_local_process_diagram(
            flows,
            activity_types=activity_types,
            container_title=container_title,
        )

    except Exception as exc:
        logger.debug("Local integration standalone diagram failed: %s", exc)
        return None


# ──────────────────────────────────────────────────────────────────────────────
# Batch helper: generate & save all diagrams to disk
# ──────────────────────────────────────────────────────────────────────────────

def generate_iflow_diagrams(
    parser,
    output_dir: Optional[Path] = None,
) -> Dict[str, Path]:
    """
    Generate all standard diagrams and save to files.

    Args:
        parser:     IFlowParser instance.
        output_dir: Output directory (default: ``./output``).

    Returns:
        Dict mapping diagram-type key → saved file Path.
    """
    if output_dir is None:
        output_dir = Path("output")
    output_dir = Path(output_dir)
    output_dir.mkdir(exist_ok=True)

    results: Dict[str, Path] = {}
    safe_name = "".join(c for c in parser.iflow_name if c.isalnum() or c in "._- ")

    integration_bytes: Optional[bytes] = None
    for dtype in ['integration_flow']:
        try:
            img_bytes = generate_diagram_bytes(parser, dtype)
            if img_bytes:
                integration_bytes = img_bytes
                path = output_dir / f"{safe_name}_{dtype}.png"
                path.write_bytes(img_bytes)
                results[dtype] = path
                logger.info(f"Generated {dtype} diagram: {path}")
        except Exception as e:
            logger.error(f"Failed to generate {dtype} diagram: {e}")

    for idx, (title, img_bytes) in enumerate(
        generate_exception_subprocess_diagrams(
            parser,
            integration_diagram_bytes=integration_bytes,
        ),
        1,
    ):
        try:
            slug = "".join(c if c.isalnum() else "_" for c in title).strip("_")[:60]
            path = output_dir / f"{safe_name}_exception_subprocess_{idx}_{slug}.png"
            path.write_bytes(img_bytes)
            results[f"exception_subprocess_{idx}"] = path
            logger.info(f"Generated exception subprocess diagram: {path}")
        except Exception as e:
            logger.error(f"Failed to save exception subprocess diagram: {e}")

    return results