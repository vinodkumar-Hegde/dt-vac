"""Measure a speaker verifier on your own clips and suggest a threshold.

    python3 scripts/calibrate_speaker_verifier.py CLIPS_DIR [--json out.json]

CLIPS_DIR holds one folder per speaker with mono 16-bit WAV clips of about ten
seconds: CLIPS_DIR/<speaker>/<clip>.wav. A clip name may start with a session
label and a double underscore (session__clip.wav). Same-speaker pairs from
different sessions are then reported separately, which is the honest case for
enrollment against a later lecture.

Run from the repository root. Clips stay on this machine.
"""
import argparse
import itertools
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dtvox.voice.speaker import Zonos3SpeakerVerifier, cosine  # noqa: E402


def rates(same, different, threshold):
    frr = sum(1 for s in same if s < threshold) / len(same)
    far = sum(1 for s in different if s >= threshold) / len(different)
    return far, frr


def summarise(same, different):
    grid = [i / 200 for i in range(-40, 201)]
    eer_threshold = min(grid, key=lambda t: abs(rates(same, different, t)[0]
                                                - rates(same, different, t)[1]))
    far, frr = rates(same, different, eer_threshold)
    result = {"same_pairs": len(same), "different_pairs": len(different),
              "same": percentiles(same), "different": percentiles(different),
              "eer": round((far + frr) / 2, 4), "eer_threshold": eer_threshold, "at": {}}
    for threshold in (0.30, 0.40, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80):
        far, frr = rates(same, different, threshold)
        result["at"]["%.2f" % threshold] = {"false_accept": round(far, 4),
                                            "false_reject": round(frr, 4)}
    return result


def percentiles(values):
    ordered = sorted(values)
    pick = lambda q: round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], 3)
    return {"min": round(ordered[0], 3), "p01": pick(0.01), "p05": pick(0.05),
            "median": pick(0.5), "p95": pick(0.95), "p99": pick(0.99),
            "max": round(ordered[-1], 3)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("clips")
    parser.add_argument("--json")
    args = parser.parse_args(argv)
    clips = []
    for speaker in sorted(os.listdir(args.clips)):
        folder = os.path.join(args.clips, speaker)
        if os.path.isdir(folder):
            for name in sorted(os.listdir(folder)):
                if name.endswith(".wav"):
                    session = name.split("__")[0] if "__" in name else None
                    clips.append((speaker, session, os.path.join(folder, name)))
    verifier = Zonos3SpeakerVerifier()
    vectors = []
    for start in range(0, len(clips), 64):
        vectors += verifier.embed([c[2] for c in clips[start:start + 64]])
    same, cross_session, different = [], [], []
    for (a, va), (b, vb) in itertools.combinations(zip(clips, vectors), 2):
        score = cosine(va, vb)
        if a[0] != b[0]:
            different.append(score)
        else:
            same.append(score)
            if a[1] is not None and a[1] != b[1]:
                cross_session.append(score)
    report = {"speakers": len({c[0] for c in clips}), "clips": len(clips),
              "verifier": verifier.name, "all_same_speaker_pairs": summarise(same, different)}
    if cross_session:
        report["different_session_pairs"] = summarise(cross_session, different)
    text = json.dumps(report, indent=2)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
