// Package caseopen renders the /csgo case opening in process: a reel of item
// cards spins past a centre marker, slows down, and stops on the winner,
// which moves to the middle and lights up by its rarity while its name and
// stars appear below. Every frame is drawn in Go; ffmpeg encodes the MP4.
package caseopen

import (
	"context"
	"errors"
	"fmt"
	"image"
	"image/color"
	"math"
	"math/rand/v2"
	"strings"
	"time"

	"golang.org/x/image/draw"
	"golang.org/x/image/vector"

	"github.com/tiennm99/tiennm99bot/internal/modules/random/frames"
)

// Output frame size and timing.
const (
	Width           = 640
	Height          = 360
	FPS             = 30
	DurationSeconds = 7
	frameCount      = FPS * DurationSeconds
)

// Seconds from the start of the clip.
const (
	spinStart     = 0.15
	rampEnd       = 0.5
	spinEnd       = 5.2
	revealEnd     = 5.6
	resultIn      = 5.45
	resultSettled = 5.95
	starsStart    = 5.85
	starStep      = 0.1
)

// renderTimeout bounds one opening; it renders in about a second.
const renderTimeout = 30 * time.Second

// Item is one entry that can land on the reel.
type Item struct {
	Label  string
	Rarity int // 3 (blue), 4 (purple), or 5 (gold)
}

var rarityColors = map[int]color.NRGBA{
	3: {0x4b, 0x69, 0xff, 0xff},
	4: {0x88, 0x47, 0xff, 0xff},
	5: {0xe4, 0xae, 0x39, 0xff},
}

var (
	backgroundTop    = color.NRGBA{0x16, 0x18, 0x1e, 0xff}
	backgroundBottom = color.NRGBA{0x0a, 0x0b, 0x0f, 0xff}
	bandColor        = color.NRGBA{0x1b, 0x1e, 0x25, 0xff}
	bandLine         = color.NRGBA{0x34, 0x38, 0x42, 0xff}
	markerColor      = color.NRGBA{0xff, 0xc8, 0x3c, 0xff}
	starColor        = color.NRGBA{0xff, 0xcc, 0x33, 0xff}
	white            = color.NRGBA{0xff, 0xff, 0xff, 0xff}
)

// Render returns the opening that lands on items[winner] as a silent H.264
// MP4 of Width x Height, DurationSeconds long. seed lays out the reel,
// where inside the winning card the marker stops, and the falling sparks.
func Render(ctx context.Context, items []Item, winner int, seed uint64) ([]byte, error) {
	if winner < 0 || winner >= len(items) {
		return nil, fmt.Errorf("caseopen: winner %d out of range", winner)
	}
	for _, item := range items {
		if strings.TrimSpace(item.Label) == "" {
			return nil, errors.New("caseopen: empty label")
		}
		if _, ok := rarityColors[item.Rarity]; !ok {
			return nil, fmt.Errorf("caseopen: rarity %d out of range", item.Rarity)
		}
	}
	scene, err := newScene(items, winner, seed)
	if err != nil {
		return nil, err
	}

	ctx, cancel := context.WithTimeout(ctx, renderTimeout)
	defer cancel()
	encoder, err := frames.NewEncoder(ctx, Width, Height, FPS)
	if err != nil {
		return nil, err
	}
	frame := image.NewRGBA(image.Rect(0, 0, Width, Height))
	for index := range frameCount {
		scene.draw(frame, float64(index)/FPS)
		if err := encoder.WriteFrame(frame); err != nil {
			encoder.Abort()
			return nil, err
		}
	}
	return encoder.Finish()
}

// scene is everything pre-rendered for one opening.
type scene struct {
	reel
	winner Item
	// cards holds the painted card of each item that is on the reel.
	cards map[int]*image.RGBA
	// stage is the bare backdrop; background is the stage with the reel's
	// empty band across it.
	stage, background *image.RGBA
	strip, band       *image.RGBA
	// settled is the background once the reel has dimmed for good, which is
	// the same from revealEnd to the last frame.
	settled *image.RGBA
	reveal  reveal
	result  frames.TextLayer
	resultH float64
	raster  *vector.Rasterizer
}

func newScene(items []Item, winner int, seed uint64) (*scene, error) {
	rng := rand.New(rand.NewPCG(seed, seed^0x9e3779b97f4a7c15))
	s := &scene{
		reel:   newReel(items, winner, rng),
		winner: items[winner],
		cards:  map[int]*image.RGBA{},
		raster: vector.NewRasterizer(1, 1),
		band:   image.NewRGBA(image.Rect(0, 0, Width, cellH)),
	}
	for _, index := range s.slots {
		if s.cards[index] != nil {
			continue
		}
		card, err := drawCard(items[index], 1)
		if err != nil {
			return nil, err
		}
		s.cards[index] = card
	}
	s.stage, s.background = drawBackground()

	var err error
	if s.reveal, err = newReveal(s.winner, rng); err != nil {
		return nil, err
	}
	lines, size, err := fitResult(s.winner.Label)
	if err != nil {
		return nil, err
	}
	face, err := frames.Face(size)
	if err != nil {
		return nil, err
	}
	defer func() { _ = face.Close() }()
	s.resultH = size * resultLine * float64(len(lines))
	glow := rarityColors[s.winner.Rarity]
	glow.A = 220
	s.result = frames.RenderTextLayer(face, lines, resultWidth, size*resultLine, true, glow, 7, 2.5)
	return s, nil
}

func (s *scene) draw(dst *image.RGBA, t float64) {
	if t <= spinEnd {
		copy(dst.Pix, s.background.Pix)
		s.drawReel(dst, t)
		s.drawMarker(dst, 1)
		return
	}
	s.drawReveal(dst, t)
	s.drawResult(dst, t)
}

// drawMarker draws the centre line and its two pointers.
func (s *scene) drawMarker(dst *image.RGBA, opacity float64) {
	if opacity <= 0 {
		return
	}
	c := markerColor
	c.A = uint8(math.Round(255 * math.Min(1, opacity)))
	paint := image.NewUniform(c)
	cx := Width / 2
	top, bottom := reelTop-bandPad, reelTop+cellH+bandPad
	draw.Draw(dst, image.Rect(cx-1, top, cx+1, bottom), paint, image.Point{}, draw.Over)
	for _, tip := range []struct{ base, point float64 }{{float64(top) - 2, float64(top) + 10}, {float64(bottom) + 2, float64(bottom) - 10}} {
		box := image.Rect(cx-10, int(math.Min(tip.base, tip.point))-1, cx+11, int(math.Max(tip.base, tip.point))+2)
		s.raster.Reset(box.Dx(), box.Dy())
		ox, oy := float32(box.Min.X), float32(box.Min.Y)
		s.raster.MoveTo(float32(cx)-9-ox, float32(tip.base)-oy)
		s.raster.LineTo(float32(cx)+9-ox, float32(tip.base)-oy)
		s.raster.LineTo(float32(cx)-ox, float32(tip.point)-oy)
		s.raster.ClosePath()
		s.raster.Draw(dst, box, paint, image.Point{})
	}
}

// drawBackground paints the dark backdrop, and a copy of it with the reel's
// band across.
func drawBackground() (stage, background *image.RGBA) {
	stage = image.NewRGBA(image.Rect(0, 0, Width, Height))
	for y := range Height {
		c := mix(backgroundTop, backgroundBottom, float64(y)/Height)
		draw.Draw(stage, image.Rect(0, y, Width, y+1), image.NewUniform(c), image.Point{}, draw.Src)
	}
	// A soft spotlight on the middle of the stage.
	frames.DrawRadial(stage, Width/2, reelTop+cellH/2, 0, Width*0.55, color.NRGBA{0x2a, 0x2f, 0x3c, 0xff}, 0.7)

	background = image.NewRGBA(stage.Bounds())
	copy(background.Pix, stage.Pix)
	band := bandRect()
	draw.Draw(background, band, image.NewUniform(bandColor), image.Point{}, draw.Src)
	draw.Draw(background, image.Rect(0, band.Min.Y, Width, band.Min.Y+1), image.NewUniform(bandLine), image.Point{}, draw.Src)
	draw.Draw(background, image.Rect(0, band.Max.Y-1, Width, band.Max.Y), image.NewUniform(bandLine), image.Point{}, draw.Src)
	return stage, background
}

// bandRect is the reel's band: the cards with a margin above and below.
func bandRect() image.Rectangle {
	return image.Rect(0, reelTop-bandPad, Width, reelTop+cellH+bandPad)
}

// blend mixes the first three bytes of an opaque pixel toward c by a out of
// 256.
func blend(px []uint8, c color.NRGBA, a int) {
	px = px[:3:3]
	// #nosec G115 — a mean of two uint8 values fits in a uint8.
	px[0], px[1], px[2] = uint8((int(px[0])*(256-a)+int(c.R)*a+128)>>8),
		uint8((int(px[1])*(256-a)+int(c.G)*a+128)>>8),
		uint8((int(px[2])*(256-a)+int(c.B)*a+128)>>8)
}

// clamp01 limits v to the range 0 to 1.
func clamp01(v float64) float64 { return math.Max(0, math.Min(1, v)) }

// mix blends a toward b by t.
func mix(a, b color.NRGBA, t float64) color.NRGBA {
	lerp := func(x, y uint8) uint8 { return uint8(float64(x) + (float64(y)-float64(x))*t + 0.5) }
	return color.NRGBA{lerp(a.R, b.R), lerp(a.G, b.G), lerp(a.B, b.B), 0xff}
}
