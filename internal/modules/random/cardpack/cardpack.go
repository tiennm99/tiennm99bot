// Package cardpack renders the /gacha card-pack wish in process. A clip per
// rarity, pre-rendered in Blender by scripts/blender/gacha-pack.py, plays the
// whole opening: a foil pack turns once and a strip is torn off its right
// side, the light of the card inside shines out, the pack is pulled off the
// card, and the card spins toward the camera and lands face up with its rank
// letter and stars. Go draws the label onto the moving card, following the
// card corners the script tracked for every frame, and adds the flashes and
// glints on top. ffmpeg decodes the clip and encodes the result.
package cardpack

import (
	"context"
	"embed"
	"errors"
	"fmt"
	"image"
	"image/color"
	"math"
	"math/rand/v2"
	"time"

	"github.com/tiennm99/tiennm99bot/internal/modules/random/frames"
)

// Output frame size and timing. They must match the clips and tracks.
const (
	Width           = 540
	Height          = 960
	FPS             = 30
	DurationSeconds = 7
	frameCount      = FPS * DurationSeconds
)

// The card's size and corner radius in card units. They must match CARD_W,
// CARD_H and CARD_RADIUS in scripts/blender/gacha-pack.py.
const (
	cardW      = 2.4
	cardH      = 3.36
	cardRadius = 0.15
)

// When and where the stars are stamped onto the card: star i of n appears
// starsStart + i*starStep seconds in, in a row centred across the card. They
// must match STARS_START, STAR_STEP, the spacing in build_card and STARS_Z in
// scripts/blender/gacha-pack.py.
const (
	starsStart  = 4.30
	starStep    = 0.14
	starSpacing = 0.4   // card units
	starsZ      = -0.98 // card units up from the card's centre
	// starFlare is the time from a star appearing to its flash of light, when
	// it has grown to full size.
	starFlare = 0.12
)

// starLight is the warm light of the stars, the same at every rarity.
var starLight = color.NRGBA{0xff, 0xb4, 0x30, 0xff}

// Light from behind the card reaches its face at cardThrough of its strength,
// so the rank letter and label stay readable. The landing flash hits the face
// in full until fullHit seconds after the landing, then eases to that share
// by hitFaded.
const (
	cardThrough = 0.3
	fullHit     = 0.07
	hitFaded    = 0.15
)

// renderTimeout bounds one wish; a render takes a second or two.
const renderTimeout = 30 * time.Second

// assets holds a clip and its track per rarity. The clips are encoded with
// +faststart so ffmpeg can read them from a pipe.
//
//go:embed assets/pack-3.mp4 assets/pack-4.mp4 assets/pack-5.mp4
//go:embed assets/track-3.json assets/track-4.json assets/track-5.json
var assets embed.FS

// look is a rarity's colours and how loud its effects are.
type look struct {
	glow, core          color.NRGBA
	textTop, textBottom color.NRGBA
	flash               float64
	glints              int
}

var looks = map[int]look{
	3: {
		glow: color.NRGBA{0x40, 0x8c, 0xff, 0xff}, core: color.NRGBA{0xd9, 0xed, 0xff, 0xff},
		textTop: color.NRGBA{0xff, 0xff, 0xff, 0xff}, textBottom: color.NRGBA{0xa8, 0xc8, 0xff, 0xff},
		flash: 0.35, glints: 6,
	},
	4: {
		glow: color.NRGBA{0xa0, 0x50, 0xff, 0xff}, core: color.NRGBA{0xf2, 0xdc, 0xff, 0xff},
		textTop: color.NRGBA{0xff, 0xff, 0xff, 0xff}, textBottom: color.NRGBA{0xdc, 0xb8, 0xff, 0xff},
		flash: 0.5, glints: 10,
	},
	5: {
		glow: color.NRGBA{0xff, 0x9c, 0x24, 0xff}, core: color.NRGBA{0xff, 0xf2, 0xcc, 0xff},
		textTop: color.NRGBA{0xff, 0xfa, 0xe6, 0xff}, textBottom: color.NRGBA{0xff, 0xc4, 0x4a, 0xff},
		flash: 0.7, glints: 16,
	},
}

// Render returns the wish revealing label at rarity stars (3 to 5) as a
// silent H.264 MP4 of Width x Height, DurationSeconds long. seed places the
// glints, so two rolls of the same label differ a little.
func Render(ctx context.Context, label string, rarity int, seed uint64) ([]byte, error) {
	label = frames.CleanLabel(label)
	if label == "" {
		return nil, errors.New("cardpack: label empty")
	}
	lk, ok := looks[rarity]
	if !ok {
		return nil, fmt.Errorf("cardpack: rarity %d out of range", rarity)
	}
	t, err := tracks[rarity]()
	if err != nil {
		return nil, err
	}
	clip, err := assets.ReadFile(fmt.Sprintf("assets/pack-%d.mp4", rarity))
	if err != nil {
		return nil, fmt.Errorf("cardpack: clip %d: %w", rarity, err)
	}
	tex, err := paintLabel(label, lk)
	if err != nil {
		return nil, err
	}
	o := &overlay{look: lk, track: t, label: tex, glints: placeGlints(t, lk, seed), stars: rarity}

	ctx, cancel := context.WithTimeout(ctx, renderTimeout)
	defer cancel()
	encoder, err := frames.NewEncoder(ctx, Width, Height, FPS)
	if err != nil {
		return nil, err
	}
	src, err := frames.OpenClip(ctx, clip, Width, Height, FPS)
	if err != nil {
		encoder.Abort()
		return nil, err
	}
	pipeErr := o.pipe(src, encoder)
	if err := src.Close(); err != nil && pipeErr == nil {
		pipeErr = fmt.Errorf("cardpack: %w", err)
	}
	if pipeErr != nil {
		encoder.Abort()
		return nil, pipeErr
	}
	return encoder.Finish()
}

// overlay draws everything that goes over the clip for one wish.
type overlay struct {
	look   look
	track  *track
	label  *labelTexture
	glints []glint
	stars  int
}

func (o *overlay) pipe(clip *frames.Clip, encoder *frames.Encoder) error {
	frame := image.NewRGBA(image.Rect(0, 0, Width, Height))
	for index := range frameCount {
		if err := clip.Next(frame); err != nil {
			return fmt.Errorf("cardpack: %w", err)
		}
		o.compose(frame, index)
		if err := encoder.WriteFrame(frame); err != nil {
			return err
		}
	}
	return nil
}

// compose draws frame index's overlay onto the clip frame in place.
func (o *overlay) compose(dst *image.RGBA, index int) {
	t := float64(index) / FPS
	f := o.track.Frames[index]
	o.drawLabel(dst, f)
	o.drawGlints(dst, f, t)
	o.drawFlashes(dst, f, t)
	o.drawStarGlints(dst, f, t)
}

// drawFlashes adds the flash as the card lands and the glow of each star as it
// is stamped on, in a single pass over the frame. The landing flash and the
// pulse with the fifth star shine from behind the card. The clip has the light
// of the tear in it already.
func (o *overlay) drawFlashes(dst *image.RGBA, f trackFrame, t float64) {
	var glows []glow
	wash := 0.0
	if a := pulse(t, o.track.Land, 0.03, 0.45) * o.look.flash; a > flashCutoff {
		x, y := f.Card.centre()
		glows = append(glows, newGlow(x, y, Height*0.9, o.look.glow, a*0.45).behind(), newGlow(x, y, Width*0.55, o.look.core, a).behind())
		wash = a * 0.12
	}
	glows = append(glows, o.starGlows(f, t)...)
	if len(glows) > 0 {
		through := 1 - (1-cardThrough)*smoothstep(fullHit, hitFaded, t-o.track.Land)
		screenLights(dst, glows, color.NRGBA{0xff, 0xff, 0xff, 0xff}, wash, newCardMask(f.Card, through))
	}
}

// starPulse is how brightly star i flares at time t, 0 to 1.
func starPulse(i int, t float64) float64 {
	return pulse(t, starsStart+float64(i)*starStep+starFlare, 0.05, 0.16)
}

// starAt is where star i of the card's stars is on screen.
func (o *overlay) starAt(f trackFrame, i int) (x, y float64) {
	u := 0.5 + (float64(i)-float64(o.stars-1)/2)*starSpacing/cardW
	return squareToQuad(f.Card).apply(u, 0.5-starsZ/cardH)
}

// starGlows is the light of the stars at time t: a warm glow on each as it is
// stamped on, a wider one on the last, and at five stars a pulse of the
// rarity colour behind the card with it.
func (o *overlay) starGlows(f trackFrame, t float64) []glow {
	var glows []glow
	for i := range o.stars {
		a := starPulse(i, t)
		if a <= flashCutoff {
			continue
		}
		x, y := o.starAt(f, i)
		last := i == o.stars-1
		radius := 90.0
		if last {
			radius = 160
		}
		glows = append(glows, newGlow(x, y, radius, starLight, a))
		if last && o.stars == 5 {
			cx, cy := f.Card.centre()
			glows = append(glows, newGlow(cx, cy, Height*0.9, o.look.glow, a*0.7*o.look.flash).behind())
		}
	}
	return glows
}

// drawStarGlints flares a glint on each star as it is stamped on.
func (o *overlay) drawStarGlints(dst *image.RGBA, f trackFrame, t float64) {
	for i := range o.stars {
		if a := starPulse(i, t); a > flashCutoff {
			x, y := o.starAt(f, i)
			drawStarGlint(dst, x, y, 45, 0, o.look.core, a)
		}
	}
}

// pulse rises linearly over rise seconds from start and decays
// exponentially with time constant decay.
func pulse(t, start, rise, decay float64) float64 {
	switch {
	case t < start:
		return 0
	case t < start+rise:
		return (t - start) / rise
	default:
		return math.Exp(-(t - start - rise) / decay)
	}
}

// glint is a star of light that flares on the landed card.
type glint struct {
	u, v  float64 // where on the card, in UVs with v running down
	start float64
	life  float64
	size  float64
	angle float64
}

// placeGlints scatters the glints over the card, mostly along its frame,
// across the seconds after the landing.
func placeGlints(t *track, lk look, seed uint64) []glint {
	rng := rand.New(rand.NewPCG(seed, 0x6c616e64))
	out := make([]glint, lk.glints)
	const first, jitter, longest = 0.35, 0.25, 0.8
	window := float64(DurationSeconds) - t.Land - first - jitter - longest
	for i := range out {
		g := glint{
			start: t.Land + first + window*float64(i)/float64(len(out)) + rng.Float64()*jitter,
			life:  0.45 + rng.Float64()*(longest-0.45),
			size:  (0.05 + rng.Float64()*0.05) * Width,
			angle: (rng.Float64() - 0.5) * 0.5,
		}
		if rng.Float64() < 0.7 {
			// On the frame: pick an edge, then a point along it.
			along, edge := 0.06+rng.Float64()*0.88, rng.IntN(4)
			inset := 0.045
			switch edge {
			case 0:
				g.u, g.v = along, inset*0.7
			case 1:
				g.u, g.v = 1-inset, along
			case 2:
				g.u, g.v = along, 1-inset*0.7
			default:
				g.u, g.v = inset, along
			}
		} else {
			g.u, g.v = 0.15+rng.Float64()*0.7, 0.1+rng.Float64()*0.8
		}
		out[i] = g
	}
	return out
}

func (o *overlay) drawGlints(dst *image.RGBA, f trackFrame, t float64) {
	if f.Facing < 0.3 {
		return
	}
	toScreen := squareToQuad(f.Card)
	for _, g := range o.glints {
		p := (t - g.start) / g.life
		if p <= 0 || p >= 1 {
			continue
		}
		strength := math.Sin(p * math.Pi)
		x, y := toScreen.apply(g.u, g.v)
		drawStarGlint(dst, x, y, g.size*(0.4+0.6*strength), g.angle+p*0.6, o.look.core, strength)
	}
}

// drawStarGlint adds a four-pointed glint: a hot core and two crossed,
// tapering streaks.
func drawStarGlint(dst *image.RGBA, cx, cy, size, angle float64, c color.NRGBA, strength float64) {
	screenLights(dst, []glow{newGlow(cx, cy, size*0.35, c, strength*0.9)}, c, 0, nil)
	cos, sin := math.Cos(angle), math.Sin(angle)
	box := image.Rect(int(cx-size), int(cy-size), int(cx+size)+1, int(cy+size)+1).Intersect(dst.Bounds())
	width := math.Max(0.8, size*0.035)
	for y := box.Min.Y; y < box.Max.Y; y++ {
		for x := box.Min.X; x < box.Max.X; x++ {
			dx, dy := float64(x)+0.5-cx, float64(y)+0.5-cy
			along, across := dx*cos+dy*sin, -dx*sin+dy*cos
			a := streak(along, across, size, width) + streak(across, along, size*0.75, width)
			if a > 0.004 {
				addLight(dst.Pix[dst.PixOffset(x, y):], c, a*strength)
			}
		}
	}
}

// streak is a line of light along the first axis, length out from the
// centre each way, tapering to its tips.
func streak(along, across, length, width float64) float64 {
	taper := 1 - math.Abs(along)/length
	if taper <= 0 {
		return 0
	}
	return taper * taper * math.Exp(-(across*across)/(2*width*width*(0.4+taper)))
}

// addLight screens c over an opaque pixel at alpha: bright light brightens
// without clipping hard to white.
func addLight(px []uint8, c color.NRGBA, alpha float64) {
	a := math.Min(1, alpha)
	for i, channel := range [3]uint8{c.R, c.G, c.B} {
		v := float64(px[i]) / 255
		l := float64(channel) / 255 * a
		px[i] = uint8((1-(1-v)*(1-l))*255 + 0.5)
	}
}
