# QA report: PASSED

- ✅ **length** [en]: 38.1s (must be under 60s; target 32-50s)
- ✅ **target length** [en]: 38.1s
- ✅ **aspect ratio** [en]: 1080x1920
- ✅ **video codec** [en]: h264
- ✅ **audio track** [en]: present
- ✅ **loudness** [en]: -14.1 LUFS, peak -1.4 dBFS (target -14 LUFS, peak <= -1)
- ✅ **hook timing** [en]: scene_01 spoken in 3.0s (target <= 4s)
- ✅ **caption sync** [en]: 96 words, 35 caption events
- ✅ **visual licenses**: 7 assets: pixabay
- ✅ **visual diversity**: all scenes use distinct footage
- ✅ **audio licenses**: music: original work, no third-party rights; sfx: original work, no third-party rights; voice: synthetic voice; no third-party performance rights
- ⚠️ **accuracy review** [en]: In scene_05, instructions say 'tap current network details, and toggle MAC address type to Private or Randomized'. However, network details settings generally only apply to that specific network when connected, whereas probe requests broadcast when disconnected are handled at the OS level (and modern iOS/Android randomize MAC addresses during scanning by default). Clarify in script scene_05: 'Open your Wi-Fi settings, tap your network or privacy options, and make sure Private or Randomized MAC address is enabled.'
- ✅ **people rule**: no women beyond face close-ups in 7 scenes and 1 thumbnail(s)