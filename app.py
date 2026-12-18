"""本地网页服务：上传 → 分析 → 调整 → 导出。"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from koubo import checkup, edit, filler, pipeline, render
from koubo.pipeline import Job, Params, WORK_ROOT

ROOT = Path(__file__).resolve().parent

app = FastAPI(title="口播流水线")
JOBS: dict[str, Job] = {}
LOCK = threading.Lock()
POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="koubo")


def _get(job_id: str) -> Job:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    return job


INT_KEYS = {"min_pause_ms", "keep_pause_ms", "max_chars", "font_size", "margin_v",
            "width", "height", "fps"}
STR_KEYS = {"language", "font", "encoder", "video_mode", "quality"}


def _params_from(payload: dict) -> Params:
    p = Params()
    for key, val in (payload or {}).items():
        if val in (None, ""):
            continue
        if key == "silence_db":
            p.silence_db = float(val)
        elif key in INT_KEYS:
            setattr(p, key, int(float(val)))
        elif key in STR_KEYS:
            setattr(p, key, str(val))
    return p


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")


@app.get("/api/info")
def info():
    """平台信息：前端用来决定默认字体、提示语。"""
    return {
        "platform": sys.platform,
        "default_font": pipeline.DEFAULT_FONT,
        "vaapi": render.has_vaapi(),
        "ffmpeg": render.available_encoders(),
    }


@app.get("/api/encoders")
def encoders():
    return {"encoders": render.available_encoders()}


@app.post("/api/jobs")
def create_job(file: UploadFile = File(...)):
    raw_name = Path(file.filename or "audio.wav").name
    safe = "".join(c for c in raw_name if c not in '\\/:*?"<>|') or "audio.wav"
    suffix = Path(safe).suffix or ".wav"
    tmp = Path(tempfile.gettempdir()) / f"koubo_{uuid.uuid4().hex[:8]}{suffix}"
    with open(tmp, "wb") as f:
        shutil.copyfileobj(file.file, f)
    try:
        job = pipeline.create_job(tmp, name=safe)
    finally:
        tmp.unlink(missing_ok=True)
    with LOCK:
        JOBS[job.id] = job
    job.progress = {"phase": "queued", "pct": 0, "msg": "排队中"}
    POOL.submit(_run_analyze, job)
    return job.to_dict()


def _run_analyze(job: Job):
    try:
        pipeline.analyze(job)
    except Exception as e:  # 让前端能看到失败原因
        job.progress = {"phase": "error", "pct": 0, "msg": f"{type(e).__name__}: {e}"}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return _get(job_id).to_dict()


@app.post("/api/jobs/{job_id}/analyze")
async def reanalyze(job_id: str, payload: dict):
    job = _get(job_id)
    if job.progress.get("phase") in ("decode", "detect", "asr"):
        raise HTTPException(409, "正在分析中")
    job.params = _params_from(payload)
    job.progress = {"phase": "queued", "pct": 0, "msg": "排队中"}
    POOL.submit(_run_analyze, job)
    return job.to_dict()


@app.patch("/api/jobs/{job_id}/segments")
async def edit_segments(job_id: str, payload: dict):
    job = _get(job_id)
    updates = {int(u["index"]): u for u in payload.get("updates", [])}
    for idx, upd in updates.items():
        if not (0 <= idx < len(job.segments)):
            continue
        seg = job.segments[idx]
        if "deleted" in upd:
            seg.deleted = bool(upd["deleted"])
        if "text" in upd:
            seg.text = str(upd["text"])
    return job.to_dict()


@app.post("/api/jobs/{job_id}/op")
async def segment_op(job_id: str, payload: dict):
    """语段编辑：拆分 / 合并下句 / 调时间 / 切片点。"""
    job = _get(job_id)
    if job.progress.get("phase") in ("decode", "detect", "asr"):
        raise HTTPException(409, "正在分析中")

    action = payload.get("action")
    index = int(payload.get("index", -1))
    try:
        if action == "split":
            edit.split_at(job.segments, index, float(payload.get("at")))
        elif action == "merge_next":
            edit.merge_next(job.segments, index)
        elif action == "adjust":
            edit.adjust(job.segments, index,
                        start=payload.get("start"), end=payload.get("end"))
        elif action == "marker":
            edit.toggle_marker(job.segments, index)
        else:
            raise HTTPException(400, f"未知操作 {action}")
    except ValueError as e:
        raise HTTPException(400, str(e))

    job.outputs = []
    return job.to_dict()


@app.post("/api/jobs/{job_id}/clean")
async def clean_fillers(job_id: str, payload: dict = Body(default=None)):
    """一键清理语气词 / 句首口头禅，并标记疑似重复的句子。"""
    job = _get(job_id)
    if job.progress.get("phase") in ("decode", "detect", "asr"):
        raise HTTPException(409, "正在分析中，稍后再清理")

    payload = payload or {}
    level = str(payload.get("level", "safe"))
    if level not in ("pure", "safe"):
        raise HTTPException(400, f"未知力度 {level}")

    stats = filler.clean(job.segments, level=level,
                         repeat=bool(payload.get("repeat", True)))
    job.outputs = []
    return {"clean": stats, "job": job.to_dict()}


@app.get("/api/jobs/{job_id}/checkup")
def run_checkup(job_id: str):
    """发布前体检：敏感词、字幕可读性、结构、响度。"""
    job = _get(job_id)
    if job.progress.get("phase") in ("decode", "detect", "asr"):
        raise HTTPException(409, "正在分析中，稍后再体检")
    if not any(s.kind == "speech" for s in job.segments):
        raise HTTPException(400, "还没有分析结果")
    return checkup.run(job)


@app.post("/api/jobs/{job_id}/export")
async def export(job_id: str, params_json: str = Form("{}"),
                 want_mp4: bool = Form(False), formats: str = Form("wav,mp3"),
                 cover: UploadFile | None = File(None)):
    job = _get(job_id)
    if job.progress.get("phase") in ("decode", "detect", "asr"):
        raise HTTPException(409, "正在分析中，稍后再导出")
    if not any(s.kind == "speech" and not s.deleted for s in job.segments):
        raise HTTPException(400, "没有保留任何语段")

    job.params = _params_from(json.loads(params_json or "{}"))
    cover_path = None
    if cover is not None and cover.filename:
        suffix = Path(cover.filename).suffix or ".jpg"
        cover_path = job.dir / f"cover{suffix}"
        with open(cover_path, "wb") as f:
            shutil.copyfileobj(cover.file, f)

    job.progress = {"phase": "export", "pct": 0, "msg": "导出中"}
    try:
        files = pipeline.export(job, cover=cover_path, want_mp4=want_mp4,
                                formats=tuple(x.strip() for x in formats.split(",") if x.strip()))
    except Exception as e:
        job.progress = {"phase": "error", "pct": 0, "msg": f"导出失败：{e}"}
        raise HTTPException(500, f"导出失败：{e}")
    job.progress = {"phase": "done", "pct": 100, "msg": "导出完成"}
    return {"files": files, "stats": job.to_dict()["stats"]}


@app.get("/api/jobs/{job_id}/files/{name}")
def download(job_id: str, name: str):
    job = _get(job_id)
    path = (job.dir / "out" / name).resolve()
    if not str(path).startswith(str((job.dir / "out").resolve())) or not path.exists():
        raise HTTPException(404, "文件不存在")
    return FileResponse(path, filename=name)


@app.get("/api/jobs/{job_id}/preview")
def preview(job_id: str):
    """当前编辑状态下的剪后试听音频（16k 单声道，仅供试听）。"""
    job = _get(job_id)
    if not any(s.kind == "speech" for s in job.segments):
        raise HTTPException(400, "还没有分析结果")
    sig = hashlib.md5(json.dumps(
        [[round(s.start, 3), round(s.end, 3), s.deleted] for s in job.segments]
        + [job.params.keep_pause_ms]).encode()).hexdigest()[:10]
    out = job.dir / f"preview_{sig}.wav"
    if not out.exists():
        try:
            pipeline.preview_audio(job, out)
        except ValueError as e:
            raise HTTPException(400, str(e))
        for old in job.dir.glob("preview_*.wav"):
            if old.name != out.name:
                old.unlink(missing_ok=True)
    return FileResponse(out, media_type="audio/wav")


@app.get("/api/jobs/{job_id}/source")
def source(job_id: str):
    job = _get(job_id)
    return FileResponse(job.src, filename=job.src.name)


@app.delete("/api/jobs/{job_id}")
def drop_job(job_id: str):
    job = JOBS.pop(job_id, None)
    if job and job.dir.exists():
        shutil.rmtree(job.dir, ignore_errors=True)
    return {"ok": True}


@app.get("/api/models")
def models():
    model_dir = ROOT / "models" / "sensevoice"
    ok = (model_dir / "model.int8.onnx").exists() and (model_dir / "tokens.txt").exists()
    return {"ready": ok, "dir": str(model_dir)}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8765)
