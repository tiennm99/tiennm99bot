package caseopen

import (
	"image"
	"image/color"
	"math"
	"math/rand/v2"

	"golang.org/x/image/draw"
	"golang.org/x/image/math/f64"

	"github.com/tiennm99/tiennm99bot/internal/modules/random/frames"
)

// Layout of the reveal, in pixels.
const (
	revealScale = 1.1 // the winning card against its size on the reel
	revealTop   = 24  // the settled card's top edge
	haloPad     = 20
	resultTop   = 232
	resultWidth = Width * 0.88
	resultLine  = 1.15 // line height over font size
	starSize    = 26.0
	starGap     = 8
)

// Timing and strength of the reveal's light. All of it starts at spinEnd, so
// nothing gives the result away while the reel still moves.
const (
	markerFade   = 0.15
	reelDim      = 0.85
	purpleFlash  = 0.15
	goldFlash    = 0.2
	ringTime     = 0.7
	rayCount     = 12
	raySpeed     = 0.25 // radians a second
	rayStrength  = 0.42
	sparkCount   = 50
	shineTime    = 0.6
	firstShine   = 5.55
	secondShine  = 6.35
	shineHalf    = 22.0 // half the width of the shine's band of light
	shineOpacity = 0.45
)

var (
	warmGold  = color.NRGBA{0xff, 0xd9, 0x7a, 0xff}
	flashGold = color.NRGBA{0xff, 0xe6, 0xa6, 0xff}
)

// flash is the strength of a flash since seconds into the reveal: full on the
// reveal's first frame, then fading over length seconds.
func flash(since, length float64) float64 {
	return 1 - clamp01((since-1.0/FPS)/length)
}

// resultSteps are the layouts the winner's name may use under its card,
// largest first. The tallest leaves room for the stars inside the frame.
var resultSteps = []frames.FitStep{{Size: 44, MaxLines: 1}, {Size: 38, MaxLines: 1}, {Size: 32, MaxLines: 2}, {Size: 28, MaxLines: 2}, {Size: 24, MaxLines: 3}, {Size: 20, MaxLines: 3}}

func fitResult(label string) (lines []string, size float64, err error) {
	return frames.FitLabel(frames.CleanLabel(label), resultWidth, resultSteps)
}

// reveal is the winning card at its final size and the light around it.
type reveal struct {
	card   *image.RGBA
	halo   *image.RGBA // the ring of light, haloPad wider than card all round
	rays   *rays       // gold only
	sparks []spark     // gold only
}

func newReveal(winner Item, rng *rand.Rand) (reveal, error) {
	card, err := drawCard(winner, revealScale)
	if err != nil {
		return reveal{}, err
	}
	r := reveal{card: card, halo: drawHalo(card.Rect.Size(), rarityColors[winner.Rarity])}
	if winner.Rarity == 5 {
		r.rays = newRays(Width/2, revealTop+float64(card.Rect.Dy())/2)
		r.sparks = newSparks(rng)
	}
	return r, nil
}

// drawHalo paints the rarity-coloured ring around a card of the given size: a
// crisp frame inside a soft glow.
func drawHalo(size image.Point, c color.NRGBA) *image.RGBA {
	halo := image.NewRGBA(image.Rect(0, 0, size.X+2*haloPad, size.Y+2*haloPad))
	inner := halo.Rect.Inset(haloPad - 3)
	mask := image.NewAlpha(halo.Rect)
	draw.Draw(mask, inner, image.Opaque, image.Point{}, draw.Src)
	frames.PaintMask(halo, frames.BlurAlpha(mask, 6), image.Point{}, c)
	draw.Draw(halo, inner, image.NewUniform(mix(c, white, 0.35)), image.Point{}, draw.Src)
	return halo
}

// drawReveal clears the reel away and brings the winning card to the middle,
// with more light the rarer it is.
func (s *scene) drawReveal(dst *image.RGBA, t float64) {
	since := t - spinEnd
	u := 1 - clamp01(since/(revealEnd-spinEnd))
	p := 1 - u*u*u
	if p < 1 || s.settled == nil {
		copy(dst.Pix, s.background.Pix)
		s.drawReel(dst, t)
		s.dimReel(dst, reelDim*p)
		s.drawMarker(dst, 1-since/markerFade)
		if p == 1 {
			s.settled = image.NewRGBA(dst.Rect)
			copy(s.settled.Pix, dst.Pix)
		}
	} else {
		copy(dst.Pix, s.settled.Pix)
	}

	// The card's top left corner and its size against the settled card.
	from, size := s.winnerRect().Min, s.reveal.card.Rect.Size()
	lerp := func(a, b float64) float64 { return a + (b-a)*p }
	scale := lerp(cellW/float64(size.X), 1)
	x := lerp(float64(from.X), math.Floor(float64(Width-size.X)/2))
	y := lerp(float64(from.Y), revealTop)

	rarity := rarityColors[s.winner.Rarity]
	switch s.winner.Rarity {
	case 4:
		wash(dst, rarity, 0.35*flash(since, purpleFlash))
		drawRing(dst, x+float64(size.X)*scale/2, y+float64(size.Y)*scale/2, since/ringTime, mix(rarity, white, 0.4))
	case 5:
		s.reveal.rays.draw(dst, since*raySpeed, rayStrength*p)
		wash(dst, flashGold, 0.7*flash(since, goldFlash))
		for _, sp := range s.reveal.sparks {
			sp.draw(dst, since)
		}
	}

	pulse := 0.8 + 0.2*math.Sin(since*5)
	place(dst, faded(s.reveal.halo, p*pulse), x-haloPad*scale, y-haloPad*scale, scale)
	place(dst, s.reveal.card, x, y, scale)

	if s.winner.Rarity == 5 {
		at := image.Rect(int(math.Round(x)), int(math.Round(y)), int(math.Round(x+float64(size.X)*scale)), int(math.Round(y+float64(size.Y)*scale)))
		drawShine(dst, at, (t-firstShine)/shineTime)
		drawShine(dst, at, (t-secondShine)/shineTime)
	}
}

// dimReel blends the reel's band toward the bare stage by amount.
func (s *scene) dimReel(dst *image.RGBA, amount float64) {
	a := int(math.Round(256 * amount))
	band := bandRect()
	from, to := dst.PixOffset(0, band.Min.Y), dst.PixOffset(0, band.Max.Y)
	stage := s.stage.Pix[from:to]
	for i, v := range dst.Pix[from:to] {
		// #nosec G115 — a weighted mean of two uint8 values fits in a uint8.
		dst.Pix[from+i] = uint8((int(v)*(256-a) + int(stage[i])*a) >> 8)
	}
}

// wash blends c over the whole of dst at opacity.
func wash(dst *image.RGBA, c color.NRGBA, opacity float64) {
	a := int(math.Round(256 * opacity))
	if a <= 0 {
		return
	}
	for i := 0; i < len(dst.Pix); i += 4 {
		blend(dst.Pix[i:], c, a)
	}
}

// faded returns a copy of src at opacity.
func faded(src *image.RGBA, opacity float64) *image.RGBA {
	out := image.NewRGBA(src.Rect)
	a := int(math.Round(256 * clamp01(opacity)))
	for i, v := range src.Pix {
		out.Pix[i] = uint8(int(v) * a >> 8) // #nosec G115 — at most v
	}
	return out
}

// place draws src over dst, scaled, with its top left corner at (x, y). At
// full size it lands on whole pixels and stays sharp.
func place(dst, src *image.RGBA, x, y, scale float64) {
	if scale == 1 {
		at := image.Pt(int(math.Round(x)), int(math.Round(y)))
		draw.Draw(dst, src.Rect.Add(at), src, image.Point{}, draw.Over)
		return
	}
	draw.ApproxBiLinear.Transform(dst, f64.Aff3{scale, 0, x, 0, scale, y}, src, src.Rect, draw.Over, nil)
}

// drawRing draws a thin circle of light that grows out from (cx, cy) and
// fades as progress goes from 0 to 1.
func drawRing(dst *image.RGBA, cx, cy, progress float64, c color.NRGBA) {
	if progress <= 0 || progress >= 1 {
		return
	}
	u := 1 - progress
	radius := 90 + 290*(1-u*u)
	const half = 7.0
	for y := range Height {
		dy := float64(y) + 0.5 - cy
		for x := range Width {
			off := math.Abs(math.Hypot(float64(x)+0.5-cx, dy) - radius)
			if off < half {
				frames.Blend(dst.Pix[dst.PixOffset(x, y):], c, 0.85*u*(1-off/half))
			}
		}
	}
}

// drawShine sweeps a soft diagonal band of light across the card at rect as
// progress goes from 0 to 1.
func drawShine(dst *image.RGBA, rect image.Rectangle, progress float64) {
	if progress <= 0 || progress >= 1 {
		return
	}
	centre := -shineHalf + (float64(rect.Dx()+rect.Dy())+2*shineHalf)*progress
	for y := range rect.Dy() {
		for x := range rect.Dx() {
			if off := math.Abs(float64(x+y) - centre); off < shineHalf {
				frames.Blend(dst.Pix[dst.PixOffset(rect.Min.X+x, rect.Min.Y+y):], white, shineOpacity*(1-off/shineHalf))
			}
		}
	}
}

// rays is a fan of light around one point, held as each pixel's place in it.
type rays struct {
	turn     []float32 // the pixel's angle, counted in rays
	strength []float32 // fades with the distance from the centre
}

func newRays(cx, cy float64) *rays {
	r := &rays{turn: make([]float32, Width*Height), strength: make([]float32, Width*Height)}
	for y := range Height {
		for x := range Width {
			dx, dy := float64(x)+0.5-cx, float64(y)+0.5-cy
			fade := 1 - math.Hypot(dx, dy)/390
			r.turn[y*Width+x] = float32((math.Atan2(dy, dx)/(2*math.Pi) + 1) * rayCount)
			r.strength[y*Width+x] = float32(math.Max(0, fade))
		}
	}
	return r
}

// draw blends the fan over dst, turned by angle radians.
func (r *rays) draw(dst *image.RGBA, angle, opacity float64) {
	turned := float32(angle / (2 * math.Pi) * rayCount)
	full := float32(256 * opacity)
	for i, turn := range r.turn {
		if r.strength[i] == 0 {
			continue
		}
		at := turn + turned
		at -= float32(int(at))
		// From 1 along the middle of a ray to 0 halfway to the next.
		beam := 2*at - 1
		if beam < 0 {
			beam = -beam
		}
		beam = (beam - 0.35) / 0.45
		if beam <= 0 {
			continue
		}
		beam = min(1, beam)
		beam *= beam * (3 - 2*beam)
		blend(dst.Pix[i*4:], warmGold, int(beam*r.strength[i]*full+0.5))
	}
}

// spark is one fleck of gold falling past the card.
type spark struct {
	x, y          float64 // where it starts
	speed         float64 // pixels a second
	sway, phase   float64
	size, delay   float64
	twinkleSpeed  float64
	twinkleOffset float64
}

func newSparks(rng *rand.Rand) []spark {
	sparks := make([]spark, sparkCount)
	between := func(low, high float64) float64 { return low + (high-low)*rng.Float64() }
	for i := range sparks {
		sparks[i] = spark{
			// One spark to each slice of the width, so they never bunch up.
			x:             (float64(i) + rng.Float64()) * Width / sparkCount,
			y:             between(-140, 200),
			speed:         between(70, 170),
			sway:          between(3, 12),
			phase:         between(0, 2*math.Pi),
			size:          between(1.8, 4),
			delay:         between(0, 0.35),
			twinkleSpeed:  between(6, 12),
			twinkleOffset: between(0, 2*math.Pi),
		}
	}
	return sparks
}

// draw draws the spark as it is since seconds into the reveal.
func (sp spark) draw(dst *image.RGBA, since float64) {
	age := since - sp.delay
	if age <= 0 {
		return
	}
	x := sp.x + sp.sway*math.Sin(sp.phase+2*age)
	y := sp.y + sp.speed*age
	light := clamp01(age/0.2) * (0.7 + 0.3*math.Sin(sp.twinkleOffset+sp.twinkleSpeed*age))
	frames.DrawRadial(dst, x, y, 0, sp.size*2.5, starColor, 0.35*light)
	frames.DrawRadial(dst, x, y, sp.size*0.4, sp.size, warmGold, light)
}

// drawResult slides the winner's name up under its card and pops its stars.
func (s *scene) drawResult(dst *image.RGBA, t float64) {
	p := clamp01((t - resultIn) / (resultSettled - resultIn))
	if p <= 0 {
		return
	}
	u := 1 - p
	ease := 1 - u*u*u
	top := resultTop + (1-ease)*14
	s.result.Draw(dst, (Width-resultWidth)/2, top, ease)

	rowWidth := float64(s.winner.Rarity)*starSize*1.15 - starSize*0.15
	cy := top + s.resultH + starGap + starSize/2
	for i := range s.winner.Rarity {
		appear := starsStart + float64(i)*starStep
		if t < appear {
			continue
		}
		q := (t - appear) / 0.2
		pop := 1.0
		if q < 0.5 {
			pop = 1.5 * q / 0.5
		} else if q < 1 {
			pop = 1.5 - 0.5*(q-0.5)/0.5
		}
		cx := (Width-rowWidth)/2 + float64(i)*starSize*1.15 + starSize/2
		frames.FillStar(s.raster, dst, cx, cy, starSize*pop, starColor, ease)
	}
}
