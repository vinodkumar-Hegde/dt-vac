# Voice model research

Survey date 2026-12-13. Goal: one English reference recording of a consenting lecturer, generating Hindi, Marathi and Malayalam speech in that voice, locally, on Apple Silicon now and an RTX 4060 (8 GB) later, for eventual commercial use.

How to read this: facts were collected from model cards, repositories and Hugging Face API responses through a page-summarising tool. Licence files were not opened and read in full. Nothing here has been run. Treat every row as a lead to confirm, not a finding.

Update 2026-12-13: ZONOS3-Mini has since been installed and run. Measured results are in BENCHMARKS.md and supersede the guesses here: Hindi and Marathi worked from an English reference in `reference` mode, Malayalam was unstable, `embedding` mode failed.

## Findings
1. No candidate is confirmed on all four needs together: commercially usable licence, all three languages, Apple Silicon support, and documented cloning from an English reference.
2. Cloning into an Indian language from an English-only reference is not documented for any model. Where sources comment, they warn of accent carry-over or advise a same-language reference [10][17][19]. This must be measured in the pilot, and a short reference in each target language may turn out to be necessary.
3. IndicF5, the model named in PLAN.md, has an unresolved licence question. Its card says MIT, but the AI4Bharat paper describes it as a fine-tune of F5-TTS [6], whose weights are CC-BY-NC because of the Emilia data [7][8]. The repository has no licence file [3] and the question raised in issue 35 is unanswered [4].
4. Two recent Apache-2.0 releases cover all three languages: ZONOS3-Mini (Zyphra, November 2026) and Maya 2 Native (Maya Research, October 2026).

## Text to speech versus voice conversion
Zero-shot TTS takes text plus a reference clip and speaks in that voice. Voice conversion takes existing speech and changes its timbre, so it needs a separate base TTS for each language and inherits that system's prosody. Seed-VC and OpenVoice V2 are conversion systems.

## Candidates covering Hindi, Marathi and Malayalam
| Model | Type | Code licence | Weights licence | Hugging Face repo and revision | Profile material | Apple Silicon | 8 GB VRAM |
|---|---|---|---|---|---|---|---|
| ZONOS3-Mini | Zero-shot TTS, 43 languages [11] | MIT [13] | Apache-2.0 [11] | `Zyphra/ZONOS3-Mini`, not gated, `2921b88` [12] | 5 to 10 s clip, no transcript, or a 192-d speaker embedding [11] | MLX server and Metal build documented [11][13] | Not verified, weights about 9 GB [13] |
| Maya 2 Native | Zero-shot TTS, 11 Indic + English [14] | Apache-2.0 [14] | Apache-2.0 [14] | `maya-research/maya2-native`, not gated, `87a83ef` [15] | 3 to 10 s clip, exact transcript, language tag [14] | Not supported, Linux with CUDA 12.8 only [14] | No: 7.7 GB steady, 9.2 GB peak, 12 GB advised [14] |
| IndicF5 | Zero-shot TTS, 11 languages [1] | None stated [3] | MIT on card, CC-BY-NC lineage [1][6][7] | `ai4bharat/IndicF5`, gated, `fb652a9` [2] | Clip plus exact transcript [1] | Open loader issue on M4 [5], community MLX port [9] | Likely (1.4 GB), not measured |
| OmniVoice | Zero-shot TTS, 600+ languages [16] | Apache-2.0 [17] | CC-BY-NC [18] | `k2-fsa/OmniVoice`, not gated, `3fc979d` [18] | 3 to 10 s clip, transcript optional, prompt can be saved [17] | `mps` documented [17] | Likely (3.3 GB), not measured |
| DhVaani-0.5 | Zero-shot TTS, 27 languages [22] | MIT per site [23] | CC-BY-NC-4.0 [22] | `ARTPARK-IISc/DhVaani-0.5`, gated [22] | 3 to 10 s clip plus transcript [22] | Not mentioned | Yes (491 MB) [22] |
| Svara voice clone beta | Zero-shot TTS, 19 languages [20] | Not verified | Apache-2.0 on card, base chain not verified [20][21] | `kenpath/svara-tts-voiceclone-beta` | About 10 s clip [20] | Not verified | Not verified |
| Indic Parler-TTS | Fixed voices, no cloning [24] | Apache-2.0 | Apache-2.0 [24] | `ai4bharat/indic-parler-tts`, gated, `660bc53` [25] | Named speaker or description | Not verified | Likely |
| Seed-VC | Voice conversion [26] | GPL-3.0, archived 2025-11-21 [26] | GPL-3.0 [27] | `Plachta/Seed-VC`, `257283f` [27] | 1 to 30 s clip [26] | Supported [26] | Likely |

## Excluded
- Lacking Marathi and Malayalam: OpenVoice V2 [28], F5-TTS base [7], F5-Hindi [32], XTTS-v2 (also non-commercial) [33][35], Chatterbox Multilingual [37], Veena [43].
- No Indian languages: CosyVoice 3 [40], IndexTTS [41].
- MMS-TTS: CC-BY-NC, one model per language, no cloning [44].
- Fish Speech: research licence, language list not verified [42].

## Notes on the leading candidates
- ZONOS3-Mini: text normalisation covers nine languages, none Indian, so numbers and units need our own normaliser [11]. Training data is not disclosed [11]. One month old, with no independent evidence on Indian language quality or code mixing. An optional extra pulls in GPL-3.0 espeak-ng [13].
- Maya 2 Native: the card says reference and output language can differ and that similarity and accent vary [14]. Code-mixed error rates are published [14]. It does not run on the Mac and exceeds the RTX 4060.
- IndicF5: strongest published Indian language evidence [6]. A third-party paper reports large error reductions on code-mixed text after transliterating to native script [45]. A community MLX port reports 0.2 to 0.7 times real time on a base M4 [9].
- OmniVoice: publishes training hours per language (Hindi 117, Marathi 157, Malayalam 167) and states that a cross-language reference gives an accented result [16][17].

## Speaker verification
| Model | Code | Weights | Gated | Note |
|---|---|---|---|---|
| SpeechBrain `spkrec-ecapa-voxceleb` | Apache-2.0 | Apache-2.0 on card [46] | No | 0.80% EER on VoxCeleb1, 16 kHz mono [46] |
| WeSpeaker | Apache-2.0 [47] | Per dataset, VoxCeleb models CC BY 4.0 [48] | Not verified | Multilingual VoxBlink2 model available [48] |
| Resemblyzer | Apache-2.0 [49] | Bundled | No | Older |
| `pyannote/embedding` | MIT | MIT [50] | Yes | About 2.8% EER [50] |

## Proposed order of evaluation
1. ZONOS3-Mini as the first adapter: the only candidate reported as permissively licensed, ungated, covering all target languages and documented on Apple Silicon. Its speaker embedding suits a stored profile.
2. IndicF5 as a research-only quality baseline, if the licence owner accepts that use.
3. Maya 2 Native as a second commercial candidate if a 12 GB or larger NVIDIA GPU becomes available.
4. SpeechBrain ECAPA for speaker checks, with the WeSpeaker multilingual model as the alternative if scores drift between English enrollment and Indian language speech.

## Unknowns
- Whether any model keeps voice identity from an English reference in the three languages.
- Indian language quality, code mixing and medical term pronunciation for ZONOS3-Mini.
- Memory and speed on the M4 Pro and whether ZONOS3-Mini fits 8 GB of VRAM.
- Training data of ZONOS3-Mini and Maya 2 Native.
- The successor that the IndicF5 card mentions could not be located.

## Sources
1. https://huggingface.co/ai4bharat/IndicF5
2. https://huggingface.co/api/models/ai4bharat/IndicF5
3. https://github.com/AI4Bharat/IndicF5
4. https://github.com/AI4Bharat/IndicF5/issues/35
5. https://github.com/AI4Bharat/IndicF5/issues/20
6. https://arxiv.org/abs/2505.20693
7. https://github.com/SWivid/F5-TTS
8. https://huggingface.co/api/models/SWivid/F5-TTS
9. https://huggingface.co/yogenghodke/indic-f5-mlx
10. https://huggingface.co/dheeyantra/dhee-indic-f5
11. https://huggingface.co/Zyphra/ZONOS3-Mini
12. https://huggingface.co/api/models/Zyphra/ZONOS3-Mini
13. https://github.com/Zyphra/ZONOS3-Mini
14. https://huggingface.co/maya-research/maya2-native
15. https://huggingface.co/api/models/maya-research/maya2-native
16. https://raw.githubusercontent.com/k2-fsa/OmniVoice/master/docs/languages.md
17. https://github.com/k2-fsa/OmniVoice
18. https://huggingface.co/k2-fsa/OmniVoice
19. https://huggingface.co/ResembleAI/chatterbox
20. https://huggingface.co/kenpath/svara-tts-voiceclone-beta
21. https://huggingface.co/kenpath/svara-tts-v1
22. https://huggingface.co/ARTPARK-IISc/DhVaani-0.5
23. https://vaani.iisc.ac.in/models
24. https://huggingface.co/ai4bharat/indic-parler-tts
25. https://huggingface.co/api/models/ai4bharat/indic-parler-tts
26. https://github.com/Plachtaa/seed-vc
27. https://huggingface.co/api/models/Plachta/Seed-VC
28. https://huggingface.co/myshell-ai/OpenVoiceV2
32. https://huggingface.co/SPRINGLab/F5-Hindi-24KHz
33. https://huggingface.co/coqui/XTTS-v2
35. https://huggingface.co/coqui/XTTS-v2/blob/main/LICENSE.txt
37. https://github.com/resemble-ai/chatterbox
40. https://github.com/FunAudioLLM/CosyVoice
41. https://github.com/index-tts/index-tts
42. https://github.com/fishaudio/fish-speech
43. https://huggingface.co/maya-research/Veena
44. https://huggingface.co/facebook/mms-tts-mar
45. https://arxiv.org/abs/2604.25441
46. https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb
47. https://github.com/wenet-e2e/wespeaker
48. https://raw.githubusercontent.com/wenet-e2e/wespeaker/master/docs/pretrained.md
49. https://github.com/resemble-ai/Resemblyzer
50. https://huggingface.co/pyannote/embedding

Source numbers follow the original survey notes, so some numbers are unused.
