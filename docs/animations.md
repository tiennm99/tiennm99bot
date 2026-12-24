# Animations

The bot renders four animated replies, all in the bot itself, encoded with the
image's ffmpeg. No other service is involved.

| Command | Drawn by | Made from |
| --- | --- | --- |
| `/wheelofnames` | `internal/modules/random/wheel` | Blender layers (stage, rim, hub, pointer, peg, light and clear-coat maps) plus segments, labels, bulbs, and confetti drawn in Go. The spin is a physics simulation: a hand push, friction and drag, pegs striking a sprung flapper, sometimes a rock back off the last peg |
| `/genshin` | `internal/modules/random/genshin` | One Blender clip per rarity (meteor over a night sea, then the 3D rank emblem) with the flash, shake, label, and stars drawn over it in Go |
| `/gacha` | `internal/modules/random/cardpack` | One Blender clip per rarity (a foil pack stamped with a cat's face, whose eyes light up, is torn open and pulled off a card with the same cat on its back; the card spins, stares, blinks twice and snaps round to its face, where the stars count up and the rank letter is stamped on last) plus a track of the card's corners on every frame and of when it lands and is stamped. Go warps the label onto the moving card with it, lit by the face's shine sweep, and adds the landing flash, a glow on each star, the light of the rank stamp, and the glints |
| `/csgo` | `internal/modules/random/caseopen` | Drawn entirely in Go: a reel of item cards with motion blur, then the winning card moves to the centre with effects that grow with its rarity |

Shared drawing (the embedded label fonts, text layout and glow, stars, the
ffmpeg encoder) lives in `internal/modules/random/frames`. Every clip is a
silent H.264 MP4, which Telegram plays as an animation.

## The `/gacha` show

The cat decides the rarity, and nothing shows it before the cat's first blink:
until then the clip is the same at every rarity, in the blue light of 3 stars.
Each of the two blinks may then change the colour of the cat's eyes and of the
whole room.

| | 3 stars | 4 stars | 5 stars |
| --- | --- | --- | --- |
| First blink, 3.57 s | stays blue | blue to violet | blue to violet |
| Second blink, 3.83 s | stays blue | stays violet | violet to gold |
| Landing, 4.3 s | the label fades in and the stars count up from 4.6 s | same | same |
| Rank stamp | 5.1 s: a glow on the letter | 5.2 s: also light behind the card | 5.4 s: brighter light, a ring that runs out from behind the card, and more confetti |
| To the end | a still card | the card's rim stays faintly lit and the light behind it swells and sinks | the same, brighter, with faster beams |

The label is fully lit from 4.43 s to the end. The landing and rank times come
from the track; a track without them is refused, so install each clip together
with its track. The star times are constants in both `gacha-pack.py` and
`cardpack.go`.

## Label text

`frames.Face` draws text with Noto Sans Bold and falls back to Noto Emoji Bold,
in one colour, for the emoji and symbols Noto Sans lacks. Every label goes
through `frames.CleanLabel` first: it turns `★` into the star emoji, drops
emoji joiners and skin tones, and replaces each run of characters neither font
has (Chinese, Thai and so on) with one `?`. The Telegram caption always keeps
the original text. `frames.FitLabel` picks the font size and line breaks from
a list of layouts to try, keeping words whole and the lines balanced.

`NotoEmoji-Bold.ttf` is made from the variable font in the
[google/fonts](https://github.com/google/fonts/tree/main/ofl/notoemoji)
repository: fixed at weight 700, with the layout features and hinting removed
because the Go renderer uses neither. To make it again, download
`NotoEmoji[wght].ttf` from there, then run:

```sh
uvx --from fonttools fonttools varLib.instancer 'NotoEmoji[wght].ttf' wght=700 -o bold.ttf
uvx --from fonttools pyftsubset bold.ttf --unicodes='*' --layout-features='' \
  --no-hinting --output-file=NotoEmoji-Bold.ttf
```

Both fonts are under the SIL Open Font License, with the licence text beside
them in `internal/modules/random/frames/assets`. Noto Emoji declares no
Reserved Font Name, so the modified file keeps its name.

## Regenerate the Blender assets

The Blender output is committed in each package's `assets/` folder, so
building and running the bot never needs Blender. Regenerate it only after
changing a scene in `scripts/blender/`:

```sh
scripts/gen-assets.sh wheel     # seconds
scripts/gen-assets.sh genshin   # several minutes
scripts/gen-assets.sh gacha     # a few hours on a CPU
scripts/gen-assets.sh --out .tmp/assets wheel   # review before replacing
```

It needs Blender 5 or newer and ffmpeg; set `BLENDER` to a Blender that is not
on `PATH`. Geometry and timing shared between a scene and its Go
renderer are noted at the top of both files; change them together.

`gacha-pack.py` renders on the GPU when Cycles can use one and warns when it
falls back to the CPU. An AMD GPU needs the HIP runtime (`libamdhip64-7` on
Ubuntu). `--device gpu` fails instead of falling back, and `--device cpu`
(`GACHA_DEVICE=cpu` for `gen-assets.sh`) forces the CPU; use it if the GPU
hangs or resets during a render.

The `/gacha` pack is not keyframed. `foil_sim.py` simulates it as thin foil,
welded at the seals and filled, whose strip is pulled off along the tear line;
`gacha-pack.py` moves the hold on the pack, the pull on the strip and the card,
and renders the result with Cycles, so the light is path traced. To try a
change quickly, keep the simulated foil and render a few small frames. Delete
the `--foil` folder after changing the pack's shape or motion, or the old foil
is reused:

```sh
blender -b --factory-startup -P scripts/blender/gacha-pack.py -- --rarity 5 \
  --out .tmp/gacha/look --foil .tmp/gacha/foil --frames 20,48,104,120,131,166 --percent 50
```

## Review a change

`scripts/demo.sh` renders sample clips of the in-process animations,
with a contact sheet beside each, into the ignored `.tmp/demo/`:

```sh
scripts/demo.sh                          # .tmp/demo/current
scripts/demo.sh -only wheel              # one kind: wheel, genshin, gacha, or csgo
scripts/demo.sh compare HEAD~1           # before and after, side by side
```

`compare` renders the given git ref in a temporary worktree and writes one
side-by-side clip per sample to `.tmp/demo/compare/`. The ref must already
contain `cmd/animdemo`. Samples share a seed (`-seed`, default 1), so two runs
of unchanged code match.
