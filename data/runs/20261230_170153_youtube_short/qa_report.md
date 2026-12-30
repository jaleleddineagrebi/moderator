# QA report: CHANGES NEEDED

- ✅ **length** [en]: 42.9s (must be under 60s; target 32-50s)
- ✅ **target length** [en]: 42.9s
- ✅ **aspect ratio** [en]: 1080x1920
- ✅ **video codec** [en]: h264
- ✅ **audio track** [en]: present
- ✅ **loudness** [en]: -14.2 LUFS, peak -1.4 dBFS (target -14 LUFS, peak <= -1)
- ✅ **hook timing** [en]: scene_01 spoken in 2.4s (target <= 4s)
- ✅ **caption sync** [en]: 108 words, 38 caption events
- ✅ **visual licenses**: 7 assets: pixabay
- ✅ **visual diversity**: all scenes use distinct footage
- ✅ **audio licenses**: music: original work, no third-party rights; sfx: original work, no third-party rights; voice: synthetic voice; no third-party performance rights
- ❌ **accuracy review** [en]: In scene_02, the instructions omit the requirement that both digits must be odd. Without specifying that both digits are odd, numbers starting with 2 and 4 (e.g., 23, 27, 43, 47) are valid, breaking the psychological force and making the explanation in scene_06 inaccurate. Change VO to: 'Make it a two-digit number under fifty where both digits are odd, and both digits are completely different from each other.' and change on_screen to: 'BOTH DIGITS ODD & DIFFERENT'. → sent to script
- ❌ **metadata review** [en]: The title 'Is Your Number 37? Read This' spoils the punchline and target number before the viewer participates, ruining the psychological reveal on YouTube Shorts where titles overlay the video. Change the title to: 'Can I Predict Your Number? (Mind Test)'. → sent to packaging
- ⚠️ **people rule**: could not check images (ReadTimeout: ); check manually