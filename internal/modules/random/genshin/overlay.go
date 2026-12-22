package genshin

import (
	"fmt"
	"image"
	"image/color"
	"math"

	"golang.org/x/image/draw"
	"golang.org/x/image/math/f64"
	"golang.org/x/image/vector"

	"github.com/tiennm99/tiennm99bot/internal/modules/random/frames"
)

const (
	labelLineHeight = 1.12
	labelWidth      = Width * 0.44
	starSize        = Height * 0.09
	starGap         = Height * 0.025 // between the name and its stars
)

// overlay draws everything that goes over the clip for one wish.
type overlay struct {
	rarity  int
	palette palette
	tier    tier
	// label is the pre-rendered name with its glow and drop shadow.
	label      frames.TextLayer
	labelLines int
	fontSize   float64
	raster     *vector.Rasterizer
}

func newOverlay(label string, rarity int) (*overlay, error) {
	pal, ok := palettes[rarity]
	if !ok {
		return nil, fmt.Errorf("genshin: rarity %d out of range", rarity)
	}
	o := &overlay{rarity: rarity, palette: pal, tier: tiers[rarity], raster: vector.NewRasterizer(1, 1)}
	if err := o.renderLabel(frames.CleanLabel(label)); err != nil {
		return nil, err
	}
	return o, nil
}

// renderLabel lays the name out as large as it fits across the left part of
// the frame and paints it once, white, over a rarity-coloured glow and a
// dark drop shadow.
func (o *overlay) renderLabel(label string) error {
	lines, size, err := frames.FitLabel(label, labelWidth, labelSteps)
	if err != nil {
		return err
	}
	face, err := frames.Face(size)
	if err != nil {
		return err
	}
	defer func() { _ = face.Close() }()

	o.fontSize = size
	o.labelLines = len(lines)
	glow := o.palette.glow
	glow.A = 204
	o.label = frames.RenderTextLayer(face, lines, labelWidth, o.fontSize*labelLineHeight, false, glow, Height*0.035/2, Height*0.012/2)
	return nil
}

// compose writes frame index's output to dst from the decoded clip frame src.
func (o *overlay) compose(dst, src *image.RGBA, index int) {
	t := float64(index) / FPS

	if s := clipZoom(t, o.tier.shake); s > 1 {
		dx, dy := shakeAt(t, o.tier.shake*Height)
		cx, cy := float64(Width)/2, float64(Height)/2
		m := f64.Aff3{s, 0, cx - s*cx + dx, 0, s, cy - s*cy + dy}
		draw.ApproxBiLinear.Transform(dst, m, src, src.Bounds(), draw.Src, nil)
	} else {
		copy(dst.Pix, src.Pix)
	}

	o.drawName(dst, t)
	o.drawFlash(dst, t)
}

// nameTop is the y of the name's first line, placing the name and its stars
// as one block level with the emblem.
func (o *overlay) nameTop() float64 {
	blockHeight := o.fontSize*labelLineHeight*float64(o.labelLines) + starGap + starSize
	return Height*emblemY - blockHeight/2
}

// drawName draws the label and its stars, sliding in from the left.
func (o *overlay) drawName(dst *image.RGBA, t float64) {
	progress := nameProgress(t)
	if progress <= 0 {
		return
	}
	left := Width*0.07 - (1-progress)*Width*0.06
	top := o.nameTop()
	o.label.Draw(dst, left, top, progress)

	rowTop := top + o.fontSize*labelLineHeight*float64(o.labelLines) + starGap
	for i, appear := range starRevealTimes(o.rarity) {
		if t < appear {
			continue
		}
		pop := interpolate(t, []float64{appear, appear + 0.12, appear + 0.24}, []float64{0, 1.6, 1}, linear)
		flare := interpolate(t, []float64{appear, appear + 0.3}, []float64{1, 0}, linear)
		cx := left + float64(i)*starSize*1.12 + starSize/2
		cy := rowTop + starSize/2
		if flare > 0 {
			glow := starSize * 2.4 * o.tier.starFlare * pop
			// A CSS circle gradient reaches the box's corner; it fades out by 65%.
			frames.DrawRadial(dst, cx, cy, 0, glow*math.Sqrt2/2*0.65, starFlareC, 0.9*flare*progress)
		}
		size := starSize * pop
		frames.FillStar(o.raster, dst, cx, cy, size*1.05, starStroke, progress)
		frames.FillStar(o.raster, dst, cx, cy, size*0.985, starFill, progress)
	}
}

// drawFlash draws the impact bloom and the full-frame flash.
func (o *overlay) drawFlash(dst *image.RGBA, t float64) {
	opacity := flashOpacity(t)
	if opacity <= 0 {
		return
	}
	radius := interpolate(t, []float64{flashStart, flashPeak}, []float64{0.1, 2.2}, linear) * Width
	// A CSS circle gradient over the bloom's square box ends at its corner.
	reach := radius * math.Sqrt2
	frames.DrawRadial(dst, Width*emblemX, Height*emblemY, reach*0.35, reach*0.7, color.NRGBA{0xff, 0xff, 0xff, 0xff}, math.Min(1, opacity*1.6))
	frames.Fill(dst, o.palette.flash, opacity)
}
