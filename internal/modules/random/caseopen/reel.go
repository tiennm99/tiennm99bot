package caseopen

import (
	"image"
	"math"
	"math/rand/v2"

	"golang.org/x/image/draw"

	"github.com/tiennm99/tiennm99bot/internal/modules/random/frames"
)

// Reel layout, in pixels.
const (
	cellGap    = 8
	pitch      = cellW + cellGap
	reelTop    = 92
	bandPad    = 12
	edgeFade   = 110
	reelLength = 29
	// winnerSlot leaves enough cells after the winner to fill the frame.
	winnerSlot = reelLength - 5
	// openingSlots are the slots in view before the reel moves.
	openingSlots = 4
)

// Reel motion: a hold, a steady acceleration over rampTime, then braking with
// the distance left falling as the power brakePower of the time left.
const (
	rampTime   = rampEnd - spinStart
	brakeTime  = spinEnd - rampEnd
	brakePower = 2.5
)

// reel is which item each slot shows and where the reel stops.
type reel struct {
	slots      []int // item index on each reel slot
	finalShift float64
}

// newReel lays out the reel. The winner is fixed; rng only picks the cards
// around it and the point of the winning card that stops at the marker.
func newReel(items []Item, winner int, rng *rand.Rand) reel {
	// Most stops are near an edge of the winning card: barely across into it,
	// or nearly out of its far side. Even those stay clear of the edge itself.
	var landing float64
	switch p := rng.Float64(); {
	case p < 0.35:
		landing = 0.04 + 0.06*rng.Float64()
	case p < 0.70:
		landing = 0.90 + 0.06*rng.Float64()
	default:
		landing = 0.20 + 0.60*rng.Float64()
	}
	// The stop is a whole pixel, so the cards at rest are sharp.
	return reel{
		slots:      fillSlots(items, winner, landing < 0.5, rng),
		finalShift: winnerSlot*pitch + math.Round(landing*cellW) - Width/2,
	}
}

// fillSlots picks the item of every slot. Cards that look the same, which is
// decided by label, never sit side by side when there are three or more
// labels, and at most two do when there are two. The winner's neighbours
// always differ from it when anything does, and the one nearer the marker
// (the slot before the winner when beforeIsNear) also differs in rarity when
// it can. The slots in view at the start show as many labels as possible.
func fillSlots(items []Item, winner int, beforeIsNear bool, rng *rand.Rand) []int {
	labels := make([]string, len(items))
	distinct := map[string]bool{}
	for i, item := range items {
		labels[i] = frames.CleanLabel(item.Label)
		distinct[labels[i]] = true
	}
	slots := make([]int, reelLength)
	for i := range slots {
		slots[i] = -1
	}
	slots[winnerSlot] = winner

	// pick returns a random item that passes every filter, dropping filters
	// from the last one until some item passes.
	pick := func(filters ...func(item int) bool) int {
		for ; ; filters = filters[:len(filters)-1] {
			var candidates []int
		next:
			for item := range items {
				for _, ok := range filters {
					if !ok(item) {
						continue next
					}
				}
				candidates = append(candidates, item)
			}
			if len(candidates) > 0 {
				return candidates[rng.IntN(len(candidates))]
			}
		}
	}
	notWinner := func(item int) bool { return labels[item] != labels[winner] }
	otherRarity := func(item int) bool { return items[item].Rarity != items[winner].Rarity }
	near, far := winnerSlot+1, winnerSlot-1
	if beforeIsNear {
		near, far = far, near
	}
	slots[near] = pick(notWinner, otherRarity)
	slots[far] = pick(notWinner)

	maxRun := 1
	if len(distinct) == 2 {
		maxRun = 2
	}
	shown := map[string]bool{}
	for slot := range slots {
		if slots[slot] >= 0 {
			continue
		}
		shortRun := func(item int) bool {
			run := 1
			for i := slot - 1; i >= 0 && labels[slots[i]] == labels[item]; i-- {
				run++
			}
			for i := slot + 1; i < reelLength && slots[i] >= 0 && labels[slots[i]] == labels[item]; i++ {
				run++
			}
			return run <= maxRun
		}
		unseen := func(item int) bool { return slot >= openingSlots || !shown[labels[item]] }
		slots[slot] = pick(shortRun, unseen)
		shown[labels[slots[slot]]] = true
	}
	return slots
}

// shift is how far the reel has scrolled at t. Distance and speed are both
// continuous where the acceleration hands over to the braking.
func (r reel) shift(t float64) float64 {
	brake := r.finalShift / (1 + brakePower*rampTime/(2*brakeTime))
	switch {
	case t <= spinStart:
		return 0
	case t < rampEnd:
		return brakePower * brake / brakeTime * (t - spinStart) * (t - spinStart) / (2 * rampTime)
	case t < spinEnd:
		return r.finalShift - brake*math.Pow((spinEnd-t)/brakeTime, brakePower)
	default:
		return r.finalShift
	}
}

// winnerRect is where the winning card sits once the reel stops.
func (r reel) winnerRect() image.Rectangle {
	x := winnerSlot*pitch - int(r.finalShift)
	return image.Rect(x, reelTop, x+cellW, reelTop+cellH)
}

// drawReel draws the visible cards, blurred along the reel over half of the
// last frame's travel, as a camera's shutter would. The shutter covers at
// least one pixel, which makes the slow crawl move by fractions of a pixel
// and leaves the reel sharp at rest.
func (s *scene) drawReel(dst *image.RGBA, t float64) {
	now := s.shift(t)
	spread := math.Max(1, (now-s.shift(t-1.0/FPS))/2)
	left := now - (spread - 1)
	start := math.Floor(left)
	s.paintStrip(int(start), Width+int(math.Ceil(spread))+1, t > spinEnd)
	smear(s.band, s.strip, left-start, spread)
	s.blitBand(dst)
}

// paintStrip draws width pixels of the reel, from pixel start on, into the
// strip buffer. withoutWinner leaves the winning card's place empty.
func (s *scene) paintStrip(start, width int, withoutWinner bool) {
	if s.strip == nil || s.strip.Rect.Dx() != width {
		if s.strip == nil || cap(s.strip.Pix) < width*cellH*4 {
			s.strip = image.NewRGBA(image.Rect(0, 0, width, cellH))
		}
		s.strip = &image.RGBA{Pix: s.strip.Pix[:width*cellH*4], Stride: width * 4, Rect: image.Rect(0, 0, width, cellH)}
	}
	draw.Draw(s.strip, s.strip.Rect, image.NewUniform(bandColor), image.Point{}, draw.Src)
	for slot := max(0, start/pitch); slot < reelLength && slot*pitch < start+width; slot++ {
		if withoutWinner && slot == winnerSlot {
			continue
		}
		card := s.cards[s.slots[slot]]
		draw.Draw(s.strip, card.Rect.Add(image.Pt(slot*pitch-start, 0)), card, image.Point{}, draw.Src)
	}
}

// smear sets each pixel x of dst to the mean of src along its row from
// x+offset to x+offset+length, counting the pixels at both ends by the
// fraction covered. src must be opaque and reach past the last such span, and
// length must stay below 64 pixels.
func smear(dst, src *image.RGBA, offset, length float64) {
	const (
		one = 128 // fixed-point unit
		// The three channels are summed at once, side by side in one word.
		// The longest span totals 255*64*one, which fits a lane.
		lane     = 21
		laneMask = 1<<lane - 1
		// Dividing by the span is a multiplication by its inverse, rounded
		// up, which is exact for totals this small.
		shift = 40
	)
	from := int(math.Round(offset * one))
	span := int(math.Round(length * one))
	i0, f0 := from/one, uint64(from%one)               // #nosec G115 — below one
	i1, f1 := (from+span)/one, uint64((from+span)%one) // #nosec G115 — below one
	inverse := uint64((1<<shift)/span + 1)             // #nosec G115 — span is positive
	half := uint64(span / 2)                           // #nosec G115 — span is positive
	width, spans := src.Rect.Dx(), dst.Rect.Dx()
	// sums[i] is the total of the first i pixels, so the total up to any
	// fractional position is an interpolation between two entries. The last
	// entry repeats, for a span that ends with the row.
	sums := make([]uint64, width+2)
	for y := range dst.Rect.Dy() {
		in, out := src.Pix[y*src.Stride:], dst.Pix[y*dst.Stride:]
		var sum uint64
		for x := range width {
			px := in[x*4 : x*4+3 : x*4+3]
			sum += uint64(px[0]) | uint64(px[1])<<lane | uint64(px[2])<<(2*lane)
			sums[x+1] = sum
		}
		sums[width+1] = sum
		first, last := sums[i0:i0+spans+1], sums[i1:i1+spans+1]
		for x := range spans {
			total := (last[x]-first[x])*one - f0*(first[x+1]-first[x]) + f1*(last[x+1]-last[x])
			px := out[x*4 : x*4+4 : x*4+4]
			// #nosec G115 — the mean of uint8 samples fits in a uint8.
			px[0], px[1], px[2], px[3] = uint8((total&laneMask+half)*inverse>>shift),
				uint8((total>>lane&laneMask+half)*inverse>>shift),
				uint8((total>>(2*lane)+half)*inverse>>shift), 0xff
		}
	}
}

// blitBand copies the band into the frame, darkening it toward both edges.
func (s *scene) blitBand(dst *image.RGBA) {
	var fades [edgeFade]int
	for x := range fades {
		fade := 1 - float64(x)/edgeFade
		fades[x] = int(math.Round(256 * fade * fade))
	}
	for y := range cellH {
		row := dst.Pix[dst.PixOffset(0, reelTop+y):]
		copy(row[:Width*4], s.band.Pix[y*s.band.Stride:])
		for x, fade := range fades {
			blend(row[x*4:], bandColor, fade)
			blend(row[(Width-1-x)*4:], bandColor, fade)
		}
	}
}
