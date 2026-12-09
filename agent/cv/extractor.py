"""CV extraction — reads DOCX or PDF and returns structured text + metadata.

Does not modify the original file.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

# CV search order: project-local cv/ dir first, then common locations
_CV_SEARCH_NAMES = [
    "cv.docx", "cv.doc", "resume.docx", "curriculum.docx",
    "cv.pdf", "resume.pdf", "curriculum.pdf",
    "AndresGonzalez_cv.docx",   # found in home/Downloads
]

_CV_SEARCH_DIRS: list[Path] = [
    Path.cwd() / "cv",
    Path.cwd(),
    Path.home() / "Downloads",
    Path.home() / "Documents",
    Path.home() / "autoApply" / "all resumes" / "default",
]


@dataclass
class CVDocument:
    source_path: Path
    full_text: str
    sections: dict[str, str] = field(default_factory=dict)
    format: str = ""  # "docx" or "pdf"


def find_cv() -> Optional[Path]:
    """Search known locations for a CV file. Returns the first match."""
    for directory in _CV_SEARCH_DIRS:
        if not directory.exists():
            continue
        # Exact name matches first
        for name in _CV_SEARCH_NAMES:
            candidate = directory / name
            if candidate.exists():
                log.info("CV found: %s", candidate)
                return candidate
        # Then any .docx or .pdf in the dir
        for suffix in (".docx", ".pdf", ".doc"):
            for f in sorted(directory.iterdir()):
                if f.suffix.lower() == suffix and any(
                    kw in f.name.lower() for kw in ("cv", "resume", "curriculum")
                ):
                    log.info("CV found (pattern match): %s", f)
                    return f
    return None


def extract_cv(path: Path) -> CVDocument:
    """Read a CV file and return a CVDocument with text and sections."""
    suffix = path.suffix.lower()
    if suffix in (".docx", ".doc"):
        return _extract_docx(path)
    elif suffix == ".pdf":
        return _extract_pdf(path)
    else:
        raise ValueError(f"Unsupported CV format: {suffix}")


def _extract_docx(path: Path) -> CVDocument:
    from docx import Document

    doc = Document(str(path))

    _SECTION_HEADINGS = {
        "experience", "work experience", "experiencia", "experiencia laboral",
        "experiencia profesional",
        "education", "educación", "educacion", "formación",
        "skills", "habilidades", "competencias", "tecnologías", "skills adicionales",
        "summary", "perfil", "sobre mí", "about",
        "projects", "proyectos",
        "certifications", "certificaciones",
        "languages", "idiomas",
        "contact", "contacto",
    }

    # Collect all text in document order: paragraphs + table cells
    all_lines: list[str] = []

    def _add_para(para) -> None:
        text = para.text.strip()
        if text:
            all_lines.append(text)

    # Regular paragraphs
    for para in doc.paragraphs:
        _add_para(para)

    # Tables (many CV templates put everything in a table)
    seen_texts: set[str] = set()
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                cell_text = cell.text.strip()
                if cell_text and cell_text not in seen_texts:
                    seen_texts.add(cell_text)
                    # Cell may contain multiple paragraphs
                    for para in cell.paragraphs:
                        _add_para(para)

    if not all_lines:
        # Fallback: get raw text from each table cell without paragraph splitting
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    t = cell.text.strip()
                    if t and t not in seen_texts:
                        seen_texts.add(t)
                        for line in t.splitlines():
                            if line.strip():
                                all_lines.append(line.strip())

    # Parse sections
    sections: dict[str, str] = {}
    current_section = "header"
    section_lines: list[str] = []

    for text in all_lines:
        is_heading = text.lower() in _SECTION_HEADINGS or (
            text.upper() == text and len(text) < 40 and text.replace(" ", "").isalpha()
        )
        if is_heading:
            if section_lines:
                sections[current_section] = "\n".join(section_lines)
            current_section = text.lower()
            section_lines = []
        else:
            section_lines.append(text)

    if section_lines:
        sections[current_section] = "\n".join(section_lines)

    full_text = "\n".join(all_lines)
    return CVDocument(source_path=path, full_text=full_text, sections=sections, format="docx")


def _extract_pdf(path: Path) -> CVDocument:
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
        full_text = "\n".join(pages)
    except Exception as exc:
        log.warning("pypdf extraction failed (%s), trying pdfminer", exc)
        try:
            from pdfminer.high_level import extract_text as pdfminer_extract
            full_text = pdfminer_extract(str(path))
        except Exception as exc2:
            raise RuntimeError(f"Cannot extract PDF text: {exc2}") from exc2

    # Basic section parsing from text
    sections: dict[str, str] = {}
    current = "header"
    lines_buf: list[str] = []
    _HEADINGS = {
        "experience", "education", "skills", "summary", "projects",
        "certifications", "languages", "contact",
        "experiencia", "educación", "habilidades", "perfil",
        "proyectos", "certificaciones", "idiomas", "contacto",
    }
    for line in full_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower() in _HEADINGS or (
            len(stripped) < 30 and stripped.upper() == stripped and stripped.isalpha()
        ):
            sections[current] = "\n".join(lines_buf)
            current = stripped.lower()
            lines_buf = []
        else:
            lines_buf.append(stripped)
    sections[current] = "\n".join(lines_buf)

    return CVDocument(source_path=path, full_text=full_text, sections=sections, format="pdf")
