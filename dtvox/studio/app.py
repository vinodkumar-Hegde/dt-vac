"""DT-VOX Studio: a local page to upload a lecture and watch each step.

    python3 -m dtvox.studio            # http://127.0.0.1:8700

This is a single-user tool for the person at this machine, with the same trust
as the command line: no tokens, loopback only. It is not the multi-user
service (dtvox.service) and must not be exposed to a network. Every use of a
voice still goes through the profile registry's consent checks.

Lectures and results are private files under ~/.dtvox/studio (DTVOX_STUDIO_DIR).
"""
import json
import os
import re
import secrets
import shutil
import threading
import time
import traceback
from typing import Dict, List, Optional

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

from .. import dub, log, transcribe
from ..probe import ProbeError, probe
from ..voice import adapters, enroll as enrollment
from ..voice import zonos3  # noqa: F401
from ..voice.dubbing import dub_lecture
from ..voice.errors import VoiceError
from ..voice.registry import LANGUAGES, Registry
from ..voice.store import Store, _inside_git_checkout, default_paths

logger = log.get_logger("studio")
HERE = os.path.dirname(os.path.abspath(__file__))
ID = re.compile(r"^L[0-9a-f]{10}$")
DEMO_ID = "DEMO-VOICE-1"
LANGUAGE_NAMES = {"en": "English", "hi": "Hindi", "mr": "Marathi", "ml": "Malayalam",
                  "te": "Telugu", "ta": "Tamil", "kn": "Kannada", "bn": "Bengali",
                  "gu": "Gujarati"}


class TranscribeRequest(BaseModel):
    model: str = "small"


class Translation(BaseModel):
    texts: Dict[str, str]


class DubRequest(BaseModel):
    faculty_id: str
    language: str


def create_app(workspace=None, adapter_name=None, store_paths=None):
    workspace = os.path.realpath(workspace or os.environ.get("DTVOX_STUDIO_DIR")
                                 or os.path.join(os.path.expanduser("~"), ".dtvox", "studio"))
    if _inside_git_checkout(workspace):
        raise RuntimeError("The studio folder must be outside any Git checkout.")
    os.makedirs(workspace, mode=0o700, exist_ok=True)
    adapter_name = adapter_name or os.environ.get("DTVOX_VOICE_ADAPTER") or "zonos3-mini"
    store_root, key_file = store_paths or default_paths()
    app = FastAPI(title="DT-VOX Studio", docs_url=None, redoc_url=None, openapi_url=None)
    lock = threading.Lock()
    busy = threading.Lock()  # one heavy step at a time

    # -- small helpers -----------------------------------------------------------
    def folder(lecture_id):
        if not ID.match(lecture_id):
            raise HTTPException(404, "Unknown lecture.")
        path = os.path.join(workspace, lecture_id)
        if not os.path.isdir(path):
            raise HTTPException(404, "Unknown lecture.")
        return path

    def load(lecture_id):
        with open(os.path.join(folder(lecture_id), "state.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def save(state):
        path = os.path.join(workspace, state["id"], "state.json")
        with lock:
            with open(path + ".tmp", "w", encoding="utf-8") as handle:
                json.dump(state, handle, ensure_ascii=False)
            os.replace(path + ".tmp", path)

    def update(lecture_id, **changes):
        state = load(lecture_id)
        state.update(changes)
        save(state)
        return state

    def registry():
        try:
            return Registry(Store.open(store_root, key_file))
        except VoiceError:
            return None

    def read_jsonl(path):
        with open(path, encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def background(lecture_id, key, work):
        """Run work() in a thread, recording running, done or failed under state[key]."""
        def runner():
            with busy:
                try:
                    update(lecture_id, **{key: {"status": "running", "started": time.time()}})
                    result = work() or {}
                    update(lecture_id, **{key: dict(result, status="done")})
                except Exception as error:  # shown to the local user
                    code = getattr(error, "code", type(error).__name__)
                    logger.error("studio_step_failed", extra={"step": key, "code": code})
                    if not isinstance(error, (VoiceError, dub.DubError,
                                              transcribe.TranscribeError)):
                        traceback.print_exc()
                    update(lecture_id, **{key: {"status": "failed", "code": code,
                                                "message": str(error)[:400]}})
        update(lecture_id, **{key: {"status": "queued"}})
        threading.Thread(target=runner, daemon=True).start()

    # -- page ----------------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def page():
        with open(os.path.join(HERE, "index.html"), encoding="utf-8") as handle:
            return HTMLResponse(handle.read(), headers={"Cache-Control": "no-store"})

    @app.get("/favicon.ico")
    def favicon():
        return Response(status_code=204)

    @app.get("/api/status")
    def status():
        model_ok, detail = False, None
        try:
            adapter = adapters.get_adapter(adapter_name)
            model_ok = bool(adapter.health()) if hasattr(adapter, "health") else True
        except VoiceError as error:
            detail = str(error)
        reg = registry()
        profiles = []
        if reg is not None:
            for entry in reg.list():
                record = reg.get(entry["faculty_id"])
                approved = [v for v in record["versions"] if v["status"] == "approved"]
                if approved:
                    profiles.append({"faculty_id": entry["faculty_id"],
                                     "name": record.get("name"),
                                     "languages": approved[-1]["approved_languages"],
                                     "version": approved[-1]["version"],
                                     "demo": entry["faculty_id"] == DEMO_ID})
        return {"speech_model": {"adapter": adapter_name, "ready": model_ok, "detail": detail},
                "transcription_ready": os.path.isfile(transcribe.asr_python()),
                "store_ready": reg is not None, "profiles": profiles,
                "languages": LANGUAGE_NAMES}

    # -- lectures --------------------------------------------------------------------
    @app.get("/api/lectures")
    def lectures():
        items = []
        for name in sorted(os.listdir(workspace), reverse=True):
            if ID.match(name) and os.path.isfile(os.path.join(workspace, name, "state.json")):
                state = load(name)
                items.append({"id": name, "name": state["name"], "created": state["created"],
                              "duration_ms": state["probe"]["duration_ms"]})
        return {"lectures": sorted(items, key=lambda i: i["created"], reverse=True)}

    @app.post("/api/lectures")
    def upload(media: UploadFile = File(...)):
        lecture_id = "L" + secrets.token_hex(5)
        path = os.path.join(workspace, lecture_id)
        os.makedirs(path, mode=0o700)
        extension = os.path.splitext(media.filename or "")[1].lower()
        extension = extension if re.match(r"^\.[a-z0-9]{2,5}$", extension) else ".mp4"
        source = os.path.join(path, "source" + extension)
        try:
            with open(source, "wb") as handle:
                shutil.copyfileobj(media.file, handle, 1024 * 1024)
            inventory = probe(source, include_frames=True)
            if inventory["reference_video_index"] is None:
                raise ProbeError("The file has no video stream.")
            end_ms = dub.media_end_ms(source)
        except (ProbeError, dub.DubError, OSError) as error:
            shutil.rmtree(path, ignore_errors=True)
            raise HTTPException(422, "This file could not be read as a video: %s" % error)
        video = next(s for s in inventory["streams"]
                     if s["index"] == inventory["reference_video_index"])
        audio = next((s for s in inventory["streams"] if s["kind"] == "audio"), None)
        state = {
            "id": lecture_id, "name": os.path.basename(media.filename or "lecture"),
            "created": time.time(), "source": os.path.basename(source),
            "source_sha256": dub.file_digest(source),
            "probe": {
                "duration_ms": end_ms, "format": inventory["file"]["format"],
                "size_bytes": inventory["file"]["size_bytes"],
                "video": {"codec": video["codec"], "width": video["width"],
                          "height": video["height"], "start_ms": video["start_ms"],
                          "frames": inventory["video_timing"]["frame_count"],
                          "timing": inventory["video_timing"]["timing"],
                          "min_frame_ms": inventory["video_timing"].get("min_delta_ms"),
                          "max_frame_ms": inventory["video_timing"].get("max_delta_ms")},
                "audio": audio and {"codec": audio["codec"], "start_ms": audio["start_ms"],
                                    "sample_rate": audio.get("sample_rate"),
                                    "channels": audio.get("channels"),
                                    "offset_from_video_ms": audio.get("offset_from_video_ms")},
                "warnings": [{"code": w["code"], "message": w["message"]}
                             for w in inventory["warnings"]],
            },
            "transcript": {"status": "none"}, "dubs": {},
        }
        save(state)
        return state

    @app.get("/api/lectures/{lecture_id}")
    def lecture(lecture_id: str):
        state = load(lecture_id)
        path = folder(lecture_id)
        segments_file = os.path.join(path, "segments.jsonl")
        state["segments"] = read_jsonl(segments_file) if os.path.isfile(segments_file) else []
        state["translations"] = {}
        for name in os.listdir(path):
            match = re.match(r"^translation_([a-z]{2})\.json$", name)
            if match:
                with open(os.path.join(path, name), encoding="utf-8") as handle:
                    state["translations"][match.group(1)] = json.load(handle)
        return state

    @app.delete("/api/lectures/{lecture_id}")
    def delete(lecture_id: str):
        shutil.rmtree(folder(lecture_id))
        return {"deleted": lecture_id}

    @app.get("/api/lectures/{lecture_id}/video")
    def video(lecture_id: str, language: Optional[str] = None):
        path = folder(lecture_id)
        if language:
            if language not in LANGUAGES:
                raise HTTPException(404, "Unknown language.")
            target = os.path.join(path, "dub_%s.mp4" % language)
        else:
            target = os.path.join(path, load(lecture_id)["source"])
        if not os.path.isfile(target):
            raise HTTPException(404, "Not available yet.")
        return FileResponse(target, headers={"Cache-Control": "no-store"})

    # -- transcription ---------------------------------------------------------------
    @app.post("/api/lectures/{lecture_id}/transcribe")
    def start_transcription(lecture_id: str, body: TranscribeRequest):
        state = load(lecture_id)
        if state["transcript"].get("status") in ("queued", "running"):
            raise HTTPException(409, "Transcription is already running.")
        if state["probe"]["audio"] is None:
            raise HTTPException(422, "This lecture has no audio track.")
        path = folder(lecture_id)

        def work():
            summary = transcribe.transcribe(os.path.join(path, state["source"]), path,
                                            model=body.model, overwrite=True)
            return {k: summary[k] for k in ("words", "segments", "flagged_segments",
                                            "elapsed_s", "speed", "model", "origin_ms")}

        background(lecture_id, "transcript", work)
        return load(lecture_id)["transcript"]

    @app.put("/api/lectures/{lecture_id}/translations/{language}")
    def put_translation(lecture_id: str, language: str, body: Translation):
        if language not in LANGUAGES or language == "en":
            raise HTTPException(422, "Choose a target language other than English.")
        path = folder(lecture_id)
        texts = {k: v.strip() for k, v in body.texts.items() if v and v.strip()}
        with open(os.path.join(path, "translation_%s.json" % language), "w",
                  encoding="utf-8") as handle:
            json.dump(texts, handle, ensure_ascii=False)
        return {"language": language, "segments": len(texts)}

    # -- dubbing ---------------------------------------------------------------------
    @app.post("/api/lectures/{lecture_id}/dub")
    def start_dub(lecture_id: str, body: DubRequest):
        state = load(lecture_id)
        path = folder(lecture_id)
        language = body.language
        if language not in LANGUAGES:
            raise HTTPException(422, "Unknown language.")
        if state["dubs"].get(language, {}).get("status") in ("queued", "running"):
            raise HTTPException(409, "This dub is already running.")
        segments_file = os.path.join(path, "segments.jsonl")
        if not os.path.isfile(segments_file):
            raise HTTPException(409, "Transcribe the lecture first.")
        segments = read_jsonl(segments_file)
        if language == "en":
            texts = {s["id"]: s["text"] for s in segments}
        else:
            translation = os.path.join(path, "translation_%s.json" % language)
            if not os.path.isfile(translation):
                raise HTTPException(409, "Enter and save translated text first.")
            with open(translation, encoding="utf-8") as handle:
                texts = json.load(handle)
        chosen = [{"id": s["id"], "start_ms": s["start_ms"], "end_ms": s["end_ms"],
                   "text": texts[s["id"]]} for s in segments if texts.get(s["id"])]
        if not chosen:
            raise HTTPException(409, "No segment has text in this language.")
        reg = registry()
        if reg is None:
            raise HTTPException(409, "No voice profile store exists yet.")
        key = "dub_" + language

        def work():
            adapter = adapters.get_adapter(adapter_name)

            def progress(done, total):
                current = load(lecture_id)
                current[key].update(done=done, total=total)
                save(current)

            try:
                report = dub_lecture(
                    reg, adapter, body.faculty_id, language,
                    os.path.join(path, state["source"]), chosen,
                    os.path.join(path, "dub_%s.wav" % language),
                    os.path.join(path, "dub_%s.mp4" % language),
                    lecture_id=lecture_id, overwrite=True, progress=progress)
            finally:
                adapter.release()
            report["skipped_without_text"] = len(segments) - len(chosen)
            current = load(lecture_id)
            current["dubs"][language] = {"status": "done", "faculty_id": body.faculty_id,
                                         "finished": time.time()}
            save(current)
            return report

        state["dubs"][language] = {"status": "running", "faculty_id": body.faculty_id}
        save(state)
        background(lecture_id, key, work)
        return {"status": "queued"}

    # -- demo voice ------------------------------------------------------------------
    @app.post("/api/demo-voice")
    def demo_voice():
        """Enroll the speech model's own bundled voice so the pipeline can be tried
        without cloning any real person."""
        home = os.environ.get("ZONOS3_HOME") or os.path.join(
            os.path.expanduser("~"), ".dtvox", "models", "ZONOS3-Mini")
        clip = os.path.join(home, "assets", "default_voices", "AmericanFemale.mp3")
        if not os.path.isfile(clip):
            raise HTTPException(409, "The speech model's bundled voice was not found.")
        try:
            reg = registry()
            if reg is None:
                reg = Registry(Store.initialise(store_root, key_file))
            if DEMO_ID in reg.store.faculty_ids():
                raise HTTPException(409, "The demo voice already exists.")
            reg.create_faculty(DEMO_ID, "Bundled model voice (not a person on staff)",
                               "demo", actor="studio")
            version = enrollment.enroll(
                reg, DEMO_ID, clip, ["en", "hi", "mr", "ml"], ["preview", "lecture_dubbing"],
                {"evidence_ref": "MODEL-BUNDLED-VOICE", "expires_at": "2099-01-01"},
                actor="studio")
            reg.approve(DEMO_ID, version, actor="studio-demo")
        except VoiceError as error:
            raise HTTPException(409, str(error))
        return {"faculty_id": DEMO_ID, "version": version}

    @app.exception_handler(HTTPException)
    async def http_error(request, error):
        return JSONResponse({"error": error.detail}, status_code=error.status_code)

    return app
