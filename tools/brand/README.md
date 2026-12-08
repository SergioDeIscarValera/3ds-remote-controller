# Console artwork

The HOME Menu icons, banners and banner sound of the agent and the probe demo, in the project's look: the README's logo, palette and faces.

```sh
uv run --with pillow python tools/brand/generate.py   # icon.png and banner.png of both titles
uv run --with numpy python tools/brand/sound.py       # the agent's banner.wav
```

Both write into `device/agent/ctr` and `examples/probe-demo`, and their outputs are committed, so building a CIA needs neither script. The sound is synthesized from scratch: a low surf riff on a plucked string with reverb, its last note with tremolo.

## Fonts

Under the SIL Open Font License 1.1, whose texts sit beside them in `fonts/`:

| File | Font |
|---|---|
| `AlfaSlabOne-Regular.ttf` | Alfa Slab One, unmodified |
| `Inter-*-ascii.woff2` | Inter, cut down to ASCII |
| `JetBrainsMono-*-ascii.woff2` | JetBrains Mono, cut down to ASCII, ligatures removed |
