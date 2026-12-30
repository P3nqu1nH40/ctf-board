"""Sample local media using bundled FFmpeg and a local Whisper model."""
import subprocess
from pathlib import Path


def inspect(path):
    from imageio_ffmpeg import get_ffmpeg_exe
    from PIL import Image, ImageDraw
    import numpy as np
    video = path.suffix in (".mp4", ".mov", ".mkv", ".webm", ".avi")
    formats = "mov,matroska,webm,avi,mp3,flac,ogg,wav,aac"
    cmd = [get_ffmpeg_exe(), "-nostdin", "-v", "error", "-threads", "1",
           "-protocol_whitelist", "file,pipe", "-format_whitelist", formats, "-i", str(path), "-t", "30"]
    def extract(*opts):
        return subprocess.run([*cmd, *opts], timeout=10, stderr=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, check=False).returncode == 0
    lines = []
    if video:
        extract("-an", "-vf", "select=not(mod(n\\,125)),scale=640:-2", "-fps_mode", "vfr", "-frames:v", "4", "out/frame-%02d.jpg")
        lines.append("抽帧 " + str(len(list(Path("out").glob("frame*")))))
        if extract("-map", "0:s:0", "-f", "srt", "sample.srt"):
            lines.append("字幕 " + Path("sample.srt").read_bytes()[:3000].decode(errors="replace"))
    if extract("-vn", "-ar", "16000", "-ac", "1", "-f", "s16le", "sample.raw"):
        pcm = np.fromfile("sample.raw", dtype="<i2", count=480000).astype("float32") / 32768
        if pcm.size >= 640:
            canvas = Image.new("RGB", (640, 128), "#10212e")
            draw = ImageDraw.Draw(canvas)
            for x, chunk in enumerate(np.array_split(pcm, 640)):
                h = int(np.abs(chunk).max() * 63)
                draw.line((x, 64-h, x, 64+h), fill="#62dcc4")
            canvas.save("out/waveform.png")
            lines.append(f"音频采样 {len(pcm)/16000:.1f} 秒")
            try:
                from faster_whisper import WhisperModel
                model = WhisperModel(str(Path(__file__).parent / "models/whisper-tiny"),
                                     device="cpu", compute_type="int8", cpu_threads=2, local_files_only=True)
                parts, _ = model.transcribe(pcm, beam_size=1, vad_filter=False)
                lines.append("语音识别 · " + ("".join(p.text for p in parts) or "无"))
            except Exception as exc:
                lines.append("语音识别不可用 · " + type(exc).__name__)
    if not lines:
        raise ValueError("unsupported")
    return "视频" if video else "音频", "\n".join(lines)
