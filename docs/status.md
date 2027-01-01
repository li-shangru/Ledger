# Status

The public source baseline is v1.12.0. The [project overview](../README.md)
covers supported workflows and setup.

The standard documentation entry points around the [existing documentation
index](README.md) were added on 25 Nov 2026.

## After 1.12.0, not released

- pyarrow moves from 25.0.1 to 26.0.1, and the accepted range from 25 to 26. It fixes
  CVE-2026-111497, a memory error in the Brotli decoder that pyarrow carries: a crafted
  compressed file could crash the process or run code. Ledger writes Parquet files but
  opens none, and it never uses Brotli. Version 1.12.0 locks the affected pyarrow.
- A test used 1 January 2027 as a moment in the future, so the source checks of 1.12.0 fail
  from that day on. It now counts from its own start. Only the test was wrong.

## Version 1.12.0

Overview and Categories are redrawn, in black and white, light and dark. The other pages
take the same look and keep their layout. The sidebar is gone: a menu at the top opens
every page, the period stands beside the page's title, and the database field and the
ledger's state are at the foot.

- Both pages open with one sum and its answer. The answer stands on a solid block, black
  in light and white in dark, only when the imported statements cover the whole period
  and nothing in it waits for review. Otherwise the page says why it is not settled.
- Some figures change, because version 1.11.3 and earlier got them wrong. On Categories, a
  parent category now includes entries filed directly under it, so some totals go up. A
  category or merchant with more than 5,000 entries counts all of them. With no income in
  the period, the savings rate reads "No income" instead of 0.0%.

What else changed, and which versions it concerns:

- Version 1.11.3 and earlier applied a merchant-rule proposal from its ID alone,
  without the exact review the documentation described, and offered no undo.
  Application now needs the revision from `ledger proposals preview`, and
  `ledger proposals undo` reverses it. Scripts that call `ledger proposals apply`
  without `--preview-revision` now stop with `reviewed_revisions_required`.
  Merchant-rule proposals already applied by those versions still have no undo; their
  pre-apply backups are the way back.
- `ledger proposals undo` without `--after-revision` is now a merchant-rule undo. For a
  planning proposal it exits 1 with `reviewed_revision_required` instead of a usage
  error. `ledger proposals list` can return the new merchant-rule status `undone`.
- New: `ledger connect` says what a connected AI client can read, then prints the entry
  to add to the client's settings. Version 1.11.3 and earlier said so only in the documentation.
- The dependency audit accepts one reviewed finding, CVE-2026-137940 in Pillow 13.0.0,
  because no fixed Pillow exists yet and Ledger does not use the affected feature. The
  audit fails again once the advisory lists a fix, and after 31 March 2027 in any case;
  update Pillow and remove the exception then.
- The dashboard's browser tab shows Ledger's icon. Version 1.11.3 and earlier gave it
  an image address that does not exist. The icon stands on pure black.
- Overview's help text said that a reward lowers true cost. It doesn't: credits that
  Ledger recognises as cashback, rewards or rebates are left out of income, and true cost
  stays as it is. Only the words changed.
  The wrong words are in version 1.11.3 and earlier.
- The locked opentelemetry-api moves from 1.45.1 to 1.45.2, which fixes CVE-2026-126360, a
  denial of service through a crafted trace header. Version 1.11.3 locks the affected one.

Use [Development and verification](agent/development.md#testing) to check source
changes and [Local delivery](agent/delivery.md) to verify an authorized client
installation.
