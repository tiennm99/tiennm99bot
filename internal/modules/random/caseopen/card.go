package caseopen

import (
	"image"
	"image/color"
	"math"
	"unicode"
	"unicode/utf8"

	"golang.org/x/image/draw"
	"golang.org/x/image/font"
	"golang.org/x/image/math/fixed"

	"github.com/tiennm99/tiennm99bot/internal/modules/random/frames"
)

// Card size on the reel, in pixels.
const (
	cellW = 168
	cellH = 176
	barH  = 6 // the rarity bar along the card's bottom edge
)

// cardSteps are the name layouts a card may use, largest first.
var cardSteps = []frames.FitStep{{Size: 30, MaxLines: 2}, {Size: 26, MaxLines: 2}, {Size: 22, MaxLines: 3}, {Size: 18, MaxLines: 3}, {Size: 15, MaxLines: 3}}

// drawCard paints one item card, scale times its size on the reel: a dark
// tile washed with its rarity colour from the bottom, a rarity bar, the
// label's initial as a faint watermark, and the label across the middle. The
// label breaks into the same lines at every scale.
func drawCard(item Item, scale float64) (*image.RGBA, error) {
	w, h := int(math.Round(cellW*scale)), int(math.Round(cellH*scale))
	bar := int(math.Round(barH * scale))
	rarity := rarityColors[item.Rarity]
	card := image.NewRGBA(image.Rect(0, 0, w, h))
	for y := range h {
		at := float64(y) / float64(h)
		c := mix(color.NRGBA{0x2c, 0x2f, 0x38, 0xff}, color.NRGBA{0x1e, 0x20, 0x27, 0xff}, at)
		if wash := (at - 0.45) / 0.55; wash > 0 {
			c = mix(c, rarity, 0.42*wash*wash)
		}
		draw.Draw(card, image.Rect(0, y, w, y+1), image.NewUniform(c), image.Point{}, draw.Src)
	}
	draw.Draw(card, image.Rect(0, h-bar, w, h), image.NewUniform(rarity), image.Point{}, draw.Src)
	edge := image.NewUniform(color.NRGBA{0x3c, 0x40, 0x4b, 0xff})
	draw.Draw(card, image.Rect(0, 0, w, 1), edge, image.Point{}, draw.Src)
	draw.Draw(card, image.Rect(0, 0, 1, h-bar), edge, image.Point{}, draw.Src)
	draw.Draw(card, image.Rect(w-1, 0, w, h-bar), edge, image.Point{}, draw.Src)

	label := frames.CleanLabel(item.Label)
	middle := float64(h-bar) / 2
	if err := drawWatermark(card, initial(label), 120*scale, middle, mix(rarity, white, 0.55)); err != nil {
		return nil, err
	}

	lines, size, err := frames.FitLabel(label, cellW-16, cardSteps)
	if err != nil {
		return nil, err
	}
	size *= scale
	face, err := frames.Face(size)
	if err != nil {
		return nil, err
	}
	defer func() { _ = face.Close() }()
	text := image.NewAlpha(card.Bounds())
	lineHeight := size * 1.18
	// Capital letters are about 0.71 of the font size tall, so this centres
	// them on the middle of their line.
	baseline := middle - lineHeight*float64(len(lines)-1)/2 + 0.355*size
	for i, line := range lines {
		drawCentered(text, face, line, float64(w)/2, baseline+float64(i)*lineHeight)
	}
	frames.PaintMask(card, frames.BlurAlpha(text, 2*scale), image.Point{Y: 1}, color.NRGBA{0, 0, 0, 230})
	frames.PaintMask(card, text, image.Point{}, color.NRGBA{0xf4, 0xf4, 0xf8, 0xff})
	return card, nil
}

// initial is the first letter or digit of label in upper case, or its first
// rune when it has neither.
func initial(label string) string {
	for _, r := range label {
		if unicode.IsLetter(r) || unicode.IsDigit(r) {
			return string(unicode.ToUpper(r))
		}
	}
	r, _ := utf8.DecodeRuneInString(label)
	return string(r)
}

// drawWatermark paints glyph faintly behind the card's text, its ink centred
// across the card and on the height middle.
func drawWatermark(card *image.RGBA, glyph string, size, middle float64, c color.NRGBA) error {
	face, err := frames.Face(size)
	if err != nil {
		return err
	}
	defer func() { _ = face.Close() }()
	ink, _ := font.BoundString(face, glyph)
	mask := image.NewAlpha(card.Bounds())
	d := font.Drawer{Dst: mask, Src: image.Opaque, Face: face}
	d.Dot = fixed.Point26_6{
		X: fixed.I(card.Rect.Dx())/2 - (ink.Min.X+ink.Max.X)/2,
		Y: fixed.Int26_6(middle*64) - (ink.Min.Y+ink.Max.Y)/2,
	}
	d.DrawString(glyph)
	c.A = 31 // about 12%
	frames.PaintMask(card, mask, image.Point{}, c)
	return nil
}

// drawCentered draws s with its advance centred on cx and its baseline at y.
func drawCentered(dst *image.Alpha, face font.Face, s string, cx, y float64) {
	d := font.Drawer{Dst: dst, Src: image.Opaque, Face: face}
	d.Dot = fixed.Point26_6{X: fixed.Int26_6((cx - frames.TextWidth(face, s)/2) * 64), Y: fixed.Int26_6(y * 64)}
	d.DrawString(s)
}
