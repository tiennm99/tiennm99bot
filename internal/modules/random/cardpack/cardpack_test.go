package cardpack

import (
	"bytes"
	"context"
	"encoding/json"
	"image"
	"image/color"
	"math"
	"os"
	"os/exec"
	"regexp"
	"strconv"
	"strings"
	"testing"

	"github.com/tiennm99/tiennm99bot/internal/modules/random/frames"
)

func TestHomographyMapsTheSquareOntoTheQuad(t *testing.T) {
	q := quad{110, 80, 430, 95, 470, 300, 90, 260}
	m := squareToQuad(q)
	for i, corner := range [][2]float64{{0, 0}, {1, 0}, {1, 1}, {0, 1}} {
		x, y := m.apply(corner[0], corner[1])
		if math.Abs(x-q[2*i]) > 1e-9 || math.Abs(y-q[2*i+1]) > 1e-9 {
			t.Fatalf("corner %d maps to (%v, %v), want (%v, %v)", i, x, y, q[2*i], q[2*i+1])
		}
	}
	inverse, ok := m.inverse()
	if !ok {
		t.Fatal("a proper quad should invert")
	}
	x, y := m.apply(0.3, 0.7)
	u, v := inverse.apply(x, y)
	if math.Abs(u-0.3) > 1e-9 || math.Abs(v-0.7) > 1e-9 {
		t.Fatalf("round trip = (%v, %v), want (0.3, 0.7)", u, v)
	}
	if _, ok := squareToQuad(quad{5, 5, 5, 5, 5, 5, 5, 5}).inverse(); ok {
		t.Fatal("a collapsed quad should not invert")
	}
}

func TestDecodeTrackRejectsOtherClips(t *testing.T) {
	encode := func(change func(fields map[string]any)) []byte {
		fields := map[string]any{
			"width": Width, "height": Height, "fps": FPS, "land": 4.3, "rank": 5.4,
			"frames": make([]trackFrame, frameCount),
		}
		change(fields)
		data, err := json.Marshal(fields)
		if err != nil {
			t.Fatal(err)
		}
		return data
	}
	for name, tc := range map[string]struct {
		change func(fields map[string]any)
		ok     bool
	}{
		"complete":              {func(map[string]any) {}, true},
		"no rank":               {func(f map[string]any) { delete(f, "rank") }, false},
		"no land":               {func(f map[string]any) { delete(f, "land") }, false},
		"rank at the landing":   {func(f map[string]any) { f["rank"] = 4.3 }, false},
		"rank too near the end": {func(f map[string]any) { f["rank"] = DurationSeconds - 1 }, false},
		"wrong size":            {func(f map[string]any) { f["width"] = Width / 2 }, false},
		"too few frames":        {func(f map[string]any) { f["frames"] = make([]trackFrame, frameCount-1) }, false},
	} {
		t.Run(name, func(t *testing.T) {
			if _, err := decodeTrack(encode(tc.change)); (err == nil) != tc.ok {
				t.Fatalf("error = %v, want ok = %v", err, tc.ok)
			}
		})
	}
}

func TestTracksMatchTheClips(t *testing.T) {
	// The show is the same at every rarity until the cat first blinks shut, and
	// the label is fully lit from lit to the end.
	const blink, lit = 107, 133
	shared, err := tracks[3]()
	if err != nil {
		t.Fatal(err)
	}
	for _, rarity := range []int{3, 4, 5} {
		tr, err := tracks[rarity]()
		if err != nil {
			t.Fatal(err)
		}
		if !(0 < tr.Land && tr.Land < tr.Rank && tr.Rank < DurationSeconds-1) {
			t.Fatalf("rarity %d: the card lands at %v and its rank at %v", rarity, tr.Land, tr.Rank)
		}
		for index, f := range tr.Frames {
			if index <= blink && f.Card != shared.Frames[index].Card {
				t.Fatalf("rarity %d: the card gives the rarity away on frame index %d: %v, want %v", rarity, index, f.Card, shared.Frames[index].Card)
			}
			if index >= lit && f.Opacity != 1 {
				t.Fatalf("rarity %d: the label is at opacity %v on frame index %d", rarity, f.Opacity, index)
			}
		}
		// The card shows its back before it spins and its face at the end,
		// with the label fully in.
		first, last := tr.Frames[0], tr.Frames[frameCount-1]
		if first.Facing > 0 || last.Facing < 0.9 || last.Opacity != 1 || first.Opacity != 0 {
			t.Fatalf("rarity %d: first frame %+v, last frame %+v", rarity, first, last)
		}
		// The label box lies inside the card on screen.
		x, y := last.Label.centre()
		if !inside(last.Card, x, y) {
			t.Fatalf("rarity %d: label centre (%v, %v) is off the card %v", rarity, x, y, last.Card)
		}
	}
}

// inside reports whether (x, y) is inside the convex quad q.
func inside(q quad, x, y float64) bool {
	sign := 0.0
	for i := range 4 {
		ax, ay, bx, by := q[2*i], q[2*i+1], q[(2*i+2)%8], q[(2*i+3)%8]
		cross := (bx-ax)*(y-ay) - (by-ay)*(x-ax)
		if sign == 0 {
			sign = cross
		} else if cross*sign < 0 {
			return false
		}
	}
	return true
}

func TestPaintLabelWrapsLongLabels(t *testing.T) {
	short, err := paintLabel("Pizza", looks[5])
	if err != nil {
		t.Fatal(err)
	}
	long, err := paintLabel(strings.Repeat("Bún bò Huế ", 5), looks[5])
	if err != nil {
		t.Fatal(err)
	}
	if rows(short.glyphs) >= rows(long.glyphs) {
		t.Fatalf("a long label should take more lines: %d rows vs %d", rows(long.glyphs), rows(short.glyphs))
	}
	// Nothing may spill past the padding, or the warp would clip it.
	b := long.glyphs.Bounds()
	for x := range b.Dx() {
		if long.glyphs.AlphaAt(x, 0).A != 0 || long.glyphs.AlphaAt(x, b.Dy()-1).A != 0 {
			t.Fatal("glyphs reach the texture edge")
		}
	}
}

func TestLabelLayouts(t *testing.T) {
	// Only an ellipsis or a broken word changes the text of the joined lines.
	for label, want := range map[string]string{
		"Phở bò tái chín":  "Phở bò tái chín",
		"Hủ tiếu Nam Vang": "Hủ tiếu / Nam Vang",
		"Đi ăn lẩu nướng Hàn Quốc ở quận 1 rồi đi xem phim với cả nhóm": "",
		"ỄẬỞ Ệ": "ỄẬỞ Ệ",
	} {
		lines, _, err := frames.FitLabel(label, texW*labelWidth, labelSteps)
		if err != nil {
			t.Fatal(err)
		}
		if got := strings.Join(lines, " / "); want != "" && got != want {
			t.Errorf("%q is laid out as %q, want %q", label, got, want)
		}
		if got := strings.Join(lines, " "); got != label {
			t.Errorf("%q was cut to %q", label, got)
		}
		tex, err := paintLabel(label, looks[5])
		if err != nil {
			t.Fatal(err)
		}
		b := tex.glyphs.Bounds()
		for y := range b.Dy() {
			for x := range b.Dx() {
				border := x == 0 || y == 0 || x == b.Dx()-1 || y == b.Dy()-1
				if border && tex.glyphs.AlphaAt(x, y).A != 0 {
					t.Fatalf("%q: glyphs reach the texture border at (%d, %d)", label, x, y)
				}
			}
		}
	}
}

func TestCardMaskHoldsBackLightFromBehindTheCard(t *testing.T) {
	// A card seen square on at 100 pixels per unit, its corner at (150, 200).
	card := quad{150, 200, 390, 200, 390, 536, 150, 536}
	white := color.NRGBA{0xff, 0xff, 0xff, 0xff}
	light := func(mask *cardMask) *image.RGBA {
		dst := image.NewRGBA(image.Rect(0, 0, Width, Height))
		glows := []glow{newGlow(270, 368, 600, white, 0.4).behind()}
		screenLights(dst, glows, white, 0.2, mask)
		return dst
	}
	open, masked := light(nil), light(newCardMask(card, cardThrough))
	gain := func(img *image.RGBA, x, y int) float64 { return float64(img.RGBAAt(x, y).R) }

	if share := gain(masked, 270, 368) / gain(open, 270, 368); math.Abs(share-cardThrough) > 0.06 {
		t.Errorf("the card's centre gains %.2f of the light, want about %.2f", share, cardThrough)
	}
	// Just outside an edge, and inside the square corner the card rounds off.
	for _, p := range []image.Point{{X: 146, Y: 368}, {X: 270, Y: 540}, {X: 151, Y: 201}, {X: 20, Y: 20}} {
		if gain(masked, p.X, p.Y) != gain(open, p.X, p.Y) {
			t.Errorf("the mask changes %v, off the card: %v, want %v", p, gain(masked, p.X, p.Y), gain(open, p.X, p.Y))
		}
	}
	// Light in front of the card is not held back.
	front := func(mask *cardMask) uint8 {
		dst := image.NewRGBA(image.Rect(0, 0, Width, Height))
		screenLights(dst, []glow{newGlow(270, 368, 90, white, 0.5)}, white, 0, mask)
		return dst.RGBAAt(270, 368).R
	}
	if a, b := front(nil), front(newCardMask(card, cardThrough)); a != b {
		t.Errorf("the mask dims light in front of the card: %d, want %d", b, a)
	}
}

// The card, its stars and its rank letter are laid out in the scene; the light
// drawn over them has to use the same numbers.
func TestLayoutMatchesTheScene(t *testing.T) {
	scene, err := os.ReadFile("../../../../scripts/blender/gacha-pack.py")
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		names string // the left side of the assignment in the script
		want  []float64
	}{
		{"CARD_W, CARD_H, CARD_T", []float64{cardW, cardH}},
		{"CARD_RADIUS", []float64{cardRadius}},
		{"RANK_Z", []float64{rankZ}},
		{"STARS_Z", []float64{starsZ}},
		{"STARS_START, STAR_STEP", []float64{starsStart, starStep}},
		{"spacing", []float64{starSpacing}},
	} {
		found := regexp.MustCompile(`(?m)^\s*`+tc.names+` = ([-0-9., ]+)`).FindAllSubmatch(scene, -1)
		if len(found) != 1 {
			t.Errorf("%s is set %d times in the scene, want once", tc.names, len(found))
			continue
		}
		values := strings.Split(string(found[0][1]), ",")
		for i, want := range tc.want {
			if got, err := strconv.ParseFloat(strings.TrimSpace(values[i]), 64); err != nil || got != want {
				t.Errorf("%s: value %d is %q in the scene and %v here", tc.names, i, values[i], want)
			}
		}
	}
}

// The stars are gold on the blue 3-star card, so the clip itself shows where
// they are.
func TestStarPositionsMatchTheClip(t *testing.T) {
	if _, err := exec.LookPath("ffmpeg"); err != nil {
		t.Skip("ffmpeg not on PATH")
	}
	tr, err := tracks[3]()
	if err != nil {
		t.Fatal(err)
	}
	data, err := assets.ReadFile("assets/pack-3.mp4")
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	clip, err := frames.OpenClip(ctx, data, Width, Height, FPS)
	if err != nil {
		t.Fatal(err)
	}
	const index = 187 // 6.23 s: the stars are settled and no shine crosses them
	frame := image.NewRGBA(image.Rect(0, 0, Width, Height))
	for range index + 1 {
		if err := clip.Next(frame); err != nil {
			t.Fatal(err)
		}
	}
	cancel()
	_ = clip.Close()

	warmth := func(x, y float64) int {
		p := frame.RGBAAt(int(x), int(y))
		return int(p.R) - int(p.B)
	}
	o := &overlay{look: looks[3], track: tr, stars: 3}
	for i := range 3 {
		x, y := o.starAt(tr.Frames[index], i)
		if got := warmth(x, y); got < 40 {
			t.Errorf("star %d: the clip is not gold at (%.0f, %.0f): red - blue = %d", i, x, y, got)
		}
		if i == 0 {
			continue
		}
		px, py := o.starAt(tr.Frames[index], i-1)
		if got := warmth((x+px)/2, (y+py)/2); got > 0 {
			t.Errorf("the gap before star %d is gold: red - blue = %d", i, got)
		}
	}
}

func TestStarGlowsFollowTheStars(t *testing.T) {
	for _, stars := range []int{3, 4, 5} {
		tr, err := tracks[stars]()
		if err != nil {
			t.Fatal(err)
		}
		o := &overlay{look: looks[stars], track: tr, stars: stars}
		at := func(seconds float64) (trackFrame, []glow) {
			f := tr.Frames[int(math.Round(seconds*FPS))]
			return f, o.starGlows(f, seconds)
		}
		if _, glows := at(starsStart); len(glows) != 0 {
			t.Fatalf("%d stars: light before the first star has landed: %+v", stars, glows)
		}
		if _, glows := at(6.5); len(glows) != 0 {
			t.Fatalf("%d stars: light long after the last star: %+v", stars, glows)
		}
		lastX, lastRadius, lastStrength := 0.0, 0.0, 0.0
		for i := range stars {
			peak := starsStart + float64(i)*starStep + starFlare + 0.05
			f, glows := at(peak)
			x, y := o.starAt(f, i)
			if x <= lastX || !inside(f.Card, x, y) {
				t.Fatalf("%d stars: star %d at (%v, %v) is out of order or off the card", stars, i, x, y)
			}
			lastX = x
			on := 0
			for _, g := range glows {
				if g.behindCard {
					t.Errorf("%d stars: star %d sets off light behind the card", stars, i)
				}
				if g.cx != x || g.cy != y {
					continue
				}
				on++
				if g.radius <= lastRadius || g.rgb[0] <= lastStrength {
					t.Errorf("%d stars: star %d glows with radius %v and strength %.2f, no more than the one before", stars, i, g.radius, g.rgb[0])
				}
				lastRadius, lastStrength = g.radius, g.rgb[0]
			}
			if on != 1 {
				t.Errorf("%d stars: star %d has %d glows at its flash", stars, i, on)
			}
		}
	}
}

func TestRankHitGrowsWithTheRarity(t *testing.T) {
	for _, tc := range []struct {
		rarity      int
		burst, ring bool
	}{{3, false, false}, {4, true, false}, {5, true, true}} {
		tr, err := tracks[tc.rarity]()
		if err != nil {
			t.Fatal(err)
		}
		// Only the rank hit: the landing's light would still be fading under it.
		lk := looks[tc.rarity]
		lk.flash = 0
		o := &overlay{look: lk, track: tr, stars: tc.rarity}
		for index, f := range tr.Frames {
			seconds := float64(index) / FPS
			burst, wash := o.burst(f, seconds)
			if glows := o.rankGlows(f, seconds); seconds < tr.Rank && len(burst)+len(glows) > 0 {
				t.Fatalf("rarity %d: light of the rank hit at %.2fs, before it at %vs", tc.rarity, seconds, tr.Rank)
			}
			if !tc.burst && (len(burst) > 0 || wash > 0) {
				t.Fatalf("rarity %d: the rank hit lights the room at %.2fs", tc.rarity, seconds)
			}
		}

		peak := tr.Rank + 0.05
		f := tr.Frames[int(math.Round(peak*FPS))]
		if burst, wash := o.burst(f, peak); tc.burst && (len(burst) != 2 || wash <= 0) {
			t.Errorf("rarity %d: the rank hit has %d lights behind the card and a wash of %v", tc.rarity, len(burst), wash)
		} else {
			for _, g := range burst {
				if !g.behindCard {
					t.Errorf("rarity %d: the light of the rank hit is in front of the card", tc.rarity)
				}
			}
		}
		x, y := o.rankAt(f)
		if !inside(f.Card, x, y) || inside(f.Label, x, y) {
			t.Errorf("rarity %d: the rank letter at (%v, %v) is off the card or in the label box", tc.rarity, x, y)
		}
		letter, rings := 0, 0
		for _, g := range o.rankGlows(f, peak) {
			switch {
			case g.hole > 0 && g.behindCard:
				rings++
			case g.cx == x && g.cy == y && !g.behindCard:
				letter++
			default:
				t.Errorf("rarity %d: unexpected light %+v", tc.rarity, g)
			}
		}
		if letter != 1 || (rings == 1) != tc.ring || rings > 1 {
			t.Errorf("rarity %d: %d glows on the letter and %d rings", tc.rarity, letter, rings)
		}
	}
}

func TestRingLightsOnlyItsBand(t *testing.T) {
	white := color.NRGBA{0xff, 0xff, 0xff, 0xff}
	dst := image.NewRGBA(image.Rect(0, 0, Width, Height))
	screenLights(dst, []glow{newRing(270.5, 400.5, 100, 20, white, 0.5)}, white, 0, nil)
	for _, tc := range []struct{ distance, want int }{
		{0, 0}, {79, 0}, {90, 32}, {100, 128}, {110, 32}, {121, 0},
	} {
		if got := int(dst.RGBAAt(270+tc.distance, 400).R); got < tc.want-3 || got > tc.want+3 {
			t.Errorf("%d px from the centre the ring adds %d, want about %d", tc.distance, got, tc.want)
		}
	}
}

// BenchmarkOverlay draws everything that goes over the clip, without ffmpeg.
func BenchmarkOverlay(b *testing.B) {
	tr, err := tracks[5]()
	if err != nil {
		b.Fatal(err)
	}
	lk := looks[5]
	tex, err := paintLabel("Phở bò tái chín", lk)
	if err != nil {
		b.Fatal(err)
	}
	o := &overlay{look: lk, track: tr, label: tex, glints: placeGlints(tr, lk, 1), stars: 5}
	dst := image.NewRGBA(image.Rect(0, 0, Width, Height))
	for b.Loop() {
		for index := range frameCount {
			o.compose(dst, index)
		}
	}
}

// BenchmarkLandingFlash compares the landing flash with and without the mask.
func BenchmarkLandingFlash(b *testing.B) {
	tr, err := tracks[5]()
	if err != nil {
		b.Fatal(err)
	}
	f := tr.Frames[int(tr.Land*FPS)+1]
	x, y := f.Card.centre()
	white := color.NRGBA{0xff, 0xff, 0xff, 0xff}
	glows := []glow{newGlow(x, y, Height*0.9, white, 0.4).behind(), newGlow(x, y, Width*0.55, white, 0.4).behind()}
	dst := image.NewRGBA(image.Rect(0, 0, Width, Height))
	for name, through := range map[string]float64{"open": 1, "masked": cardThrough} {
		b.Run(name, func(b *testing.B) {
			for b.Loop() {
				screenLights(dst, glows, white, 0.2, newCardMask(f.Card, through))
			}
		})
	}
}

// rows counts the texture rows that hold any glyph coverage.
func rows(img *image.Alpha) int {
	n := 0
	b := img.Bounds()
	for y := range b.Dy() {
		for x := range b.Dx() {
			if img.AlphaAt(x, y).A > 0 {
				n++
				break
			}
		}
	}
	return n
}

func TestGlintsLandOnTheCardAfterTheRankStamp(t *testing.T) {
	for _, rarity := range []int{3, 4, 5} {
		tr, err := tracks[rarity]()
		if err != nil {
			t.Fatal(err)
		}
		// The label box in glint UVs, which run down the card.
		left, top, right, bottom := tr.LabelUV[0], 1-tr.LabelUV[1], tr.LabelUV[2], 1-tr.LabelUV[3]
		for seed := range uint64(50) {
			glints := placeGlints(tr, looks[rarity], seed)
			if len(glints) != looks[rarity].glints {
				t.Fatalf("rarity %d: got %d glints, want %d", rarity, len(glints), looks[rarity].glints)
			}
			for _, g := range glints {
				if g.start <= tr.Rank || g.start+g.life > DurationSeconds || g.u < 0 || g.u > 1 || g.v < 0 || g.v > 1 {
					t.Fatalf("rarity %d: glint %+v outside the card, or before the stamp or after the clip", rarity, g)
				}
				if g.u > left && g.u < right && g.v > top && g.v < bottom {
					t.Fatalf("rarity %d: glint %+v on the label", rarity, g)
				}
			}
		}
	}
}

func TestRenderRejectsBadInput(t *testing.T) {
	if _, err := Render(context.Background(), " ", 5, 1); err == nil {
		t.Fatal("empty label should fail")
	}
	if _, err := Render(context.Background(), "Pizza", 6, 1); err == nil {
		t.Fatal("rarity 6 should fail")
	}
}

func TestRenderProducesTheWish(t *testing.T) {
	if _, err := exec.LookPath(frames.FFmpeg); err != nil {
		t.Skip("ffmpeg not on PATH")
	}
	for _, rarity := range []int{3, 4, 5} {
		t.Run(strconv.Itoa(rarity), func(t *testing.T) {
			data, err := Render(context.Background(), "Bún bò", rarity, 7)
			if err != nil {
				t.Fatal(err)
			}
			if len(data) < 8 || !bytes.Equal(data[4:8], []byte("ftyp")) {
				t.Fatal("output is not an MP4")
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
