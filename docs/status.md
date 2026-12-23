# Status

The public source baseline is v1.11.3. The [project overview](../README.md)
covers supported workflows and setup.

The standard documentation entry points around the [existing documentation
index](README.md) were added on 25 Nov 2026.

## Unreleased

For the next release notes, naming the affected versions:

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
- `ledger connect` says what a connected AI client can read before it prints the
  client's entry. Version 1.11.3 and earlier said so only in the documentation.
- The dependency audit accepts one reviewed finding, CVE-2026-137940 in Pillow 13.0.0,
  because no fixed Pillow exists yet and Ledger does not use the affected feature. The
  audit fails again once the advisory lists a fix, and after 31 March 2027 in any case;
  update Pillow and remove the exception then.
- The dashboard's browser tab shows Ledger's icon. Version 1.11.3 and earlier gave it
  an image address that does not exist.

Use [Development and verification](agent/development.md#testing) to check source
changes and [Local delivery](agent/delivery.md) to verify an authorized client
installation.
