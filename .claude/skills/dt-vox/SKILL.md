---
name: dt-vox
description: Use for DT-VOX development, Claude and Codex Git handoffs, and local testing of medical lecture dubbing into Hindi, Marathi and Malayalam with unchanged English handwriting, speech timing and faculty lip sync.
---

# DT-VOX

Read the repository's AGENTS.md, HANDOFF.md and PLAN.md first. If starting a new repo, use references/plan.md. Treat the tracked plan as authoritative thereafter.

1. Inspect git status, branch, remote and recent history. Fetch if connected. Preserve local edits. Use a separate branch and worktree per contributor, such as claude/m1-events or codex/m1-tests. Check open work before claiming a milestone. Never edit another contributor's active files without coordinating.
2. Choose the next unblocked step. Record assumptions and an acceptance test. Keep all media and model processing offline on the local machine. Use synthetic fixtures in Git. Require specific faculty authorization before voice cloning and face editing. Keep consent records, transcripts, voices, patient data and credentials out of Git and cloud prompts.
3. Preserve original presentation timestamps and the entire teaching surface. Link speech concepts to observed marks, including intentional leads and delays. Flag ambiguous links for review. Reject changes to numbers, units, negations and medical meaning. Generate lip motion only on approved speaking face regions after timing passes.
4. Run python3 -m unittest discover -s tests -v and milestone checks. Report measured results separately from targets. For GPU runs record model revision, device, peak VRAM and elapsed time. Use a native-speaking medical reviewer before release.
5. Update HANDOFF.md with branch, changes, commands, outcomes, blockers and next task. Inspect the staged diff for private files. Commit explicit paths and push the assigned branch when authorized. Share the commit ID and branch. A local commit is not a remote handoff. Never force push. Git transfers committed files only.
