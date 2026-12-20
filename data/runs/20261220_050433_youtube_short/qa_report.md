# QA report: CHANGES NEEDED

- ✅ **length** [en]: 32.6s (must be under 60s; target 32-50s)
- ✅ **target length** [en]: 32.6s
- ✅ **aspect ratio** [en]: 1080x1920
- ✅ **video codec** [en]: h264
- ✅ **audio track** [en]: present
- ✅ **loudness** [en]: -14.0 LUFS, peak -1.5 dBFS (target -14 LUFS, peak <= -1)
- ✅ **hook timing** [en]: scene_01 spoken in 2.2s (target <= 4s)
- ✅ **caption sync** [en]: 89 words, 33 caption events
- ✅ **visual licenses**: 7 assets: pixabay
- ✅ **visual diversity**: all scenes use distinct footage
- ✅ **audio licenses**: music: original work, no third-party rights; sfx: original work, no third-party rights; voice: synthetic voice; no third-party performance rights
- ❌ **accuracy review** [en]: The math trick is fundamentally flawed. Asking a user to pick any number from 5 to 12 and then perform unrelated calculations (2+2, 4+4, 8+8-1) does not mathematically force the number 7. The script says 'Go back to that first number you picked' and then guesses '7', which is only a 1 in 8 chance of being correct. The trick should use a forced mathematical result. Fix: Change scene_06 to 'Most people think of 7 when asked to pick a number between 5 and 12' or use a different force technique. → sent to script
- ⚠️ **grammar review** [en]: In scene_07, the narration ends abruptly with 'because you must' without completing the thought. Fix: Remove 'because you must' or change to 'because you've been caught!'
- ✅ **people rule**: no women beyond face close-ups in 7 scenes and 1 thumbnail(s)