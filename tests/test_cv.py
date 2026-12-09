"""Tests for CV extraction and generation."""
import tempfile
from pathlib import Path
import pytest

from agent.cv.extractor import CVDocument, extract_cv, find_cv


def _make_docx(path: Path, text: str = "Hello world") -> Path:
    from docx import Document
    doc = Document()
    doc.add_paragraph(text)
    doc.save(str(path))
    return path


def test_find_cv_in_cv_dir(monkeypatch, tmp_path):
    """find_cv() finds cv.docx in the cv/ subdirectory."""
    cv_dir = tmp_path / "cv"
    cv_dir.mkdir()
    cv_file = cv_dir / "cv.docx"
    _make_docx(cv_file, "My CV content")

    # Patch search dirs to include tmp_path
    import agent.cv.extractor as ext_module
    monkeypatch.setattr(ext_module, "_CV_SEARCH_DIRS", [cv_dir, tmp_path])

    found = find_cv()
    assert found is not None
    assert found == cv_file


def test_find_cv_returns_none_when_no_cv(monkeypatch, tmp_path):
    import agent.cv.extractor as ext_module
    monkeypatch.setattr(ext_module, "_CV_SEARCH_DIRS", [tmp_path])
    assert find_cv() is None


def test_extract_docx_basic(tmp_path):
    cv_file = tmp_path / "cv.docx"
    from docx import Document
    doc = Document()
    doc.add_heading("Skills", level=1)
    doc.add_paragraph("Python, SQL, Docker")
    doc.add_heading("Experience", level=1)
    doc.add_paragraph("Software Engineer at Acme, 2020-2023")
    doc.save(str(cv_file))

    result = extract_cv(cv_file)
    assert result.format == "docx"
    assert "Python" in result.full_text
    assert "Software Engineer" in result.full_text
    assert isinstance(result.sections, dict)


def test_extract_docx_has_full_text(tmp_path):
    cv_file = tmp_path / "resume.docx"
    _make_docx(cv_file, "Andrés González\nSoftware Engineer\nPython, FastAPI")
    result = extract_cv(cv_file)
    assert "Andrés" in result.full_text


def test_extract_unsupported_format(tmp_path):
    bad_file = tmp_path / "cv.xlsx"
    bad_file.write_text("not a cv")
    with pytest.raises(ValueError, match="Unsupported"):
        extract_cv(bad_file)


def test_generate_docx_produces_file(tmp_path):
    from agent.cv.extractor import CVDocument
    from agent.cv.generator import generate_tailored_cv

    # Create a template docx
    from docx import Document
    template = tmp_path / "cv" / "cv.docx"
    template.parent.mkdir()
    doc = Document()
    doc.add_paragraph("John Doe")
    doc.add_paragraph("Software Engineer")
    doc.save(str(template))

    cv_doc = CVDocument(
        source_path=template,
        full_text="John Doe\nSoftware Engineer",
        sections={"header": "John Doe\nSoftware Engineer"},
        format="docx",
    )

    adapted = {"header": "John Doe\nSenior Software Engineer"}
    out_dir = tmp_path / "output"
    result = generate_tailored_cv(cv_doc, adapted, out_dir, "abc123", "Test Corp")

    assert result.exists()
    assert result.suffix == ".docx"
    assert "Test_Corp" in result.name or "TestCorp" in result.name or "Test" in result.name
