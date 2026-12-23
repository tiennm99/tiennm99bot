# Blacklist

The `blacklist` module lets a chat keep two lists of text, a blacklist and a
whitelist.

| Command | Parameters | What it does |
|---|---|---|
| `/blacklist` | `[text...]` | With text, adds it to the blacklist, or removes it if already there; bare, lists the blacklist |
| `/whitelist` | `[text...]` | The same for the whitelist |
| `/blacklist_rules` | — | Lists both lists in one message |

All are public and single-shot.

Sending the same text twice undoes it. A bare command only lists and never
changes anything, even when sent as a reply. The two lists are independent: the
same text may be in both.

## The bot does not police the chat

This is the first thing to know, because the module's name promises something it
deliberately does not do. Nothing happens automatically. The bot never reads
ordinary messages, never deletes anything, and never warns or restricts anyone.
The lists are only a record the chat keeps.

Automatic moderation would need three things this bot does not have: a
message-level hook in the dispatcher, privacy mode disabled in BotFather so
Telegram delivers ordinary group messages at all, and admin rights with
permission to delete in every group. All three are out of scope by choice.

## Lists belong to a topic, not to the bot

Each thread keeps its own two lists. In a forum supergroup, entries added in one
topic are invisible in the next. A non-forum group has one set of lists; a
private chat with the bot has its own, shared with nobody.

Within a thread, anyone can add and anyone can remove — including entries
someone else added. The lists belong to the conversation, so the permission to
edit them does too. A per-owner rule would strand entries whose author has left
the group.

## When two texts are the same entry

Whether a text is already in a list is decided after it is normalized:

- **Case does not matter.** `Cat`, `CAT` and `cat` are one entry.
- **Spacing does not matter.** `cat  dog` and `cat dog` are one entry, and a
  newline is just a space.
- **Diacritics do matter.** `ma`, `má` and `mà` are three separate entries.
- **The same word matches across devices.** Vietnamese typed on an iPhone and on
  an Android phone can differ in how the accents are encoded; normalization
  resolves that, so the two forms are one entry.
- **Full-width and other presentation variants fold** onto their plain forms.

An entry is capped at 200 bytes — roughly 200 plain letters, or about 65
Vietnamese characters.

## Listing

Every add and remove answers with the current contents of the list it touched,
so you see the result without running anything else. Each list is shown with its
entry count, and entries appear as they were typed rather than in the normalized
form. Tap an entry to copy it, ready to paste after the command that removes it.

Telegram caps a message at 4096 characters. A list longer than that is trimmed
with a count of what was left out. In `/blacklist_rules` both headings always
appear, so a long blacklist never hides the whitelist entirely.
