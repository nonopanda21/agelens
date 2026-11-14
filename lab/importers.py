"""Reading CVs, ads and case pairs from TXT, PDF, DOCX, pasted text and CSV."""
import csv
import io
import os
import re

MIN_CHARS = 20   # fewer visible characters than this is treated as "no text extracted"
ID_RE = re.compile(r"^[\w.\-]{1,64}$")   # \w includes Chinese characters


class ImportFail(Exception):
    pass


def decode_text(data):
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ImportFail("文件编码无法识别（请保存为 UTF-8 或 GBK）")


def clean(text):
    """Normalise line endings only; the wording itself is kept as it is."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")


def visible_len(text):
    return len(re.sub(r"\s", "", text or ""))


def check_text(text, what="正文"):
    text = clean(text or "")
    if visible_len(text) < MIN_CHARS:
        raise ImportFail(f"{what}为空或过短（少于 {MIN_CHARS} 个字符），未导入")
    return text


def id_from_filename(filename):
    stem = os.path.splitext(os.path.basename(filename or ""))[0].strip()
    stem = re.sub(r"[^\w.\-]+", "_", stem).strip("_")[:64]
    return stem


def valid_id(value):
    return bool(value) and bool(ID_RE.match(value))


def extract_file(filename, data):
    ext = os.path.splitext(filename or "")[1].lower()
    if ext == ".txt":
        text = decode_text(data)
    elif ext == ".pdf":
        text = _pdf(data)
    elif ext == ".docx":
        text = _docx(data)
    else:
        raise ImportFail(f"不支持的文件类型 {ext or '(无扩展名)'}，只支持 TXT、PDF、DOCX")
    return check_text(text, "提取到的文字")


def _pdf(data):
    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                raise ImportFail("PDF 已加密，无法读取")
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    except ImportFail:
        raise
    except Exception as exc:
        raise ImportFail(f"PDF 无法读取：{exc.__class__.__name__}")
    if visible_len(text) < MIN_CHARS:
        raise ImportFail("PDF 中提取不到文字，可能是扫描件或图片。请改用粘贴文本，或先做文字识别（OCR）后再导入。")
    return text


def _docx(data):
    import docx
    try:
        doc = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ImportFail(f"DOCX 无法读取：{exc.__class__.__name__}")
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            cells = []
            for cell in row.cells:
                if not cells or cell.text != cells[-1]:   # merged cells repeat
                    cells.append(cell.text)
            parts.append("\t".join(cells))
    return "\n".join(parts)


def read_csv(data, required):
    text = decode_text(data)
    reader = csv.DictReader(io.StringIO(text))
    header = [(h or "").strip().lstrip("﻿") for h in (reader.fieldnames or [])]
    missing = [c for c in required if c not in header]
    if missing:
        raise ImportFail("CSV 缺少列：" + "、".join(missing) + "（需要：" + ", ".join(required) + "）")
    reader.fieldnames = header
    rows = []
    for i, row in enumerate(reader, start=2):
        rows.append((i, {k: (row.get(k) or "") for k in header}))
    return rows
