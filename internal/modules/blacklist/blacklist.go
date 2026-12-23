// Package blacklist keeps two per-thread lists of text, a blacklist and a
// whitelist, that a chat edits and reads through commands.
//
// The module is passive on purpose: it never reads ordinary chat messages and
// never deletes, warns or restricts anyone. Enforcement would need a
// message-level hook the dispatcher does not have, privacy mode disabled in
// BotFather, and group-admin delete rights — all deliberately out of scope.
//
// Scope is one thread: (Chat.ID, MessageThreadID), the same pair the lol module
// keys subscriptions by. Entries added in one forum topic are invisible in the
// next, and a DM is simply the thread (user's chat ID, 0). Within a thread the
// lists are world-writable, the same trust model the alias module uses: the
// list belongs to the conversation, so the permission to edit it does too.
package blacklist

import (
	"github.com/tiennm99/tiennm99bot/internal/modules"
	"github.com/tiennm99/tiennm99bot/internal/storage"
)

// Entry is one stored rule.
//
// The storage key holds the normalized form, so Text carries what the adder
// actually typed — the only place the original casing and spacing survive, and
// what the listings show.
type Entry struct {
	Text      string `bson:"text"`      // as typed, for echoing back
	OwnerID   int64  `bson:"ownerId"`   // who added it
	CreatedAt int64  `bson:"createdAt"` // unix millis
}

// Store is the module's typed view over its collection. Both lists live in it,
// separated by the key prefixes in scope.go.
type Store = storage.DocStore[Entry]

// state holds what the handlers share.
type state struct {
	store Store
}

// New is the module Factory.
func New(deps modules.Deps) modules.Module {
	s := &state{store: storage.Typed[Entry](deps.Store)}
	return modules.Module{
		Commands: []modules.Command{
			{
				// Each list behind one short name: bare it lists, with an
				// argument it adds the text or removes it if already there.
				Name:        "blacklist",
				Visibility:  modules.VisibilityPublic,
				Description: "Add/remove a text, or list all",
				Parameters:  "[text...]",
				Handler:     s.handleToggle(listBlack),
			},
			{
				Name:        "whitelist",
				Visibility:  modules.VisibilityPublic,
				Description: "Add/remove a text, or list all",
				Parameters:  "[text...]",
				Handler:     s.handleToggle(listWhite),
			},
			{
				Name:        "blacklist_rules",
				Visibility:  modules.VisibilityPublic,
				Description: "List both lists here",
				Handler:     s.handleRules,
			},
		},
	}
}
