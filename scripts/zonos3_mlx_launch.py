"""Start the ZONOS3-Mini MLX server and expose its alignment record.

Run with the model environment's interpreter (scripts/serve_zonos3_mlx.sh does
this). The upstream server computes a LACI record for every guarded request,
saying whether the reading reached the end of the text and what it had to
retry, but does not return it. This launcher adds it to buffered responses as
an `X-Laci` header holding compact JSON. No upstream file is modified.

It relies on internals of the pinned upstream commit. If they have changed it
says so and starts the server without the header.
"""
import contextvars
import json
import logging
import sys

_headers = contextvars.ContextVar("dtvox_headers", default=None)


def summarise(record):
    failures = record.get("failures") or []
    kinds = {}
    for failure in failures:
        kind = failure.get("kind") if isinstance(failure, dict) else str(failure)
        kinds[str(kind)] = kinds.get(str(kind), 0) + 1
    return {"end": record.get("end"), "attempts": record.get("attempts"),
            "capped": record.get("capped"), "failures": kinds,
            "final_rows": record.get("final_rows"), "text_len": record.get("text_len"),
            "pace_retries": record.get("pace_retries")}


def install():
    from zonos3_mlx.server import generate

    original_headers = generate.speech_headers
    original_wait = generate.JobRun.wait

    def speech_headers(**kwargs):
        headers = original_headers(**kwargs)
        _headers.set(headers)
        return headers

    async def wait(self):
        audio = await original_wait(self)
        headers = _headers.get()
        if headers is not None and self.record is not None:
            headers["X-Laci"] = json.dumps(summarise(self.record), separators=(",", ":"))
        return audio

    generate.speech_headers = speech_headers
    generate.JobRun.wait = wait


def main():
    try:
        install()
    except Exception as error:  # upstream layout changed
        logging.basicConfig()
        logging.getLogger("dtvox").warning("X-Laci header unavailable: %s", error)
    from zonos3_mlx.__main__ import main as serve
    return serve(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
