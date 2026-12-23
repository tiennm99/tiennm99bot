package blacklist

import (
	"context"
	"errors"
	"fmt"
	"html"
	"strings"
	"time"

	"github.com/go-telegram/bot"
	"github.com/go-telegram/bot/models"

	"github.com/tiennm99/tiennm99bot/internal/log"
	"github.com/tiennm99/tiennm99bot/internal/modules"
	"github.com/tiennm99/tiennm99bot/internal/modules/util/chathelper"
	"github.com/tiennm99/tiennm99bot/internal/storage"
)

const (
	// handlerTimeout bounds every handler. The bot dispatches updates inline on
	// a single worker with no deadline of its own, so without this the
	// library's 60s per-call HTTP ceiling is the only bound. These handlers
	// only touch storage, so the budget is generous.
	handlerTimeout = 10 * time.Second

	// maxListBytes keeps every list reply — a bare /blacklist or /whitelist,
	// /blacklist_rules, and the listing appended to each add and remove —
	// inside Telegram's 4096-character sendMessage limit, with room for the
	// second heading and a trim notice after the budget is spent.
	//
	// The budget counts the <code> markup, not only the entries: Telegram
	// measures the message it is sent, and at 13 bytes a pair the tags outweigh
	// a short entry.
	maxListBytes = 3800
)

const genericFailure = "Something went wrong. Try again in a moment."

// The two ways resolveText can fail: no argument, which asks for the listing,
// and one too long to become a storage key.
var (
	errNoText   = errors.New("blacklist: no text given")
	errLongText = errors.New("blacklist: text too long to store as a rule")
)

// threadOf returns the scope of a message: one forum topic, or the whole chat.
//
// MessageThreadID on its own is not enough to identify a topic. Telegram
// associates a thread id with any reply chain in a supergroup, not only with a
// forum topic, so trusting the field alone would give an entry added while
// replying its own scope — one that a later standalone /blacklist in the same
// chat could never read back. IsTopicMessage is the flag that marks a real
// forum topic, so everything else — a plain group, a DM, a forum's General
// topic — is thread 0.
func threadOf(msg *models.Message) (int64, int) {
	if !msg.IsTopicMessage {
		return msg.Chat.ID, 0
	}
	return msg.Chat.ID, msg.MessageThreadID
}

// listName names a list tag for a sentence, listTitle for a heading.
func listName(list string) string {
	if list == listWhite {
		return "whitelist"
	}
	return "blacklist"
}

func listTitle(list string) string {
	if list == listWhite {
		return "Whitelist"
	}
	return "Blacklist"
}

// resolveText reads the entry text from the command argument.
//
// It returns the raw text for echoing back and the normalized form for keying.
// The length cap is checked against both: a user reads the raw text they typed,
// while the key is built from the normalized one, and NFKC can expand as easily
// as it can contract.
func resolveText(msg *models.Message) (raw, normText string, err error) {
	raw = strings.TrimSpace(chathelper.ArgAfterCommand(msg.Text))
	switch {
	case raw == "":
		return "", "", errNoText
	case len(raw) > maxEntryBytes:
		return "", "", errLongText
	}

	normText, ok := Normalize(raw)
	switch {
	case !ok:
		// Defensive: TrimSpace and Normalize agree on what whitespace is, so
		// non-empty raw text should always normalize to something.
		return "", "", errNoText
	case len(normText) > maxEntryBytes:
		return "", "", errLongText
	}
	return raw, normText, nil
}

// get reads an entry. A missing key is not an error — it is the normal state
// for text nobody has listed.
func (s *state) get(ctx context.Context, key string) (Entry, bool, error) {
	entry, _, err := s.store.Get(ctx, key)
	if errors.Is(err, storage.ErrNotFound) {
		return Entry{}, false, nil
	}
	if err != nil {
		return Entry{}, false, err
	}
	return entry, true, nil
}

// replyWithList answers an add or a remove with its confirmation followed by
// the current contents of the list, so the sender sees the result of what they
// just did without asking for it.
//
// The confirmation goes into the builder first, so renderSection's byte budget
// already accounts for it and the combined message still fits one reply.
//
// A failed read here is logged but not reported: the change itself succeeded,
// and answering a completed write with a generic failure would be a lie.
func (s *state) replyWithList(ctx context.Context, b *bot.Bot, msg *models.Message, list, prefix, confirmation string) error {
	var sb strings.Builder
	sb.WriteString(confirmation)

	docs, err := s.store.Scan(ctx, prefix)
	if err != nil {
		log.Error("blacklist_mutation_scan", "list", list, "err", err)
		return chathelper.ReplyHTML(ctx, b, msg, sb.String())
	}
	renderSection(&sb, list, prefix, docs)
	return chathelper.ReplyHTML(ctx, b, msg, sb.String())
}

// handleToggle is /blacklist and /whitelist: one list behind one name. Bare it
// shows that list; with an argument it adds the text, or removes it when it is
// already there.
//
// Only an argument toggles. A bare command sent as a reply still lists, so
// asking to see a list can never change it.
//
// Anyone may remove anyone's entry. The list belongs to the thread, so the
// permission model does too; a per-owner rule would strand entries whose adder
// has left the group.
func (s *state) handleToggle(list string) modules.CommandHandler {
	return func(ctx context.Context, b *bot.Bot, update *models.Update) error {
		ctx, cancel := context.WithTimeout(ctx, handlerTimeout)
		defer cancel()

		msg := update.Message
		if msg == nil {
			return nil
		}

		raw, normText, err := resolveText(msg)
		if errors.Is(err, errNoText) {
			return s.showList(ctx, b, msg, list)
		}
		if err != nil {
			return chathelper.Reply(ctx, b, msg, fmt.Sprintf(
				"That text is too long to keep as a rule. Keep it to at most %d bytes — roughly %d plain letters, or a third of that in Vietnamese.",
				maxEntryBytes, maxEntryBytes))
		}

		chatID, threadID := threadOf(msg)
		prefix := scopePrefix(chatID, threadID, list)
		key := entryKey(chatID, threadID, list, normText)

		_, found, err := s.get(ctx, key)
		if err != nil {
			log.Error("blacklist_toggle_lookup", "list", list, "err", err)
			return chathelper.Reply(ctx, b, msg, genericFailure)
		}

		if found {
			if err := s.store.Delete(ctx, key); err != nil {
				log.Error("blacklist_toggle_remove", "list", list, "err", err)
				return chathelper.Reply(ctx, b, msg, genericFailure)
			}
			return s.replyWithList(ctx, b, msg, list, prefix, fmt.Sprintf(
				"Removed <code>%s</code> from this topic's %s.",
				html.EscapeString(raw), listName(list)))
		}

		entry := Entry{Text: raw, CreatedAt: chathelper.NowMillis()}
		if msg.From != nil {
			entry.OwnerID = msg.From.ID
		}
		if err := s.store.Put(ctx, key, entry); err != nil {
			log.Error("blacklist_toggle_add", "list", list, "err", err)
			return chathelper.Reply(ctx, b, msg, genericFailure)
		}
		return s.replyWithList(ctx, b, msg, list, prefix, fmt.Sprintf(
			"Added <code>%s</code> to this topic's %s.",
			html.EscapeString(raw), listName(list)))
	}
}

// showList renders one of the two lists for the message's thread.
func (s *state) showList(ctx context.Context, b *bot.Bot, msg *models.Message, list string) error {
	chatID, threadID := threadOf(msg)
	prefix := scopePrefix(chatID, threadID, list)
	docs, err := s.store.Scan(ctx, prefix)
	if err != nil {
		log.Error("blacklist_list_scan", "list", list, "err", err)
		return chathelper.Reply(ctx, b, msg, genericFailure)
	}

	var sb strings.Builder
	renderSection(&sb, list, prefix, docs)
	return chathelper.ReplyHTML(ctx, b, msg, sb.String())
}

// handleRules lists both of the thread's lists in one message.
func (s *state) handleRules(ctx context.Context, b *bot.Bot, update *models.Update) error {
	ctx, cancel := context.WithTimeout(ctx, handlerTimeout)
	defer cancel()

	msg := update.Message
	if msg == nil {
		return nil
	}

	chatID, threadID := threadOf(msg)
	blackPrefix := scopePrefix(chatID, threadID, listBlack)
	whitePrefix := scopePrefix(chatID, threadID, listWhite)

	// Scan rather than List: this needs the stored text of every entry, and
	// Scan reads a whole list in one round trip where List would cost a Get per
	// rule. Handlers run inline on the bot's single update worker, so a read
	// that scales with the entry count is how an ordinary store latency becomes
	// a request that expires before it is answered.
	black, err := s.store.Scan(ctx, blackPrefix)
	if err != nil {
		log.Error("blacklist_rules_scan", "list", listBlack, "err", err)
		return chathelper.Reply(ctx, b, msg, genericFailure)
	}
	white, err := s.store.Scan(ctx, whitePrefix)
	if err != nil {
		log.Error("blacklist_rules_scan", "list", listWhite, "err", err)
		return chathelper.Reply(ctx, b, msg, genericFailure)
	}

	var sb strings.Builder
	renderSection(&sb, listBlack, blackPrefix, black)
	sb.WriteString("\n")
	renderSection(&sb, listWhite, whitePrefix, white)
	return chathelper.ReplyHTML(ctx, b, msg, sb.String())
}

// renderSection appends one headed list, trimmed to what is left of the shared
// byte budget.
//
// Both sections draw on the one budget, and the heading is written before the
// budget is consulted, so a blacklist long enough to fill the message still
// leaves the whitelist visibly present rather than silently absent.
//
// Scan returns entries ordered by key, which is their normalized form, so the
// listing is stable across calls without a sort here.
func renderSection(sb *strings.Builder, list, prefix string, docs []storage.Doc[Entry]) {
	fmt.Fprintf(sb, "\n<b>%s</b> (%d)", listTitle(list), len(docs))
	if len(docs) == 0 {
		sb.WriteString("\n— nothing yet")
		return
	}

	for i, doc := range docs {
		// The record carries what the adder typed; the key carries only the
		// normalized form, which is the fallback if a record ever lacks text.
		text := doc.Val.Text
		if text == "" {
			text = decodeKeyText(strings.TrimPrefix(doc.ID, prefix))
		}

		// Wrapped in <code> so tapping an entry copies it ready to paste after
		// the command that removes it. Reserve room for the trim notice before
		// committing to a line, so the trim can never be what pushes the
		// message over.
		line := "\n<code>" + html.EscapeString(text) + "</code>"
		if sb.Len()+len(line) > maxListBytes {
			fmt.Fprintf(sb, "\n…and %d more.", len(docs)-i)
			return
		}
		sb.WriteString(line)
	}
}
