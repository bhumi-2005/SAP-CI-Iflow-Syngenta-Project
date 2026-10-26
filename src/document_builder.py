"""
Document Builder - Enterprise-Grade SAP CI Technical Specification Generator.

Features:
- Professional enterprise document formatting
- BPMN-style diagram integration
- Colored tables with proper spacing
- Clean cover page
- Table of contents
- Proper headers and footers
- Professional typography
- Production-ready output

CHANGES (v2 — required refinements):
  Section 2  : Overview heading leads directly to 2.1 Executive Summary (no duplicate paragraph)
  Section 3.4: Technical Dependencies always rendered (no longer conditional on AI returning text)
  Section 4  : Message Flow summary always a plain paragraph, never converted to bullet steps
  Section 5  : startEvent / endEvent rows removed (fixed in iflow_parser.py)
  Section 5.2: Local diagram is a standalone BPMN-style render of the resolved local /
              SAP event scope (not a crop of the main integration image).
  Section 5.7: Groovy script blurbs use AI 1-liner first; fallback is a real technical sentence
"""

from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple
from datetime import datetime
import sys
import logging
import io
import re

from docx import Document
from docx.shared import Inches, Pt, RGBColor, Cm, Twips
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ROW_HEIGHT_RULE
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn, nsmap
from docx.oxml import OxmlElement

sys.path.insert(0, str(Path(__file__).parent.parent))
from config.settings import (
    OUTPUT_DIR,
    DOC_AUTHOR,
    DOC_VERSION,
    ENABLE_BATCH_MODE,
    TECH_SPEC_SCOPE_MODE,
)

logger = logging.getLogger(__name__)

W15_WORDML_NS = "http://schemas.microsoft.com/office/word/2012/wordml"


class DocumentBuilderError(Exception):
    """Custom exception for document building errors."""
    pass


class EnterpriseDocumentBuilder:
    """Creates enterprise-grade Word documents for SAP CI technical specs."""

    # Professional color palette
    PRIMARY_BLUE = RGBColor(0, 82, 147)
    SECONDARY_BLUE = RGBColor(0, 120, 180)
    DARK_TEXT = RGBColor(33, 37, 41)
    MUTED_TEXT = RGBColor(108, 117, 125)
    TABLE_HEADER_BG = "005293"
    TABLE_ALT_ROW = "F5F8FA"

    def __init__(self, iflow_name: str, output_dir: Optional[Path] = None):
        self.iflow_name = iflow_name
        self.output_dir = output_dir or OUTPUT_DIR
        self.output_dir.mkdir(exist_ok=True)
        self.doc = Document()
        self._bookmark_id_counter = 1
        self._ensure_wordml_namespaces()
        self._setup_page()
        self._set_modern_compatibility_mode()
        self._setup_header_footer()

    def _ensure_wordml_namespaces(self):
        """Ensure helper namespace map supports w15 element creation."""
        nsmap.setdefault('w15', W15_WORDML_NS)

    def _setup_page(self):
        """Configure page layout."""
        section = self.doc.sections[0]
        section.page_width = Inches(8.5)
        section.page_height = Inches(11)
        section.top_margin = Inches(1)
        section.bottom_margin = Inches(1)
        section.left_margin = Inches(1.25)
        section.right_margin = Inches(1)

    def _set_modern_compatibility_mode(self):
        """Set Word compatibility mode to modern format."""
        settings = self.doc.settings.element
        compat = settings.find(qn('w:compat'))
        if compat is None:
            compat = OxmlElement('w:compat')
            settings.append(compat)

        for child in list(compat):
            if child.tag == qn('w:compatSetting') and child.get(qn('w:name')) == 'compatibilityMode':
                compat.remove(child)

        compat_setting = OxmlElement('w:compatSetting')
        compat_setting.set(qn('w:name'), 'compatibilityMode')
        compat_setting.set(qn('w:uri'), 'http://schemas.microsoft.com/office/word')
        compat_setting.set(qn('w:val'), '16')
        compat.append(compat_setting)

    def _append_field(self, paragraph, instruction: str, default_text: str = ""):
        """Append a Word field code to a paragraph."""
        run = paragraph.add_run()
        fld_char_begin = OxmlElement('w:fldChar')
        fld_char_begin.set(qn('w:fldCharType'), 'begin')

        instr_text = OxmlElement('w:instrText')
        instr_text.set(qn('xml:space'), 'preserve')
        instr_text.text = instruction

        fld_char_sep = OxmlElement('w:fldChar')
        fld_char_sep.set(qn('w:fldCharType'), 'separate')

        fld_char_end = OxmlElement('w:fldChar')
        fld_char_end.set(qn('w:fldCharType'), 'end')

        run._r.append(fld_char_begin)
        run._r.append(instr_text)
        run._r.append(fld_char_sep)
        if default_text:
            run._r.append(OxmlElement('w:t'))
            run._r[-1].text = default_text
        run._r.append(fld_char_end)

    def _setup_header_footer(self):
        """Add a professional header and page numbers."""
        section = self.doc.sections[0]

        header = section.header
        header_para = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
        header_para.text = f"{self.iflow_name} - Technical Specification"
        header_para.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        for run in header_para.runs:
            run.font.name = 'Calibri'
            run.font.size = Pt(9)
            run.font.color.rgb = self.MUTED_TEXT

        footer = section.footer
        footer_para = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
        footer_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        footer_para.add_run("Page ")
        self._append_field(footer_para, "PAGE")
        footer_para.add_run(" of ")
        self._append_field(footer_para, "NUMPAGES")

        for run in footer_para.runs:
            run.font.name = 'Calibri'
            run.font.size = Pt(9)
            run.font.color.rgb = self.MUTED_TEXT

    def _enable_auto_field_updates(self):
        """Ask Word to update fields on open."""
        settings = self.doc.settings.element
        update_fields = settings.find(qn('w:updateFields'))
        if update_fields is None:
            update_fields = OxmlElement('w:updateFields')
            settings.append(update_fields)
        update_fields.set(qn('w:val'), 'true')

    def _set_cell_shading(self, cell, color_hex: str):
        """Set background color for a table cell."""
        shading = OxmlElement('w:shd')
        shading.set(qn('w:fill'), color_hex)
        cell._tc.get_or_add_tcPr().append(shading)

    def _set_repeat_table_header(self, row):
        """Repeat table header row when a table spans multiple pages."""
        tr_pr = row._tr.get_or_add_trPr()
        tbl_header = OxmlElement('w:tblHeader')
        tbl_header.set(qn('w:val'), 'true')
        tr_pr.append(tbl_header)

    def _set_row_cant_split(self, row):
        """Prevent a table row from being split across pages."""
        tr_pr = row._tr.get_or_add_trPr()
        cant_split = OxmlElement('w:cantSplit')
        tr_pr.append(cant_split)

    @staticmethod
    def _strip_markdown_inline(text: str) -> str:
        """Remove simple markdown formatting artifacts from generated prose."""
        if text is None:
            return ""

        cleaned = str(text)

        # [label](url) -> label
        cleaned = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'\1', cleaned)
        # **bold** / __bold__ -> bold
        cleaned = re.sub(r'\*\*(.*?)\*\*', r'\1', cleaned)
        cleaned = re.sub(r'__(.*?)__', r'\1', cleaned)
        # *italic* / _italic_ -> italic (only around words)
        cleaned = re.sub(r'(?<!\*)\*(?!\*)([^*]+?)(?<!\*)\*(?!\*)', r'\1', cleaned)
        # inline code
        cleaned = cleaned.replace('`', '')

        return cleaned.strip()

    def add_cover_page(self):
        """Add professional cover page."""
        for _ in range(4):
            self.doc.add_paragraph()

        p = self.doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run("SAP Integration Suite")
        run.font.size = Pt(32)
        run.font.bold = True
        run.font.name = 'Calibri Light'
        run.font.color.rgb = self.PRIMARY_BLUE

        p = self.doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run("Cloud Integration")
        run.font.size = Pt(24)
        run.font.name = 'Calibri Light'
        run.font.color.rgb = self.SECONDARY_BLUE

        for _ in range(2):
            self.doc.add_paragraph()

        p = self.doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run("Technical Specification Document")
        run.font.size = Pt(18)
        run.font.name = 'Calibri'
        run.font.italic = True
        run.font.color.rgb = self.MUTED_TEXT

        for _ in range(2):
            self.doc.add_paragraph()

        p = self.doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(self.iflow_name)
        run.font.size = Pt(16)
        run.font.bold = True
        run.font.name = 'Calibri'
        run.font.color.rgb = self.DARK_TEXT

        for _ in range(8):
            self.doc.add_paragraph()

        table = self.doc.add_table(rows=4, cols=2)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER

        meta = [
            ("Version:", DOC_VERSION),
            ("Author:", DOC_AUTHOR),
            ("Date:", datetime.today().strftime("%B %d, %Y")),
            ("Status:", "Draft"),
        ]

        for i, (key, val) in enumerate(meta):
            table.rows[i].cells[0].text = key
            table.rows[i].cells[1].text = val
            for para in table.rows[i].cells[0].paragraphs:
                para.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                for r in para.runs:
                    r.bold = True
                    r.font.color.rgb = self.MUTED_TEXT

        self.doc.add_page_break()

    def add_toc_placeholder(self, entries: Optional[List[str]] = None):
        """Add a static table of contents without Word TOC field prompts."""
        h = self.doc.add_heading("Table of Contents", level=1)
        for run in h.runs:
            run.font.color.rgb = self.PRIMARY_BLUE

        toc_entries = entries or []
        if not toc_entries:
            self.add_paragraph("Sections will be listed in the document body.")
            self.doc.add_page_break()
            return

        for raw_entry in toc_entries:
            entry = self._strip_markdown_inline(raw_entry)
            if not entry:
                continue

            level_match = re.match(r"^(\d+)\.(\d+)\b", entry)
            indent_level = 1 if level_match else 0

            para = self.doc.add_paragraph(entry)
            para.paragraph_format.left_indent = Inches(0.28 * indent_level)
            para.paragraph_format.space_after = Pt(4)
            for run in para.runs:
                run.font.name = 'Calibri'
                run.font.size = Pt(11)
                run.font.color.rgb = self.DARK_TEXT

        self.doc.add_page_break()

    def _set_paragraph_outline_level(self, paragraph, level: int):
        """Ensure heading outline level is explicit."""
        p_pr = paragraph._p.get_or_add_pPr()
        outline = p_pr.find(qn('w:outlineLvl'))
        if outline is None:
            outline = OxmlElement('w:outlineLvl')
            p_pr.append(outline)
        outline.set(qn('w:val'), str(max(0, min(8, level - 1))))

    def _set_paragraph_collapsed(self, paragraph, collapsed: bool = True):
        """Mark a heading paragraph as collapsed by default."""
        p_pr = paragraph._p.get_or_add_pPr()

        for tag in ('w:collapsed', 'w14:collapsed', 'w15:collapsed'):
            node = p_pr.find(qn(tag))
            if node is not None:
                p_pr.remove(node)

        if not collapsed:
            return

        legacy = OxmlElement('w:collapsed')
        legacy.set(qn('w:val'), '1')
        p_pr.append(legacy)

        modern = OxmlElement('w15:collapsed')
        p_pr.append(modern)

    def add_heading(self, text: str, level: int = 1, collapsed: bool = False):
        """Add heading with styling."""
        normalized_level = min(level, 4)
        h = self.doc.add_heading(text, level=normalized_level)
        self._set_paragraph_outline_level(h, normalized_level)
        h.paragraph_format.keep_with_next = True
        h.paragraph_format.keep_together = True
        for run in h.runs:
            run.font.name = 'Calibri Light'
            if level == 1:
                run.font.size = Pt(18)
                run.font.color.rgb = self.PRIMARY_BLUE
            elif level == 2:
                run.font.size = Pt(14)
                run.font.color.rgb = self.SECONDARY_BLUE
            else:
                run.font.size = Pt(12)
                run.font.color.rgb = self.DARK_TEXT

        if collapsed:
            self._set_paragraph_collapsed(h, True)

        return h

    def add_paragraph(self, text: str, bold: bool = False, italic: bool = False):
        """Add paragraph."""
        p = self.doc.add_paragraph()
        run = p.add_run(self._strip_markdown_inline(text))
        run.bold = bold
        run.italic = italic
        run.font.name = 'Calibri'
        run.font.size = Pt(11)
        run.font.color.rgb = self.DARK_TEXT
        p.paragraph_format.space_after = Pt(8)
        p.paragraph_format.line_spacing = 1.15
        return p

    def _next_bookmark_id(self) -> int:
        """Return the next unique Word bookmark id."""
        next_id = self._bookmark_id_counter
        self._bookmark_id_counter += 1
        return next_id

    def add_bookmark(self, paragraph, bookmark_name: str):
        """Attach a Word bookmark to the provided paragraph."""
        name = str(bookmark_name or "").strip()
        if not name:
            name = f"bookmark_{self._next_bookmark_id()}"

        bookmark_id = str(self._next_bookmark_id())

        bookmark_start = OxmlElement('w:bookmarkStart')
        bookmark_start.set(qn('w:id'), bookmark_id)
        bookmark_start.set(qn('w:name'), name)

        bookmark_end = OxmlElement('w:bookmarkEnd')
        bookmark_end.set(qn('w:id'), bookmark_id)

        paragraph._p.insert(0, bookmark_start)
        paragraph._p.append(bookmark_end)
        return name

    def add_internal_hyperlink(self, paragraph, text: str, anchor: str):
        """Add an internal clickable hyperlink to a bookmark anchor."""
        hyperlink = OxmlElement('w:hyperlink')
        hyperlink.set(qn('w:anchor'), str(anchor))
        hyperlink.set(qn('w:history'), '1')

        run = OxmlElement('w:r')
        run_pr = OxmlElement('w:rPr')

        run_style = OxmlElement('w:rStyle')
        run_style.set(qn('w:val'), 'Hyperlink')
        run_pr.append(run_style)

        color = OxmlElement('w:color')
        color.set(qn('w:val'), '0563C1')
        run_pr.append(color)

        underline = OxmlElement('w:u')
        underline.set(qn('w:val'), 'single')
        run_pr.append(underline)

        run.append(run_pr)

        text_node = OxmlElement('w:t')
        text_node.text = self._strip_markdown_inline(text)
        run.append(text_node)

        hyperlink.append(run)
        paragraph._p.append(hyperlink)
        return paragraph

    def add_internal_link_paragraph(self, text: str, anchor: str):
        """Add a paragraph that links to another place in the same document."""
        p = self.doc.add_paragraph()
        self.add_internal_hyperlink(p, text, anchor)
        p.paragraph_format.space_after = Pt(8)
        p.paragraph_format.line_spacing = 1.15
        return p

    def add_bullet_list(self, items: List[str]):
        """Add bullet list."""
        for item in items:
            p = self.doc.add_paragraph(self._strip_markdown_inline(item), style='List Bullet')
            for run in p.runs:
                run.font.name = 'Calibri'
                run.font.size = Pt(11)

    def add_numbered_list(self, items: List[str]):
        """Add numbered list."""
        for item in items:
            text = self._strip_markdown_inline(str(item).strip())
            if not text:
                continue
            p = self.doc.add_paragraph(text, style='List Number')
            for run in p.runs:
                run.font.name = 'Calibri'
                run.font.size = Pt(11)

    def add_numbered_steps_from_text(self, text: str) -> bool:
        """Split text like '1. ... 2. ...' into a real numbered list."""
        compact = re.sub(r"\s+", " ", self._strip_markdown_inline(str(text))).strip()
        if not compact:
            return False

        matches = re.findall(r'(?:^|\s)(\d{1,2})[\.)]\s+(.*?)(?=(?:\s+\d{1,2}[\.)]\s+)|$)', compact)
        if len(matches) < 2:
            return False

        items = [m[1].strip() for m in matches if m[1].strip()]
        if len(items) < 2:
            return False

        self.add_numbered_list(items)
        return True

    def add_table(self, headers: List[str], rows: List[List[str]], caption: Optional[str] = None):
        """Add professional table with header styling."""
        if not headers:
            return

        num_cols = len(headers)
        normalized_rows: List[List[str]] = []
        for row_data in rows:
            if row_data is None:
                continue
            cells = [str(cell).strip() if cell is not None else "" for cell in row_data]
            if len(cells) < num_cols:
                cells.extend([""] * (num_cols - len(cells)))
            elif len(cells) > num_cols:
                cells = cells[:num_cols]

            if any(cells):
                normalized_rows.append(cells)

        if not normalized_rows:
            if caption:
                p = self.add_paragraph(f"Table: {caption}", bold=True)
                p.paragraph_format.space_after = Pt(4)
            self.add_paragraph("No data available.", italic=True)
            return

        if caption:
            p = self.add_paragraph(f"Table: {caption}", bold=True)
            p.paragraph_format.space_after = Pt(4)

        table = self.doc.add_table(rows=1, cols=num_cols)
        table.style = 'Table Grid'
        table.alignment = WD_TABLE_ALIGNMENT.LEFT
        table.autofit = False

        width_map = {
            2: [Cm(5.5), Cm(10.2)],
            3: [Cm(4.0), Cm(5.0), Cm(6.7)],
            4: [Cm(3.2), Cm(4.0), Cm(4.0), Cm(4.5)],
        }
        column_widths = width_map.get(num_cols)
        if column_widths:
            for idx, width in enumerate(column_widths):
                table.columns[idx].width = width

        # Header row
        hdr_row = table.rows[0]
        self._set_repeat_table_header(hdr_row)
        self._set_row_cant_split(hdr_row)
        for i, hdr_text in enumerate(headers):
            cell = hdr_row.cells[i]
            cell.text = hdr_text
            if column_widths:
                cell.width = column_widths[i]
            self._set_cell_shading(cell, self.TABLE_HEADER_BG)
            for para in cell.paragraphs:
                para.paragraph_format.keep_with_next = True
                for run in para.runs:
                    run.bold = True
                    run.font.color.rgb = RGBColor(255, 255, 255)
                    run.font.size = Pt(10)
                    run.font.name = 'Calibri'

        # Data rows
        for row_idx, row_data in enumerate(normalized_rows):
            row = table.add_row()
            self._set_row_cant_split(row)
            for i, cell_text in enumerate(row_data):
                if i < num_cols:
                    cell = row.cells[i]
                    cell.text = self._strip_markdown_inline(str(cell_text)) if cell_text else ""
                    if column_widths:
                        cell.width = column_widths[i]
                    if row_idx % 2 == 1:
                        self._set_cell_shading(cell, self.TABLE_ALT_ROW)
                    for para in cell.paragraphs:
                        for run in para.runs:
                            run.font.size = Pt(10)
                            run.font.name = 'Calibri'

        self.doc.add_paragraph()

    def add_code_block(self, code: str, language: str = "", max_lines: Optional[int] = 40):
        """Add code block."""
        if language:
            p = self.add_paragraph(f"[{language}]", italic=True)
            p.paragraph_format.space_after = Pt(2)

        lines = code.strip().split('\n')
        if max_lines is not None and max_lines > 0 and len(lines) > max_lines:
            code = '\n'.join(lines[:max_lines]) + f"\n\n... [{len(lines) - max_lines} more lines]"

        p = self.doc.add_paragraph()
        run = p.add_run(code)
        run.font.name = 'Consolas'
        run.font.size = Pt(9)
        p.paragraph_format.left_indent = Inches(0.25)

    def add_image(self, image_bytes: bytes, width: float = 6.0, caption: Optional[str] = None):
        """Add image from bytes."""
        try:
            img_stream = io.BytesIO(image_bytes)
            p = self.doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = p.add_run()
            run.add_picture(img_stream, width=Inches(width))

            if caption:
                from src.spec_content import normalize_figure_caption

                cap = self.doc.add_paragraph()
                cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run = cap.add_run(f"Figure: {normalize_figure_caption(caption)}")
                run.font.size = Pt(10)
                run.font.italic = True
                run.font.color.rgb = self.MUTED_TEXT

            self.doc.add_paragraph()
        except Exception as e:
            logger.error(f"Failed to add image: {e}")
            self.add_paragraph(f"[Image could not be loaded: {caption}]", italic=True)

    def add_page_break(self):
        """Add page break."""
        self.doc.add_page_break()

    def save(self, filename: Optional[str] = None) -> Path:
        """Save document."""
        # if filename is None:
        #     safe_name = "".join(c for c in self.iflow_name if c.isalnum() or c in "._- ")
        #     filename = f"{safe_name}_TechSpec.docx"
        if filename is None:
            safe_name = "".join(c for c in self.iflow_name if c.isalnum() or c in "._- ")
            timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            filename = f"{safe_name}_TechSpec_{timestamp}.docx"

        output_path = self.output_dir / filename
        self.doc.save(str(output_path))
        logger.info(f"Document saved: {output_path}")
        return output_path


# ============================================================================
# HELPER UTILITIES (module-level, shared across build function)
# ============================================================================

def _polish_prose(text: str) -> str:
    """
    Replace known low-quality autogenerated phrases with enterprise SAP CI wording.

    Does not alter technical tokens, tables, diagrams, or script bodies — only prose strings.
    """
    if not text:
        return ""
    s = str(text)
    replacements = (
        (
            "Configured mapping activity in SAP CI integration flow.",
            "SAP CI applies the referenced XSLT or message-mapping definition to reshape the payload for the next hop in the integration chain.",
        ),
        (
            "Processes the message as part of the integration flow.",
            "Participates in the SAP CI orchestration to advance the payload toward the next BPMN checkpoint.",
        ),
        (
            "Current scenario details are not explicitly configured in the iFlow.",
            "The as-is operating model is not documented inside the supplied iFlow package; capture it with business stakeholders before go-live.",
        ),
        (
            "The integration automates message processing between source and target landscapes.",
            "The target design routes messages through SAP CI so transformations, validations, and governed hand-offs replace manual reconciliation between the source and target landscapes.",
        ),
        (
            "Business requirement is captured through source-to-target system integration.",
            "The interface requirement is to automate structured exchange between the participating systems while preserving traceability, timeliness, and the control points evidenced in this iFlow.",
        ),
        (
            "This document describes design and implementation details for the integration flow.",
            "This specification documents the integration design, configuration surfaces, and operational considerations so project, operations, and audit stakeholders can deploy and support the iFlow with confidence.",
        ),
        (
            "summarizing scope, participants, and business intent",
            "routing invoice payloads through SAP CI",
        ),
        (
            "complements the deployed iFlow",
            "documents the deployed iFlow",
        ),
        (
            "for executive readers",
            "for implementation and operations teams",
        ),
        (
            "The integration is implemented using SAP CI with adapter-based communication.",
            "SAP CI implements the integration using the BPMN model shown in this document—adapters, mappings, scripts, subprocesses, and message flows work together as deployed.",
        ),
    )
    for old, new in replacements:
        if old in s:
            s = s.replace(old, new)
    s = s.replace(
        "Processes the message",
        "Executes within the integration flow",
    )
    return s


def _cap_to_two_sentences(text: str) -> str:
    """
    Return at most 2 sentences from *text*.

    Splits on '. ', '! ', '? ' sentence boundaries. If fewer than 2
    sentences exist the original text is returned unchanged.
    """
    if not text:
        return text
    # Simple sentence splitter — good enough for AI-generated prose
    parts = re.split(r'(?<=[.!?])\s+', text.strip())
    return " ".join(parts[:2])


def _bullets_from_text(text: str) -> List[str]:
    """
    Convert a newline- or bullet-separated string into a list of items.

    Handles:
      - Lines starting with '-', '*', or '•'
      - Plain newline-separated lines
    """
    if not text:
        return []
    lines = text.replace("\r\n", "\n").split("\n")
    items: List[str] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        # Strip leading bullet markers
        line = re.sub(r'^[-*•]\s*', '', line)
        if line:
            items.append(line)
    return items


def _exception_step_summary(step_name: str) -> str:
    """Enterprise-style one-line summary for an exception-flow table row."""
    clean = step_name.replace("_", " ").strip()
    return f"Executes the {clean} step in the exception handling flow."


def _default_error_handling_description(catalog: List[Dict[str, Any]]) -> str:
    if not catalog:
        return (
            "The integration flow does not define a dedicated BPMN exception subprocess; "
            "faults rely on standard SAP CI message processing log entries for diagnosis."
        )
    count = len(catalog)
    proc_word = "process" if count == 1 else "processes"
    parts = [
        f"The iFlow includes {count} exception sub{proc_word} to handle errors. "
        "When an error occurs during message processing, control transfers to the "
        "corresponding exception subprocess so fault details can be captured before "
        "the error is propagated."
    ]
    all_headers: List[str] = []
    for entry in catalog:
        for h in entry.get("error_headers") or []:
            if h not in all_headers:
                all_headers.append(h)
    if all_headers:
        header_phrase = ", ".join(f"'{h}'" for h in all_headers)
        parts.append(
            f"Configured enricher steps persist error context in message headers "
            f"{header_phrase} for downstream correlation and operator troubleshooting."
        )
    return " ".join(parts)


def _default_exception_handling_detail(catalog: List[Dict[str, Any]]) -> str:
    if not catalog:
        return "No exception subprocess template is defined in the BPMN model."
    lines: List[str] = []
    for entry in catalog:
        flow = entry.get("flow_label") or "Exception Subprocess"
        headers = entry.get("error_headers") or []
        steps = entry.get("steps") or []
        step_names = [s.get("name") for s in steps if s.get("name")]
        if headers:
            hdr = ", ".join(f"'{h}'" for h in headers)
            lines.append(
                f"The '{flow}' stores error information in headers {hdr} "
                "and propagates the fault to the caller or monitoring layer."
            )
        elif step_names:
            activity_list = ", ".join(step_names)
            lines.append(
                f"The '{flow}' executes {activity_list} to normalize the error "
                "response before propagation."
            )
        else:
            lines.append(f"The '{flow}' handles faults raised within its parent process scope.")
    return " ".join(lines)


def build_error_handling_aspect_rows(
    error_ai: Dict[str, Any],
    catalog: List[Dict[str, Any]],
) -> List[List[str]]:
    """Aspect / Details table for section 5.8 (enterprise template)."""
    description = (error_ai.get("description") or "").strip() or _default_error_handling_description(catalog)
    exception_handling = (
        (error_ai.get("exception_handling") or "").strip()
        or _default_exception_handling_detail(catalog)
    )
    alerting = (error_ai.get("alerting") or "").strip() or "Not configured."
    retry_logic = (error_ai.get("retry_logic") or "").strip() or "Not configured."

    def _complete_sentence(text: str) -> str:
        t = (text or "").strip()
        if not t:
            return t
        if t[-1] not in ".!?":
            t += "."
        return t

    ordered = [
        ("Description", _complete_sentence(description)),
        ("Exception Handling", _complete_sentence(exception_handling)),
        ("Alerting", _complete_sentence(alerting)),
        ("Retry Logic", _complete_sentence(retry_logic)),
    ]
    return [[label, text] for label, text in ordered if text]


def _groovy_one_line(text: str, max_len: int = 240) -> str:
    """Keep a single sentence suitable for summary tables and script blurbs."""
    if not text:
        return ""
    cleaned = re.sub(r"\s+", " ", str(text).strip())
    match = re.search(r"^(.+?[.!?])(?:\s+|$)", cleaned)
    line = (match.group(1) if match else cleaned).strip()
    if not line.endswith((".", "!", "?")):
        line += "."
    if len(line) > max_len:
        line = line[: max_len - 3].rstrip() + "..."
    return line


def _strip_groovy_filename_prefix(description: str, script_name: str) -> str:
    """Remove redundant 'file.groovy:' prefix when the filename is already shown."""
    desc = description.strip()
    for prefix in (f"{script_name}:", f"{script_name} -"):
        if desc.lower().startswith(prefix.lower()):
            return desc[len(prefix) :].strip()
    return desc


GENERIC_GROOVY_PHRASES = (
    "applies custom groovy logic to the sap ci message payload",
    "processes message payload using message",
    "implements message header and property handling required by this integration flow",
    "processes message content",
    "processdata()",
)


def _groovy_description_from_filename(script_name: str, content: str) -> str:
    """Filename-based one-liner when code analysis would be too generic."""
    nm = script_name.strip()
    name_lower = nm.lower().replace(".groovy", "")
    content_l = content.lower()

    filename_hints = (
        ("callheader", "Populates standard SAP CI interface headers on the message before routing."),
        ("header", "Sets or reads SAP CI message headers required by the integration flow."),
        ("replace_envelop", "Removes or replaces the XML SOAP envelope wrapper on the outbound payload."),
        ("envelop", "Removes or replaces the XML envelope wrapper on the outbound payload."),
        ("script1", "Normalizes or strips XML namespaces in the message body before mapping."),
        ("namespace", "Normalizes or strips XML namespaces in the message body before mapping."),
        ("file name", "Builds the outbound file name from message headers or properties."),
        ("filename", "Builds the outbound file name from message headers or properties."),
        ("log_payload", "Writes the message payload to the SAP CI message processing log for troubleshooting."),
        ("log", "Writes structured diagnostic output to the SAP CI message processing log."),
        ("geterror", "Captures error details from the exchange for logging or downstream handling."),
        ("error", "Enriches or reads error-related headers for fault handling and logging."),
        ("concatenate", "Concatenates or assembles message fragments for the target document format."),
        ("sendinvoice", "Applies Saudi e-invoicing payload rules before the invoice is transmitted."),
        ("transform", "Applies a custom payload transformation not covered by declarative mappings."),
        ("validate", "Validates the payload against integration rules before downstream delivery."),
    )
    for token, sentence in filename_hints:
        if token in name_lower.replace("_", " ").replace("-", " "):
            return sentence
    if "csid" in name_lower or "pih" in content_l:
        return "Trims whitespace from CSID and PIH values so cryptographic hashes remain valid."
    return ""


def _is_generic_groovy_description(text: str) -> bool:
    low = (text or "").lower()
    return any(p in low for p in GENERIC_GROOVY_PHRASES)


def resolve_groovy_script_description(
    script: Dict[str, Any],
    ai_by_name: Dict[str, Dict[str, Any]],
) -> str:
    """One line per script describing what it contains (functions, headers, properties)."""
    from src.artifact_extractor import analyze_groovy_script_description

    script_name = str(script.get("file_name") or script.get("name") or "script").strip()
    key = script_name.lower()
    content = str(script.get("content", "") or "").strip()

    code_desc = analyze_groovy_script_description(script)
    if code_desc:
        return _groovy_one_line(code_desc, max_len=320)

    def _from_ai(entry: Dict[str, Any]) -> str:
        summary = str(entry.get("summary", "") or "").strip()
        if summary and len(summary) > 5 and not _is_generic_groovy_description(summary):
            line = _groovy_one_line(summary, max_len=320)
            if "contain" in line.lower() or "function" in line.lower() or "(" in line:
                return _strip_groovy_filename_prefix(line, script_name)
        purpose = str(entry.get("purpose", "") or "").strip()
        if purpose and not _is_generic_groovy_description(purpose):
            return _strip_groovy_filename_prefix(_groovy_one_line(purpose, max_len=320), script_name)
        return ""

    entry = ai_by_name.get(key)
    if not entry:
        for cand_key, cand_val in ai_by_name.items():
            if cand_key.endswith("/" + key) or cand_key.endswith("\\" + key):
                entry = cand_val
                break
    if not entry:
        for cand_key, cand_val in ai_by_name.items():
            if key.endswith(cand_key) or cand_key.endswith(key):
                entry = cand_val
                break

    if entry:
        ai_line = _from_ai(entry)
        if ai_line:
            return ai_line

    name_line = _groovy_description_from_filename(script_name, content)
    if name_line:
        return name_line

    return f"Contains Groovy logic invoked by the {script_name} step in this integration flow."


def build_exception_flow_detail_rows(catalog: List[Dict[str, Any]]) -> List[List[str]]:
    """Rows for Exception Flow | Key Steps | Summary table."""
    rows: List[List[str]] = []
    for entry in catalog:
        flow_label = entry.get("flow_label") or "Exception Subprocess"
        steps = entry.get("steps") or []
        if not steps:
            rows.append([flow_label, "—", "No executable steps were identified in this exception subprocess."])
            continue
        for step in steps:
            step_name = str(step.get("name") or "").strip()
            if not step_name:
                continue
            rows.append([flow_label, step_name, _exception_step_summary(step_name)])
    return rows


def build_specification_document(
    parser,
    ai_generator,
    groovy_scripts: List[Dict[str, Any]],
    schemas: Optional[List[Dict[str, Any]]] = None,
    parameters: Optional[Dict[str, str]] = None,
    parameter_definitions: Optional[Dict[str, str]] = None,
    all_files: Optional[List[Dict[str, Any]]] = None,
    file_type_summary: Optional[Dict[str, int]] = None,
    text_artifacts: Optional[List[Dict[str, Any]]] = None,
    artifact_analysis_context: str = "",
    output_dir: Optional[Path] = None,
    include_diagrams: bool = True,
    functional_spec_context: str = "",
    functional_spec_analysis: Optional[Dict[str, Any]] = None,
    project_metadata: Optional[Dict[str, str]] = None,
    scope_mode: str = TECH_SPEC_SCOPE_MODE,
) -> Path:
    """Build a detailed enterprise specification document."""

    schemas = schemas or []
    parameters = parameters or {}
    parameter_definitions = parameter_definitions or {}
    project_metadata = project_metadata or {}
    all_files = all_files or []
    file_type_summary = file_type_summary or {}
    text_artifacts = text_artifacts or []
    functional_spec_analysis = functional_spec_analysis or {}
    scope_mode = str(scope_mode or TECH_SPEC_SCOPE_MODE).strip().lower()
    is_extended_scope = scope_mode == "extended"

    iflow_name = parser.iflow_name
    all_processes = parser.get_integration_processes()
    message_flows = parser.extract_message_flows_with_names()
    sequence_flows = parser.extract_sequence_flows_with_names()
    sender_props = parser.extract_sender_properties()
    receiver_props = parser.extract_receiver_properties()
    mapping_props = parser.extract_mapping_properties()
    security_props = parser.extract_security_properties()
    exception_props = parser.extract_exception_properties()
    metadata = parser.extract_metadata()

    from src.spec_content import (
        build_current_scenario_fallback,
        build_executive_summary_fallback,
        build_functional_assumptions_fallback,
        build_high_level_design_fallback,
        build_interface_requirement_fallback,
        build_local_integration_intro,
        build_process_flow_fallback,
        build_purpose_fallback,
        build_security_intro_fallback,
        build_technical_dependencies_fallback,
        build_tobe_scenario_fallback,
        detect_integration_profile,
        normalize_figure_caption,
    )

    integration_profile = detect_integration_profile(
        iflow_name, message_flows, functional_spec_context
    )
    groovy_file_names = [
        str(s.get("file_name") or s.get("name") or "")
        for s in groovy_scripts
        if str(s.get("file_name") or s.get("name") or "").strip()
    ]

    builder = EnterpriseDocumentBuilder(iflow_name, output_dir)

    print("\n" + "=" * 70)
    print("  SAP CI Technical Specification Generator")
    print("=" * 70)
    print(f"  iFlow: {iflow_name}")
    print(f"  Processes: {len(all_processes)}")
    print(f"  Scripts: {len(groovy_scripts)}")
    print(f"  Schemas: {len(schemas)}")
    print(f"  Total Files Analyzed: {len(all_files)}")
    print(f"  Diagrams: {'Enabled' if include_diagrams else 'Disabled'}")
    print("=" * 70)

    # ========================================================================
    # GENERATE DIAGRAMS
    # ========================================================================
    diagram_bytes: Dict[str, bytes] = {}
    exception_subprocess_diagrams: List[Tuple[str, bytes]] = []
    diagram_parameters: Dict[str, Any] = {**parameters, **parameter_definitions}
    diagram_parameters = {
        k: v for k, v in diagram_parameters.items() if not str(k).startswith("_")
    }

    def resolve_kv_rows(rows: Optional[List[List[str]]]) -> List[List[str]]:
        """Resolve CPI placeholders in Key/Value table rows."""
        if not rows:
            return []
        try:
            from src.diagram_generator import resolve_document_key_value_rows
            resolved_rows = resolve_document_key_value_rows(
                rows, parser, iflow_name, diagram_parameters
            )
            return [
                r
                for r in resolved_rows
                if r and not should_exclude_table_key(r[0], r[1] if len(r) > 1 else "")
            ]
        except Exception as exc:
            logger.warning("Could not resolve property placeholders: %s", exc)
            return [
                list(r)
                for r in rows
                if r
                and not should_exclude_table_key(
                    r[0] if len(r) > 0 else "",
                    r[1] if len(r) > 1 else "",
                )
            ]

    def resolve_document_text(text: str) -> str:
        """Resolve CPI placeholders inside a string."""
        if not str(text).strip():
            return ""
        try:
            from src.diagram_generator import resolve_document_key_value_rows
            rows = resolve_document_key_value_rows(
                [["Text", str(text)]], parser, iflow_name, diagram_parameters
            )
            return rows[0][1] if rows else str(text)
        except Exception as exc:
            logger.warning("Could not resolve document text placeholders: %s", exc)
            return str(text)

    def resolve_document_dict(data: Dict[str, Any]) -> Dict[str, Any]:
        resolved: Dict[str, Any] = {}
        for key, value in data.items():
            if isinstance(value, str):
                resolved[key] = resolve_document_text(value)
            elif isinstance(value, dict):
                resolved[key] = resolve_document_dict(value)
            elif isinstance(value, list):
                resolved[key] = [
                    resolve_document_text(str(v)) if isinstance(v, str) else v
                    for v in value
                ]
            else:
                resolved[key] = value
        return resolved

    def _normalize_table_key(key: Any) -> str:
        return re.sub(r'[^a-z0-9]+', '', str(key or "").strip().lower())

    def should_exclude_table_key(key: Any, value: Any = "") -> bool:
        """Drop low-value technical noise rows from tables."""
        from src.iflow_parser import should_display_property

        nk = _normalize_table_key(key)
        if not nk:
            return False
        if not should_display_property(str(key or ""), str(value or "")):
            return True

        excluded_exact = {
            "mappinguri",
            "mappingheadernamekey",
            "mappingpath",
            "mappingsource",
            "cmdvarianturi",
            "componentversion",
            "componentswcvid",
            "componentswcvname",
            "componentns",
            "componentid",
            "subactivitytype",
            "publickeyaliasresponseencryption",
            "soapwsdlurl",
            "soapservicename",
            "soapwsdlportname",
            "privatekeyaliasresponsesigning",
        }
        if nk in excluded_exact:
            return True

        excluded_contains = (
            "mappinguri",
            "mappingheader",
            "mappingpath",
            "mappingsource",
            "cmdvarianturi",
            "componentversion",
            "componentswcv",
            "subactivitytype",
        )
        return any(token in nk for token in excluded_contains)

    def props_to_map(rows: List[List[str]]) -> Dict[str, str]:
        normalized: Dict[str, str] = {}
        for key, value in rows:
            lookup = _normalize_table_key(key)
            rendered = str(value or "").strip()
            if lookup and rendered and lookup not in normalized:
                normalized[lookup] = rendered
        return normalized

    def pick_prop_value(
        prop_map: Dict[str, str],
        candidate_keys: List[str],
        fallback: str = "",
    ) -> str:
        for key in candidate_keys:
            if key == "_protocol":
                transport = prop_map.get("transportprotocol", "").strip()
                message = prop_map.get("messageprotocol", "").strip()
                if message.lower() == "none":
                    message = ""
                if message and transport:
                    return f"{message} over {transport}"
                rendered = message or transport
            else:
                rendered = prop_map.get(_normalize_table_key(key), "").strip()
            if rendered:
                return rendered
        return fallback

    def build_adapter_summary_rows(
        prop_map: Dict[str, str],
        direction: str,
    ) -> List[List[str]]:
        if direction == "sender":
            ordered_fields = [
                ("System", ["system"]),
                ("Adapter Type", ["componenttype", "name"]),
                ("Address", ["address", "urlpath", "addressinbound"]),
                ("Protocol", ["_protocol"]),
                ("Authentication", ["senderauthtype", "authorization", "authentication"]),
            ]
        else:
            ordered_fields = [
                ("System", ["system"]),
                ("Adapter Type", ["componenttype", "name"]),
                ("Address", ["address", "soapwsdlurl", "url", "urlpath", "host", "alias"]),
                ("Protocol", ["_protocol"]),
                ("Authentication", ["authentication"]),
            ]
        rows: List[List[str]] = []
        for label, keys in ordered_fields:
            value = pick_prop_value(prop_map, keys, "N/A")
            rows.append([label, value])
        return rows

    def filter_detailed_property_rows(rows: List[List[str]]) -> List[List[str]]:
        filtered: List[List[str]] = []
        seen: set = set()
        for key, value in rows:
            if should_exclude_table_key(key, value):
                continue
            dedupe = (_normalize_table_key(key), str(value or "").strip())
            if dedupe in seen:
                continue
            seen.add(dedupe)
            filtered.append([str(key), str(value)])
        return filtered

    def mapping_summary_lookup(ai_mapping: Dict[str, Any]) -> Dict[str, str]:
        lookup: Dict[str, str] = {}
        entries = ai_mapping.get("mappings", [])
        if not isinstance(entries, list):
            return lookup
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name", "")).strip()
            summary = str(entry.get("summary", "")).strip()
            if name and summary:
                lookup[name.lower()] = summary
        return lookup

    def heuristic_mapping_summary(mapping_name: str) -> str:
        """Distinct 2-sentence fallback summaries keyed by mapping activity name."""
        key = re.sub(r"[^a-z0-9]+", "", mapping_name.lower())
        presets = {
            "extractinvoiceandprefixcorrection": (
                "Extracts the core invoice payload and corrects namespace prefixes for downstream ZATCA processing. "
                "Normalizes the document structure before namespace enrichment and PIH handling."
            ),
            "addnamepacestoinvoicetag": (
                "Injects required UBL namespaces at the invoice root element. "
                "Prepares the payload for schema-compliant clearance and reporting interfaces."
            ),
            "updatepih": (
                "Embeds the cleaned Previous Invoice Hash (PIH) back into the invoice XML. "
                "Links the current document to the prior invoice chain required for ZATCA compliance."
            ),
            "addublextensions": (
                "Adds UBL extension elements required for ZATCA compliance signatures and supplementary data. "
                "Completes the invoice envelope after PIH and namespace preparation steps."
            ),
        }
        if key in presets:
            return presets[key]
        readable = mapping_name.replace("_", " ").strip() or "Mapping"
        return (
            f"Transforms the payload in the {readable} step within the SAP CI local integration process. "
            f"Applies the packaged mapping logic before the message proceeds to the next orchestration activity."
        )

    def build_metadata_table_rows(
        xml_metadata: Dict[str, str],
        ai_metadata: Dict[str, Any],
        file_metadata: Optional[Dict[str, str]] = None,
    ) -> List[List[str]]:
        from src.iflow_parser import is_unavailable_metadata_value

        file_metadata = file_metadata or {}
        merged: Dict[str, str] = {}
        for source in (file_metadata, xml_metadata, ai_metadata):
            if not isinstance(source, dict):
                continue
            for key, value in source.items():
                if value is None:
                    continue
                rendered = str(value).strip()
                if not rendered:
                    continue
                label = key.replace("_", " ").title() if key == key.lower() else str(key)
                if is_unavailable_metadata_value(rendered):
                    continue
                merged[label] = rendered

        def pick(*keys: str) -> str:
            for key in keys:
                for candidate in (key, key.title(), key.lower(), key.capitalize()):
                    if candidate in merged and str(merged[candidate]).strip():
                        return str(merged[candidate]).strip()
                    nk = _normalize_table_key(candidate)
                    for mk, mv in merged.items():
                        if _normalize_table_key(mk) == nk and str(mv).strip():
                            return str(mv).strip()
            return ""

        required_rows = [
            ("Componentversion", pick("Componentversion", "componentversion", "version")),
            (
                "Version (Collaboration version)",
                pick("Componentversion", "componentversion", "version", "Bundle-Version")
                or pick("Version"),
            ),
            ("Package", pick("Package", "package", "Bundle-Name")),
            ("Author", pick("Author", "author")),
            ("Description", pick("Description", "description")),
            ("Componentns", pick("Componentns", "componentns")),
            ("Componentswcvname", pick("Componentswcvname", "componentswcvname")),
            ("Componentswcvid", pick("Componentswcvid", "componentswcvid")),
        ]

        rows: List[List[str]] = []
        for label, value in required_rows:
            rendered = value.strip() if value else "N/A"
            if is_unavailable_metadata_value(rendered):
                rendered = "N/A"
            rows.append([label, rendered])
        return rows

    def filter_component_rows(rows: List[List[str]]) -> List[List[str]]:
        filtered: List[List[str]] = []
        for row in rows:
            if not row or len(row) < 3:
                continue
            if should_exclude_table_key(row[1], row[2] if len(row) > 2 else ""):
                continue
            filtered.append(row)
        return filtered

    # Diagrams are rendered from iFlow BPMN/XML and runtime parameters only — functional
    # specification context does not alter diagram bytes (by design).
    if include_diagrams:
        print("\n[INFO] Generating diagrams...")
        try:
            from src.diagram_generator import (
                generate_diagram_bytes,
                extract_exception_subdiagrams_bytes,
                generate_exception_subprocess_diagrams,
                generate_local_integration_diagram_bytes,
            )

            for dtype in ['integration_flow', 'sender_adapter', 'receiver_adapter']:
                print(f"   - {dtype.replace('_', ' ').title()}...", end=" ")
                try:
                    img = generate_diagram_bytes(parser, dtype, parameters=diagram_parameters)
                    if img:
                        diagram_bytes[dtype] = img
                        print("[OK]")
                    else:
                        print("[WARN]")
                except Exception as e:
                    print(f"[ERROR] {e}")

            print("   - Exception Subprocess Diagram(s)...", end=" ")
            try:
                integration_png = diagram_bytes.get("integration_flow")
                exception_subprocess_diagrams = generate_exception_subprocess_diagrams(
                    parser,
                    diagram_parameters,
                    integration_diagram_bytes=integration_png,
                )
                if not exception_subprocess_diagrams and integration_png:
                    exception_subprocess_diagrams = extract_exception_subdiagrams_bytes(
                        parser,
                        integration_png,
                        diagram_parameters,
                    )
                if exception_subprocess_diagrams:
                    diagram_bytes["exception_subprocess"] = exception_subprocess_diagrams[0][1]
                    print(f"[OK] {len(exception_subprocess_diagrams)} diagram(s)")
                else:
                    print("[SKIP]")
            except Exception as e:
                print(f"[WARN] {e}")

            print("   - Local Integration Diagram...", end=" ")
            try:
                local_img = generate_local_integration_diagram_bytes(
                    parser,
                    diagram_parameters,
                )
                if local_img:
                    diagram_bytes["local_integration_process"] = local_img
                    print("[OK]")
                else:
                    print("[SKIP]")
            except Exception as e:
                print(f"[WARN] {e}")
        except ImportError as e:
            print(f"   [WARN] Diagrams not available: {e}")

    # ========================================================================
    # BATCH AI GENERATION
    # ========================================================================
    batch: Dict[str, Any] = {}

    if ENABLE_BATCH_MODE and hasattr(ai_generator, 'generate_all_sections_batch'):
        print("\n[INFO] Generating AI content...")

        combined_xml = "\n".join([
            parser.extract_collaboration_xml(),
            parser.extract_process_xml(),
            parser.extract_message_flows_xml(),
            parser.sender_props_to_xml(),
            parser.receiver_props_to_xml(),
            parser.mapping_props_to_xml(),
            parser.exception_props_to_xml(),
            parser.metadata_to_xml(),
        ])

        generated = ai_generator.generate_all_sections_batch(
            iflow_name=iflow_name,
            xml_content=combined_xml,
            groovy_scripts=groovy_scripts,
            functional_spec_context=functional_spec_context,
            functional_spec_analysis=functional_spec_analysis,
            artifact_analysis_context=artifact_analysis_context,
        )

        if isinstance(generated, dict):
            batch = generated
            print("   [OK] AI content generated")
        else:
            print(
                "   [WARN] Using fallback mode — AI batch failed (see log; often API quota 429: "
                "use gemini-2.0-flash, AI_MODEL_FALLBACK, or billing on the API key)"
            )

    def value_to_text(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, list):
            return ", ".join(str(v) for v in value if str(v).strip())
        if isinstance(value, dict):
            parts = []
            for k, v in value.items():
                rendered = value_to_text(v)
                if rendered:
                    parts.append(f"{k.replace('_', ' ').title()}: {rendered}")
            return "; ".join(parts)
        return str(value)

    def get_text(key: str, default: str = "") -> str:
        if key not in batch:
            return _polish_prose(default) if default else ""
        rendered = value_to_text(batch.get(key))
        chosen = rendered if rendered else default
        return _polish_prose(chosen) if chosen else ""

    def get_dict(key: str) -> Dict[str, Any]:
        value = batch.get(key, {})
        return value if isinstance(value, dict) else {}

    def get_list(key: str) -> List[Any]:
        value = batch.get(key, [])
        return value if isinstance(value, list) else []

    ai_stats: Dict[str, Any] = {}
    if hasattr(ai_generator, "get_stats"):
        raw_stats = ai_generator.get_stats()
        if isinstance(raw_stats, dict):
            ai_stats = raw_stats

    assumptions = get_dict("functional_assumptions")
    functional_alignment = get_dict("functional_spec_alignment")
    artifact_coverage = get_dict("artifact_coverage")
    dependencies_text = get_text("technical_dependencies")
    process_flow_data = get_dict("process_flow")
    include_traceability_section = is_extended_scope and bool(
        functional_spec_analysis or functional_alignment
    )

    def dict_to_rows(data: Dict[str, Any]) -> List[List[str]]:
        rows: List[List[str]] = []
        for k, v in data.items():
            rendered = value_to_text(v)
            if rendered:
                rows.append([k.replace('_', ' ').title(), rendered])
        return rows

    print("\n[INFO] Building document...")

    # Cover + TOC
    print("   [1/10] Cover Page...")
    builder.add_cover_page()

    print("   [2/10] Table of Contents...")
    toc_entries: List[str] = [
        "1. Change History",
        "1.1 Document Control",
        "2. Overview",
        "2.1 Executive Summary",
        "2.2 Purpose",
        "2.3 Interface Requirement",
    ]
    toc_entries.append("2.4 Functional Assumptions")
    toc_entries.extend([
        "2.5 Integration Snapshot",
        "3. High level iFlow Design",
        "3.1 Current Scenario",
        "3.2 To-Be Scenario",
        "3.3 High Level Design",
        "3.4 Technical Dependencies",
    ])
    if include_traceability_section:
        toc_entries.insert(
            toc_entries.index("3. High level iFlow Design"),
            "2.6 Functional Specification Traceability",
        )
    toc_entries.extend([
        "4. Message Flow",
        "4.1 Process Flow",
        "4.2 Message Flow Connections",
        "4.3 Integration Flow Diagram",
    ])
    toc_entries.extend([
        "5. Technical Description",
        "5.1 Main Integration Process",
        "5.2 Local Integration Process",
        "5.2.1 Local Integration Process Diagram",
        "5.2.2 Local Integration Process Details",
        "5.3 Sender",
        "5.4 Receiver",
        "5.5 Mappings",
        "5.6 Security",
        "5.7 Groovy Scripts",
        "5.8 Error Handling & Logging",
        "6. Version and Metadata",
        "7. Appendix",
        "7.1 Technical Artifacts",
        "7.2 Schemas",
        "7.3 Externalized Parameters",
    ])
    if is_extended_scope:
        toc_entries.extend([
            "7.4 Glossary",
            "7.5 References",
            "7.6 Generation Statistics",
            "7.7 File Type Summary",
            "7.8 File Inventory",
            "7.9 Artifact Evidence",
        ])
    # Keep the index limited to main section titles.
    toc_entries = [entry for entry in toc_entries if entry.split(" ", 1)[0].endswith(".")]
    builder.add_toc_placeholder(toc_entries)

    # -------------------------------------------------------------------------
    # 1. Change History
    # -------------------------------------------------------------------------
    print("   [3/10] Change History...")
    builder.add_heading("1. Change History", 1)
    builder.add_table(
        ["Version", "Date", "Author", "Description"],
        [[DOC_VERSION, datetime.today().strftime("%Y-%m-%d"), DOC_AUTHOR, "Initial autogenerated version"]],
    )

    builder.add_heading("1.1 Document Control", 2)
    builder.add_table(
        ["Attribute", "Value"],
        [
            ["Document ID", f"TS-{iflow_name}"],
            ["Integration Flow", iflow_name],
            ["Generated On", datetime.today().strftime("%Y-%m-%d %H:%M")],
            ["Generation Mode", "Batch" if ENABLE_BATCH_MODE else "Section-by-section"],
            ["Diagrams Included", "Yes" if include_diagrams else "No"],
            ["Functional Spec Context", "Provided" if functional_spec_context.strip() else "Not Provided"],
        ],
    )

    # -------------------------------------------------------------------------
    # 2. Overview — heading only; executive summary lives in 2.1 (no duplicate paragraph)
    # -------------------------------------------------------------------------
    print("   [4/10] Overview...")
    builder.add_page_break()
    builder.add_heading("2. Overview", 1)

    builder.add_heading("2.1 Executive Summary", 2)
    builder.add_paragraph(
        _polish_prose(
            get_text(
                "executive_summary",
                build_executive_summary_fallback(integration_profile, iflow_name),
            )
        )
    )

    builder.add_heading("2.2 Purpose", 2)
    builder.add_paragraph(
        _polish_prose(get_text("purpose", build_purpose_fallback(iflow_name)))
    )

    builder.add_heading("2.3 Interface Requirement", 2)
    builder.add_paragraph(
        _polish_prose(
            get_text(
                "interface_requirement",
                build_interface_requirement_fallback(integration_profile),
            )
        )
    )

    builder.add_heading("2.4 Functional Assumptions", 2)
    assumption_values = build_functional_assumptions_fallback(integration_profile, assumptions)
    builder.add_table(
        ["Assumption", "Value"],
        [[k.replace("_", " ").title(), v] for k, v in assumption_values.items()],
    )

    builder.add_heading("2.5 Integration Snapshot", 2)
    snapshot_rows = [
        ["Integration Processes", str(len(all_processes))],
        ["Message Flows", str(len(message_flows))],
        ["Sequence Flows", str(len(sequence_flows))],
        ["Groovy Scripts", str(len(groovy_scripts))],
        ["Schemas", str(len(schemas))],
        ["Externalized Parameters", str(len(parameters))],
    ]
    if is_extended_scope:
        snapshot_rows.append(["Total Files Analyzed", str(len(all_files))])
    builder.add_table(["Metric", "Value"], snapshot_rows)

    if include_traceability_section:
        builder.add_heading("2.6 Functional Specification Traceability", 2)
        if functional_spec_analysis:
            analysis_summary_rows = dict_to_rows(
                {
                    "analysis_summary": functional_spec_analysis.get("analysis_summary", ""),
                    "document_count": functional_spec_analysis.get("document_count", ""),
                    "source_files": functional_spec_analysis.get("source_files", []),
                    "top_terms": functional_spec_analysis.get("top_terms", []),
                }
            )
            if analysis_summary_rows:
                builder.add_table(["Aspect", "Details"], analysis_summary_rows)

            fs_req = functional_spec_analysis.get("business_requirements", [])
            if isinstance(fs_req, list) and fs_req:
                builder.add_heading("Detected Requirement Signals", 3)
                builder.add_bullet_list([str(item) for item in fs_req])

            fs_interfaces = functional_spec_analysis.get("interface_points", [])
            if isinstance(fs_interfaces, list) and fs_interfaces:
                builder.add_heading("Detected Interface Signals", 3)
                builder.add_bullet_list([str(item) for item in fs_interfaces])

        if functional_alignment:
            builder.add_heading("AI Traceability Interpretation", 3)
            alignment_rows = dict_to_rows(
                {
                    "requirement_traceability": functional_alignment.get("requirement_traceability", []),
                    "assumptions_used": functional_alignment.get("assumptions_used", []),
                    "open_questions": functional_alignment.get("open_questions", []),
                }
            )
            if alignment_rows:
                builder.add_table(["Traceability Aspect", "Details"], alignment_rows)

        if not functional_spec_analysis and not functional_alignment:
            builder.add_paragraph(
                "Functional specification traceability is not available because no readable "
                "functional specification evidence was loaded.",
                italic=True,
            )

    # -------------------------------------------------------------------------
    # 3. High Level iFlow Design
    # -------------------------------------------------------------------------
    print("   [5/10] High Level Design...")
    builder.add_page_break()
    builder.add_heading("3. High level iFlow Design", 1)
    builder.add_heading("3.1 Current Scenario", 2)
    builder.add_paragraph(
        _polish_prose(
            get_text(
                "current_scenario",
                build_current_scenario_fallback(integration_profile),
            )
        )
    )

    builder.add_heading("3.2 To-Be Scenario", 2)
    builder.add_paragraph(
        _polish_prose(
            get_text(
                "tobe_scenario",
                build_tobe_scenario_fallback(integration_profile, iflow_name),
            )
        )
    )

    builder.add_heading("3.3 High Level Design", 2)
    builder.add_paragraph(
        _polish_prose(
            get_text(
                "high_level_design",
                build_high_level_design_fallback(
                    integration_profile, iflow_name, groovy_file_names
                ),
            )
        )
    )

    # CHANGE: Section 3.4 is now ALWAYS rendered (no conditional gate).
    # When AI returns bullet text, each line becomes a bullet point.
    # When AI returns nothing, we fall back to listing actual artifact types.
    builder.add_heading("3.4 Technical Dependencies", 2)
    if dependencies_text and dependencies_text.strip():
        dep_bullets = _bullets_from_text(dependencies_text)
        if dep_bullets:
            builder.add_bullet_list([_polish_prose(b) for b in dep_bullets])
        else:
            builder.add_paragraph(_polish_prose(dependencies_text))
    else:
        fallback_deps = build_technical_dependencies_fallback(
            integration_profile,
            sender_props,
            len(mapping_props),
            groovy_scripts,
            len(parameters),
        )
        builder.add_bullet_list([_polish_prose(b) for b in fallback_deps])

    # -------------------------------------------------------------------------
    # 4. Message Flow — one short paragraph (max 2 sentences), never bulletized.
    # -------------------------------------------------------------------------
    print("   [6/10] Message Flow...")
    builder.add_page_break()
    builder.add_heading("4. Message Flow", 1)

    flow_summary = _cap_to_two_sentences(
        _polish_prose(
            get_text(
                "technical_flow_description",
                (
                    f"{integration_profile.get('source_system', 'SAP ERP')} sends invoice messages through the "
                    f"SOAP sender adapter into SAP CI, where mappings and Groovy scripts prepare UBL/XML payloads "
                    f"before ProcessDirect routing to reporting, clearance, and signing paths."
                    if integration_profile.get("is_einvoice")
                    else (
                        f"{iflow_name} receives payloads on the inbound adapter, applies in-flow transformations "
                        f"in SAP CI, and routes messages to the configured ProcessDirect or receiver targets."
                    )
                ),
            )
        )
    )
    builder.add_paragraph(flow_summary)

    flow_fallback = build_process_flow_fallback(integration_profile, message_flows)
    process_steps = (
        process_flow_data.get("steps", [])
        if isinstance(process_flow_data.get("steps"), list) and process_flow_data.get("steps")
        else flow_fallback.get("steps", [])
    )

    builder.add_heading("4.1 Process Flow", 2)
    if process_steps:
        builder.add_table(
            ["Step", "Description"],
            [[str(idx + 1), _polish_prose(str(step))] for idx, step in enumerate(process_steps)],
        )
    flow_attrs = {
        "source_system": process_flow_data.get("source_system") or flow_fallback.get("source_system", ""),
        "target_system": process_flow_data.get("target_system") or flow_fallback.get("target_system", ""),
        "trigger": process_flow_data.get("trigger") or flow_fallback.get("trigger", ""),
    }
    summary_rows = dict_to_rows(flow_attrs)
    if summary_rows:
        builder.add_table(["Flow Attribute", "Value"], summary_rows)

    builder.add_heading(
        "4.2 Message Flow Connections" if message_flows else "4.2 Sequence Flow Connections",
        2,
    )
    if message_flows:
        builder.add_table(
            ["Source", "Target", "Name"],
            [[src, tgt, name] for src, tgt, name in message_flows],
        )
    elif sequence_flows:
        builder.add_table(
            ["Source", "Target", "Label"],
            [[src, tgt, name] for src, tgt, name in sequence_flows],
        )
    else:
        builder.add_paragraph("No message flow connections were parsed from the iFlow model.", italic=True)

    builder.add_heading("4.3 Integration Flow Diagram", 2)
    if "integration_flow" in diagram_bytes:
        builder.add_image(
            diagram_bytes["integration_flow"],
            width=6.2,
            caption="Integration Flow Diagram",
        )
    else:
        builder.add_paragraph(
            "Integration flow diagram is not available for this generation run.", italic=True
        )

    # -------------------------------------------------------------------------
    # 5. Technical Description
    # -------------------------------------------------------------------------
    print("   [7/10] Technical Description...")
    builder.add_page_break()
    builder.add_heading("5. Technical Description", 1)

    process_ai = {
        str(item.get("name", "")).strip(): item
        for item in get_list("integration_processes")
        if isinstance(item, dict)
    }

    def render_process_block(processes: List[Dict[str, Any]], heading: str):
        builder.add_heading(heading, 2)
        if not processes:
            builder.add_paragraph("No processes available in this section.", italic=True)
            return

        for idx, process in enumerate(processes, start=1):
            proc_name = process.get("name", f"Process {idx}")
            process_elem = process.get("element")
            builder.add_heading(proc_name, 3)

            ai_entry = process_ai.get(proc_name, {})
            summary = str(ai_entry.get("description") or "").strip()
            if not summary and process_elem is not None:
                summary = parser.build_default_process_description(process_elem)
            if summary:
                builder.add_paragraph(_polish_prose(summary))

            key_activities = (
                ai_entry.get("key_activities", [])
                if isinstance(ai_entry.get("key_activities"), list)
                else []
            )
            if not key_activities and process_elem is not None:
                key_activities = parser.extract_key_activities_for_process(process_elem)
            if key_activities:
                builder.add_table(
                    ["Key Activity"],
                    [[str(activity)] for activity in key_activities],
                )

            steps = (
                ai_entry.get("steps", [])
                if isinstance(ai_entry.get("steps"), list)
                else []
            )
            if not steps and process_elem is not None:
                steps = parser.build_process_step_descriptions(process_elem)
            if steps:
                builder.add_table(
                    ["Step", "Description"],
                    [[str(i + 1), str(step)] for i, step in enumerate(steps)],
                )

            if process_elem is None:
                continue

            components = parser.extract_components_from_process(process_elem)

            filtered_components = []

            for comp in components:
                if not comp:
                    continue

                full_text = " ".join(str(x).lower() for x in comp if x)

                # Skip unwanted blocks
                if any(x in full_text for x in ["subprocess", "callactivity"]):
                    continue

                filtered_components.append(comp)

            components = filtered_components

            if components:
                component_rows = filter_component_rows(components)
                if component_rows:
                    builder.add_table(["Component Name", "Key", "Value"], component_rows)

            # Child property blocks (subProcess / callActivity sub-tables) are
            # intentionally suppressed here — they generate unwanted sections
            # like "subProcess Exception SubProcess Properties" and
            # "callActivity Mapping_... Properties" in Section 5.1.
            # These are rendered in Section 5.8 (Error Handling) instead.
            # child_props = parser.extract_child_properties(process_elem)
            # for child in child_props:
            #     child_heading = child.get("heading", "").strip()
            #     props = child.get("properties", [])
            #     if child_heading and props:
            #         prop_keys = {str(k or "").strip().lower() for k, _ in props}
            #         if {"property table", "header table"} & prop_keys:
            #             continue
            #         builder.add_heading(f"{child_heading} Properties", 4)
            #         builder.add_table(["Key", "Value"], resolve_kv_rows(props))

    main_elem = parser.get_main_integration_process_element()
    local_elem = parser.get_local_integration_process_element()
    main_processes = (
        [parser.get_process_info(main_elem)] if main_elem is not None else []
    )
    local_processes = (
        [parser.get_process_info(local_elem)] if local_elem is not None else []
    )

    # 5.1 — Main Integration Process (top-level orchestration pool)
    render_process_block(main_processes, "5.1 Main Integration Process")

    # -------------------------------------------------------------------------
    # 5.2 — Local Integration Process (payload preparation pool / subprocess)
    # -------------------------------------------------------------------------
    builder.add_heading("5.2 Local Integration Process", 2)

    if local_processes:
        for idx, process in enumerate(local_processes, start=1):
            proc_name = process.get("name", f"Local Process {idx}")
            process_elem = process.get("element")
            builder.add_heading(proc_name, 3)

            ai_entry = process_ai.get(proc_name, {})
            summary = str(ai_entry.get("description") or "").strip()
            if not summary and process_elem is not None:
                summary = parser.build_default_process_description(process_elem)
            if summary:
                builder.add_paragraph(_polish_prose(summary))

            key_activities = (
                ai_entry.get("key_activities", [])
                if isinstance(ai_entry.get("key_activities"), list)
                else []
            )
            if not key_activities and process_elem is not None:
                key_activities = parser.extract_key_activities_for_process(process_elem)
            if key_activities:
                builder.add_table(
                    ["Key Activity"],
                    [[str(activity)] for activity in key_activities],
                )

            steps = (
                ai_entry.get("steps", [])
                if isinstance(ai_entry.get("steps"), list)
                else []
            )
            if not steps and process_elem is not None:
                steps = parser.build_process_step_descriptions(process_elem)
            if steps:
                builder.add_table(
                    ["Step", "Description"],
                    [[str(i + 1), str(step)] for i, step in enumerate(steps)],
                )

            if process_elem is not None:
                components = parser.extract_components_from_process(process_elem)
                if components:
                    component_rows = filter_component_rows(components)
                    if component_rows:
                        builder.add_table(["Component Name", "Key", "Value"], component_rows)
    else:
        builder.add_paragraph(
            "No dedicated local integration process pool was detected in this iFlow.",
            italic=True,
        )

    # ------------------------------------------------------------------
    # 5.2.1 Local Integration Process Diagram (standalone BPMN-style render)
    # ------------------------------------------------------------------
    builder.add_heading("5.2.1 Local Integration Process Diagram", 3)

    # Scope only when a dedicated local pool/subprocess exists — never reuse the
    # main integration process fallback from resolve_local_integration_targets().
    _local_scope_el = local_elem

    _local_integration_png = (
        diagram_bytes.get("local_integration_process") if include_diagrams else None
    )
    if local_elem is not None and _local_integration_png:
        builder.add_image(
            _local_integration_png,
            width=6.2,
            caption="Local Integration Process Flow Diagram",
        )
    else:
        builder.add_paragraph("NA")

    # ------------------------------------------------------------------
    # 5.2.2 Local Integration Process Details (table)
    # ------------------------------------------------------------------
    builder.add_heading("5.2.2 Local Integration Process Details", 3)

    if local_elem is not None:
        builder.add_paragraph(_polish_prose(build_local_integration_intro(integration_profile)))

    if _local_scope_el is not None:
        _ordered_steps = parser.extract_ordered_activity_steps_for_scope(
            _local_scope_el,
            exclude_error_subgraph=True,
        )
        if _ordered_steps:
            step_table_rows: List[List[str]] = []
            for i, (step_name, step_type) in enumerate(_ordered_steps, start=1):
                _type_desc = {
                    "Mapping": (
                        "Applies the packaged XSLT or message mapping to translate or canonicalize the payload "
                        "structure expected by downstream receivers."
                    ),
                    "Script": (
                        "Runs embedded Groovy to implement imperative rules—payload repair, logging, or "
                        "header manipulation—that are difficult to express declaratively."
                    ),
                    "Enricher": (
                        "Uses a Content Modifier or enricher step to read or set headers, properties, or body "
                        "fragments so later activities receive a complete, contextualized message."
                    ),
                }.get(
                    step_type,
                    "Participates in the SAP CI orchestration for this scope, handing the message to the "
                    "next BPMN element according to the configured sequence flows.",
                )
                step_table_rows.append([str(i), step_name.replace("_", " "), step_type, _type_desc])

            builder.add_table(
                ["#", "Step Name", "Type", "Description"],
                step_table_rows,
            )
        else:
            builder.add_paragraph("NA")

    else:
        builder.add_paragraph("NA")

    # -------------------------------------------------------------------------
    # 5.3 Sender
    # -------------------------------------------------------------------------
    builder.add_heading("5.3 Sender", 2)
    sender_ai = resolve_document_dict(get_dict("sender_details"))
    sender_prop_map = props_to_map(resolve_kv_rows(sender_props))
    sender_summary_rows = build_adapter_summary_rows(sender_prop_map, "sender")
    if sender_summary_rows:
        builder.add_table(["Attribute", "Value"], sender_summary_rows)
    sender_description = str(sender_ai.get("description", "") or "").strip() if sender_ai else ""
    if sender_description:
        builder.add_paragraph(resolve_document_text(sender_description))
    sender_detail_rows = filter_detailed_property_rows(resolve_kv_rows(sender_props))
    if sender_detail_rows:
        builder.add_table(
            ["Key", "Value"],
            sender_detail_rows,
            caption="Detailed Sender Adapter Properties",
        )
    if not sender_summary_rows and not sender_detail_rows:
        builder.add_paragraph("No sender configuration found.", italic=True)

    if 'sender_adapter' in diagram_bytes:
        builder.add_image(
            diagram_bytes['sender_adapter'],
            width=5.6,
            caption="Sender adapter configuration (diagram)",
        )

    # -------------------------------------------------------------------------
    # 5.4 Receiver
    # -------------------------------------------------------------------------
    builder.add_heading("5.4 Receiver", 2)
    receiver_prop_map = props_to_map(resolve_kv_rows(receiver_props))
    receiver_summary_rows = build_adapter_summary_rows(receiver_prop_map, "receiver")
    if receiver_summary_rows:
        builder.add_table(["Attribute", "Value"], receiver_summary_rows)
    receiver_detail_rows = filter_detailed_property_rows(resolve_kv_rows(receiver_props))
    if receiver_detail_rows:
        builder.add_table(
            ["Key", "Value"],
            receiver_detail_rows,
            caption="Detailed Receiver Adapter Properties",
        )
    if not receiver_summary_rows and not receiver_detail_rows:
        builder.add_paragraph("No receiver configuration found.", italic=True)

    if 'receiver_adapter' in diagram_bytes:
        builder.add_image(
            diagram_bytes['receiver_adapter'],
            width=5.6,
            caption="Receiver adapter configuration (diagram)",
        )

    # -------------------------------------------------------------------------
    # 5.5 Mappings
    # -------------------------------------------------------------------------
    builder.add_heading("5.5 Mappings", 2)
    mapping_ai = get_dict("mapping_details")

    if mapping_props:
        mapping_rows: List[List[str]] = []
        per_mapping_ai = mapping_summary_lookup(mapping_ai)
        for idx, mapping in enumerate(mapping_props, start=1):
            low = {str(a or "").strip().lower(): str(b or "") for a, b in mapping}
            name = (low.get("mappingname") or "").strip()
            uri_raw = low.get("mappinguri", "")
            path_raw = low.get("mappingpath", "")
            uri_rows = resolve_kv_rows([["Mapping URI", uri_raw]])
            path_rows = resolve_kv_rows([["Mapping path", path_raw]])
            uri = uri_rows[0][1] if uri_rows else uri_raw
            path = path_rows[0][1] if path_rows else path_raw
            resolved_name = name or f"Mapping {idx}"
            mapping_link = uri or path or "Not available"
            summary = per_mapping_ai.get(resolved_name.lower(), "")
            if not summary:
                summary = heuristic_mapping_summary(resolved_name)
            summary = summary.replace("  ", " ").strip()
            if "\n" not in summary and len(summary) > 120:
                parts = re.split(r"(?<=[.!?])\s+", summary, maxsplit=1)
                summary = "\n".join(parts[:2]) if len(parts) > 1 else summary
            mapping_rows.append([resolved_name, summary, mapping_link])

        builder.add_table(["Name", "2-Line Summary", "Mapping File Link"], mapping_rows)
    else:
        builder.add_paragraph(
            "No mapping activities found in this integration flow.", italic=True
        )

    # -------------------------------------------------------------------------
    # 5.6 Security
    # -------------------------------------------------------------------------
    builder.add_heading("5.6 Security", 2)
    security_ai = resolve_document_dict(get_dict("security_config"))
    builder.add_paragraph(_polish_prose(build_security_intro_fallback(security_ai)))
    if security_ai:
        sec_rows = dict_to_rows(security_ai)
        if sec_rows:
            builder.add_table(["Security Aspect", "Details"], resolve_kv_rows(sec_rows))
    if security_props:
        builder.add_table(["Key", "Value"], resolve_kv_rows(security_props))
    else:
        builder.add_paragraph("No explicit security properties found.", italic=True)

    # -------------------------------------------------------------------------
    # 5.7 Groovy Scripts — one-line summary per script; collapsible source code
    # -------------------------------------------------------------------------
    builder.add_heading("5.7 Groovy Scripts", 2)
    groovy_ai = get_dict("groovy_scripts")

    groovy_script_ai: Dict[str, Dict[str, Any]] = {}
    if isinstance(groovy_ai.get("scripts"), list):
        for item in groovy_ai.get("scripts") or []:
            if isinstance(item, dict):
                nm = str(item.get("name", "")).strip()
                if nm:
                    groovy_script_ai[nm.lower()] = item

    groovy_overview = _polish_prose(str(groovy_ai.get("overview") or "").strip())
    if not groovy_overview and groovy_scripts:
        names = ", ".join(
            str(s.get("file_name") or s.get("name") or "script") for s in groovy_scripts[:4]
        )
        groovy_overview = (
            f"Groovy scripts ({names}) complement XSLT mappings by enforcing header and property rules "
            f"that are impractical to model declaratively, including CSID/PIH whitespace handling for ZATCA processing."
            if integration_profile.get("is_einvoice")
            else (
                f"Groovy scripts ({names}) provide concise imperative logic for payload and header handling "
                f"alongside the BPMN mappings and ProcessDirect routes in this iFlow."
            )
        )
    elif not groovy_overview:
        groovy_overview = (
            "Groovy scripts extend the BPMN model with concise logic for payload hygiene, headers, "
            "and logging where mappings alone are insufficient."
        )
    builder.add_heading("Groovy Scripts", 3)
    builder.add_paragraph(_cap_to_two_sentences(groovy_overview))

    if groovy_scripts:
        used_descriptions: set = set()
        for idx, script in enumerate(groovy_scripts, start=1):
            script_name = str(script.get("file_name") or script.get("name") or f"Script {idx}")
            content = str(script.get("content", "") or "")
            script_line = resolve_groovy_script_description(script, groovy_script_ai)
            if script_line in used_descriptions:
                script_line = f"{script_line.rstrip('.')} ({script_name})."
            used_descriptions.add(script_line)

            builder.add_heading(f"{idx}. {script_name}", 3, collapsed=False)
            builder.add_paragraph(script_line)

            builder.add_heading("Code", 4, collapsed=True)
            if content.strip():
                builder.add_code_block(content, "Groovy", max_lines=None)
            else:
                builder.add_paragraph("No script content available.", italic=True)
    else:
        builder.add_paragraph("No Groovy scripts in this integration flow.", italic=True)

    # -------------------------------------------------------------------------
    # 5.8 Error Handling & Logging
    # -------------------------------------------------------------------------
    builder.add_heading("5.8 Error Handling & Logging", 2)
    error_ai = get_dict("error_handling")
    exception_catalog = parser.extract_exception_flow_catalog()
    aspect_rows = build_error_handling_aspect_rows(error_ai, exception_catalog)
    if aspect_rows:
        builder.add_table(["Aspect", "Details"], resolve_kv_rows(aspect_rows))

    diagram_by_title: Dict[str, bytes] = {
        title: img for title, img in exception_subprocess_diagrams
    }
    if not diagram_by_title and "exception_subprocess" in diagram_bytes:
        if exception_catalog:
            diagram_by_title[exception_catalog[0].get("diagram_title", "")] = diagram_bytes[
                "exception_subprocess"
            ]
        else:
            diagram_by_title["Exception Subprocess"] = diagram_bytes["exception_subprocess"]

    for entry in exception_catalog:
        flow_label = entry.get("flow_label") or "Exception Subprocess"
        diagram_title = entry.get("diagram_title") or flow_label
        figure_caption = normalize_figure_caption(
            entry.get("figure_caption") or f"{flow_label} Exception Subprocess Diagram"
        )
        exc_img = diagram_by_title.get(diagram_title)

        if exc_img:
            builder.add_image(exc_img, width=5.4, caption=figure_caption)

        flow_rows = build_exception_flow_detail_rows([entry])
        if flow_rows:
            builder.add_table(["Exception Flow", "Key Steps", "Summary"], flow_rows)

    if not exception_catalog and not aspect_rows:
        builder.add_paragraph("No exception subprocess configuration found.", italic=True)

    # -------------------------------------------------------------------------
    # 6. Version and Metadata
    # -------------------------------------------------------------------------
    print("   [8/10] Version and Metadata...")
    builder.add_page_break()
    builder.add_heading("6. Version and Metadata", 1)
    meta_rows = build_metadata_table_rows(
        metadata,
        get_dict("metadata"),
        project_metadata,
    )
    if meta_rows:
        builder.add_table(["Key", "Value"], meta_rows)
    else:
        builder.add_paragraph("No metadata found in the integration flow.", italic=True)

    # -------------------------------------------------------------------------
    # 7. Appendix
    # -------------------------------------------------------------------------
    print("   [9/10] Appendix...")
    builder.add_page_break()
    builder.add_heading("7. Appendix", 1)
    appendix = get_dict("appendix")

    artifacts = [f"iFlow: {iflow_name}.iflw"]
    artifacts.extend([f"Groovy Script: {s.get('file_name', 'Unknown')}" for s in groovy_scripts])
    artifacts.extend([f"Schema: {s.get('file_name', 'Unknown')}" for s in schemas])
    artifacts.append(f"Message Flows: {len(message_flows)}")
    artifacts.append(f"Sequence Flows: {len(sequence_flows)}")
    artifacts.append(f"Mapping Activities: {len(mapping_props)}")

    appendix_artifacts = appendix.get("artifacts", [])
    if isinstance(appendix_artifacts, list):
        artifacts.extend([str(item) for item in appendix_artifacts])

    builder.add_heading("7.1 Technical Artifacts", 2)
    builder.add_bullet_list(artifacts)

    if schemas:
        builder.add_heading("7.2 Schemas", 2)
        schema_rows = []
        for schema in schemas:
            schema_rows.append([
                str(schema.get("file_name", "")),
                str(schema.get("target_namespace", "")),
                str(len(schema.get("elements", []))) if isinstance(schema.get("elements"), list) else "0",
                str(len(schema.get("complex_types", []))) if isinstance(schema.get("complex_types"), list) else "0",
            ])
        builder.add_table(["File", "Namespace", "Elements", "Complex Types"], schema_rows)

    if parameters:
        builder.add_heading("7.3 Externalized Parameters", 2)
        param_rows = [[str(k), str(v)] for k, v in parameters.items()]
        builder.add_table(["Parameter", "Value"], param_rows)

    if is_extended_scope:
        glossary = appendix.get("glossary", []) if isinstance(appendix.get("glossary"), list) else []
        if glossary:
            builder.add_heading("7.4 Glossary", 2)
            builder.add_bullet_list([str(item) for item in glossary])

        references = appendix.get("references", "")
        if references:
            builder.add_heading("7.5 References", 2)
            builder.add_paragraph(str(references))

        if ai_stats:
            builder.add_heading("7.6 Generation Statistics", 2)
            stat_rows = [
                ["API Calls", str(ai_stats.get("api_calls", 0))],
                ["Batch Calls", str(ai_stats.get("batch_calls", 0))],
                ["Cache Hits", str(ai_stats.get("cache_hits", 0))],
                ["Cache Hit Rate", f"{ai_stats.get('cache_hit_rate', 0)}%"],
                ["Failures", str(ai_stats.get("failures", 0))],
            ]
            builder.add_table(["Statistic", "Value"], stat_rows)

        if file_type_summary:
            builder.add_heading("7.7 File Type Summary", 2)
            type_rows = [[str(ext), str(count)] for ext, count in file_type_summary.items()]
            builder.add_table(["File Type", "Count"], type_rows)

        if all_files:
            builder.add_heading("7.8 File Inventory", 2)
            inventory_rows: List[List[str]] = []
            max_inventory_rows = 160
            sorted_files = sorted(
                all_files,
                key=lambda item: str(item.get("relative_path", "")).lower(),
            )
            for entry in sorted_files[:max_inventory_rows]:
                inventory_rows.append(
                    [
                        str(entry.get("relative_path", "")),
                        str(entry.get("category", "")),
                        str(entry.get("extension", "")),
                        str(entry.get("size_bytes", "")),
                    ]
                )

            builder.add_table(["File", "Category", "Type", "Size (bytes)"], inventory_rows)
            if len(sorted_files) > max_inventory_rows:
                builder.add_paragraph(
                    f"Inventory truncated in document view: showing {max_inventory_rows} of "
                    f"{len(sorted_files)} files.",
                    italic=True,
                )

        if artifact_coverage or text_artifacts:
            builder.add_heading("7.9 Artifact Evidence", 2)

            if artifact_coverage:
                builder.add_table(
                    ["Artifact Coverage Aspect", "Details"],
                    dict_to_rows(
                        {
                            "analyzed_file_types": artifact_coverage.get("analyzed_file_types", []),
                            "critical_non_iflow_artifacts": artifact_coverage.get(
                                "critical_non_iflow_artifacts", []
                            ),
                            "observations": artifact_coverage.get("observations", []),
                        }
                    ),
                )

            if text_artifacts:
                evidence_rows: List[List[str]] = []
                for artifact in text_artifacts[:60]:
                    signals = artifact.get("signal_lines", [])
                    signal_text = (
                        " | ".join([str(line) for line in signals[:2]])
                        if isinstance(signals, list)
                        else ""
                    )
                    evidence_rows.append(
                        [
                            str(artifact.get("relative_path", "")),
                            str(artifact.get("category", "")),
                            signal_text,
                        ]
                    )

                builder.add_table(["File", "Category", "Evidence Snippets"], evidence_rows)

    print("   [10/10] Finalizing...")
    output_path = builder.save()

    print("\n" + "=" * 70)
    print(f"  [OK] Document generated: {output_path}")
    print("=" * 70)
    return output_path


# Backward compatibility for older imports
build_specification = build_specification_document