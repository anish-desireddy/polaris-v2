"""Resume validation and storage.

Uploads are validated by extension, declared type, size, and PDF magic bytes.
Files are stored with random names under a private media root and are only
served by an authorized download view. Uploaded files are never executed.
"""

from __future__ import annotations

import logging
import os
import re

from django.conf import settings
from django.core.exceptions import ValidationError

logger = logging.getLogger("applications.documents")

PDF_CONTENT_TYPES = {"application/pdf", "application/x-pdf", "application/octet-stream", ""}


def validate_resume_upload(uploaded) -> None:
    if uploaded is None:
        raise ValidationError("Choose a PDF resume to upload.")
    name = os.path.basename(uploaded.name or "")
    if not name.lower().endswith(".pdf"):
        raise ValidationError("Resumes must be PDF files.")
    if uploaded.size > settings.MAX_RESUME_BYTES:
        limit_mb = settings.MAX_RESUME_BYTES / (1024 * 1024)
        raise ValidationError(f"The file is too large. The maximum size is {limit_mb:.0f} MB.")
    content_type = (getattr(uploaded, "content_type", "") or "").lower()
    if content_type not in PDF_CONTENT_TYPES:
        raise ValidationError("The uploaded file is not a PDF.")
    header = uploaded.read(5)
    uploaded.seek(0)
    if header != b"%PDF-":
        raise ValidationError("The file does not appear to be a valid PDF.")
    if uploaded.size == 0:
        raise ValidationError("The uploaded file is empty.")


def extract_resume_text(uploaded, max_pages: int = 5, max_chars: int = 18000) -> str:
    """Best-effort text extraction for matching; never required for upload."""
    try:
        from pypdf import PdfReader

        uploaded.seek(0)
        reader = PdfReader(uploaded)
        chunks = []
        for page in reader.pages[:max_pages]:
            chunks.append(page.extract_text() or "")
        uploaded.seek(0)
        text = re.sub(r"\s+", " ", " ".join(chunks)).strip()
        return text[:max_chars]
    except Exception as exc:
        # A malformed PDF must not block an upload. Log one line without a
        # stack trace; text extraction is an optional matching enhancement.
        logger.info("Resume text extraction skipped: %s", type(exc).__name__)
        try:
            uploaded.seek(0)
        except Exception:
            pass
        return ""


def save_resume(student, uploaded):
    from .models import UploadedDocument

    validate_resume_upload(uploaded)
    resume_text = extract_resume_text(uploaded)
    original_name = os.path.basename(uploaded.name or "resume.pdf")[:255]
    document = UploadedDocument.objects.create(
        student=student,
        kind=UploadedDocument.Kind.RESUME,
        file=uploaded,
        original_name=original_name,
        content_type=(getattr(uploaded, "content_type", "") or "application/pdf")[:100],
        size=uploaded.size,
        resume_text=resume_text,
        is_active=True,
    )
    return document
