package cardpack

import (
	"image"
	"image/color"
	"math"
	"runtime"
	"sync"
)

// flashCutoff is the strength below which a decaying flash is dropped: by
// then it moves a pixel by about two levels at most, which no one can see.
const flashCutoff = 0.02

// glow is a soft disc of light whose brightness falls off as (1 - d)^2 to
// nothing at its radius, or a ring of light, brightest along its middle, that
// falls off the same way to its two edges.
type glow struct {
	cx, cy, radius float64
	// hole is a ring's inner edge as a share of radius, 0 for a disc.
	hole float64
	// rgb is the light's colour times its strength, each 0 to 1.
	rgb [3]float64
	// behindCard marks light that the mask holds back over the card.
	behindCard bool
}

func newGlow(cx, cy, radius float64, c color.NRGBA, strength float64) glow {
	s := math.Min(1, strength) / 255
	return glow{cx: cx, cy: cy, radius: radius, rgb: [3]float64{float64(c.R) * s, float64(c.G) * s, float64(c.B) * s}}
}

// newRing returns a ring of light that is brightest at distance middle from its
// centre and reaches halfWidth to either side.
func newRing(cx, cy, middle, halfWidth float64, c color.NRGBA, strength float64) glow {
	g := newGlow(cx, cy, middle+halfWidth, c, strength)
	g.hole = max(0, middle-halfWidth) / g.radius
	return g
}

// behind returns g as light from behind the card.
func (g glow) behind() glow {
	g.behindCard = true
	return g
}

// maskFeather is how many pixels wide the mask's edge is.
const maskFeather = 2

// cardMask holds light back over the card: only the share through of it
// reaches a pixel inside the card's rounded outline, and all of it one
// outside.
type cardMask struct {
	toCard  homography
	bounds  image.Rectangle
	scale   float64 // pixels per card unit
	through float64
}

// newCardMask returns the mask for a card whose corners are at q, or nil,
// which masks nothing, when the card is edge on or nothing is held back.
func newCardMask(q quad, through float64) *cardMask {
	toCard, ok := squareToQuad(q).inverse()
	if !ok || through >= 1 {
		return nil
	}
	minX, maxX := min(q[0], q[2], q[4], q[6]), max(q[0], q[2], q[4], q[6])
	minY, maxY := min(q[1], q[3], q[5], q[7]), max(q[1], q[3], q[5], q[7])
	return &cardMask{
		toCard: toCard,
		bounds: image.Rect(int(minX)-maskFeather, int(minY)-maskFeather, int(maxX)+maskFeather+1, int(maxY)+maskFeather+1),
		// The mean of the left and right edges, which stay about full length
		// as the card turns.
		scale:   (math.Hypot(q[6]-q[0], q[7]-q[1]) + math.Hypot(q[4]-q[2], q[5]-q[3])) / 2 / cardH,
		through: through,
	}
}

// at is the share of the light behind the card that reaches (x, y).
func (m *cardMask) at(x, y float64) float64 {
	u, v := m.toCard.apply(x, y)
	// The signed distance to the rounded outline, negative inside.
	dx := math.Abs(u-0.5)*cardW - (cardW/2 - cardRadius)
	dy := math.Abs(v-0.5)*cardH - (cardH/2 - cardRadius)
	distance := max(dx, dy) - cardRadius
	if dx > 0 && dy > 0 {
		distance = math.Sqrt(dx*dx+dy*dy) - cardRadius
	}
	cover := max(0, min(1, 0.5-distance*m.scale/maskFeather))
	return 1 - cover*(1-m.through)
}

// falloff holds (1 - d)^2 indexed by d^2, so a disc needs no square root per
// pixel; only the pixels in a ring's band take one.
var falloff = func() [4097]float64 {
	var table [4097]float64
	for i := range table {
		d := math.Sqrt(float64(i) / 4096)
		table[i] = (1 - d) * (1 - d)
	}
	return table
}()

// screenLights screens the glows, and wash over the whole frame if its
// strength is above zero, onto dst in one pass. Screening is order-free, so
// this equals applying each light in turn: a pixel v becomes
// 1 - (1 - v) * product(1 - light). A mask, if given, holds back the wash and
// the glows from behind the card. Rows are split across the CPUs.
func screenLights(dst *image.RGBA, glows []glow, wash color.NRGBA, washStrength float64, mask *cardMask) {
	area := image.Rectangle{}
	for _, g := range glows {
		area = area.Union(image.Rect(int(g.cx-g.radius), int(g.cy-g.radius), int(g.cx+g.radius)+1, int(g.cy+g.radius)+1))
	}
	var washLight [3]float64
	if washStrength > 0 {
		area = dst.Bounds()
		washLight = newGlow(0, 0, 0, wash, washStrength).rgb
	}
	area = area.Intersect(dst.Bounds())
	if area.Empty() {
		return
	}
	parallelRows(area, func(y0, y1 int) {
		for y := y0; y < y1; y++ {
			py := float64(y) + 0.5
			row := dst.Pix[dst.PixOffset(area.Min.X, y):]
			masked := mask != nil && y >= mask.bounds.Min.Y && y < mask.bounds.Max.Y
			for x := area.Min.X; x < area.Max.X; x++ {
				px := float64(x) + 0.5
				through := 1.0
				if masked && x >= mask.bounds.Min.X && x < mask.bounds.Max.X {
					through = mask.at(px, py)
				}
				keep := [3]float64{1 - washLight[0]*through, 1 - washLight[1]*through, 1 - washLight[2]*through}
				lit := washStrength > 0
				for i := range glows {
					g := &glows[i]
					dx, dy := (px-g.cx)/g.radius, (py-g.cy)/g.radius
					d2 := dx*dx + dy*dy
					if d2 >= 1 || d2 < g.hole*g.hole {
						continue
					}
					if g.hole > 0 {
						// From the middle of the ring, 0, to its edges, 1.
						d := (2*math.Sqrt(d2) - 1 - g.hole) / (1 - g.hole)
						d2 = min(1, d*d)
					}
					f := falloff[int(d2*4096)]
					if g.behindCard {
						f *= through
					}
					keep[0] *= 1 - g.rgb[0]*f
					keep[1] *= 1 - g.rgb[1]*f
					keep[2] *= 1 - g.rgb[2]*f
					lit = true
				}
				if lit {
					p := row[(x-area.Min.X)*4:]
					for c := range 3 {
						p[c] = uint8(255 - (255-float64(p[c]))*keep[c] + 0.5)
					}
				}
			}
		}
	})
}

// parallelRows runs fn over bands of area's rows, one band per CPU.
func parallelRows(area image.Rectangle, fn func(y0, y1 int)) {
	workers := min(runtime.NumCPU(), area.Dy())
	if workers <= 1 {
		fn(area.Min.Y, area.Max.Y)
		return
	}
	band := (area.Dy() + workers - 1) / workers
	var wg sync.WaitGroup
	for y := area.Min.Y; y < area.Max.Y; y += band {
		wg.Go(func() { fn(y, min(y+band, area.Max.Y)) })
	}
	wg.Wait()
}
