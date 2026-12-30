import argparse
import json
from PIL import Image, ImageOps
import zxingcpp

parser = argparse.ArgumentParser(description="识别本地图片中的二维码或条形码，按 JSON 行输出。")
parser.add_argument("image", help="图片文件")
args = parser.parse_args()
try:
    with Image.open(args.image) as im:
        codes = zxingcpp.read_barcodes(ImageOps.exif_transpose(im).convert("RGB"))
except (OSError, ValueError, Image.DecompressionBombError) as exc:
    parser.exit(1, f"无法读取图片，{exc}\n")
if not codes:
    parser.exit(1, "没有识别到二维码或条形码。\n")
for code in codes:
    print(json.dumps(dict(format=str(code.format), text=code.text, hex=code.bytes.hex()), ensure_ascii=False))
