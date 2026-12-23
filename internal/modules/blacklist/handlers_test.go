package blacklist_test

import (
	"context"
	"fmt"
	"strings"
	"testing"

	"github.com/go-telegram/bot/models"

	"github.com/tiennm99/tiennm99bot/internal/modules"
	"github.com/tiennm99/tiennm99bot/internal/modules/blacklist"
	"github.com/tiennm99/tiennm99bot/internal/storage"
	"github.com/tiennm99/tiennm99bot/internal/testutil"
)

// installBlacklist builds a registry holding only this module. Every command is
// public, so no auth is needed for them to dispatch.
func installBlacklist(t *testing.T) *testutil.RecordingBot {
	t.Helper()
	rb := testutil.NewRecordingBot(t)
	reg, err := modules.Build([]string{"blacklist"},
		map[string]modules.Factory{"blacklist": blacklist.New},
		storage.NewMemoryProvider(), modules.BuildOptions{})
	if err != nil {
		t.Fatalf("Build: %v", err)
	}
	modules.Install(rb.Bot, reg, modules.Auth{})
	return rb
}

// inTopic builds a supergroup message inside a forum topic.
func inTopic(chatID int64, threadID int, text string) *models.Update {
	upd := testutil.NewSupergroupMessage(chatID, 7, text)
	upd.Message.MessageThreadID = threadID
	upd.Message.IsTopicMessage = true
	return upd
}

// send dispatches one command and returns the text of the reply it produced.
func send(t *testing.T, rb *testutil.RecordingBot, upd *models.Update) string {
	t.Helper()
	rb.Reset()
	rb.Bot.ProcessUpdate(context.Background(), upd)
	sent := rb.Sent()
	if len(sent) == 0 {
		t.Fatalf("no reply to %q", upd.Message.Text)
	}
	return sent[len(sent)-1].Text()
}

// dm sends one private message and returns the reply.
func dm(t *testing.T, rb *testutil.RecordingBot, text string) string {
	t.Helper()
	return send(t, rb, testutil.NewPrivateMessage(7, text))
}

// wantContains fails unless got holds every one of wants.
func wantContains(t *testing.T, got string, wants ...string) {
	t.Helper()
	for _, want := range wants {
		if !strings.Contains(got, want) {
			t.Fatalf("reply = %q; missing %q", got, want)
		}
	}
}

// /blacklist and /whitelist each toggle an entry of their own list, and leave
// the other list alone.
func TestToggle_AddsThenRemoves(t *testing.T) {
	tests := []struct{ command, title, otherTitle string }{
		{command: "/blacklist", title: "Blacklist", otherTitle: "Whitelist"},
		{command: "/whitelist", title: "Whitelist", otherTitle: "Blacklist"},
	}
	for _, tc := range tests {
		t.Run(tc.command, func(t *testing.T) {
			rb := installBlacklist(t)

			// The reply shows what was typed, and only the list it changed.
			added := dm(t, rb, tc.command+"  Cat  Dog ")
			wantContains(t, added, "Added <code>Cat  Dog</code>", "<b>"+tc.title+"</b> (1)\n<code>Cat  Dog</code>")
			if strings.Contains(added, tc.otherTitle) {
				t.Fatalf("add reply = %q; want only the changed list", added)
			}
			wantContains(t, dm(t, rb, "/blacklist_rules"), "<b>"+tc.title+"</b> (1)", "<b>"+tc.otherTitle+"</b> (0)")

			// Existence is judged on the normalized text.
			wantContains(t, dm(t, rb, tc.command+" CAT DOG"), "Removed", "<b>"+tc.title+"</b> (0)", "nothing yet")
			wantContains(t, dm(t, rb, tc.command+" cat dog"), "Added")
		})
	}
}

func TestToggle_RemovesOnlyTheNamedEntry(t *testing.T) {
	rb := installBlacklist(t)
	dm(t, rb, "/blacklist cat")
	wantContains(t, dm(t, rb, "/blacklist dog"), "<b>Blacklist</b> (2)", "<code>cat</code>", "<code>dog</code>")

	// Only the listing may be checked for absence: the confirmation line above
	// it echoes the removed text by design.
	_, listing, _ := strings.Cut(dm(t, rb, "/blacklist cat"), "<b>Blacklist</b>")
	wantContains(t, listing, "(1)", "<code>dog</code>")
	if strings.Contains(listing, "<code>cat</code>") {
		t.Fatalf("listing = %q; the removed entry is still there", listing)
	}
}

// Diacritics are significant by design: "ma" and "má" are separate entries.
func TestToggle_DiacriticsAreSignificant(t *testing.T) {
	rb := installBlacklist(t)
	dm(t, rb, "/blacklist ma")
	wantContains(t, dm(t, rb, "/blacklist má"), "Added", "<b>Blacklist</b> (2)")
}

// Bare, or with only whitespace, each command lists its own list.
func TestToggle_BareListsItsOwnList(t *testing.T) {
	rb := installBlacklist(t)
	dm(t, rb, "/blacklist cat")
	dm(t, rb, "/whitelist dog")

	tests := []struct{ text, want, notWant string }{
		{text: "/blacklist", want: "<code>cat</code>", notWant: "<code>dog</code>"},
		{text: "/blacklist    ", want: "<code>cat</code>", notWant: "<code>dog</code>"},
		{text: "/whitelist", want: "<code>dog</code>", notWant: "<code>cat</code>"},
		{text: "/whitelist    ", want: "<code>dog</code>", notWant: "<code>cat</code>"},
	}
	for _, tc := range tests {
		t.Run(tc.text, func(t *testing.T) {
			got := dm(t, rb, tc.text)
			wantContains(t, got, tc.want)
			if strings.Contains(got, tc.notWant) {
				t.Fatalf("%q = %q; want no %q", tc.text, got, tc.notWant)
			}
		})
	}
}

// A bare command is a request to see the list, so replying with it must not
// change anything.
func TestToggle_BareReplyListsWithoutChanging(t *testing.T) {
	rb := installBlacklist(t)
	upd := testutil.NewPrivateMessage(7, "/blacklist")
	upd.Message.ReplyToMessage = &models.Message{Text: "cat"}
	wantContains(t, send(t, rb, upd), "<b>Blacklist</b> (0)")
}

func TestToggle_RefusesTooLongText(t *testing.T) {
	tests := map[string]string{
		"as typed": strings.Repeat("a", 201),
		// NFKC can expand as easily as it can contract, so the cap applies to
		// the normalized text too: 30 bytes as sent, 330 once normalized.
		"once normalized": strings.Repeat("ﷺ", 10),
	}
	for name, text := range tests {
		t.Run(name, func(t *testing.T) {
			rb := installBlacklist(t)
			wantContains(t, dm(t, rb, "/blacklist "+text), "too long")
			wantContains(t, dm(t, rb, "/blacklist"), "<b>Blacklist</b> (0)")
		})
	}
}

func TestThreadsAndChatsAreIsolated(t *testing.T) {
	rb := installBlacklist(t)
	send(t, rb, inTopic(-100, 11, "/blacklist cat"))

	// A sibling topic of the same forum, and a DM.
	wantContains(t, send(t, rb, inTopic(-100, 12, "/blacklist")), "<b>Blacklist</b> (0)")
	wantContains(t, dm(t, rb, "/blacklist"), "<b>Blacklist</b> (0)")
	// The original topic still has it.
	wantContains(t, send(t, rb, inTopic(-100, 11, "/blacklist")), "<code>cat</code>")
}

// Telegram sets a thread id for reply chains in ordinary supergroups too, not
// only for forum topics. Those must fall back to the chat-wide list, or text
// added while replying would land somewhere a plain /blacklist cannot read.
func TestReplyChainThreadIsNotATopic(t *testing.T) {
	rb := installBlacklist(t)

	// A reply in a non-forum supergroup: thread id set, IsTopicMessage false.
	add := testutil.NewSupergroupMessage(-100, 7, "/blacklist cat")
	add.Message.MessageThreadID = 4242
	send(t, rb, add)

	// A later command with no thread id at all must still see it.
	wantContains(t, send(t, rb, testutil.NewSupergroupMessage(-100, 7, "/blacklist")), "<code>cat</code>")
}

func TestRules_ShowsBothLists(t *testing.T) {
	rb := installBlacklist(t)
	wantContains(t, dm(t, rb, "/blacklist_rules"), "<b>Blacklist</b> (0)", "<b>Whitelist</b> (0)", "nothing yet")

	dm(t, rb, "/blacklist cat")
	dm(t, rb, "/whitelist dog")
	wantContains(t, dm(t, rb, "/blacklist_rules"), "<code>cat</code>", "<code>dog</code>")
}

// Replies use parse_mode HTML, so every site that echoes user text must escape
// it.
func TestReplies_EscapeUserText(t *testing.T) {
	rb := installBlacklist(t)
	// In order: added, both listings, removed.
	for _, text := range []string{
		"/blacklist <b>bold</b>", "/blacklist", "/blacklist_rules", "/blacklist <b>bold</b>",
	} {
		got := dm(t, rb, text)
		wantContains(t, got, "&lt;b&gt;bold&lt;/b&gt;")
		if strings.Contains(got, "<b>bold</b>") {
			t.Fatalf("%q = %q; user markup was not escaped", text, got)
		}
	}
}

// An entry containing '/' (which cannot appear literally in a storage key) and
// '%' (the escape marker) must survive the round trip through the store.
func TestEntry_WithKeyHazardsRoundTrips(t *testing.T) {
	rb := installBlacklist(t)
	const hazard = "50%2F/off"
	dm(t, rb, "/blacklist "+hazard)
	wantContains(t, dm(t, rb, "/blacklist"), hazard)
	wantContains(t, dm(t, rb, "/blacklist "+hazard), "Removed")
}

// Every reply that carries a list stays inside one Telegram message, the add
// confirmation included.
func TestListings_TrimToOneMessage(t *testing.T) {
	rb := installBlacklist(t)
	var added string
	for i := range 400 {
		added = dm(t, rb, fmt.Sprintf("/blacklist %s%03d", strings.Repeat("x", 30), i))
	}

	rules := dm(t, rb, "/blacklist_rules")
	for name, got := range map[string]string{
		"add": added, "bare": dm(t, rb, "/blacklist"), "rules": rules,
	} {
		if n := len([]rune(got)); n > 4096 {
			t.Fatalf("%s reply is %d characters, over Telegram's limit", name, n)
		}
		wantContains(t, got, "more.")
	}
	// Both headings survive a blacklist long enough to fill the message.
	wantContains(t, rules, "<b>Whitelist</b>")
}
