package genshin

import (
	"bytes"
	"context"
	"image"
	"math"
	"os/exec"
	"strconv"
	"strings"
	"testing"

	"github.com/tiennm99/tiennm99bot/internal/modules/random/frames"
)

func TestTimelineOrder(t *testing.T) {
	if !(flashStart < flashPeak && flashPeak < flashHoldEnd && flashHoldEnd < flashEnd) {
		t.Fatal("flash phases out of order")
	}
	if revealStart > flashHoldEnd {
		t.Fatal("the cut to the reveal must happen while the flash is opaque")
	}
	last := starRevealTimes(5)[4]
	if last+1 >= DurationSeconds {
		t.Fatalf("last star at %vs leaves no time to read it", last)
	}
}

func TestFlashCoversTheCut(t *testing.T) {
	if got := flashOpacity(revealStart); got != 1 {
		t.Fatalf("flash at the cut = %v, want 1", got)
	}
	if flashOpacity(flashStart) != 0 || flashOpacity(flashEnd) != 0 {
		t.Fatal("flash should be clear before it starts and after it ends")
	}
}

func TestStarRevealTimes(t *testing.T) {
	for _, rarity := range []int{3, 4, 5} {
		times := starRevealTimes(rarity)
		if len(times) != rarity || times[0] != starsStart {
			t.Fatalf("rarity %d: times = %v", rarity, times)
		}
	}
}

func TestLandingIsSeenBeforeTheFlash(t *testing.T) {
	if got := flashOpacity(impactAt); got != 0 {
		t.Fatalf("flash at the impact = %v, want 0", got)
	}
}

func TestShakeStartsAtTheImpact(t *testing.T) {
	justAfter := impactAt + 1.0/FPS
	for rarity, want := range map[int]bool{3: false, 4: true, 5: true} {
		if x, y := shakeAt(impactAt-0.01, tiers[rarity].shake*Height); x != 0 || y != 0 {
			t.Fatalf("rarity %d shakes before the impact", rarity)
		}
		x, y := shakeAt(justAfter, tiers[rarity].shake*Height)
		if got := x != 0 || y != 0; got != want {
			t.Fatalf("rarity %d shakes after the impact = %v, want %v", rarity, got, want)
		}
	}
}

func TestShakeNeverShowsTheFrameEdge(t *testing.T) {
	for _, rarity := range []int{4, 5} {
		for index := range frameCount {
			at := float64(index) / FPS
			x, y := shakeAt(at, tiers[rarity].shake*Height)
			margin := (clipZoom(at, tiers[rarity].shake)-1)/2 + 1e-9
			if math.Abs(x) > margin*Width || math.Abs(y) > margin*Height {
				t.Errorf("rarity %d at %.2fs: shake (%.1f, %.1f) exceeds the zoom's margin", rarity, at, x, y)
			}
		}
	}
}

func TestLabelLayout(t *testing.T) {
	tests := []struct {
		label   string
		lines   int
		minSize float64
	}{
		{"Bún bò", 1, 48},
		{"Bún đậu mắm tôm", 2, 34},
		{"Đi ăn lẩu nướng với cả nhóm", 2, 34},
		{"WWWWWWWW", 1, 22},
		{"Đi ăn lẩu nướng Hàn Quốc ở quận 1 rồi đi xem phim với cả nhóm", 3, 24},
	}
	for _, tt := range tests {
		lines, size, err := frames.FitLabel(tt.label, labelWidth, labelSteps)
		if err != nil {
			t.Fatal(err)
		}
		if len(lines) != tt.lines || size < tt.minSize {
			t.Errorf("%q: %q at %v px, want %d lines at %v px or more", tt.label, lines, size, tt.lines, tt.minSize)
		}
		if got := strings.Join(lines, " "); got != tt.label {
			t.Errorf("%q was drawn as %q", tt.label, got)
		}
	}
}

func TestNameIsLevelWithTheEmblem(t *testing.T) {
	const emblemLeft = 330 // the diamond's left tip
	for _, label := range []string{"Bún bò", "Bún đậu mắm tôm", "Đi ăn lẩu nướng Hàn Quốc ở quận 1 rồi đi xem phim với cả nhóm"} {
		o, err := newOverlay(label, 5)
		if err != nil {
			t.Fatal(err)
		}
		dst := image.NewRGBA(image.Rect(0, 0, Width, Height))
		o.drawName(dst, 6.5)
		var ink image.Rectangle
		for y := range Height {
			for x := range Width {
				// The text and stars are bright; the glow around them is not.
				if p := dst.RGBAAt(x, y); p.R > 200 && p.G > 180 {
					ink = ink.Union(image.Rect(x, y, x+1, y+1))
				}
			}
		}
		if middle := float64(ink.Min.Y+ink.Max.Y) / 2; math.Abs(middle-Height*emblemY) > 12 {
			t.Errorf("%q: drawn over %v, centred at y = %v, want about %v", label, ink, middle, Height*emblemY)
		}
		if ink.Empty() || ink.Max.X >= emblemLeft {
			t.Errorf("%q: drawn over %v, want it left of the emblem at x = %d", label, ink, emblemLeft)
		}
	}
}

func TestShakeDecaysToRest(t *testing.T) {
	if x, y := shakeOffset(1, 2, 10); x != 0 || y != 0 {
		t.Fatal("no shake before the impact")
	}
	if x, y := shakeOffset(3, 2, 10); x != 0 || y != 0 {
		t.Fatal("shake should settle")
	}
	ex, ey := shakeOffset(2.05, 2, 10)
	lx, ly := shakeOffset(2.7, 2, 10)
	if ex*ex+ey*ey <= lx*lx+ly*ly {
		t.Fatal("shake should decay")
	}
}

func TestTiersGrowWithRarity(t *testing.T) {
	if !(tiers[3].shake < tiers[4].shake && tiers[4].shake < tiers[5].shake) {
		t.Fatal("shake should grow with rarity")
	}
	if !(tiers[3].starFlare < tiers[4].starFlare && tiers[4].starFlare < tiers[5].starFlare) {
		t.Fatal("star flare should grow with rarity")
	}
}

func TestRenderRejectsBadInput(t *testing.T) {
	if _, err := Render(context.Background(), " ", 5); err == nil {
		t.Fatal("empty label should fail")
	}
	if _, err := Render(context.Background(), "Pizza", 6); err == nil {
		t.Fatal("rarity 6 should fail")
	}
}

func TestRenderProducesTheWish(t *testing.T) {
	if _, err := exec.LookPath(frames.FFmpeg); err != nil {
		t.Skip("ffmpeg not on PATH")
	}
	for _, rarity := range []int{3, 4, 5} {
		t.Run(strconv.Itoa(rarity), func(t *testing.T) {
			data, err := Render(context.Background(), "Bún bò", rarity)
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
