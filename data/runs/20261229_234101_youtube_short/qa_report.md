# QA report: CHANGES NEEDED

- ✅ **length** [en]: 45.7s (must be under 60s; target 32-50s)
- ✅ **target length** [en]: 45.7s
- ✅ **aspect ratio** [en]: 1080x1920
- ✅ **video codec** [en]: h264
- ✅ **audio track** [en]: present
- ✅ **loudness** [en]: -13.9 LUFS, peak -1.5 dBFS (target -14 LUFS, peak <= -1)
- ✅ **hook timing** [en]: scene_01 spoken in 2.4s (target <= 4s)
- ✅ **caption sync** [en]: 124 words, 46 caption events
- ✅ **visual licenses**: 7 assets: pixabay
- ✅ **visual diversity**: all scenes use distinct footage
- ✅ **audio licenses**: music: original work, no third-party rights; sfx: original work, no third-party rights; voice: synthetic voice; no third-party performance rights
- ❌ **visual_fit review** [en]: Scene 01 is missing the primary visual stimulus. The user is told to stare at a vortex, but 'hypnotic spiral vortex' is in scene 01 while the 'vortex' script starts in scene 02. Additionally, the vortex must remain on screen until the transition in scene 05 for the effect to work. Change scene 01, 02, 03, and 04 visual queries to ensure a consistent high-contrast rotating spiral is visible throughout. → sent to visuals
- ❌ **visual_fit review** [en]: Scene 05 is where the user is told to look at their hand or a wall. Showing 'liquid metal ripple' stock footage will interfere with the actual illusion. Change scene 05 visual query to a prompt for the user to look away, or use a static, high-detail image like 'brick wall texture' to make the perceived melting effect more obvious. → sent to visuals
- ⚠️ **sensitivity review** [en]: The script uses the term 'hallucinating' and 'hallucination test' which can be sensitive. However, in the context of the 'Motion Aftereffect' science, it is technically accurate, though 'perceptual distortion' is safer. No change required unless strict medical guidelines apply.
- ✅ **people rule**: no women beyond face close-ups in 7 scenes and 1 thumbnail(s)