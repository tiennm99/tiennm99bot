package stock

import (
	"context"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/go-telegram/bot"
	"github.com/go-telegram/bot/models"

	"github.com/tiennm99/tiennm99bot/internal/log"
	"github.com/tiennm99/tiennm99bot/internal/modules/util/chathelper"
)

const (
	stockEventsDefaultDays = 30
	stockEventsMaxDays     = 90
	stockEventsReplyLimit  = 4000
	stockEventTitleLimit   = 500
)

// StockEventProvider returns raw corporate-action fields for display. It is
// separate from DividendEventProvider and does not imply portfolio semantics.
type StockEventProvider interface {
	FetchStockEvents(ctx context.Context, symbol string, after, through time.Time) ([]StockEvent, error)
}

// StockEvent preserves VNDirect's corporate-action fields, with dates shown as
// dd/mm/yyyy. cursorAt is used only for range filtering and deterministic
// ordering; it is not displayed in place of the source strings.
type StockEvent struct {
	ID             string
	Symbol         string
	Type           string
	TypeDesc       string
	Note           string
	DisclosureDate string
	EffectiveDate  string
	ExpiredDate    string
	ActualDate     string
	Dividend       string
	Ratio          string
	SourceURL      string

	cursorAt time.Time
}

func (s *state) handleStockEvents(ctx context.Context, b *bot.Bot, update *models.Update) error {
	args := argsAfterCommand(update.Message.Text)
	if len(args) < 1 || len(args) > 2 {
		return chathelper.Reply(ctx, b, update.Message, "Usage: /stock_events <ticker> [days]")
	}

	days := stockEventsDefaultDays
	if len(args) == 2 {
		parsed, err := strconv.Atoi(args[1])
		if err != nil || parsed < 1 || parsed > stockEventsMaxDays {
			return chathelper.Reply(ctx, b, update.Message, "Days must be a whole number from 1 to 90.")
		}
		days = parsed
	}

	symbol, err := normalizeStockSymbol(args[0])
	if err != nil {
		if errors.Is(err, ErrUnknownTicker) {
			return chathelper.Reply(ctx, b, update.Message, "Unknown stock ticker \""+strings.ToUpper(args[0])+"\".")
		}
		return chathelper.Reply(ctx, b, update.Message, "Could not parse that ticker. Try again later.")
	}

	through := s.now()
	after := through.Add(-time.Duration(days) * 24 * time.Hour)
	fetchCtx, cancel := chathelper.FetchContext(ctx)
	defer cancel()
	events, err := s.events.FetchStockEvents(fetchCtx, symbol, after, through)
	if err != nil {
		log.Error("stock_fetch_events", "ticker", symbol, "days", days, "err", err)
		return chathelper.Reply(ctx, b, update.Message, "Could not fetch stock events for "+symbol+". Try again later.")
	}
	if len(events) == 0 {
		return chathelper.Reply(ctx, b, update.Message, fmt.Sprintf("No stock events found for %s in the last %d days.", symbol, days))
	}

	blocks := make([]string, 0, len(events))
	for _, event := range events {
		blocks = append(blocks, formatStockEvent(event))
	}
	for _, reply := range chunkStockEventReplies(symbol, blocks) {
		if err := chathelper.Reply(ctx, b, update.Message, reply); err != nil {
			return err
		}
	}
	return nil
}

func formatStockEvent(event StockEvent) string {
	code := truncateRunes(strings.TrimSpace(event.Type), 80)
	if code == "" {
		code = "Corporate action"
	}
	lines := []string{event.Symbol + " event · " + code}
	for _, field := range []struct {
		label string
		value string
		limit int
	}{
		{"Type", event.TypeDesc, 240},
		{"Note", event.Note, stockEventTitleLimit},
		{"Dividend", event.Dividend, 160},
		{"Ratio", event.Ratio, 160},
		{"Disclosed", event.DisclosureDate, 100},
		{"Effective", event.EffectiveDate, 100},
		{"Expires", event.ExpiredDate, 100},
		{"Actual", event.ActualDate, 100},
	} {
		if value := truncateRunes(strings.TrimSpace(field.value), field.limit); value != "" {
			lines = append(lines, field.label+": "+value)
		}
	}
	lines = append(lines, "VNDirect event: "+event.ID)
	if source := strings.TrimSpace(event.SourceURL); source != "" {
		lines = append(lines, "Source: "+source)
	}
	return strings.Join(lines, "\n")
}

func chunkStockEventReplies(symbol string, blocks []string) []string {
	// Reserve enough space for the heading and part numbering so every final
	// reply remains below Telegram's 4000-character safety margin.
	const bodyLimit = stockEventsReplyLimit - 80
	chunks := make([]string, 0, 1)
	current := ""
	for _, block := range blocks {
		if utf8.RuneCountInString(block) > bodyLimit {
			block = truncateRunes(block, bodyLimit-16) + "\n…(truncated)"
		}
		candidate := block
		if current != "" {
			candidate = current + "\n\n" + block
		}
		if utf8.RuneCountInString(candidate) > bodyLimit && current != "" {
			chunks = append(chunks, current)
			current = block
		} else {
			current = candidate
		}
	}
	if current != "" {
		chunks = append(chunks, current)
	}

	replies := make([]string, len(chunks))
	for i, chunk := range chunks {
		heading := symbol + " events"
		if len(chunks) > 1 {
			heading += fmt.Sprintf(" (%d/%d)", i+1, len(chunks))
		}
		replies[i] = heading + "\n\n" + chunk
	}
	return replies
}
