"""CV generation worker for Job Hunter AI.

This worker can run independently of the Local AI Orchestrator.
It handles CV modification using python-docx.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional
from docx import Document
from docx.shared import RGBColor


@dataclass
class CVEnv:
    name: str
    replaced_text: str


@dataclass
class CVResult:
    success: bool
    output_path: Optional[str] = None
    error: Optional[str] = None


class CVWorker:
    """Worker that generates tailored CVs from a template."""

    TEMPLATE_PATH = "cv/cv.docx"

    def __init__(self) -> None:
        self.doc: Optional[Document] = None

    def run(self, env: CVEnv) -> CVResult:
        """Generate a tailored CV from the template."""
        try:
            if not os.path.exists(self.TEMPLATE_PATH):
                return CVResult(success=False, error=f"Template not found: {self.TEMPLATE_PATH}")

            self.doc = Document(self.TEMPLATE_PATH)
            output_name = f"cv/{env.name} CV.docx"

            if os.path.exists(output_name):
                return CVResult(success=True, output_path=output_name)

            for paragraph in self.doc.paragraphs:
                if "waos" in paragraph.text:
                    new_text = paragraph.text.replace("waos", env.replaced_text)
                    paragraph.text = new_text
                    for run in paragraph.runs:
                        run.font.color.rgb = RGBColor(255, 255, 255)

            os.makedirs("cv", exist_ok=True)
            self.doc.save(output_name)

            return CVResult(success=True, output_path=output_name)
        except Exception as exc:  # noqa: BLE001
            return CVResult(success=False, error=str(exc))
