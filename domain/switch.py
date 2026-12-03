"""Switch the active acoustic contract and carry surviving reservations forward.

A 换版 is one atomic command: the draft contract is activated with the same
optimistic expectation as ``activate-contract`` and every provisional hold is
re-ranked against the *new* contract rules while reusing the measurement
readings bound under the *previous* contract. Each order replays the search it
originally ran (same need, quota equal to the number of windows that search
returned). The occupancy view for an order only vacates that order's own window;
every other commitment keeps the placeholder it had before the switch.

An original window that still makes the truncated re-ranked selection is
``retained``: a fresh search snapshot under the new epoch is recorded, the old
bound reading is attached to the new contract for that room, and the commitment
points at the new result so the ordinary confirm checks apply the new rules.
Every other hold is ``released`` with an audited note. If anything raises, the
whole transaction rolls back and the old contract keeps serving search and
confirmation.
"""
from datetime import date

from runtime.errors import BusinessError
from domain import (
    contracts,
    input_fields as parse,
    measurements,
    reservations,
    rooms,
    suggestions,
)


def read_body(body):
    if not isinstance(body, dict):
        raise BusinessError("Command body must be an object", 400)
    contract_name = parse.identifier(body.get("contract"), "new contract")
    previous = body.get("previous")
    if previous is not None:
        previous = parse.identifier(previous, "previous contract")
    reference = body.get("reference")
    if reference is not None:
        reference = parse.identifier(reference, "switch reference")
    return contract_name, previous, reference


def old_binding_assessment(conn, new_contract, old_contract, room, target_day):
    """Assess a room with the rules of ``new_contract`` and the old binding.

    The binding epoch check used by live search is deliberately skipped: the
    whole point of the switch batch is to judge the readings attached under the
    retiring contract against the incoming rules.
    """
    attached = conn.execute(
        "SELECT m.*, b.bound_epoch FROM feature_bindings b "
        "JOIN sound_readings m ON m.code = b.reading "
        "WHERE b.contract=? AND b.room=?",
        (old_contract, room),
    ).fetchone()
    if attached is None:
        return {"state": "review", "reason": "missing compatible binding"}
    if attached["status"] != "verified":
        return {"state": "review", "reason": "reading retired"}
    age = (date.fromisoformat(target_day) - date.fromisoformat(attached["day"])).days
    if not 0 <= age <= new_contract["max_age_days"]:
        return {"state": "review", "reason": "reading outside permitted effective dates"}
    try:
        loss, layout = measurements.attenuation(
            attached, new_contract["layout"], new_contract["permits_basic"],
        )
    except BusinessError:
        return {"state": "review", "reason": "incompatible feature layout"}
    if loss < new_contract["minimum_loss"]:
        return {"state": "filtered", "reason": "measured isolation below this rehearsal contract"}
    return {"state": "eligible", "loss": round(loss, 4), "layout": layout,
            "age_days": age, "reading": attached["code"]}


def rerank(conn, new_contract, old_contract, need, own_opening, occupied):
    """Replay one order's search under the new rules and old bindings.

    ``occupied`` is the fixed pre-switch placeholder set. Only
    ``own_opening`` is excluded from that set so the order can still see the
    window it currently holds; all other claimed windows stay unavailable.
    """
    candidates = []
    outcomes = {}
    degraded = []
    for slot in rooms.openings_for(conn, need.day, need.starts, need.ends):
        if not suggestions.suitable(slot, need):
            outcomes[slot["code"]] = {
                "state": "blocked", "reason": "Opening no longer fits the selected rehearsal",
            }
            continue
        if slot["code"] in occupied and slot["code"] != own_opening:
            outcomes[slot["code"]] = {
                "state": "occupied", "reason": "Window is still held by another reservation",
            }
            continue
        assess = old_binding_assessment(
            conn, new_contract, old_contract, slot["room"], need.day,
        )
        outcomes[slot["code"]] = assess
        item = {"opening": slot["code"], "room": slot["room"], "name": slot["name"],
                "district": slot["district"], "starts": slot["starts"], "ends": slot["ends"]}
        if assess["state"] == "review":
            suggestions.reserve_review(conn, slot, new_contract, assess["reason"])
            degraded.append({**item, "state": "review_required", "reason": assess["reason"]})
        elif assess["state"] == "eligible":
            candidates.append((
                {**item, "state": "bookable",
                 "score": suggestions.score(slot, assess, need),
                 "reading": assess["reading"], "layout": assess["layout"]},
                slot, assess,
            ))
    candidates.sort(key=lambda pair: (-pair[0]["score"], pair[0]["opening"]))
    # 名额按当时返回的窗口数: truncate exactly as the original result did.
    return candidates[:need.limit], degraded, outcomes


def persist_result(conn, need, contract_row, chosen):
    result_id = conn.execute(
        "INSERT INTO availability_results(day,group_size,district,lower_minute,upper_minute,"
        "minimum_duration,contract,epoch) VALUES(?,?,?,?,?,?,?,?)",
        (need.day, need.group_size, need.district, need.starts, need.ends,
         need.minimum_duration, contract_row["name"], contract_row["epoch"]),
    ).lastrowid
    conn.executemany(
        "INSERT INTO availability_choices VALUES(?,?,?,?,?,?)",
        [(result_id, item["opening"], item["score"], slot["revision"],
          slot["room_revision"], item["reading"])
         for item, slot, _assess in chosen],
    )
    return result_id


def drop_reason(outcomes, own_opening, quota):
    outcome = outcomes.get(own_opening)
    if outcome is None:
        return "Original window is no longer advertised for the search interval"
    if outcome.get("state") == "eligible":
        return (f"Original window ranks beyond the {quota} windows returned by the "
                "original search")
    return outcome.get("reason") or "Original window no longer qualifies under the new contract"


def report_for(conn, key=None):
    if isinstance(key, int) and not isinstance(key, bool):
        header = conn.execute(
            "SELECT rowid AS id, * FROM contract_switches WHERE rowid=?", (key,),
        ).fetchone()
    elif key:
        header = conn.execute(
            "SELECT rowid AS id, * FROM contract_switches WHERE reference=?", (key,),
        ).fetchone()
    else:
        header = conn.execute(
            "SELECT rowid AS id, * FROM contract_switches ORDER BY rowid DESC LIMIT 1",
        ).fetchone()
    header = parse.require_row(header, "Contract switch")
    rows = conn.execute(
        "SELECT commitment,opening,decision,reason,result,position FROM contract_switch_items "
        "WHERE switch_reference=? ORDER BY position,id",
        (header["reference"],),
    ).fetchall()
    items = [{
        "reference": row["commitment"],
        "commitment": row["commitment"],
        "opening": row["opening"],
        "decision": row["decision"],
        "reason": row["reason"],
        "result": row["result"],
        "position": row["position"],
    } for row in rows]
    return {
        "id": header["id"],
        "reference": header["reference"],
        "switch": header["reference"],
        "status": "committed",
        "old_contract": header["old_contract"],
        "old_epoch": header["old_epoch"],
        "contract": header["new_contract"],
        "epoch": header["new_epoch"],
        "actor_role": header["actor_role"],
        "created_at": header["created_at"],
        "retained": [item["reference"] for item in items if item["decision"] == "retained"],
        "released": [item["reference"] for item in items if item["decision"] == "released"],
        "items": items,
    }


def switch_version(conn, body, role):
    contract_name, previous, requested_reference = read_body(body)
    # The active contract before the switch is the rule version whose bindings
    # are the "old bindings" reused by every re-rank.
    before = contracts.active(conn)
    # Reuse the activation command so expectation checks, epoch allocation and
    # retirement transitions stay identical to plain activation. Any failure
    # raises before commit and the surrounding transaction rolls back.
    new_contract = contracts.publish(
        conn, {"contract": contract_name, "previous": previous}, role,
    )
    old_name, old_epoch = before["name"], before["epoch"]
    reference = requested_reference or f"SW-{new_contract['epoch']:03d}"
    parse.identifier(reference, "switch reference")
    if conn.execute(
        "SELECT 1 FROM contract_switches WHERE reference=?", (reference,),
    ).fetchone():
        raise BusinessError("A contract switch with this reference already exists",
                            409, code="conflict")
    conn.execute(
        "INSERT INTO contract_switches(reference,old_contract,old_epoch,new_contract,new_epoch,"
        "actor_role) VALUES(?,?,?,?,?,?)",
        (reference, old_name, old_epoch, new_contract["name"], new_contract["epoch"], role),
    )
    # Fixed placeholder picture for the whole batch: captured after activation
    # (which does not touch commitments) and before any order is processed.
    occupied = {row["opening"] for row in conn.execute(
        "SELECT opening FROM commitments WHERE state IN ('held','confirmed')",
    )}
    orders = conn.execute(
        "SELECT * FROM commitments WHERE state='held' ORDER BY reference",
    ).fetchall()
    for position, order in enumerate(orders):
        original = suggestions.recorded(conn, order["result"])
        returned = conn.execute(
            "SELECT COUNT(*) AS count FROM availability_choices WHERE result=?",
            (original["id"],),
        ).fetchone()["count"]
        quota = max(1, returned)
        need = suggestions.Need(
            original["day"], original["lower_minute"], original["upper_minute"],
            original["group_size"], original["minimum_duration"], original["district"], quota,
        )
        chosen, _degraded, outcomes = rerank(
            conn, new_contract, old_name, need, order["opening"], occupied,
        )
        selected_openings = [item["opening"] for item, _slot, _assess in chosen]
        new_result = persist_result(conn, need, new_contract, chosen)
        room = rooms.opening(conn, order["opening"])["room"]
        if order["opening"] in selected_openings:
            own_assessment = outcomes[order["opening"]]
            # Carry the exact old-bound reading onto the new epoch for the room
            # of the surviving original window, so the ordinary confirm path
            # re-checks the new contract and sees the same acoustic evidence.
            conn.execute(
                "INSERT INTO feature_bindings VALUES(?,?,?,?) ON CONFLICT(contract,room) DO "
                "UPDATE SET reading=excluded.reading,bound_epoch=excluded.bound_epoch",
                (new_contract["name"], room, own_assessment["reading"],
                 new_contract["epoch"]),
            )
            conn.execute(
                "UPDATE commitments SET result=? WHERE reference=?",
                (new_result, order["reference"]),
            )
            reservations.event(conn, order["reference"], "retained", reference, role)
            conn.execute(
                "INSERT INTO contract_switch_items(switch_reference,commitment,opening,decision,"
                "reason,result,position) VALUES(?,?,?,?,?,?,?)",
                (reference, order["reference"], order["opening"], "retained", None,
                 new_result, position),
            )
        else:
            reason = drop_reason(outcomes, order["opening"], quota)
            note = parse.words(
                f"Rule switch {reference}: {reason}", "switch release note", maximum=140,
            )
            conn.execute(
                "UPDATE commitments SET state='released',release_note=? WHERE reference=?",
                (note, order["reference"]),
            )
            reservations.event(conn, order["reference"], "released", note, role)
            conn.execute(
                "INSERT INTO contract_switch_items(switch_reference,commitment,opening,decision,"
                "reason,result,position) VALUES(?,?,?,?,?,?,?)",
                (reference, order["reference"], order["opening"], "released", reason,
                 new_result, position),
            )
    return report_for(conn, reference)


def report(conn, body, _role):
    if not isinstance(body, dict):
        raise BusinessError("Command body must be an object", 400)
    key = (body.get("reference") or body.get("switch") or body.get("switch_id")
           or body.get("id"))
    if isinstance(key, str):
        key = parse.identifier(key, "switch reference")
    elif key is not None and (type(key) is not int or isinstance(key, bool)):
        raise BusinessError("Switch reference must be an uppercase reference or id", 400)
    return report_for(conn, key)


# Alternate entry-point names for the same orchestration.
switch_contract = switch_version
switch_report = report
rollover = switch_version
