#!/usr/bin/env python3
"""Extract text from uploaded files (Excel, CSV, PDF, Word, text) for the SMM Generator agent."""

from __future__ import annotations

import csv
import io
import sys
from pathlib import Path


def extract(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xls"}:
        return _from_excel(path)
    if suffix == ".csv":
        return _from_csv(path)
    if suffix == ".pdf":
        return _from_pdf(path)
    if suffix in {".docx", ".doc"}:
        return _from_word(path)
    if suffix in {".txt", ".md", ".markdown"}:
        return path.read_text(encoding="utf-8", errors="replace")
    # Fallback: try reading as text
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return f"[Cannot read {path.name}: {e}]"


def _from_excel(path: Path) -> str:
    try:
        from openpyxl import load_workbook
    except ImportError:
        return "[openpyxl not installed: pip install openpyxl]"

    wb = load_workbook(path, read_only=True, data_only=True)
    parts: list[str] = []
    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        rows: list[str] = []
        for row in ws.iter_rows(values_only=True):
            cells = [str(c) if c is not None else "" for c in row]
            if any(c.strip() for c in cells):
                rows.append(" | ".join(cells))
        if rows:
            parts.append(f"=== Sheet: {sheet_name} ===\n" + "\n".join(rows))
    wb.close()
    return "\n\n".join(parts) if parts else "[Empty workbook]"


def _from_csv(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        reader = csv.reader(io.StringIO(text))
        rows = [" | ".join(row) for row in reader if any(c.strip() for c in row)]
        return "\n".join(rows) if rows else "[Empty CSV]"
    except Exception as e:
        return f"[CSV read error: {e}]"


def _from_pdf(path: Path) -> str:
    # Try pdfplumber first, then PyMuPDF, then pdfminer
    try:
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            pages = []
            for i, page in enumerate(pdf.pages, 1):
                text = page.extract_text() or ""
                # also extract tables
                tables = page.extract_tables()
                table_text = ""
                for table in tables:
                    for row in table:
                        if row and any(cell for cell in row if cell):
                            table_text += " | ".join(str(c or "") for c in row) + "\n"
                combined = text
                if table_text:
                    combined += f"\n[Tables on page {i}]\n{table_text}"
                if combined.strip():
                    pages.append(f"--- Page {i} ---\n{combined.strip()}")
            return "\n\n".join(pages) if pages else "[Empty PDF]"
    except ImportError:
        pass

    try:
        import fitz  # PyMuPDF
        doc = fitz.open(path)
        pages = []
        for i, page in enumerate(doc, 1):
            text = page.get_text()
            if text.strip():
                pages.append(f"--- Page {i} ---\n{text.strip()}")
        doc.close()
        return "\n\n".join(pages) if pages else "[Empty PDF]"
    except ImportError:
        pass

    return (
        "[PDF extraction requires pdfplumber or PyMuPDF.\n"
        "Install: pip install pdfplumber   OR   pip install pymupdf]"
    )


def _from_word(path: Path) -> str:
    try:
        from docx import Document
    except ImportError:
        return "[python-docx not installed: pip install python-docx]"

    doc = Document(path)
    parts: list[str] = []

    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style = para.style.name if para.style else ""
        if "Heading" in style:
            level = "".join(c for c in style if c.isdigit()) or "1"
            parts.append(f"{'#' * int(level)} {text}")
        else:
            parts.append(text)

    # Tables
    for table in doc.tables:
        rows = []
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                rows.append(" | ".join(cells))
        if rows:
            parts.append("[Table]\n" + "\n".join(rows))

    return "\n\n".join(parts) if parts else "[Empty document]"


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python extract.py <file>", file=sys.stderr)
        sys.exit(1)

    path = Path(sys.argv[1])
    if not path.exists():
        # Try relative to Inbox/
        inbox_path = Path(__file__).parent / "Inbox" / sys.argv[1]
        if inbox_path.exists():
            path = inbox_path
        else:
            print(f"File not found: {sys.argv[1]}", file=sys.stderr)
            sys.exit(1)

    result = extract(path)
    print(result)


if __name__ == "__main__":
    main()
