"""Metadata and offline OCR."""
import warnings


def inspect(path):
    from PIL import Image, ExifTags
    Image.MAX_IMAGE_PIXELS = 20_000_000
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    with Image.open(path, formats=("PNG", "JPEG", "WEBP", "GIF", "BMP")) as im:
        kind = f"{im.format} · {im.width}×{im.height}"
        lines = [f"{ExifTags.TAGS.get(k,k)} = {str(v)[:160]}" for k, v in list(im.getexif().items())[:16]]
        lines.extend(f"{k} = {v[:160]}" for k, v in list(im.info.items())[:8] if isinstance(v, str))
        im.thumbnail((1600,1600))
        try:
            import numpy as np
            from rapidocr_onnxruntime import RapidOCR
            engine = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
            rows, _ = engine(np.asarray(im.convert("RGB"))[:, :, ::-1].copy())
            lines.insert(0, "OCR · " + ("\n".join(row[1] for row in (rows or [])[:60]) or "未识别到文字"))
        except Exception as exc:
            lines.insert(0, "OCR 不可用 · " + type(exc).__name__)
    return kind, "\n".join(lines)


IMAGE_LIMIT = 5 * 1024 * 1024


def image_attachment(root, task):
    part = task.get("preview")
    if not part:
        return None
    entry = task["files"][part["index"] - 1]
    if not 0 < entry["size"] <= IMAGE_LIMIT:
        return None
    # Use only the current attachment, including when resuming at a nonzero offset.
    folder = root / "tasks" / task["id"] / "attachments"
    path = folder / entry["name"]
    if folder.parent.parent != root / "tasks" or path.resolve().parent != folder:
        raise ValueError("图片附件路径无效")
    with path.open("rb") as f:
        head = f.read(12)
        if head.startswith(b"\xff\xd8\xff"):
            ext = ".jpg"
        elif head.startswith(b"\x89PNG\r\n\x1a\n"):
            ext = ".png"
        elif head[:4] == b"RIFF" and head[8:] == b"WEBP":
            ext = ".webp"
        else:
            return None
        data = head + f.read(IMAGE_LIMIT + 1 - len(head))
    if len(data) != entry["size"]:
        raise ValueError("图片附件大小已变化")
    return ext, data
