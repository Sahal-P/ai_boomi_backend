# Diary accuracy and webhook — contract (30 November 2026)

The human asked for the high-priority Jira work that fits one round. This round takes:
- **SCRUM-12**, amounts said in words;
- **SCRUM-13**'s sums;
- **SCRUM-15**, entries that went to Ask;
- **SCRUM-14**'s bare amounts;
- **SCRUM-21**, the webhook.

All of it is in `apps/api`. There is no migration, no flag and no new dependency, because these fix
existing behaviour. Nothing new is stored, and logs carry codes and field paths, never values.

## Why
Each cause was checked on release `d3a7ac3` and in the 29 November production export.
- **Amounts said in words were dropped.** "ചായ ഇരുപത്", "breakfast sixty", "रोटी बीस" and "ബസ്
  ഫെയർ നാൽപ്പത്തി മൂന്ന്" saved no amount. `find_amounts` ignores a lone number word unless rupees
  are named, so that "do chai" isn't read as ₹2.
- **The waiting entry already worked.** Of 15 "amount unclear" cases in the kept messages, 10 were
  saved within two minutes once people repeated the amount. The cost was friction, not lost entries.
- **Entries reached Ask.** A two-word entry, an item and 300, got "I can't add payments directly
  here", and a bare "20" got "What would you like to do with ₹20?".
- **The webhook rejected whole calls.** 59 calls got 400 when one item failed a check, and the
  reason wasn't logged.

## What changes
- **Amounts after the item.** In a diary entry, a lone number word is the amount when all of these
  hold:
  - it follows the item;
  - only rupees, "only" or a paid/got word comes after it;
  - it is 10 or more.

  Counts are still refused: "രണ്ട് ചായ", "do chai" and "ചായ രണ്ട്". Bank SMS, statements and
  screenshots keep the old rule (`hindi_numbers.find_amounts(entry=False)`).
- **Sums.** In an entry, "100+250+50+20" is one amount, ₹420.
  - Code adds it up, even when the model copies only one part.
  - A sum the model splits into its parts stays one entry.
  - A sum inside one of several items belongs to that item.
- **Spellings.** `ഒന്നൂറ്` (100) and `നുപ്പത്` (30), as speech-to-text writes them, count inside
  amounts only. "one fifty" and "two fifty" are asked about, since "two fifty" can mean two ₹50
  notes.
- **Short entries are saved, not sent to Ask.** This applies when the reader calls a message a
  question or chat, but code reads it as an entry: 6 words or fewer, one amount, no question word
  or "?", no budget or saving word, and not a bank SMS. It's saved as spent, or as received when
  it says got, salary or കിട്ടി. `statement.as_entry` decides this for the app and for
  `pnpm eval:diary` alike.
- **Bare amounts.** "20" with nothing waiting gets "What was ₹20 for?".
  - The amount waits in memory, never stored, for up to ten minutes, like a missing amount.
  - The reply is read together with the amount and saved.
  - A reply with its own amount is a new entry.
- **Questions.** "Any …" starts a question, so "Any payment for January" goes to Ask.
- **The webhook.**
  - Each message and status is checked on its own. One that can't be read, or one for another
    account or number, is skipped and logged as `whatsapp.webhook_item_skipped` with:
    - `stage`: entry, change, message or status;
    - `outcome`: the reason;
    - `field`: the path, such as `text.body` or `from`;
    - `error_type`.
  - Only a body that isn't JSON, isn't a WhatsApp event or is oversized gets 400. A bad signature
    still gets 403.

## What stays
- WhatsApp never merges or deletes records.
- Receipts keep their fixed error codes. The "what was it for?" reply has none.
- Typed card, account and phone numbers are masked before anything reads a message.
- Logs never carry message text, payees, amounts or phone numbers. The new events are
  `diary.read_as_entry`, `diary.item_asked`, `diary.amount_recovered` and
  `whatsapp.webhook_item_skipped`.

## Verification
- `pnpm check` and `pnpm build`.
- `pnpm eval:diary --check`, then `pnpm eval:diary`, live with 81 cases (16 new).
- `pnpm eval:triage`, with 10 new routing cases in English, Hindi, Malayalam and Manglish.
- `pnpm test:integration` on the disposable `finboy_signup` database.
- Release follows `docs/production.md`. There is no migration and no flag, and the human decides
  when.
