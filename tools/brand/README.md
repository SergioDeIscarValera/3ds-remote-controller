# Console artwork

The HOME Menu icons, banners and banner sound of the agent and the probe demo, and the agent's top screen, in the project's look: the README's logo, palette and faces.

```sh
uv run --with pillow python tools/brand/generate.py   # icon.png and banner.png of both titles
uv run --with numpy python tools/brand/sound.py       # the agent's banner.wav
uv run --with pillow python tools/brand/screens.py    # the agent's top screen, as C data
```

They write into `device/agent/ctr`, `device/agent/src` and `examples/probe-demo`, and their outputs are committed, so building a CIA needs none of them. The sound is synthesized from scratch: a low surf riff on a plucked string with reverb, its last note with tremolo.

`screens.py` writes `device/agent/src/home_assets.c`. It holds three things:

- **The background**, everything on the top screen that never changes: the logo, the name and the panel. It is stored as runs of palette colours, in the order the display keeps its pixels, so the agent paints it in one pass.
- **The fonts**, as four-bit coverage for printable ASCII. The agent blends each glyph between two colours as it writes.
- **The flat areas**: the panel and footer rectangles, where the agent writes the state over a single colour. The script fails if either one is not flat.

`make -C device/agent preview` draws every state into PPM files, so the screen can be checked without a console.

## Fonts

Under the SIL Open Font License 1.1, whose texts sit beside them in `fonts/`:

| File | Font |
|---|---|
| `AlfaSlabOne-Regular.ttf` | Alfa Slab One, unmodified |
| `Inter-*-ascii.woff2` | Inter, cut down to ASCII |
| `JetBrainsMono-*-ascii.woff2` | JetBrains Mono, cut down to ASCII, ligatures removed |
