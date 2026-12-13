"""Dub one lecture with a stored voice profile. Shared by the command line and the studio."""
from .. import dub
from . import jobs


def dub_lecture(registry, adapter, faculty_id, language, video, segments, out_audio,
                out_video=None, version=None, lecture_id=None, settings=None, overwrite=False,
                progress=None):
    """Synthesize every segment, build the track, optionally attach it to the video.

    One authorization pins the profile version for the whole lecture, and every
    segment is still rechecked by the job path. Raises dub.DubError or VoiceError.
    """
    end_ms = dub.media_end_ms(video)
    dub.validate_segments(segments, end_ms)
    source_digest = dub.file_digest(video)
    binding = registry.authorize(faculty_id, language, "lecture", version)
    done = {"count": 0}

    def synthesize(segment, wav_path):
        job_id = jobs.submit(registry, faculty_id, language, segment["text"], "lecture",
                             version=binding["version"], lecture_id=lecture_id)
        result = jobs.run(registry, job_id, adapter)
        jobs.deliver(registry, job_id, wav_path, overwrite=True)
        done["count"] += 1
        if progress:
            progress(done["count"], len(segments))
        return {"job_id": job_id, "review_flags": result["review_flags"],
                "cache_hit": result["cache_hit"],
                "reference_language": result["reference_used"]["language"]}

    report = dub.build_track(segments, synthesize, out_audio, end_ms, settings)
    report.update(faculty_id=faculty_id, version=binding["version"], language=language,
                  adapter={"name": adapter.name, "revision": adapter.revision,
                           "test_double": adapter.is_test_double})
    if out_video:
        report["video"] = dub.mux(video, out_audio, out_video, overwrite=overwrite)
    report["source_unchanged"] = dub.file_digest(video) == source_digest
    return report
