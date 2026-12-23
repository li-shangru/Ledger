# Preview, apply and undo merchant-rule proposals

Date: 2026-12-23

## Decision

- `ledger proposals apply` accepts a merchant-rule proposal only with the revision of
  its current preview, as typed planning proposals already did.
- `ledger proposals undo` reverses an applied merchant-rule proposal. The receipt it
  needs is stored with the application's audit row, in the same transaction.
- `ledger connect` states what a connected client can read before it prints the entry.

## Why

The documentation said that application binds to an exact review. Merchant-rule
proposals did not: an ID was enough, and going back meant restoring a whole backup.

A revision proves what was reviewed, not who reviewed it. An assistant with a terminal
can run the same commands as the operator, on every supported platform, so no flag or
prompt in this command could prove approval. Undo is the safeguard that holds either
way: an application nobody wanted can be taken back without losing later work.

The receipt lives in the existing audit row because that row already survives statement
repair, and a new table would change the schema the read server pins.

## Affects

[Planning](../agent/planning.md#merchant-rule-proposals), [Security](../security.md) and
[MCP](../agent/mcp.md).
