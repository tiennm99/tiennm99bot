package caseopen

import (
	"bytes"
	"context"
	"image"
	"image/color"
	"math"
	"math/rand/v2"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"unicode/utf8"

	"github.com/tiennm99/tiennm99bot/internal/modules/random/frames"
)

var sampleItems = []Item{{"Bún bò", 5}, {"Phở bò tái chín", 4}, {"Cơm tấm", 3}, {"Bánh mì", 3}}

// testReel lays out the reel as newScene does for seed, without painting it.
func testReel(items []Item, winner int, seed uint64) reel {
	return newReel(items, winner, rand.New(rand.NewPCG(seed, seed^0x9e3779b97f4a7c15)))
}

// numbered returns n items with different labels and mixed rarities.
func numbered(n int) []Item {
	items := make([]Item, n)
	for i := range items {
		items[i] = Item{"Món " + strconv.Itoa(i+1), 3 + i%3}
	}
	return items
}

func TestReelStopsInsideTheWinningCard(t *testing.T) {
	const margin = cellW * 0.03
	nearLeft, nearRight := 0, 0
	for seed := range uint64(1000) {
		r := testReel(sampleItems, 1, seed)
		if r.slots[winnerSlot] != 1 {
			t.Fatalf("seed %d: winner slot holds item %d", seed, r.slots[winnerSlot])
		}
		win := r.winnerRect()
		if float64(Width/2-win.Min.X) < margin || float64(win.Max.X-Width/2) < margin {
			t.Fatalf("seed %d: marker at %d is too close to the winning card's edge %v", seed, Width/2, win)
		}
		if win.Max.X > Width-1 || win.Min.X < 0 {
			t.Fatalf("seed %d: winning card %v leaves the frame", seed, win)
		}
		if last := reelLength*pitch - int(r.finalShift); last < Width {
			t.Fatalf("seed %d: the reel runs out %d px into the frame", seed, last)
		}
		switch landing := float64(Width/2-win.Min.X) / cellW; {
		case landing < 0.11:
			nearLeft++
		case landing > 0.89:
			nearRight++
		}
	}
	if nearLeft < 280 || nearLeft > 420 || nearRight < 280 || nearRight > 420 {
		t.Fatalf("near stops: %d just inside, %d nearly out; want about 350 of 1000 each", nearLeft, nearRight)
	}
}

func TestReelMotion(t *testing.T) {
	for seed := range uint64(1000) {
		r := testReel(sampleItems, 1, seed)
		previous := 0.0
		for ms := range DurationSeconds * 1000 {
			at := r.shift(float64(ms) / 1000)
			if at < previous {
				t.Fatalf("seed %d: the reel goes back at %d ms", seed, ms)
			}
			if at-previous > 3 {
				t.Fatalf("seed %d: the reel jumps %.1f px at %d ms", seed, at-previous, ms)
			}
			previous = at
		}
		if previous != r.finalShift || r.shift(spinEnd) != r.finalShift {
			t.Fatalf("seed %d: the reel ends at %v, want %v", seed, previous, r.finalShift)
		}

		// The winning card's left edge is the last to cross the marker.
		landing := Width/2 - r.winnerRect().Min.X
		crossing := r.finalShift - float64(landing)
		earliest := 3.8
		if float64(landing) <= math.Round(0.10*cellW) {
			earliest = 4.5
		}
		if r.shift(earliest) >= crossing {
			t.Fatalf("seed %d: landing %d px in, decided before %v s", seed, landing, earliest)
		}
	}
}

func TestNeighboursDiffer(t *testing.T) {
	duplicates := []Item{{"Phở", 5}, {"Phở", 3}, {"Bún", 4}, {" Phở ", 4}, {"Cơm", 3}}
	for name, items := range map[string][]Item{
		"3 items": numbered(3), "4 items": numbered(4), "40 items": numbered(40), "duplicates": duplicates,
	} {
		for seed := range uint64(1000) {
			slots := testReel(items, 0, seed).slots
			for i := 1; i < len(slots); i++ {
				if frames.CleanLabel(items[slots[i]].Label) == frames.CleanLabel(items[slots[i-1]].Label) {
					t.Fatalf("%s, seed %d: slots %d and %d are the same: %v", name, seed, i-1, i, slots)
				}
			}
			opening := map[int]bool{}
			for _, item := range slots[:openingSlots] {
				opening[item] = true
			}
			if name != "duplicates" && len(opening) != min(openingSlots, len(items)) {
				t.Fatalf("%s, seed %d: opening shows only %d items: %v", name, seed, len(opening), slots)
			}
		}
	}
}

func TestTwoItemsRunAtMostTwice(t *testing.T) {
	items := numbered(2)
	for seed := range uint64(1000) {
		slots := testReel(items, 1, seed).slots
		if slots[winnerSlot-1] != 0 || slots[winnerSlot+1] != 0 {
			t.Fatalf("seed %d: the winner's neighbours are not the other item: %v", seed, slots)
		}
		for i := 2; i < len(slots); i++ {
			if slots[i] == slots[i-1] && slots[i] == slots[i-2] {
				t.Fatalf("seed %d: three in a row at slot %d: %v", seed, i, slots)
			}
		}
	}
	if slots := testReel(items[:1], 0, 1).slots; len(slots) != reelLength {
		t.Fatalf("one item fills %d slots, want %d", len(slots), reelLength)
	}
}

func TestNearestNeighbourHasAnotherRarity(t *testing.T) {
	items := []Item{{"A", 5}, {"B", 5}, {"C", 5}, {"D", 3}}
	for seed := range uint64(1000) {
		r := testReel(items, 0, seed)
		near := winnerSlot + 1
		if Width/2-r.winnerRect().Min.X < cellW/2 {
			near = winnerSlot - 1
		}
		if r.slots[near] != 3 {
			t.Fatalf("seed %d: the near neighbour is item %d, want the only other rarity", seed, r.slots[near])
		}
	}
}

func TestOnlyCardsOnTheReelArePainted(t *testing.T) {
	items := numbered(2000)
	s, err := newScene(items, 1234, 3)
	if err != nil {
		t.Fatal(err)
	}
	if len(s.cards) > reelLength {
		t.Fatalf("%d cards painted, want at most %d", len(s.cards), reelLength)
	}
	if s.cards[1234] == nil || s.reveal.card == nil {
		t.Fatal("the winner's card is missing")
	}
}

func TestReelIsLitFromTheFirstFrame(t *testing.T) {
	s, err := newScene(sampleItems, 0, 7)
	if err != nil {
		t.Fatal(err)
	}
	mean := func(at float64) float64 {
		frame := image.NewRGBA(image.Rect(0, 0, Width, Height))
		s.draw(frame, at)
		total := 0
		for i, v := range frame.Pix {
			if i%4 != 3 {
				total += int(v)
			}
		}
		return float64(total) / float64(Width*Height*3)
	}
	if first, held := mean(0), mean(0.1); first != held || first < 20 {
		t.Fatalf("brightness %.2f at 0 s and %.2f at 0.1 s, want equal and lit", first, held)
	}
}

func TestSmearSpreadsALineEvenly(t *testing.T) {
	src := image.NewRGBA(image.Rect(0, 0, 60, 2))
	for y := range 2 {
		for x := range 60 {
			src.SetRGBA(x, y, color.RGBA{A: 255})
		}
		src.SetRGBA(30, y, color.RGBA{R: 210, G: 210, B: 210, A: 255})
	}
	dst := image.NewRGBA(image.Rect(0, 0, 40, 2))
	smear(dst, src, 0.25, 10.5)
	for y := range 2 {
		var run []int
		total := 0
		for x := range 40 {
			v := int(dst.RGBAAt(x, y).G)
			total += v
			if v > 0 {
				run = append(run, v)
			} else if len(run) > 0 && total < 205 {
				t.Fatalf("row %d: gap in the blur at %d", y, x)
			}
		}
		// 210 over 10.5 px is 20 a pixel, with the fractions at the two ends.
		if len(run) < 11 || len(run) > 12 {
			t.Fatalf("row %d: blur is %d px long: %v", y, len(run), run)
		}
		for i, v := range run {
			if end := i == 0 || i == len(run)-1; (!end && v != 20) || (end && v > 20) {
				t.Fatalf("row %d: uneven blur %v", y, run)
			}
		}
		if total < 208 || total > 212 {
			t.Fatalf("row %d: total light %d, want 210", y, total)
		}
	}
}

func TestSmearIsTheExactMean(t *testing.T) {
	rng := rand.New(rand.NewPCG(1, 2))
	src := image.NewRGBA(image.Rect(0, 0, 80, 1))
	for i := range src.Pix {
		src.Pix[i] = uint8(rng.IntN(256))
		if i%4 == 3 || i < 160 { // a fully white stretch gives the largest totals
			src.Pix[i] = 255
		}
	}
	dst := image.NewRGBA(image.Rect(0, 0, 40, 1))
	const offset, length = 0.75, 35.5
	smear(dst, src, offset, length)
	for x := range 40 {
		for channel := range 3 {
			want := 0.0
			for i := range 80 {
				covered := math.Min(float64(i+1), float64(x)+offset+length) - math.Max(float64(i), float64(x)+offset)
				want += math.Max(0, covered) * float64(src.Pix[i*4+channel])
			}
			if got := float64(dst.Pix[x*4+channel]); math.Abs(got-want/length) > 0.51 {
				t.Fatalf("pixel %d, channel %d: %v, want %.2f", x, channel, got, want/length)
			}
		}
	}
}

func TestReelIsSharpAtRest(t *testing.T) {
	s, err := newScene(sampleItems, 0, 7)
	if err != nil {
		t.Fatal(err)
	}
	frame := image.NewRGBA(image.Rect(0, 0, Width, Height))
	s.drawReel(frame, spinEnd+1)
	blurred := bytes.Clone(s.band.Pix)
	s.paintStrip(int(s.finalShift), Width, true)
	if !bytes.Equal(blurred, s.strip.Pix) {
		t.Fatal("the resting band differs from an unblurred paint")
	}
}

const longVietnamese = "Bún đậu mắm tôm chả cốm nem rán đầy đủ cho bốn người ăn tối thứ bảy tuần này ở phố cổ Hà Nội nhé"

func TestResultFitsTheFrame(t *testing.T) {
	if n := utf8.RuneCountInString(longVietnamese); n != 96 {
		t.Fatalf("the long label has %d characters, want 96", n)
	}
	for _, label := range []string{"Bún bò", "🍕 Pizza ❤️", longVietnamese, strings.Repeat("Bánhmìthịt", 6)} {
		s, err := newScene([]Item{{label, 5}, {"Phở", 3}}, 0, 1)
		if err != nil {
			t.Fatal(err)
		}
		if bottom := resultTop + s.resultH + starGap + starSize; bottom > 352 {
			t.Errorf("%q: the stars end at %.0f", label, bottom)
		}
		lines, _, err := fitResult(label)
		if err != nil {
			t.Fatal(err)
		}
		if text := strings.Join(lines, " "); strings.Contains(text, frames.Ellipsis) {
			t.Errorf("%q is cut short: %q", label, lines)
		}
	}
}

func TestRenderRejectsBadInput(t *testing.T) {
	for name, items := range map[string][]Item{
		"empty label": {{" ", 5}},
		"bad rarity":  {{"Pizza", 6}},
	} {
		if _, err := Render(context.Background(), items, 0, 1); err == nil {
			t.Errorf("%s: want an error", name)
		}
	}
	if _, err := Render(context.Background(), sampleItems, 9, 1); err == nil {
		t.Error("winner out of range: want an error")
	}
}

func TestRenderProducesTheOpening(t *testing.T) {
	if _, err := exec.LookPath(frames.FFmpeg); err != nil {
		t.Skip("ffmpeg not on PATH")
	}
	for winner, item := range sampleItems[:3] {
		t.Run(strconv.Itoa(item.Rarity), func(t *testing.T) {
			data, err := Render(context.Background(), sampleItems, winner, uint64(winner))
			if err != nil {
				t.Fatal(err)
			}
			if len(data) < 8 || !bytes.Equal(data[4:8], []byte("ftyp")) {
				t.Fatal("output is not an MP4")
			}
			if dir := os.Getenv("CASEOPEN_DUMP_DIR"); dir != "" {
				if err := os.WriteFile(filepath.Join(dir, "case-"+strconv.Itoa(item.Rarity)+".mp4"), data, 0o600); err != nil {
					t.Fatal(err)
				}
			}
			probe, err := exec.LookPath("ffprobe")
			if err != nil {
				return
			}
			cmd := exec.Command(probe, "-v", "error", "-select_streams", "v:0", "-count_packets",
				"-show_entries", "stream=width,height,nb_read_packets", "-of", "csv=p=0", "-i", "pipe:0")
			cmd.Stdin = bytes.NewReader(data)
			got, err := cmd.Output()
			if err != nil {
				t.Fatal(err)
			}
			want := strconv.Itoa(Width) + "," + strconv.Itoa(Height) + "," + strconv.Itoa(frameCount)
			if strings.TrimSpace(string(got)) != want {
				t.Fatalf("stream = %q, want %q", strings.TrimSpace(string(got)), want)
			}
		})
	}
}
