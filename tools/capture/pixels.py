"""Pillow processing in an isolated interpreter. All geometry uses source pixel space."""
from pathlib import Path
import json
import sys
import warnings
import resource

resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
resource.setrlimit(resource.RLIMIT_CPU, (12, 12))
from PIL import Image, ImageDraw, ImageOps

warnings.simplefilter("error", Image.DecompressionBombWarning)
Image.MAX_IMAGE_PIXELS = 18_000_000


def process(src, opts):
    with Image.open(src, formats=("PNG","WEBP","JPEG")) as raw:
        if raw.width > 9000 or raw.height > 9000:
            raise ValueError("dimensions")
        im = ImageOps.exif_transpose(raw).convert("RGB")
    def rect(item):
        if (not isinstance(item,list) or len(item)!=4 or not all(type(x) is int for x in item)
                or not (0 <= item[0] < item[2] <= im.width and 0 <= item[1] < item[3] <= im.height)):
            raise ValueError("invalid coordinates")
        return tuple(item)
    pen = ImageDraw.Draw(im)
    if opts.get("highlight"):
        pen.rounded_rectangle(rect(opts["highlight"]), radius=6, width=3, outline="#ff515f")
    for mask in opts.get("masks", []):
        pen.rectangle(rect(mask),fill="#080b12")
    if opts.get("crop"):
        im=im.crop(rect(opts["crop"]))
    if min(im.size)<32 or max(b-a for a,b in im.getextrema())<6:
        raise ValueError("blank")
    im.thumbnail((2560,4800))
    im.info.clear()
    im.save(src.with_suffix(".clean"),"PNG")


for name in sys.argv[1:]:
    f = Path(name)
    try:
        process(f,json.loads(f.with_suffix(".json").read_text()))
    except Exception:
        continue
