"""CV generator — creates a tailored copy of the original CV.

For DOCX: replaces section content while preserving paragraph styles, fonts,
  colours, and overall layout. Never modifies the template.
For PDF: generates a styled PDF using the adapted text since PDFs cannot be
  structurally edited programmatically without specialised tools.
"""
from __future__ import annotations

import copy
import logging
import shutil
from pathlib import Path
from typing import Optional

from agent.cv.extractor import CVDocument

log = logging.getLogger(__name__)


def generate_tailored_cv(
    original: CVDocument,
    adapted_sections: dict[str, str],
    output_dir: Path,
    offer_id: str,
    company: str,
) -> Path:
    """Generate a tailored CV file and return its path."""
    safe_company = "".join(c for c in company if c.isalnum() or c in " _-")[:40].strip()
    stem = f"CV_{safe_company}_{offer_id}"

    if original.format == "docx":
        return _generate_docx(original, adapted_sections, output_dir, stem)
    else:
        return _generate_pdf_from_text(original, adapted_sections, output_dir, stem)


def _generate_docx(
    original: CVDocument,
    adapted_sections: dict[str, str],
    output_dir: Path,
    stem: str,
) -> Path:
    from docx import Document
    from docx.shared import Pt

    output_path = output_dir / f"{stem}.docx"

    # Work on a deep copy of the document loaded from the source file
    doc = Document(str(original.source_path))

    _SECTION_HEADINGS = set(adapted_sections.keys())

    current_section: Optional[str] = None
    adapted_lines_remaining: list[str] = []
    paragraphs_to_delete: list[int] = []

    # Pass 1: identify which paragraphs to replace
    for i, para in enumerate(doc.paragraphs):
        text = para.text.strip()
        if not text:
            continue

        # Detect section change
        is_heading = (
            para.style.name.startswith("Heading")
            or any(run.bold for run in para.runs if run.text.strip())
        )
        if is_heading and text.lower() in _SECTION_HEADINGS:
            current_section = text.lower()
            new_content = adapted_sections.get(current_section, "")
            adapted_lines_remaining = (
                new_content.splitlines() if isinstance(new_content, str) and new_content else []
            )
        elif current_section and adapted_sections.get(current_section):
            # Replace the content of this paragraph with the next adapted line
            if adapted_lines_remaining:
                new_line = adapted_lines_remaining.pop(0)
                # Preserve the formatting of the first run
                if para.runs:
                    # Clear all runs except the first, set first run text
                    first_run = para.runs[0]
                    first_run.text = new_line
                    for run in para.runs[1:]:
                        run.text = ""
                else:
                    para.text = new_line
            else:
                # Extra paragraph in this section beyond adapted content — clear it
                for run in para.runs:
                    run.text = ""

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    log.info("Tailored DOCX saved: %s", output_path)
    return output_path


def _generate_pdf_from_text(
    original: CVDocument,
    adapted_sections: dict[str, str],
    output_dir: Path,
    stem: str,
) -> Path:
    """Generate a plain-text PDF when the source is a PDF.

    Uses reportlab if available, otherwise produces a plain .txt file
    so the caller always gets a usable output.
    """
    output_path = output_dir / f"{stem}.pdf"

    # Build adapted text: stitch sections in original order
    adapted_full = []
    seen = set()
    for section_name, content in adapted_sections.items():
        if not isinstance(section_name, str) or not isinstance(content, str):
            log.warning("Skipping non-text CV section %r", section_name)
            continue
        seen.add(section_name)
        adapted_full.append(section_name.upper())
        adapted_full.append(content)
        adapted_full.append("")

    adapted_text = "\n".join(adapted_full)

    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
        from reportlab.lib.units import cm
        from reportlab.lib import colors

        doc = SimpleDocTemplate(
            str(output_path),
            pagesize=A4,
            rightMargin=2 * cm,
            leftMargin=2 * cm,
            topMargin=2 * cm,
            bottomMargin=2 * cm,
        )
        styles = getSampleStyleSheet()
        heading_style = ParagraphStyle(
            "SectionHeading",
            parent=styles["Heading2"],
            textColor=colors.HexColor("#1a1a2e"),
            spaceAfter=4,
        )
        body_style = ParagraphStyle(
            "Body",
            parent=styles["Normal"],
            fontSize=10,
            leading=14,
        )
        story = []
        for line in adapted_text.splitlines():
            line = line.strip()
            if not line:
                story.append(Spacer(1, 6))
                continue
            if line == line.upper() and len(line) < 40:
                story.append(Paragraph(line, heading_style))
            else:
                # Escape XML special chars for reportlab
                safe = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                story.append(Paragraph(safe, body_style))

        doc.build(story)
        log.info("Tailored PDF saved: %s", output_path)
        return output_path

    except ImportError:
        log.warning("reportlab not installed; saving the tailored CV as DOCX")
        return _generate_docx_from_sections(adapted_sections, output_dir, stem)
    except Exception as exc:
        log.error("PDF generation failed: %s", exc)
        log.warning("Saving the tailored CV as DOCX instead")
        return _generate_docx_from_sections(adapted_sections, output_dir, stem)


def _generate_docx_from_sections(
    sections: dict[str, str],
    output_dir: Path,
    stem: str,
) -> Path:
    """Build an uploadable DOCX fallback when a PDF renderer is unavailable."""
    from docx import Document
    from docx.shared import Pt

    output_path = output_dir / f"{stem}.docx"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(10)

    for section_name, content in sections.items():
        if not isinstance(section_name, str) or not isinstance(content, str) or not content.strip():
            log.warning("Skipping invalid DOCX fallback section %r", section_name)
            continue
        doc.add_heading(section_name.strip().title(), level=1)
        for paragraph in content.splitlines():
            paragraph = paragraph.strip()
            if paragraph:
                doc.add_paragraph(paragraph)

    doc.save(str(output_path))
    log.info("Tailored DOCX fallback saved: %s", output_path)
    return output_path
