// Package genshin renders the /genshin meteor wish in-process: a pre-rendered
// clip per rarity (a meteor falling over a night sea, then a 3D rank emblem;
// built in Blender by scripts/blender/genshin-wish.py) with the white impact flash, the
// impact shake, the label, and its stars drawn over it in Go. ffmpeg decodes
// the clip and encodes the result.
package genshin

import (
	"image/color"
	"math"

	"github.com/tiennm99/tiennm99bot/internal/modules/random/frames"
)

// Output frame size and timing. Telegram plays the silent H.264 MP4 as an
// animation.
const (
	Width           = 640
	Height          = 360
	FPS             = 30
	DurationSeconds = 7
	frameCount      = FPS * DurationSeconds
)

// Seconds from the start of the clip. The meteor lands at impactAt, which
// starts the first shake and the white flash, so the landing itself is seen.
// The flash peaks and holds, and the clip cuts to the emblem reveal at
// revealStart, while the flash is opaque; the second shake starts as the flash
// begins to clear. impactAt and revealStart must match the clip.
const (
	impactAt      = 2.5
	zoomStart     = 2.4
	flashStart    = 2.5
	flashPeak     = 2.85
	flashHoldEnd  = 2.95
	flashEnd      = 3.3
	revealStart   = 2.95
	revealShakeAt = 3.0
	nameIn        = 3.6
	nameSettled   = 4.1
	starsStart    = 4.1
	starStep      = 0.18
)

// minShakeZoom is the least a shaking clip is enlarged.
const minShakeZoom = 1.04

// The rank emblem's centre, where the meteor strikes, as fractions of the
// frame. The clip is rendered with the same point.
const (
	emblemX = 0.66
	emblemY = 0.47
)

var (
	// starFill is the same gold at every rarity, as in the source game.
	starFill   = color.NRGBA{0xff, 0xcc, 0x33, 0xff}
	starStroke = color.NRGBA{0xff, 0xf6, 0xcf, 0xff}
	starFlareC = color.NRGBA{0xff, 0xf4, 0xc2, 0xff}
)

// palette is the rarity colour of the label glow and the 5★ flash tint.
type palette struct {
	glow  color.NRGBA
	flash color.NRGBA
}

var palettes = map[int]palette{
	3: {glow: color.NRGBA{0x6f, 0xb6, 0xff, 0xff}, flash: color.NRGBA{0xff, 0xff, 0xff, 0xff}},
	4: {glow: color.NRGBA{0xc8, 0x8c, 0xff, 0xff}, flash: color.NRGBA{0xff, 0xff, 0xff, 0xff}},
	5: {glow: color.NRGBA{0xff, 0xd3, 0x6b, 0xff}, flash: color.NRGBA{0xff, 0xf6, 0xdc, 0xff}},
}

// tier is the loudness drawn over the clip; the clip itself scales the
// meteor, rays, rings, and particles by tier.
type tier struct {
	shake     float64 // impact shake amplitude, as a fraction of height
	starFlare float64 // size multiplier of each star's pop flare
}

var tiers = map[int]tier{
	3: {shake: 0, starFlare: 1},
	4: {shake: 0.012, starFlare: 1.4},
	5: {shake: 0.03, starFlare: 2},
}

func easeInOutQuad(t float64) float64 {
	if t < 0.5 {
		return 2 * t * t
	}
	u := -2*t + 2
	return 1 - u*u/2
}

func easeOutCubic(t float64) float64 {
	u := 1 - t
	return 1 - u*u*u
}

func linear(t float64) float64 { return t }

// interpolate maps t through the piecewise-linear curve (xs, ys), clamped at
// both ends, applying ease within each segment.
func interpolate(t float64, xs, ys []float64, ease func(float64) float64) float64 {
	if t <= xs[0] {
		return ys[0]
	}
	for i := 1; i < len(xs); i++ {
		if t <= xs[i] {
			p := ease((t - xs[i-1]) / (xs[i] - xs[i-1]))
			return ys[i-1] + (ys[i]-ys[i-1])*p
		}
	}
	return ys[len(ys)-1]
}

// flashOpacity is the white flash's opacity: it swells from the meteor's
// impact, holds over the cut to the reveal, then fades.
func flashOpacity(t float64) float64 {
	return interpolate(t, []float64{flashStart, flashPeak, flashHoldEnd, flashEnd}, []float64{0, 1, 1, 0}, easeInOutQuad)
}

// nameProgress slides and fades the label in, 0 to 1.
func nameProgress(t float64) float64 {
	return interpolate(t, []float64{nameIn, nameSettled}, []float64{0, 1}, easeOutCubic)
}

// starRevealTimes gives the second each reveal star pops in, one per rarity
// level.
func starRevealTimes(rarity int) []float64 {
	times := make([]float64, rarity)
	for i := range times {
		times[i] = starsStart + float64(i)*starStep
	}
	return times
}

// labelSteps are the layouts tried for the name, largest first: long names
// get smaller text, and a third line once two would be too small to read.
var labelSteps = []frames.FitStep{
	{Size: 48, MaxLines: 2},
	{Size: 43, MaxLines: 2},
	{Size: 38, MaxLines: 2},
	{Size: 34, MaxLines: 3},
	{Size: 30, MaxLines: 3},
	{Size: 27, MaxLines: 3},
	{Size: 24, MaxLines: 3},
	{Size: 22, MaxLines: 3},
}

// clipZoom is the enlargement of a clip that shakes by up to shake, a fraction
// of the height: enough that the frame edge never shows. It eases in just
// before the impact and stays, so its onset is not seen.
func clipZoom(t, shake float64) float64 {
	if shake <= 0 {
		return 1
	}
	zoom := math.Max(minShakeZoom, 1+2*shake)
	return interpolate(t, []float64{zoomStart, impactAt}, []float64{1, zoom}, easeInOutQuad)
}

// shakeAt is the shake in pixels at t: one from the impact, then, once the
// clip has cut to the reveal, one from revealShakeAt.
func shakeAt(t, amplitude float64) (x, y float64) {
	if t < revealStart {
		return shakeOffset(t, impactAt, amplitude)
	}
	return shakeOffset(t, revealShakeAt, amplitude)
}

// shakeOffset is the decaying impact shake in pixels: zero before start and
// once it settles 0.8s later.
func shakeOffset(t, start, amplitude float64) (x, y float64) {
	elapsed := t - start
	if amplitude <= 0 || elapsed < 0 || elapsed > 0.8 {
		return 0, 0
	}
	remaining := 1 - elapsed/0.8
	decay := amplitude * remaining * remaining
	return math.Sin(elapsed*71) * decay, math.Cos(elapsed*53) * decay
}
