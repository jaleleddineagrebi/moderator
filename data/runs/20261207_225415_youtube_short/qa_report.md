# QA report: CHANGES NEEDED

- ✅ **length** [en]: 40.6s (must be under 60s; target 32-50s)
- ✅ **target length** [en]: 40.6s
- ✅ **aspect ratio** [en]: 1080x1920
- ✅ **video codec** [en]: h264
- ✅ **audio track** [en]: present
- ✅ **loudness** [en]: -14.2 LUFS, peak -1.5 dBFS (target -14 LUFS, peak <= -1)
- ✅ **hook timing** [en]: scene_01 spoken in 2.4s (target <= 4s)
- ✅ **caption sync** [en]: 115 words, 43 caption events
- ✅ **visual licenses**: 7 assets: pixabay
- ✅ **visual diversity**: all scenes use distinct footage
- ✅ **audio licenses**: music: original work, no third-party rights; sfx: original work, no third-party rights; voice: synthetic voice; no third-party performance rights
- ⚠️ **accuracy review** [en]: The prompt 'comment YES if your dot moved, which is exactly why...' in scene_07 ends abruptly without completing the thought. Fix: Change to 'comment YES if your dot moved, because you need to...'
- ❌ **people rule**: scene_06: In all three frames, a woman is clearly visible in the second row, wearing a light-colored jacket over a dark top.. Replace with footage without women (a face-only close-up is the only exception). → sent to visuals