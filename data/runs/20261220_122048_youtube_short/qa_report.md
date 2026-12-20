# QA report: CHANGES NEEDED

- ✅ **length** [en]: 39.8s (must be under 60s; target 32-50s)
- ✅ **target length** [en]: 39.8s
- ✅ **aspect ratio** [en]: 1080x1920
- ✅ **video codec** [en]: h264
- ✅ **audio track** [en]: present
- ✅ **loudness** [en]: -14.2 LUFS, peak -2.2 dBFS (target -14 LUFS, peak <= -1)
- ✅ **hook timing** [en]: scene_01 spoken in 2.0s (target <= 4s)
- ✅ **caption sync** [en]: 98 words, 35 caption events
- ✅ **visual licenses**: 7 assets: pixabay
- ✅ **visual diversity**: all scenes use distinct footage
- ✅ **audio licenses**: music: original work, no third-party rights; sfx: original work, no third-party rights; voice: synthetic voice; no third-party performance rights
- ⚠️ **accuracy review** [en]: In the referenced 2023 research paper on acoustic side-channel attacks, the model achieved 95% accuracy using a smartphone microphone, but 93% accuracy over a Zoom call. Change 'ninety-five percent accuracy' to 'ninety-three percent accuracy' in the VO and '93 PERCENT ACCURACY' on screen.
- ❌ **people rule**: scene_07: A woman is shown sitting in a park using a laptop, showing her upper body and legs rather than a tight face-only close-up.. Replace with footage without women (a face-only close-up is the only exception). → sent to visuals