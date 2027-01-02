"""整集拼接导出（G1 mastering）：SRT 字幕 + TTS 配音 + FFmpeg 拼整集。

TTS provider 抽象，三种实现并标注 engine：
- muse 桥接（engine="muse"）：后端只导出台词清单任务（type=tts），
  由 Muse 智能体在对话里生成音频后经 /api/jobs/{id}/result 回填；
- 本地引擎（engine="local:<引擎名>"）：运行时实际探测——edge-tts / espeak /
  espeak-ng 命令、pyttsx3 / edge_tts / gTTS 模块、ffmpeg flite 滤镜；
  flite 只有英文声库，另做中文探针（试合成中文短句，时长过短视为念不了中文）；
- 都没有（engine="none"）：导出降级为仅字幕，产物元数据标注 audio=none，
  绝不静默无声冒充有配音。

拼接：FFmpeg 按镜序 concat，统一 720x1280 / 30fps；源片段短于分镜时长时
尾帧定格补足（tpad clone），长于则裁切。字幕可烧录（burn）或外挂（external，
mov_text 软字幕 + 独立 .srt 文件）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

FPS = 30
RESOLUTION = "720x1280"

_SPEAKER = re.compile(r"^([^：:，。！？\n]{1,12})[：:]\s*(.*)$", re.S)


def export_dir() -> Path:
    return Path(os.getenv("DRAMA_EXPORT_DIR", "./data/exports"))


def parse_dialogue(dialogue: str) -> tuple[str, str]:
    """'林晚：台词' → (说话人, 台词)；无前缀时说话人为空。"""
    m = _SPEAKER.match((dialogue or "").strip())
    if m:
        return m.group(1), m.group(2)
    return "", (dialogue or "").strip()


# ---------------- SRT ----------------

def _srt_time(sec: float) -> str:
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt(shots: list[dict]) -> str:
    """按分镜顺序与每镜时长生成 SRT，时间轴与镜头对齐。"""
    lines, t = [], 0.0
    for i, shot in enumerate(shots, 1):
        dur = float(shot.get("duration_sec") or 5)
        text = (shot.get("dialogue") or "").strip()
        if text:
            lines.append(f"{i}\n{_srt_time(t)} --> {_srt_time(t + dur)}\n{text}\n")
        t += dur
    return "\n".join(lines)


# ---------------- TTS 探测 ----------------

_probe_cache: dict | None = None


def _run(cmd: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _media_duration(path: str) -> float:
    out = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "csv=p=0", path])
    try:
        return float(out.stdout.strip())
    except ValueError:
        return 0.0


def _flite_chinese_probe(workdir: Path) -> bool:
    """flite 只有英文声库：试合成中文短句，产物时长过短即判定念不了中文。

    实测（2026-12-31 本机）：flite 合成「你好世界」产物仅 0.185s（英文对照
    "hello world" 为 1.235s），中文字符基本被跳过，故判不可用。
    """
    probe = workdir / "flite_zh_probe.wav"
    try:
        r = _run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                  "-i", "flite=text='你好世界，这是一个测试':voice=slt",
                  "-t", "5", str(probe)])
        if r.returncode != 0 or not probe.exists():
            return False
        return _media_duration(str(probe)) >= 0.8
    except Exception:  # noqa: BLE001
        return False


def detect_local_tts() -> dict:
    """实际检查本机可用 TTS，返回 {available, engine, checked, notes}。"""
    global _probe_cache
    if _probe_cache is not None:
        return _probe_cache
    checked, notes = [], []
    engine = None

    for cmd in ("edge-tts", "espeak", "espeak-ng"):
        checked.append(f"command:{cmd}")
        if shutil.which(cmd):
            engine = cmd
            break
    if engine is None:
        import importlib.util
        for mod in ("edge_tts", "pyttsx3", "gTTS"):
            checked.append(f"module:{mod}")
            if importlib.util.find_spec(mod):
                engine = mod
                break
    if engine is None:
        checked.append("ffmpeg-filter:flite")
        try:
            filters = _run(["ffmpeg", "-hide_banner", "-filters"]).stdout
            if " flite " in filters or "\n .. flite" in filters or "flite" in filters:
                tmp = Path(os.getenv("TMPDIR", "/tmp")) / "drama-tts-probe"
                tmp.mkdir(parents=True, exist_ok=True)
                if _flite_chinese_probe(tmp):
                    engine = "flite"
                else:
                    notes.append("ffmpeg flite 滤镜存在，但只有英文声库，中文探针"
                                 "产物时长过短，判定念不了中文台词，不可用")
            else:
                notes.append("ffmpeg 无 flite 滤镜")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"flite 探测失败：{type(exc).__name__}")
    _probe_cache = {
        "available": engine is not None,
        "engine": f"local:{engine}" if engine else None,
        "checked": checked,
        "notes": notes,
    }
    return _probe_cache


def synthesize_local(text: str, out_path: Path) -> dict:
    """用本地引擎合成一句台词；不可用时抛 RuntimeError 并写明原因。"""
    info = detect_local_tts()
    if not info["available"]:
        raise RuntimeError("本地 TTS 不可用：" + "；".join(info["notes"] or info["checked"]))
    engine = info["engine"].split(":", 1)[1]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if engine == "flite":
        safe = text.replace("'", "")
        r = _run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                  "-i", f"flite=text='{safe}':voice=slt", str(out_path)])
        if r.returncode != 0:
            raise RuntimeError(f"flite 合成失败：{r.stderr.strip()[:200]}")
    elif engine in ("espeak", "espeak-ng"):
        r = _run([engine, "-v", "zh", "-w", str(out_path), text])
        if r.returncode != 0:
            raise RuntimeError(f"{engine} 合成失败：{r.stderr.strip()[:200]}")
    elif engine == "edge-tts":
        r = _run(["edge-tts", "--text", text, "--write-media", str(out_path)])
        if r.returncode != 0:
            raise RuntimeError(f"edge-tts 合成失败：{r.stderr.strip()[:200]}")
    else:
        raise RuntimeError(f"本地引擎 {engine} 已探测到但未实现合成调用")
    return {"engine": info["engine"], "file": str(out_path),
            "duration_sec": _media_duration(str(out_path))}


# ---------------- FFmpeg 拼接 ----------------

def probe(path: str) -> dict:
    out = _run(["ffprobe", "-v", "error", "-show_format", "-show_streams",
                "-of", "json", path])
    return json.loads(out.stdout or "{}")


def assemble_episode(shots: list[dict], out_path: Path, *,
                     audio_files: dict[int, str] | None = None,
                     srt_path: Path | None = None,
                     subtitle_mode: str = "external") -> dict:
    """按镜序拼接整集。shots[i]['video_ref'] 必须为存在的本地文件（调用方已校验）。

    audio_files: {shot_id: 音频路径}，有则逐镜对齐时长后混入音轨。
    subtitle_mode: burn=烧录 / external=软字幕轨（另存独立 srt）/ none。
    返回 ffprobe 核验信息。
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    inputs: list[str] = []
    filters: list[str] = []
    for i, shot in enumerate(shots):
        inputs += ["-i", str(shot["video_ref"])]
    n = len(shots)
    for i, shot in enumerate(shots):
        dur = float(shot.get("duration_sec") or 5)
        filters.append(
            f"[{i}:v]scale=720:1280:force_original_aspect_ratio=decrease,"
            f"pad=720:1280:(ow-iw)/2:(oh-ih)/2,fps={FPS},"
            f"tpad=stop_mode=clone:stop_duration={dur},trim=0:{dur},"
            f"setpts=PTS-STARTPTS[v{i}]")
    audio_files = audio_files or {}
    has_audio = any(shot["id"] in audio_files for shot in shots)
    if has_audio:
        base = n  # 音频输入紧随视频输入之后编号
        audio_idx = {}
        for shot in shots:
            if shot["id"] in audio_files:
                audio_idx[shot["id"]] = base
                inputs += ["-i", str(audio_files[shot["id"]])]
                base += 1
        for i, shot in enumerate(shots):
            dur = float(shot.get("duration_sec") or 5)
            if shot["id"] in audio_idx:
                filters.append(
                    f"[{audio_idx[shot['id']]}:a]aresample=44100,apad,"
                    f"atrim=0:{dur},asetpts=PTS-STARTPTS[a{i}]")
            else:
                filters.append(
                    f"anullsrc=r=44100:cl=stereo,atrim=0:{dur},"
                    f"asetpts=PTS-STARTPTS[a{i}]")
    concat_in = "".join(f"[v{i}]" for i in range(n))
    if has_audio:
        # concat v=1:a=1 要求输入按段交错 [v0][a0][v1][a1]...，
        # 若先排全部视频再排全部音频，第 2 段的视频会接到音频 pad 上报错
        concat_in = "".join(f"[v{i}][a{i}]" for i in range(n))
        filters.append(f"{concat_in}concat=n={n}:v=1:a=1[vcat][acat]")
    else:
        filters.append(f"{concat_in}concat=n={n}:v=1:a=0[vcat]")
    vlabel = "[vcat]"
    if subtitle_mode == "burn" and srt_path is not None:
        esc = str(srt_path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        filters.append(f"[vcat]subtitles='{esc}'[vout]")
        vlabel = "[vout]"
    cmd = ["ffmpeg", "-y", "-v", "error", *inputs,
           "-filter_complex", ";".join(filters), "-map", vlabel]
    if has_audio:
        cmd += ["-map", "[acat]", "-c:a", "aac"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            str(out_path)]
    r = _run(cmd, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"FFmpeg 拼接失败：{r.stderr.strip()[-500:]}")
    final_path = out_path
    if subtitle_mode == "external" and srt_path is not None:
        soft = out_path.with_name(out_path.stem + "_softsub.mp4")
        cmd2 = ["ffmpeg", "-y", "-v", "error", "-i", str(out_path),
                "-i", str(srt_path), "-map", "0", "-map", "1",
                "-c", "copy", "-c:s", "mov_text", str(soft)]
        r2 = _run(cmd2, timeout=300)
        if r2.returncode == 0:
            soft.replace(out_path)
        # 软字幕轨合入失败时保留无字幕轨版本，独立 srt 仍随包提供（元数据标注）
    info = probe(str(final_path))
    fmt = info.get("format", {})
    vstream = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    return {
        "file": str(final_path),
        "duration_sec": round(float(fmt.get("duration", 0)), 3),
        "size_bytes": int(fmt.get("size", 0)),
        "width": vstream.get("width"),
        "height": vstream.get("height"),
        "has_audio": any(s.get("codec_type") == "audio" for s in info.get("streams", [])),
        "has_subtitle_stream": any(
            s.get("codec_type") == "subtitle" for s in info.get("streams", [])),
    }
