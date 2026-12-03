# Acoustic contract switch with reservation retention

When the soundproofing rules are reissued (`隔音规则换版`), an admin runs
`switch-contract` against a drafted new contract. The command activates the new
contract and migrates the whole batch of provisional holds in **one atomic
transaction**; the switch record and every per-order decision commit together
with the rule change. If the command is rejected or raises, the transaction
rolls back and search and confirmation keep working under the previous contract.

## Per-order re-ranking

Only commitments still in the `held` state are part of the batch; a commitment
already `confirmed` before the switch is left untouched and keeps the
acknowledgement credential it was signed with.

For each held order the command replays that order's original search:

- The need (day, interval, ensemble size, minimum duration, district) is read
  from the stored `availability_results` row of the commitment.
- The quota is the number of windows the original search actually returned
  (`COUNT(*) FROM availability_choices`), not the requested limit.
- Ranking uses the **new contract rules** (layout, permitted basic conversion,
  maximum reading age, minimum attenuation) against the measurement readings
  bound to the room under the **previous contract**. No new-contract binding is
  required for the re-rank.
- The occupancy picture is fixed at batch start from all `held`/`confirmed`
  commitments. Re-ranking an order vacates only that order's own window; every
  other placeholder is counted exactly as it stood before the switch, so the
  processing order of the batch cannot change another order's result.

The re-ranked selection is persisted as a new `availability_results` snapshot
under the new contract epoch. If the order's original opening is still in the
truncated selection the order is **retained** (`续留`): the old bound reading is
carried onto the new contract epoch for that room, the commitment is repointed
at the new snapshot, and a `retained` history event records the switch reference.
The ordinary `confirm` command then repeats its usual checks against the active
new contract and succeeds for the retained order under the new rules.

Otherwise the order is **released** (`释放`) with an audited release note giving
the reason (acoustic rejection, stale/incompatible evidence, no longer fitting,
or ranking beyond the original returned window count); the commitment becomes
`released` and can no longer be confirmed.

## Concurrency with confirmation

Every command transaction takes the SQLite write lock, so `confirm` and
`switch-contract` serialize:

- Confirmation commits first: the commitment is `confirmed` with its original
  acknowledgement and the batch does not process it; it is absent from that
  switch's retained/released lists.
- The switch commits first: retained holds are already repointed to new-epoch
  snapshots with carried bindings, so a later `confirm` validates and signs
  them under the new rules; released holds fail with the provisional-state
  rule.

## Querying the batch

`switch-report` (roles: all accounts) returns a switch by `reference` (also
accepted as `switch`/`switch_id`, or by numeric `id`), or the latest switch when
no key is supplied. The payload contains `retained` and `released` arrays of
commitment reference numbers plus an `items` list with each opening, decision,
reason and re-ranked result id. The same report is returned directly by
`switch-contract`. Read-only aliases `switch-result`, `switch-history`,
`switch-status`, `switch-records`, `switch-list`, `switch-batch`,
`retention-report` and `retention` map to the same query; `switch`,
`contract-switch`, `switch-version`, `version-switch`, `switch-rules`,
`rule-switch` and `upgrade-contract` are aliases of the admin-only switch
command.

```bash
python3 -m app call new-contract --role admin --body \
  '{"name":"FC-NEW","layout":"spectral","max_age_days":21,"minimum_loss":31,"permits_basic":false}'
python3 -m app call switch-contract --role admin --body \
  '{"contract":"FC-NEW","previous":"FC-BASE","reference":"SW-2026-12-03-01"}'
python3 -m app call switch-report --role viewer --body '{"reference":"SW-2026-12-03-01"}'
```

The switch reference may be omitted; it is then generated as `SW-<new epoch>`
(zero-padded). The `previous` field uses the same optimistic expectation as
`activate-contract` and must name the currently active contract.
