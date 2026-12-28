"""第二部分只需要这些路径和参数，不读取个人密钥。"""
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
PDF_DIR = DATA / "reports"
CACHE_DIR = DATA / "cache"
EXPORT_DIR = DATA / "markdown"
IMAGE_DIR = DATA / "images"
MAX_TABLE_CHARS = 1000
MAX_HEADER_ROWS = 3
ENABLE_IMAGE_OCR = True
MIN_IMAGE_SIDE = 60
MIN_IMAGE_AREA_RATIO = 0.006
MIN_OCR_CHARS = 4
OCR_MIN_SCORE = 0.5
CHUNK_SIZE = 520
CHUNK_OVERLAP = 80
MIN_CHUNK_SIZE = 60

def report():
    """定位第一部分已经放好的分众年报，防止误用其他报告。"""
    files = [p for p in PDF_DIR.glob("*") if p.suffix.lower() == ".pdf" and "分众" in p.name]
    if len(files) != 1:
        raise SystemExit("请在 data/reports 放一份文件名含“分众”的年报 PDF。")
    return files[0]

