"""Extract text and table samples. Never evaluate macros or formulas."""
import zipfile
from .archives import validate_zip


def inspect(path):
    if path.suffix == ".pdf":
        import pymupdf
        with pymupdf.open(path, filetype="pdf") as doc:
            if doc.needs_pass:
                raise ValueError("encrypted")
            return "PDF", f"{len(doc)} 页\n" + "\n".join(doc[i].get_text()[:2000] for i in range(min(len(doc), 5)))
    if path.suffix == ".xls":
        import xlrd
        book = xlrd.open_workbook(path, on_demand=True)
        try:
            sheet = book.sheet_by_index(0)
            return "Excel", sheet.name + "\n" + "\n".join(
                str(sheet.row_values(i, 0, 20)) for i in range(min(20, sheet.nrows)))
        finally:
            book.release_resources()
    with zipfile.ZipFile(path) as z:
        validate_zip(z)
        if path.suffix == ".docx":
            from defusedxml import ElementTree
            root = ElementTree.fromstring(z.read("word/document.xml"))
            return "Word", "\n".join("".join(p.itertext()) for p in root.iter() if p.tag.endswith("}p"))
    import openpyxl
    book = openpyxl.load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        lines = []
        for sheet in book.worksheets[:3]:
            lines.append(sheet.title)
            for row in sheet.iter_rows(max_row=20, max_col=20, values_only=True):
                lines.append(" | ".join(str(v)[:100] if v is not None else "" for v in row).rstrip(" |"))
        return "Excel", "\n".join(lines)
    finally:
        book.close()
