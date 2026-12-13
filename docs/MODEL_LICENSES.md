# Model and dependency licences

Status as of 2026-12-13. "Reported" means read from a model card or repository page through a summarising tool, not from the licence text itself. Confirm each licence text by hand before adoption. Source numbers refer to VOICE_MODEL_RESEARCH.md.

## Installed
| Component | Version | Licence | Use |
|---|---|---|---|
| cryptography | 51.0.1 | Apache-2.0 or BSD-3-Clause | Store encryption |
| FFmpeg | 9.0.2 (Homebrew) | LGPL or GPL depending on build | Called as a separate program |
| fastapi, uvicorn, python-multipart | 0.168.0, 0.56.0, 0.0.34 | MIT, BSD-3-Clause, Apache-2.0 as commonly published, not re-read here | HTTP service |
| httpx2 | 2.18.1 | Not checked | Test client only |

| ZONOS3-Mini code | `77a3baf` | MIT (LICENSE file read, GitHub reports MIT) | Local speech server, own environment outside the repository |
| ZONOS3-Mini weights | `2921b88`, GGUF files | Apache-2.0 per Hugging Face metadata | Speech synthesis |

The model was installed on 2026-12-13 with the project owner's approval, under `~/.dtvox/models/ZONOS3-Mini`. Files fetched: `backbone-ptq`, `zac-keep2`, `zac-encoder`, `ssl-teacher`, `spk-encoder`, `steer`. The optional `phonemize` group (GPL-3.0 espeak-ng) is not installed, and `scripts/serve_zonos3_mlx.sh` does not enable it. Its third-party notices are in the model checkout's NOTICE file and have not been reviewed in full. No weights are stored in this repository.

### Transcription, in its own environment `~/.dtvox/envs/asr`
| Component | Version | Licence per package metadata | Use |
|---|---|---|---|
| faster-whisper | 1.2.1 | MIT | Speech recognition |
| WhisperX | 3.8.6 | BSD-2-Clause | Word alignment |
| ctranslate2 | 4.9.3 | MIT | Inference runtime |
| torch, torchaudio | 2.8.0 | BSD-3-Clause | Alignment model runtime |
| pyannote.audio | 4.2.0 | MIT | Voice activity detection inside WhisperX |

Models fetched on first use, stored in the user's model caches: Whisper `small` and `large-v3-turbo` in CTranslate2 form (Whisper weights are published by OpenAI under MIT, the conversions come from third-party Hugging Face repositories whose terms were not read), and the torchaudio `WAV2VEC2_ASR_BASE_960H` alignment model (360 MB, licence not read). Installed 2026-12-13 with the project owner's approval.

### Speaker verifier
The speaker encoder is part of the ZONOS3-Mini weights already listed (`gguf/spk-encoder.gguf`). Its registry entry states it was trained on VoxCeleb2 and VoxBlink2. Decision 6 below (VoxCeleb provenance) therefore applies to it.

### Calibration data, stored outside the repository
| Dataset | Source | Licence as listed | Use |
|---|---|---|---|
| LibriSpeech dev-clean | Hugging Face `openslr/librispeech_asr` | CC BY 4.0 | Threshold calibration only |
| OpenSLR 63 Malayalam, female subset | Hugging Face `openslr/openslr` | CC BY-SA 4.0 | Threshold calibration only |

No voice from these datasets was enrolled as a profile or used as a cloning reference.

## Candidates, not adopted
| Model | Code | Weights | Gated | Commercial use as reported | Decision |
|---|---|---|---|---|---|
| ZONOS3-Mini `2921b88` | MIT | Apache-2.0 | No | Permitted. Training data undisclosed | Installed for evaluation. Commercial adoption still needs the decisions below |
| Maya 2 Native `87a83ef` | Apache-2.0 | Apache-2.0 | No | Permitted. Training data undisclosed | Pending, hardware |
| IndicF5 `fb652a9` | None stated | MIT on card, CC-BY-NC lineage | Yes | Unclear | Hold |
| OmniVoice `3fc979d` | Apache-2.0 | CC-BY-NC | No | Not permitted | Excluded unless research-only use is approved |
| DhVaani-0.5 | MIT per site | CC-BY-NC-4.0 | Yes | Not permitted | Excluded unless research-only use is approved |
| Seed-VC `257283f` | GPL-3.0 | GPL-3.0 | No | Copyleft, archived | Excluded |
| XTTS-v2 | MPL-2.0 | Coqui Public Model License | No | Not permitted | Excluded |
| SpeechBrain ECAPA | Apache-2.0 | Apache-2.0 on card | No | Permitted. Trained on VoxCeleb | Pending |

## Decisions needed from the project owner
1. IndicF5: use at all, given the MIT label against a CC-BY-NC lineage, no repository licence and an unanswered licence issue. Written confirmation from AI4Bharat would settle it.
2. Gated repositories (IndicF5, Indic Parler-TTS, DhVaani, pyannote): whose Hugging Face account accepts the terms. Acceptance shares account details with the model owner.
3. ZONOS3-Mini and Maya 2 Native: whether an Apache-2.0 grant is enough when training data is not named.
4. Non-commercial weights: whether internal evaluation by a company is acceptable, or whether they are excluded outright.
5. GPL-3.0 components, including ZONOS3-Mini's optional espeak-ng extra.
6. VoxCeleb provenance for every speaker verification model listed.
7. Hardware: Maya 2 Native needs more than the RTX 4060's 8 GB.

## Rules
- Pin the exact model revision in the adapter and record it on every job.
- Weights stay in the model cache outside the repository. `.gitignore` excludes common weight formats.
- Voice cloning of a real person needs that person's recorded consent first, whatever the model licence allows.
