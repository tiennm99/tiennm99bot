package frames

import (
	"slices"
	"strings"
	"testing"

	"golang.org/x/image/font"
	"golang.org/x/image/font/sfnt"
)

func TestWrapTextClampsLines(t *testing.T) {
	face, err := Face(40)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = face.Close() }()
	const width = 200
	lines := WrapText(face, "Phở bò tái chín nạm gầu gân sách bò viên", width, 2)
	if len(lines) != 2 || !strings.HasSuffix(lines[1], Ellipsis) {
		t.Fatalf("lines = %q, want two lines ending in an ellipsis", lines)
	}
	for _, line := range WrapText(face, strings.Repeat("W", 30), width, 10) {
		if TextWidth(face, line) > width {
			t.Fatalf("line %q is wider than %d", line, width)
		}
	}
	if got := WrapText(face, "Pizza", width, 2); len(got) != 1 || got[0] != "Pizza" {
		t.Fatalf("short label = %q", got)
	}
}

func TestCleanLabel(t *testing.T) {
	tests := map[string]string{
		"🍜 Phở 🍕":              "🍜 Phở 🍕",
		"🍕 Pizza ❤\ufe0f":      "🍕 Pizza ❤",
		"🍕":                    "🍕",
		"4★":                   "4⭐",
		"☆ Tea":                "⭐ Tea",
		"👍\U0001f3fd ok":       "👍 ok",
		"👩\u200d🍳":             "👩🍳",
		"寿司 ラーメン":              "? ?",
		"寿司Pho":                "?Pho",
		"寿\u200b司":             "?",
		"\u200d\ufe0f":         "?",
		"  Bún \t\n  bò  ":     "Bún bò",
		"Bu\u0301n bo\u0300":   "Bún bò",
		"Hủ tiếu Nam Vang đặc": "Hủ tiếu Nam Vang đặc",
		"Pizza ":               "Pizza",
		" \n ":                 "",
		"":                     "",
	}
	text, err := parseFont()
	if err != nil {
		t.Fatal(err)
	}
	emoji, err := parseEmoji()
	if err != nil {
		t.Fatal(err)
	}
	var buf sfnt.Buffer
	for in, want := range tests {
		got := CleanLabel(in)
		if got != want {
			t.Errorf("CleanLabel(%q) = %q, want %q", in, got, want)
		}
		for _, r := range got {
			if !hasGlyph(text, &buf, r) && !hasGlyph(emoji, &buf, r) {
				t.Errorf("CleanLabel(%q) keeps %U, which no font draws", in, r)
			}
		}
	}
}

func TestFaceDrawsEmojiFromTheEmojiFont(t *testing.T) {
	face, err := Face(40)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = face.Close() }()
	mixed, ok := face.(*labelFace)
	if !ok {
		t.Fatalf("Face returned %T", face)
	}
	for r, want := range map[rune]font.Face{'P': mixed.Face, 'ở': mixed.Face, '4': mixed.Face, '🍕': mixed.emoji, '❤': mixed.emoji, '寿': mixed.Face} {
		wantAdvance, _ := want.GlyphAdvance(r)
		if advance, _ := face.GlyphAdvance(r); mixed.pick(r) != want || advance != wantAdvance {
			t.Errorf("%c is drawn from the wrong font", r)
		}
	}
	if got := face.Kern('A', '🍕'); got != 0 {
		t.Errorf("kern across fonts = %v, want 0", got)
	}
	if got, want := face.Kern('A', 'V'), mixed.Face.Kern('A', 'V'); got != want {
		t.Errorf("kern = %v, want the text font's %v", got, want)
	}
}

func TestFitLabel(t *testing.T) {
	width := func(size float64, s string) float64 {
		face, err := Face(size)
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = face.Close() }()
		return TextWidth(face, s)
	}
	tests := []struct {
		name, label string
		width       float64
		steps       []FitStep
		want        []string
		size        float64
	}{
		{"one line at the first size", "Pizza", 200, []FitStep{{40, 1}, {30, 2}}, []string{"Pizza"}, 40},
		{"smaller before wrapping", "Bánh mì", width(30, "Bánh mì"), []FitStep{{40, 1}, {30, 1}, {30, 2}}, []string{"Bánh mì"}, 30},
		{"balanced pair", "Hủ tiếu Nam Vang", width(40, "Hủ tiếu Nam"), []FitStep{{40, 2}}, []string{"Hủ tiếu", "Nam Vang"}, 40},
		{"balanced long pair", "Trà sữa trân châu", width(40, "Trà sữa trân"), []FitStep{{40, 2}}, []string{"Trà sữa", "trân châu"}, 40},
		{"balanced three", "aaa aaa aaa aaa aaa aaa", width(40, "aaa aaa aaa") - 1, []FitStep{{40, 3}}, []string{"aaa aaa", "aaa aaa", "aaa aaa"}, 40},
		{"whole word at a later step", "Nghiêng", width(30, "Nghiêng"), []FitStep{{40, 3}, {30, 1}}, []string{"Nghiêng"}, 30},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			lines, size, err := FitLabel(tt.label, tt.width, tt.steps)
			if err != nil {
				t.Fatal(err)
			}
			if !slices.Equal(lines, tt.want) || size != tt.size {
				t.Errorf("FitLabel() = %q at %v, want %q at %v", lines, size, tt.want, tt.size)
			}
		})
	}
	if _, _, err := FitLabel("Pizza", 100, nil); err == nil {
		t.Error("no steps: want an error")
	}
}

func TestFitLabelCutsAtAWord(t *testing.T) {
	face, err := Face(20)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = face.Close() }()
	fit := func(label, room string) []string {
		t.Helper()
		lines, size, err := FitLabel(label, TextWidth(face, room), []FitStep{{30, 1}, {20, 1}})
		if err != nil || size != 20 {
			t.Fatalf("FitLabel(%q) = size %v, err %v", label, size, err)
		}
		return lines
	}
	for _, tt := range []struct{ label, room, want string }{
		{"Cơm tấm sườn bì chả", "Cơm tấm sườn", "Cơm tấm…"},
		{"Cơm tấm sườn bì chả", "Cơm tấm sườn…", "Cơm tấm sườn…"},
		{"Pho supercalifragilistic bo", "Pho supercalifragilistic", ""}, // a long piece stays
		{"supercalifragilistic", "super…", "super…"},
	} {
		got := fit(tt.label, tt.room)
		if tt.want == "" {
			tt.want = WrapText(face, tt.label, TextWidth(face, tt.room), 1)[0]
			if len(tt.want) < len("Pho supercalifrag…") {
				t.Fatalf("WrapText cut %q too short for this case", tt.want)
			}
		}
		if len(got) != 1 || got[0] != tt.want {
			t.Errorf("FitLabel(%q) = %q, want %q", tt.label, got, tt.want)
		}
	}
}
