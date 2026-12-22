// Package frames holds the drawing and encoding shared by the animations the
// bot renders in process: the embedded label font, text layout, soft
// shadows, star shapes, pixel blending, and the ffmpeg H.264 encoder.
package frames

import (
	_ "embed"
	"errors"
	"fmt"
	"image"
	"image/color"
	"math"
	"strings"
	"sync"
	"unicode"
	"unicode/utf8"

	"golang.org/x/image/draw"
	"golang.org/x/image/font"
	"golang.org/x/image/font/opentype"
	"golang.org/x/image/font/sfnt"
	"golang.org/x/image/math/fixed"
	"golang.org/x/image/vector"
	"golang.org/x/text/unicode/norm"
)

// labelFont is Noto Sans Bold, which covers Vietnamese. See assets/OFL.txt.
//
//go:embed assets/NotoSans-Bold.ttf
var labelFont []byte

// emojiFont is Noto Emoji Bold, single-colour outlines for the emoji and
// symbols Noto Sans lacks. See assets/OFL-NotoEmoji.txt.
//
//go:embed assets/NotoEmoji-Bold.ttf
var emojiFont []byte

var (
	parseFont  = sync.OnceValues(func() (*opentype.Font, error) { return opentype.Parse(labelFont) })
	parseEmoji = sync.OnceValues(func() (*opentype.Font, error) { return opentype.Parse(emojiFont) })
)

// Ellipsis ends a label that WrapText had to cut short.
const Ellipsis = "…"

// Face returns the label font at size pixels, with emoji drawn from the emoji
// font. Close it when done. Like any font.Face, it is not safe for concurrent
// use.
func Face(size float64) (font.Face, error) {
	text, err := parseFont()
	if err != nil {
		return nil, fmt.Errorf("frames: parse font: %w", err)
	}
	emoji, err := parseEmoji()
	if err != nil {
		return nil, fmt.Errorf("frames: parse emoji font: %w", err)
	}
	options := &opentype.FaceOptions{Size: size, DPI: 72, Hinting: font.HintingNone}
	textFace, err := opentype.NewFace(text, options)
	if err != nil {
		return nil, fmt.Errorf("frames: font face: %w", err)
	}
	emojiFace, err := opentype.NewFace(emoji, options)
	if err != nil {
		_ = textFace.Close()
		return nil, fmt.Errorf("frames: emoji font face: %w", err)
	}
	return &labelFace{Face: textFace, emoji: emojiFace, textFont: text, emojiFont: emoji}, nil
}

// labelFace is the text face, whose line metrics it keeps, with the emoji
// face standing in for the runes the text font lacks.
type labelFace struct {
	font.Face
	emoji               font.Face
	textFont, emojiFont *opentype.Font
	buf                 sfnt.Buffer
}

// pick returns the face that draws r. A rune neither font has stays with the
// text face, which draws its missing-glyph box.
func (f *labelFace) pick(r rune) font.Face {
	if !hasGlyph(f.textFont, &f.buf, r) && hasGlyph(f.emojiFont, &f.buf, r) {
		return f.emoji
	}
	return f.Face
}

func (f *labelFace) Glyph(dot fixed.Point26_6, r rune) (image.Rectangle, image.Image, image.Point, fixed.Int26_6, bool) {
	return f.pick(r).Glyph(dot, r)
}

func (f *labelFace) GlyphBounds(r rune) (fixed.Rectangle26_6, fixed.Int26_6, bool) {
	return f.pick(r).GlyphBounds(r)
}

func (f *labelFace) GlyphAdvance(r rune) (fixed.Int26_6, bool) {
	return f.pick(r).GlyphAdvance(r)
}

// Kern is zero between runes drawn from different fonts.
func (f *labelFace) Kern(r0, r1 rune) fixed.Int26_6 {
	face := f.pick(r0)
	if face != f.pick(r1) {
		return 0
	}
	return face.Kern(r0, r1)
}

func (f *labelFace) Close() error { return errors.Join(f.Face.Close(), f.emoji.Close()) }

func hasGlyph(parsed *opentype.Font, buf *sfnt.Buffer, r rune) bool {
	index, err := parsed.GlyphIndex(buf, r)
	return err == nil && index != 0
}

// CleanLabel prepares a user's text for drawing with Face: composed, trimmed,
// with single spaces, and holding only runes the fonts can draw. Stars become
// the star emoji, emoji joiners and skin tones go, and each run of runes
// neither font has (Chinese, Thai and so on) becomes one "?". The result is
// empty only when label is blank.
func CleanLabel(label string) string {
	if strings.TrimSpace(label) == "" {
		return ""
	}
	text, textErr := parseFont()
	emoji, emojiErr := parseEmoji()
	if textErr != nil || emojiErr != nil {
		// Face reports the error; leave the runes alone here.
		return norm.NFC.String(strings.TrimSpace(label))
	}
	var (
		buf     sfnt.Buffer
		out     strings.Builder
		missing bool // the last rune kept was part of an undrawable run
		space   bool // a space is due before the next rune
	)
	for _, r := range norm.NFC.String(label) {
		switch {
		case r == '\u2605' || r == '\u2606': // black and white star
			r = '\u2b50'
		case r == '\ufe0e' || r == '\ufe0f' || r == '\u200b' || r == '\u200d' || (r >= 0x1f3fb && r <= 0x1f3ff):
			continue
		case unicode.IsSpace(r):
			space, missing = out.Len() > 0, false
			continue
		}
		drawable := hasGlyph(text, &buf, r) || hasGlyph(emoji, &buf, r)
		if !drawable {
			if missing {
				continue
			}
			r = '?'
		}
		missing = !drawable
		if space {
			out.WriteByte(' ')
			space = false
		}
		out.WriteRune(r)
	}
	if out.Len() == 0 {
		return "?"
	}
	return out.String()
}

// TextWidth is the advance width of s in pixels.
func TextWidth(face font.Face, s string) float64 {
	return float64(font.MeasureString(face, s)) / 64
}

// WrapText breaks text into lines no wider than width, breaking inside a word
// only when the word alone is too wide, and clamps it to maxLines with an
// ellipsis.
func WrapText(face font.Face, text string, width float64, maxLines int) []string {
	fits := func(s string) bool { return TextWidth(face, s) <= width }
	var lines []string
	current := ""
	for _, word := range strings.FieldsFunc(text, unicode.IsSpace) {
		candidate := word
		if current != "" {
			candidate = current + " " + word
		}
		if fits(candidate) {
			current = candidate
			continue
		}
		if current != "" {
			lines = append(lines, current)
		}
		current = ""
		for _, r := range word {
			if current != "" && !fits(current+string(r)) {
				lines = append(lines, current)
				current = ""
			}
			current += string(r)
		}
	}
	if current != "" {
		lines = append(lines, current)
	}
	if len(lines) <= maxLines {
		return lines
	}
	last := []rune(lines[maxLines-1])
	for len(last) > 0 && !fits(string(last)+Ellipsis) {
		last = last[:len(last)-1]
	}
	return append(lines[:maxLines-1], strings.TrimRightFunc(string(last), unicode.IsSpace)+Ellipsis)
}

// FitStep is one layout FitLabel may try: a font size in pixels and the most
// lines the text may take at that size.
type FitStep struct {
	Size     float64
	MaxLines int
}

// maxCutBack is the longest cut-off piece of a word FitLabel removes so that
// the ellipsis follows a whole word.
const maxCutBack = 8

// FitLabel lays label out in lines no wider than width, at the first of steps
// where it fits with every word whole, and returns that step's size. Wrapped
// lines are balanced: the words are split so that the widest line is as
// narrow as possible. When no step fits, the last one is used with WrapText,
// which may break words and end in an ellipsis.
func FitLabel(label string, width float64, steps []FitStep) (lines []string, size float64, err error) {
	if len(steps) == 0 {
		return nil, 0, errors.New("frames: no label layout to try")
	}
	words := strings.FieldsFunc(label, unicode.IsSpace)
	for i, step := range steps {
		face, err := Face(step.Size)
		if err != nil {
			return nil, 0, err
		}
		maxLines := max(1, step.MaxLines)
		lines, fits := wrapWords(face, words, width, maxLines)
		if !fits && i == len(steps)-1 {
			lines, fits = cutAtWord(WrapText(face, label, width, maxLines), words), true
		}
		_ = face.Close()
		if fits {
			return lines, step.Size, nil
		}
	}
	return nil, 0, errors.New("frames: label does not fit") // unreachable: the last step always fits
}

// wrapWords breaks words into the fewest lines no wider than width, balanced,
// or reports false when that takes more than maxLines or a word is too wide.
func wrapWords(face font.Face, words []string, width float64, maxLines int) ([]string, bool) {
	count, current := 0, ""
	for _, word := range words {
		if TextWidth(face, word) > width {
			return nil, false
		}
		if joined := current + " " + word; current != "" && TextWidth(face, joined) <= width {
			current = joined
			continue
		}
		current = word
		if count++; count > maxLines {
			return nil, false
		}
	}
	if count == 0 {
		return nil, true
	}
	lines, _ := balance(face, words, count)
	return lines, true
}

// balance splits words into exactly n lines, 1 <= n <= len(words), whose
// widest line is as narrow as possible, and returns them with that width.
func balance(face font.Face, words []string, n int) ([]string, float64) {
	if n == 1 {
		line := strings.Join(words, " ")
		return []string{line}, TextWidth(face, line)
	}
	var best []string
	bestWidth := math.Inf(1)
	for i := 1; i <= len(words)-n+1; i++ {
		first := strings.Join(words[:i], " ")
		firstWidth := TextWidth(face, first)
		if firstWidth >= bestWidth {
			break
		}
		rest, restWidth := balance(face, words[i:], n-1)
		if widest := math.Max(firstWidth, restWidth); widest < bestWidth {
			best, bestWidth = append([]string{first}, rest...), widest
		}
	}
	return best, bestWidth
}

// cutAtWord moves the ellipsis that ends lines, WrapText's layout of words,
// back to the previous space when it follows a piece of a word no longer than
// maxCutBack.
func cutAtWord(lines, words []string) []string {
	if len(lines) == 0 {
		return lines
	}
	end := len(lines) - 1
	last, cut := strings.CutSuffix(lines[end], Ellipsis)
	if !cut {
		return lines
	}
	rest := strings.Join(words, " ")
	for _, line := range lines[:end] {
		rest = strings.TrimPrefix(strings.TrimPrefix(rest, line), " ")
	}
	rest = strings.TrimPrefix(rest, last)
	if rest == "" || rest[0] == ' ' || strings.HasPrefix(rest, Ellipsis) {
		return lines // whole words, or an ellipsis of the label's own
	}
	space := strings.LastIndexByte(last, ' ')
	if space < 0 || utf8.RuneCountInString(last[space+1:]) > maxCutBack {
		return lines
	}
	lines[end] = last[:space] + Ellipsis
	return lines
}

// PaintMask fills c through mask, offset by off, over dst.
func PaintMask(dst *image.RGBA, mask *image.Alpha, off image.Point, c color.NRGBA) {
	draw.DrawMask(dst, dst.Bounds().Add(off), image.NewUniform(c), image.Point{}, mask, image.Point{}, draw.Over)
}

// BlurAlpha approximates a Gaussian blur of standard deviation sigma with
// three box blurs.
func BlurAlpha(src *image.Alpha, sigma float64) *image.Alpha {
	radius := int(math.Round((math.Sqrt(1+4*sigma*sigma) - 1) / 2))
	out := image.NewAlpha(src.Bounds())
	copy(out.Pix, src.Pix)
	if radius < 1 {
		return out
	}
	w, h := src.Bounds().Dx(), src.Bounds().Dy()
	tmp := make([]uint8, len(out.Pix))
	for range 3 {
		boxBlur(out.Pix, tmp, w, h, radius, 1, w)
		boxBlur(tmp, out.Pix, h, w, radius, w, 1)
	}
	return out
}

// boxBlur averages runs of length 2*radius+1 along one axis: each of `lines`
// lines holds `n` samples `step` apart, and consecutive lines are `stride`
// apart.
func boxBlur(src, dst []uint8, n, lines, radius, step, stride int) {
	span := 2*radius + 1
	for line := range lines {
		base := line * stride
		sum := 0
		for i := -radius; i <= radius; i++ {
			sum += int(src[base+min(max(i, 0), n-1)*step])
		}
		for i := range n {
			// #nosec G115 — the mean of uint8 samples fits in a uint8.
			dst[base+i*step] = uint8(sum / span)
			sum += int(src[base+min(i+radius+1, n-1)*step]) - int(src[base+max(i-radius, 0)*step])
		}
	}
}

// starPath is a five-pointed star in a 24-unit box centred on (12, 12).
var starPath = [][2]float64{
	{12, 1.6}, {15.1, 8.2}, {22.3, 9.1}, {17, 14.1}, {18.4, 21.2},
	{12, 17.7}, {5.6, 21.2}, {7, 14.1}, {1.7, 9.1}, {8.9, 8.2},
}

// FillStar draws a five-pointed star size pixels across, centred on
// (cx, cy), in c at opacity. raster is reused between calls.
func FillStar(raster *vector.Rasterizer, dst *image.RGBA, cx, cy, size float64, c color.NRGBA, opacity float64) {
	if size < 1 || opacity <= 0 {
		return
	}
	box := image.Rect(int(cx-size/2)-1, int(cy-size/2)-1, int(cx+size/2)+2, int(cy+size/2)+2).Intersect(dst.Bounds())
	if box.Empty() {
		return
	}
	raster.Reset(box.Dx(), box.Dy())
	scale := size / 24
	for i, p := range starPath {
		x := float32(cx + (p[0]-12)*scale - float64(box.Min.X))
		y := float32(cy + (p[1]-12)*scale - float64(box.Min.Y))
		if i == 0 {
			raster.MoveTo(x, y)
		} else {
			raster.LineTo(x, y)
		}
	}
	raster.ClosePath()
	c.A = uint8(math.Round(float64(c.A) * math.Min(1, opacity)))
	raster.Draw(dst, box, image.NewUniform(c), image.Point{})
}

// Blend mixes an opaque RGBA pixel toward c by alpha.
func Blend(px []uint8, c color.NRGBA, alpha float64) {
	a := math.Min(1, alpha)
	px[0] = uint8(float64(px[0]) + (float64(c.R)-float64(px[0]))*a + 0.5)
	px[1] = uint8(float64(px[1]) + (float64(c.G)-float64(px[1]))*a + 0.5)
	px[2] = uint8(float64(px[2]) + (float64(c.B)-float64(px[2]))*a + 0.5)
	px[3] = 0xff
}

// DrawRadial blends c over dst in a disc around (cx, cy): fully at alpha up
// to inner, fading linearly to nothing at outer.
func DrawRadial(dst *image.RGBA, cx, cy, inner, outer float64, c color.NRGBA, alpha float64) {
	if alpha <= 0 || outer <= 0 {
		return
	}
	box := image.Rect(int(cx-outer), int(cy-outer), int(cx+outer)+1, int(cy+outer)+1).Intersect(dst.Bounds())
	for y := box.Min.Y; y < box.Max.Y; y++ {
		for x := box.Min.X; x < box.Max.X; x++ {
			d := math.Hypot(float64(x)+0.5-cx, float64(y)+0.5-cy)
			a := alpha
			if d > inner {
				a *= math.Max(0, math.Min(1, (outer-d)/(outer-inner)))
			}
			if a > 0 {
				Blend(dst.Pix[dst.PixOffset(x, y):], c, a)
			}
		}
	}
}

// Fill blends c over the whole of dst at alpha.
func Fill(dst *image.RGBA, c color.NRGBA, alpha float64) {
	for i := 0; i < len(dst.Pix); i += 4 {
		Blend(dst.Pix[i:], c, alpha)
	}
}

// TextLayer is text painted once for reuse across frames: white glyphs over
// a soft glow and a drop shadow, padded by Pad pixels on every side so the
// blur has room.
type TextLayer struct {
	Image *image.RGBA
	Pad   int
}

// RenderTextLayer lays lines out width pixels wide, lineHeight apart, either
// centred or left-aligned, with a glow of standard deviation glowSigma and a
// dark drop shadow of shadowSigma.
func RenderTextLayer(face font.Face, lines []string, width, lineHeight float64, centered bool, glow color.NRGBA, glowSigma, shadowSigma float64) TextLayer {
	metrics := face.Metrics()
	ascent, descent := float64(metrics.Ascent)/64, float64(metrics.Descent)/64
	baseline := (lineHeight-(ascent+descent))/2 + ascent
	pad := int(math.Ceil(glowSigma * 3))
	w := int(math.Ceil(width)) + 2*pad
	h := int(math.Ceil(lineHeight*float64(len(lines)))) + 2*pad

	mask := image.NewAlpha(image.Rect(0, 0, w, h))
	drawer := font.Drawer{Dst: mask, Src: image.Opaque, Face: face}
	for i, line := range lines {
		x := float64(pad)
		if centered {
			x += (width - TextWidth(face, line)) / 2
		}
		drawer.Dot = fixed.Point26_6{
			X: fixed.Int26_6(x * 64),
			Y: fixed.Int26_6((float64(pad) + float64(i)*lineHeight + baseline) * 64),
		}
		drawer.DrawString(line)
	}

	layer := image.NewRGBA(mask.Bounds())
	PaintMask(layer, BlurAlpha(mask, glowSigma), image.Point{}, glow)
	PaintMask(layer, BlurAlpha(mask, shadowSigma), image.Point{Y: 2}, color.NRGBA{0, 0, 0, 204})
	PaintMask(layer, mask, image.Point{}, color.NRGBA{0xff, 0xff, 0xff, 0xff})
	return TextLayer{Image: layer, Pad: pad}
}

// Draw blends the layer over dst with its text box's top-left at (x, y).
func (l TextLayer) Draw(dst *image.RGBA, x, y, opacity float64) {
	if opacity <= 0 {
		return
	}
	at := image.Pt(int(math.Round(x))-l.Pad, int(math.Round(y))-l.Pad)
	alpha := uint8(math.Round(255 * math.Min(1, opacity)))
	draw.DrawMask(dst, l.Image.Bounds().Add(at), l.Image, image.Point{}, image.NewUniform(color.Alpha{alpha}), image.Point{}, draw.Over)
}
