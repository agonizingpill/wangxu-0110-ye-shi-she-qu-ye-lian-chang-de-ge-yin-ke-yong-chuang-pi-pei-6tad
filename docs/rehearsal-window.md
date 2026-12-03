# Rehearsal windows and commitments

An opening advertises a physical room on a civil date. Time is expressed in minutes from local midnight. Two intervals from the same room cannot overlap. A commitment uses the entire advertised window even if the desired activity finishes early.

Search snapshots store the room and opening revisions that were current at ranking. Holding a result requires its acoustic reading and active epoch to match. Confirming repeats the same checks. Releasing retains the acknowledgment and both operator events.

Unbound or stale acoustic reports create an explicit review item and can never enter the available choices. Closing an unconfirmed opening invalidates its holds. A confirmed rehearsal requires supervisor release before closure.

A contract version switch (`switch-contract`, see [contract switch](contract-switch.md)) activates new acoustic rules and re-ranks every provisional hold's original search with the new rules against the old bindings. Only the order's own window is removed from the occupancy view; other placeholders keep their pre-switch state. An original window still inside the original returned window count is retained on a new epoch snapshot with its binding carried forward and stays confirmable under the new rules; every other hold is released. Activation and the whole batch commit together, so a failed switch leaves search and confirmation on the old contract. A confirmation that commits before the switch keeps its original acknowledgement and is not migrated.
