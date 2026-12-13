"""Command line for the local voice profile proof of concept.

    python3 -m dtvox.voice init
    python3 -m dtvox.voice faculty-add --id FAC-0001 --name "..." --subject "..."
    python3 -m dtvox.voice enroll --id FAC-0001 --source ref.wav --languages hi,mr,ml \\
        --consent-ref CONSENT-2026-014 --consent-expires 2027-12-31 --actor admin1
    python3 -m dtvox.voice approve --id FAC-0001 --actor reviewer1
    python3 -m dtvox.voice synthesize --id FAC-0001 --language hi --text-file hi.txt --out hi.wav

Each command is a separate process. Nothing is kept in memory between them, so
every synthesis after enrollment is a reuse of the stored profile. Results are
JSON on stdout. Refusals are JSON on stderr with exit code 3.
"""
import argparse
import json
import os
import sys

from .. import log
from . import adapters, enroll as enrollment, errors as E, jobs, lecture
from . import zonos3  # noqa: F401  registers the adapter
from .errors import VoiceError
from .registry import Registry
from .store import Store, default_paths


def _read_text(args):
    if getattr(args, "text_file", None):
        with open(args.text_file, encoding="utf-8") as handle:
            return handle.read()
    if getattr(args, "text", None):
        return args.text
    raise VoiceError(E.INVALID_INPUT, "Give --text-file or --text.")


def _registry(args):
    return Registry(Store.open(args.store, args.key_file))


def _synthesize(args, purpose):
    registry = _registry(args)
    if os.path.lexists(args.out) and not args.overwrite:
        raise VoiceError(E.INVALID_INPUT, "Output file exists. Pass --overwrite to replace it.")
    adapter = adapters.get_adapter(args.adapter)
    job_id = jobs.submit(registry, args.id, args.language, _read_text(args), purpose,
                         version=getattr(args, "version", None),
                         lecture_id=getattr(args, "lecture_id", None))
    try:
        result = jobs.run(registry, job_id, adapter)
    finally:
        adapter.release()
    jobs.deliver(registry, job_id, args.out, overwrite=args.overwrite)
    result["delivered_to"] = args.out
    return result


def cmd_init(args):
    Store.initialise(args.store, args.key_file)
    return {"store": args.store, "key_file": args.key_file}


def cmd_faculty_add(args):
    _registry(args).create_faculty(args.id, args.name, args.subject, actor=args.actor)
    return {"faculty_id": args.id}


def cmd_enroll(args):
    transcript = None
    if args.transcript_file:
        with open(args.transcript_file, encoding="utf-8") as handle:
            transcript = handle.read()
    registry = _registry(args)
    version = enrollment.enroll(
        registry, args.id, args.source, args.languages.split(","), args.scope.split(","),
        {"evidence_ref": args.consent_ref, "expires_at": args.consent_expires,
         "granted_at": args.consent_granted},
        transcript=transcript, reference_language=args.reference_language,
        denoise=args.denoise, actor=args.actor)
    item = registry.summary(args.id)["versions"][version - 1]
    return {"faculty_id": args.id, "version": version, "status": item["status"],
            "reference": item["reference"]}


def cmd_add_reference(args):
    transcript = None
    if args.transcript_file:
        with open(args.transcript_file, encoding="utf-8") as handle:
            transcript = handle.read()
    registry = _registry(args)
    version = enrollment.add_reference(
        registry, args.id, args.source, args.language, version=args.version,
        new_version=args.new_version, transcript=transcript, denoise=args.denoise,
        actor=args.actor, verifier=lecture.get_verifier(args.verifier),
        allow_speaker_mismatch=args.allow_speaker_mismatch)
    item = registry.summary(args.id)["versions"][version - 1]
    return {"faculty_id": args.id, "version": version, "status": item["status"],
            "reference_languages": sorted({item["reference"]["language"]}
                                          | set(item.get("references") or {})),
            "reference": item["references"][args.language]}


def cmd_set_transcript(args):
    with open(args.transcript_file, encoding="utf-8") as handle:
        _registry(args).set_transcript(args.id, args.version, handle.read(), actor=args.actor,
                                       language=args.language)
    return {"faculty_id": args.id, "version": args.version}


def _lifecycle(action):
    def command(args):
        registry = _registry(args)
        if action == "revoke":
            registry.revoke(args.id, actor=args.actor, reason=args.reason)
            return {"faculty_id": args.id, "status": "revoked"}
        version = getattr(registry, action)(args.id, args.version, actor=args.actor,
                                            reason=args.reason)
        return {"faculty_id": args.id, "version": version, "action": action}
    return command


def cmd_show(args):
    return _registry(args).summary(args.id)


def cmd_list(args):
    return _registry(args).list()


def cmd_preview(args):
    return _synthesize(args, "preview")


def cmd_synthesize(args):
    return _synthesize(args, "lecture")


def cmd_upload(args):
    with open(args.metadata, encoding="utf-8") as handle:
        metadata = json.load(handle)
    return lecture.route_upload(_registry(args), metadata, args.media,
                                lecture.get_verifier(args.verifier),
                                args.allow_unverified_speaker)


def cmd_verify(args):
    """Score only. Decides nothing and changes nothing."""
    import shutil
    import tempfile
    from ..audio import extract_audio
    registry = _registry(args)
    record = registry.get(args.id)
    usable = [v for v in record["versions"] if v["status"] in ("approved", "pending")
              and (args.version is None or v["version"] == args.version)]
    if not usable:
        raise VoiceError(E.NO_APPROVED_PROFILE, "No usable version to compare with.")
    item = usable[-1]
    verifier = lecture.get_verifier(args.verifier)
    work = tempfile.mkdtemp(prefix="dtvox-verify-")
    try:
        candidate = os.path.join(work, "candidate.wav")
        extract_audio(args.media, candidate)
        path = Store.blob_path(args.id, item["version"], item["reference"]["file"])
        with registry.store.decrypted(path, ".wav") as reference_path:
            detail = lecture.verify(verifier, reference_path, candidate)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    detail.update(faculty_id=args.id, version=item["version"], verifier=verifier.name,
                  threshold=verifier.threshold, match=detail["score"] >= verifier.threshold,
                  test_double=verifier.is_test_double)
    registry._audit("speaker_verified", args.id, version=item["version"],
                    verifier=verifier.name, match=detail["match"])
    return detail


def cmd_dub(args):
    """Synthesize every segment with the stored profile and build the dubbed lecture."""
    from .. import dub
    registry = _registry(args)
    for path in (args.out_audio, args.out_video, args.report):
        if path and os.path.lexists(path) and not args.overwrite:
            raise VoiceError(E.INVALID_INPUT, "Output exists. Pass --overwrite: "
                             + os.path.basename(path))
    try:
        segments = dub.load_segments(args.segments)
        end_ms = dub.media_end_ms(args.video)
        dub.validate_segments(segments, end_ms)
        source_digest = dub.file_digest(args.video)
        adapter = adapters.get_adapter(args.adapter)
        # One authorization for the whole lecture pins the profile version.
        binding = registry.authorize(args.id, args.language, "lecture", args.version)

        def synthesize(segment, wav_path):
            job_id = jobs.submit(registry, args.id, args.language, segment["text"], "lecture",
                                 version=binding["version"], lecture_id=args.lecture_id)
            result = jobs.run(registry, job_id, adapter)
            jobs.deliver(registry, job_id, wav_path, overwrite=True)
            return {"job_id": job_id, "review_flags": result["review_flags"],
                    "cache_hit": result["cache_hit"],
                    "reference_language": result["reference_used"]["language"]}

        try:
            settings = {k: v for k, v in (("max_overflow_ms", args.max_overflow_ms),
                                          ("max_tempo", args.max_tempo)) if v is not None}
            report = dub.build_track(segments, synthesize, args.out_audio, end_ms, settings)
        finally:
            adapter.release()
        report.update(faculty_id=args.id, version=binding["version"], language=args.language,
                      adapter={"name": adapter.name, "revision": adapter.revision,
                               "test_double": adapter.is_test_double})
        if args.out_video:
            report["video"] = dub.mux(args.video, args.out_audio, args.out_video,
                                      overwrite=args.overwrite)
        report["source_unchanged"] = dub.file_digest(args.video) == source_digest
    except dub.DubError as error:
        raise VoiceError(error.code, str(error)) from None
    if args.report:
        with open(args.report, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2, ensure_ascii=False)
    return dict(report, segments="%d segments, see --report" % len(report["segments"])
                if args.report else report["segments"])


def cmd_job(args):
    return jobs.status(_registry(args), args.job_id)


def cmd_audit(args):
    return _registry(args).store.audit_entries()


def build_parser():
    store, key_file = default_paths()
    parser = argparse.ArgumentParser(prog="python3 -m dtvox.voice", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", default=store, help="private store directory, outside Git")
    parser.add_argument("--key-file", default=key_file, help="store key, kept apart from the store")
    parser.add_argument("--log-level", default="WARNING")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name, function, help_text):
        sub = commands.add_parser(name, help=help_text)
        sub.set_defaults(function=function)
        return sub

    add("init", cmd_init, "create the store and its key")
    sub = add("faculty-add", cmd_faculty_add, "register a faculty member")
    sub.add_argument("--id", required=True, help="opaque id, not a personal name")
    sub.add_argument("--name", required=True)
    sub.add_argument("--subject")
    sub.add_argument("--actor")
    sub = add("enroll", cmd_enroll, "store reference speech as a pending version")
    sub.add_argument("--id", required=True)
    sub.add_argument("--source", required=True, help="authorized audio or video")
    sub.add_argument("--languages", required=True, help="comma separated, e.g. hi,mr,ml")
    sub.add_argument("--scope", default="preview,lecture_dubbing")
    sub.add_argument("--consent-ref", required=True, help="pointer to the consent record")
    sub.add_argument("--consent-expires", required=True, help="ISO date")
    sub.add_argument("--consent-granted")
    sub.add_argument("--transcript-file")
    sub.add_argument("--reference-language", default="en")
    sub.add_argument("--denoise", action="store_true", help="compare denoised with untreated")
    sub.add_argument("--actor")
    sub = add("add-reference", cmd_add_reference,
              "add a clip of the same person in another language")
    sub.add_argument("--id", required=True)
    sub.add_argument("--source", required=True, help="authorized audio or video")
    sub.add_argument("--language", required=True, help="language spoken in the clip, e.g. hi")
    sub.add_argument("--version", type=int, help="pending version, default the latest")
    sub.add_argument("--new-version", action="store_true",
                     help="carry the approved version forward into a new pending version")
    sub.add_argument("--transcript-file")
    sub.add_argument("--denoise", action="store_true")
    sub.add_argument("--verifier", choices=lecture.VERIFIERS,
                     default=os.environ.get("DTVOX_SPEAKER_VERIFIER"),
                     help="check the clip is the enrolled speaker")
    sub.add_argument("--allow-speaker-mismatch", action="store_true",
                     help="store the clip even if the check fails (recorded)")
    sub.add_argument("--actor")
    sub = add("set-transcript", cmd_set_transcript, "set the reference transcript")
    sub.add_argument("--id", required=True)
    sub.add_argument("--version", type=int, required=True)
    sub.add_argument("--language", help="which clip, default the enrollment clip")
    sub.add_argument("--transcript-file", required=True)
    sub.add_argument("--actor")
    for name in ("approve", "suspend", "reinstate", "revoke"):
        sub = add(name, _lifecycle(name), name + " a profile")
        sub.add_argument("--id", required=True)
        if name != "revoke":
            sub.add_argument("--version", type=int)
        sub.add_argument("--actor", required=True)
        sub.add_argument("--reason")
    sub = add("show", cmd_show, "show one profile without transcripts")
    sub.add_argument("--id", required=True)
    add("list", cmd_list, "list faculty and version states")
    for name, function in (("preview", cmd_preview), ("synthesize", cmd_synthesize)):
        sub = add(name, function, "generate speech with the stored profile")
        sub.add_argument("--id", required=True)
        sub.add_argument("--language", required=True)
        sub.add_argument("--text-file")
        sub.add_argument("--text")
        sub.add_argument("--out", required=True)
        sub.add_argument("--overwrite", action="store_true")
        sub.add_argument("--adapter", required=True,
                         help="speech model adapter: " + ", ".join(adapters.available()))
        sub.add_argument("--version", type=int)
        sub.add_argument("--lecture-id")
    sub = add("dub", cmd_dub, "build a dubbed lecture from timed text segments")
    sub.add_argument("--id", required=True)
    sub.add_argument("--language", required=True)
    sub.add_argument("--video", required=True, help="original lecture, read only")
    sub.add_argument("--segments", required=True,
                     help="JSONL: id, start_ms, end_ms, text in the target language")
    sub.add_argument("--out-audio", required=True, help="dub track WAV on the lecture clock")
    sub.add_argument("--out-video", help="copy of the lecture with the dub track")
    sub.add_argument("--report", help="JSON report with per-segment timing")
    sub.add_argument("--adapter", required=True)
    sub.add_argument("--version", type=int)
    sub.add_argument("--lecture-id")
    sub.add_argument("--max-overflow-ms", type=int,
                     help="how far speech may run past the original end, default 1000")
    sub.add_argument("--max-tempo", type=float, help="largest speed-up, default 1.12")
    sub.add_argument("--overwrite", action="store_true")
    sub = add("upload", cmd_upload, "choose the profile for an uploaded lecture")
    sub.add_argument("--metadata", required=True, help="JSON with lecture_id, faculty_id, languages")
    sub.add_argument("--media")
    sub.add_argument("--verifier", choices=lecture.VERIFIERS,
                     default=os.environ.get("DTVOX_SPEAKER_VERIFIER"))
    sub.add_argument("--allow-unverified-speaker", action="store_true")
    sub = add("verify", cmd_verify, "score a recording against the enrolled voice")
    sub.add_argument("--id", required=True)
    sub.add_argument("--media", required=True)
    sub.add_argument("--version", type=int)
    sub.add_argument("--verifier", choices=lecture.VERIFIERS,
                     default=os.environ.get("DTVOX_SPEAKER_VERIFIER") or "zonos3-ownmect-s2")
    sub = add("job", cmd_job, "show a job and whether it is still authorized")
    sub.add_argument("--job-id", required=True)
    add("audit", cmd_audit, "print the redacted action log")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    log.configure(args.log_level.upper())
    try:
        result = args.function(args)
    except VoiceError as error:
        sys.stderr.write(json.dumps(error.as_dict()) + "\n")
        return 3
    except (OSError, ValueError) as error:
        sys.stderr.write(json.dumps({"error": E.INVALID_INPUT, "message": str(error)}) + "\n")
        return 2
    sys.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return 0 if not (isinstance(result, dict) and result.get("decision") == "review") else 4
