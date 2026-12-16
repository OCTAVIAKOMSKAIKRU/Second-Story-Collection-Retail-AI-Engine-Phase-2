# Fulfilment and returns

How a paid order gets to the shopper, and what happens when a piece comes back. Both are recorded from
the command line on the machine where the shop runs (your laptop for now), like refunds.

## What changes in the database, and how to undo it

Two tables are added: `fulfilments` (one row per order) and `returns` (one row per returned piece).
Nothing existing is changed or removed. The first time the shop, or any script that opens the orders
database, starts with this version, it does this:

1. Copies `data/store.db` to `data/backups/store-<UTC time>-before-fulfilments-returns.db`. It uses SQLite's
   own backup, so the copy is consistent even if the shop is running. The copy holds customer contact details, so it is
   ignored by git. On Linux and macOS it is made readable by your user only. On Windows it relies on the
   folder: inside your user profile (`C:\Users\<you>\...`) only you and administrators can open it, so keep
   the shop there, not in a shared folder.
2. Only then creates the two tables.

If the copy can't be made, nothing is changed and the shop doesn't start: it prints the error. This happens
once. After that the tables exist and no further backups are made.

**To undo:** stop the shop and copy the backup file back over `data/store.db`. You lose anything recorded
since, so do this before you start recording dispatches.

## Sending orders

```powershell
python scripts/fulfil.py todo                                    # paid orders not sent yet, oldest first
python scripts/fulfil.py dispatch SS-ABC123 --by Kamo --arranged whatsapp --ref PX12345678
python scripts/fulfil.py delivered SS-ABC123 --by Kamo
python scripts/fulfil.py failed SS-ABC123 --by Kamo --note "returned to sender, not collected"
python scripts/fulfil.py collected SS-ABC123 --by Thabang        # older Woodstock-collection orders only (retired 2026-12-16)
python scripts/fulfil.py list --open                             # still on their way
python scripts/fulfil.py unpaid                                  # unpaid orders holding pieces off sale
python scripts/fulfil.py cancel SS-ABC123 --by Thabang           # cancel one (refused within 2 hours of a payment attempt); pieces go back on sale
```

- Checkout doesn't ask for a delivery address, and the shop doesn't store one. Arrange it with the shopper,
  then record how (`--arranged whatsapp|phone|email|in_person`). Don't type the address into `--note`.
  Emails and phone numbers in notes are removed, but an address can't be detected.
- `--ref` is the courier's tracking reference: 4 to 40 letters, digits or dashes. The buyer sees it on their
  order page (only in the browser that placed the order) until the parcel is delivered.
- The promise for "on time" is taken from the delivery option's ETA at dispatch: PAXI "7-9 days" means 9,
  Postnet "2-3 days" means 3. Door-to-door and collection carry no day count.
- An order must have a confirmed payment before it can be recorded as sent.

## Returns

```powershell
python scripts/returns.py open SS-ABC123 SSC-0005 --by Kamo --reason damaged_in_transit --note "glass cracked"
python scripts/returns.py received 4 --by Kamo                   # the piece is back with us
python scripts/returns.py restock 4 --by Thabang                 # back on sale at its listed price
python scripts/returns.py write-off 4 --by Thabang               # stays off sale for good
python scripts/returns.py reject 4 --by Thabang                  # not accepted (before it arrives)
python scripts/returns.py list --open
```

Reasons: `damaged_in_transit`, `not_as_described`, `faulty`, `changed_mind`, `other`.

- **One named person decides** whether a received piece goes back on sale. The name and time are recorded.
- **Restock** releases the piece's hold in the same step, so anyone can buy it again. The original order
  keeps its line: the sale happened, and the return is recorded next to it.
- **A return never moves money.** If money is owed, request a refund separately with `scripts/refund.py`,
  which needs two people. The tool reminds you when no refund is recorded.

## Where it shows up

- **Weekly report** (`/ops/report` and the Monday email): orders sent and collected, days from payment to
  dispatch, delivery time and on-time count per courier, orders paid but not sent, return rate and
  reasons, and pieces restocked or written off (with their list value). A restocked piece counts as on
  offer again.
- **Daily digest email:** paid orders not sent after 2 days, and returns that are back but undecided or
  were expected over 7 days ago.
- **Event log:** `fulfilment_updated` and `return_updated`, with order and item ids only.
