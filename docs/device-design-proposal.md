# Approved device design — 20 Dec 2026

Preview: `device-design-proposal.png`. This is a concept, not a device screenshot. Labels 1–6 are for review and are not part of the UI. The album and song are fictional examples. Preserve the previously approved weather view.

1. Idle: 1.5× larger clock; tapping the screen reveals the assistant controls. Return to idle after 30 seconds of inactivity.
2. Volume: chosen design D — open with BOOT; show speaker icon, slim adjustable bar, minus and plus over a blurred/dimmed snapshot of the previous screen. No percentage, Done button or legible clock. Tap outside dismisses and restores the previous screen. Blur implementation and speed require physical-device testing.
3. Ready: show Ask and a concise instruction.
4. Listening: animate waveform while recording; automatically send about 1.5 seconds after speech stops, with Send available to finish earlier; handle no speech and the 10-second maximum visibly.
5. Answer: center answer; Stop interrupts speech while playing; return button to Ask after speech ends. Do not display the transcript on the device.
6. Music: proposed Apple Music now-playing view with album art, song, artist, elapsed/total time and touch-adjustable seek bar. When Apple Music is playing and the assistant is idle, show the music screen. Tapping outside the seek bar reveals Ask; dragging the bar seeks. Never interrupt an active conversation to show music. Handle paused/stopped playback, missing artwork, unsupported seeking and Mac disconnect gracefully. Music is to be tackled after other features. Do not change Mac audio routing or start music automatically.

The user explicitly approved the six-screen design and the proposed music-screen behavior on 20 Dec 2026. This approves the direction for implementation; confirm readiness and scope with the user before the final firmware upload if the implementation introduces additional unreviewed UI changes. Show the actual implementation if it differs materially from the approved concept. Backend features, Calendar/Reminders, memory and file access are not represented as new screens here; refer to HANDOFF.md for scope and test status.
