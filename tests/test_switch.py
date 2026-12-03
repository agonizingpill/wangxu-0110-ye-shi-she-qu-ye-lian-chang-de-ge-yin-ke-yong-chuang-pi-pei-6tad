"""Acoustic rule 换版: atomic contract switch with per-order retention batch."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime import dispatch, storage
from runtime.errors import BusinessError
from domain import seed
from tests.helpers import RehearsalCase


class SwitchTests(RehearsalCase):
    def new_rules(self, name="FC-NEW", **fields):
        body = {"name": name, "layout": "spectral", "max_age_days": 21,
                "minimum_loss": 31, "permits_basic": False}
        return self.call("new-contract", {**body, **fields}, "admin")

    def switch(self, reference="SW-BATCH-1", contract="FC-NEW", previous="FC-BASE",
               role="admin", **extra):
        body = {"contract": contract, "previous": previous, "reference": reference, **extra}
        return self.call("switch-contract", body, role)

    def hold_on(self, reference, opening):
        ranked = self.search()
        return self.call("hold", {"reference": reference, "opening": opening,
                                  "result": ranked["result"], "group_name": "Rehearsal group"})

    def test_switch_retains_surviving_hold_and_confirmation_uses_new_rules(self):
        held = self.hold()
        self.assertEqual(held["opening"], "WIN-SOUTH")
        self.new_rules()
        report = self.switch()

        self.assertEqual(report["reference"], "SW-BATCH-1")
        self.assertEqual((report["old_contract"], report["old_epoch"]), ("FC-BASE", 1))
        self.assertEqual((report["contract"], report["epoch"]), ("FC-NEW", 2))
        self.assertEqual(report["retained"], ["HOLD-A"])
        self.assertEqual(report["released"], [])
        item = report["items"][0]
        self.assertEqual((item["reference"], item["opening"], item["decision"]),
                         ("HOLD-A", "WIN-SOUTH", "retained"))
        self.assertIsNone(item["reason"])

        active = self.call("active-contract")
        self.assertEqual((active["contract"]["name"], active["contract"]["epoch"]),
                         ("FC-NEW", 2))
        # The old verified reading is carried onto the new epoch for the kept room.
        self.assertEqual(active["bindings"], [
            {"room": "ROOM-SOUTH", "reading": "MIC-SOUTH", "bound_epoch": 2},
        ])

        stored = self.call("commitment", {"reference": "HOLD-A"})
        self.assertEqual(stored["commitment"]["state"], "held")
        self.assertEqual(stored["commitment"]["result"], item["result"])
        self.assertEqual(stored["search_contract"], "FC-NEW")

        signed = self.call("confirm",
                           {"reference": "HOLD-A", "acknowledgement": "SIGN-NEW"}, "admin")
        self.assertEqual((signed["state"], signed["acknowledgement"]),
                         ("confirmed", "SIGN-NEW"))
        history = self.call("commitment", {"reference": "HOLD-A"})["changes"]
        self.assertEqual([(event["event"], event["witness"]) for event in history],
                         [("held", None), ("retained", "SW-BATCH-1"),
                          ("confirmed", "SIGN-NEW")])

        # The query interface returns the retained/released order numbers.
        queried = self.call("switch-report", {"reference": "SW-BATCH-1"}, "viewer")
        self.assertEqual(queried["retained"], ["HOLD-A"])
        self.assertEqual(queried["released"], [])
        latest = self.call("switch-report", {}, "operator")
        self.assertEqual(latest["reference"], "SW-BATCH-1")

    def test_switch_releases_window_below_new_minimum_loss(self):
        self.hold()
        self.new_rules(name="FC-STRICT", minimum_loss=50, max_age_days=30,
                       permits_basic=True)
        report = self.switch(reference="SW-STRICT-1", contract="FC-STRICT")

        self.assertEqual(report["retained"], [])
        self.assertEqual(report["released"], ["HOLD-A"])
        self.assertIn("below this rehearsal contract", report["items"][0]["reason"])
        stored = self.call("commitment", {"reference": "HOLD-A"})
        self.assertEqual(stored["commitment"]["state"], "released")
        self.assertIn("SW-STRICT-1", stored["commitment"]["release_note"])
        with self.assertRaisesRegex(BusinessError, "Only a provisional hold"):
            self.call("confirm", {"reference": "HOLD-A", "acknowledgement": "SIGN-X"}, "admin")
        self.assertEqual(self.call("unconfirmed")["holds"], [])

    def test_batch_retains_south_and_releases_east_when_basic_conversion_ends(self):
        self.hold_on("HOLD-A", "WIN-SOUTH")
        self.hold_on("HOLD-E", "WIN-EAST")
        self.new_rules()  # spectral only, 21 days, loss 31, no basic conversion

        report = self.switch(reference="SW-MIX-1")
        self.assertEqual(report["retained"], ["HOLD-A"])
        self.assertEqual(report["released"], ["HOLD-E"])
        by_reference = {item["reference"]: item for item in report["items"]}
        self.assertEqual(by_reference["HOLD-E"]["reason"], "incompatible feature layout")
        self.assertEqual(by_reference["HOLD-A"]["decision"], "retained")

        self.call("confirm",
                  {"reference": "HOLD-A", "acknowledgement": "SIGN-A-NEW"}, "admin")
        with self.assertRaises(BusinessError):
            self.call("confirm",
                      {"reference": "HOLD-E", "acknowledgement": "SIGN-E-NEW"}, "admin")
        book = self.call("day-book", {"day": "2026-12-18"})
        states = {entry["reference"]: entry["state"] for entry in book["commitments"]}
        self.assertEqual(states["HOLD-A"], "confirmed")
        self.assertEqual(states["HOLD-E"], "released")

    def test_new_basic_rules_judge_the_old_binding_natively_and_retain_east(self):
        # Under FC-BASE the East basic reading only qualified via the three-unit
        # conversion haircut. A new basic contract judges it natively.
        self.hold_on("HOLD-E", "WIN-EAST")
        self.new_rules(name="FC-BASIC", layout="basic", max_age_days=30,
                       minimum_loss=30, permits_basic=False)
        report = self.switch(reference="SW-BASIC-1", contract="FC-BASIC")

        self.assertEqual(report["retained"], ["HOLD-E"])
        self.assertEqual(report["released"], [])
        active = self.call("active-contract")
        self.assertEqual(active["contract"]["layout"], "basic")
        self.assertEqual(active["bindings"], [
            {"room": "ROOM-EAST", "reading": "MIC-EAST", "bound_epoch": 2},
        ])
        signed = self.call("confirm",
                           {"reference": "HOLD-E", "acknowledgement": "SIGN-BASIC"}, "admin")
        self.assertEqual((signed["state"], signed["acknowledgement"]),
                         ("confirmed", "SIGN-BASIC"))

    def test_quota_follows_the_windows_returned_by_the_original_search(self):
        self.hold_on("HOLD-E", "WIN-EAST")
        # A looser new contract lets the old ROOM-OLD reading back in; its score
        # (South district, fresh-enough age under 180 days) outranks WIN-EAST.
        self.new_rules(name="FC-LOOSE", max_age_days=180, minimum_loss=10,
                       permits_basic=True)
        report = self.switch(reference="SW-QUOTA-1", contract="FC-LOOSE")

        self.assertEqual(report["retained"], [])
        self.assertEqual(report["released"], ["HOLD-E"])
        reason = report["items"][0]["reason"]
        self.assertIn("beyond the 2 windows returned", reason)
        receipt = self.call("search-receipt", {"result": report["items"][0]["result"]}, "viewer")
        self.assertEqual(
            [choice["opening"] for choice in receipt["recorded_choices"]],
            ["WIN-SOUTH", "WIN-OLD"],
        )

    def test_failed_switch_keeps_old_rules_for_search_and_confirmation(self):
        self.hold()
        self.new_rules()
        with self.assertRaisesRegex(BusinessError, "activation expectation"):
            self.switch(reference="SW-BAD-1", previous="FC-OLDER")

        active = self.call("active-contract")["contract"]
        self.assertEqual((active["name"], active["epoch"]), ("FC-BASE", 1))
        with self.assertRaisesRegex(BusinessError, "Contract switch not found"):
            self.call("switch-report", {}, "viewer")

        signed = self.call("confirm",
                           {"reference": "HOLD-A", "acknowledgement": "SIGN-OLD"}, "admin")
        self.assertEqual((signed["state"], signed["acknowledgement"]),
                         ("confirmed", "SIGN-OLD"))

        # A switch naming a non-draft contract is rejected and leaves no record.
        with self.assertRaisesRegex(BusinessError, "Only a draft"):
            self.switch(reference="SW-BAD-2", contract="FC-BASE")
        self.assertEqual(self.call("active-contract")["contract"]["name"], "FC-BASE")
        with self.assertRaisesRegex(BusinessError, "Contract switch not found"):
            self.call("switch-report", {"reference": "SW-BAD-2"}, "viewer")

    def test_confirm_before_switch_keeps_original_credential_and_skips_batch(self):
        self.hold()
        signed = self.call("confirm",
                           {"reference": "HOLD-A", "acknowledgement": "SIGN-FIRST"}, "admin")
        self.assertEqual(signed["state"], "confirmed")
        self.new_rules()

        report = self.switch(reference="SW-FIRST-1")
        self.assertEqual((report["retained"], report["released"], report["items"]),
                         ([], [], []))
        stored = self.call("commitment", {"reference": "HOLD-A"})
        self.assertEqual(stored["commitment"]["state"], "confirmed")
        self.assertEqual(stored["commitment"]["acknowledgement"], "SIGN-FIRST")
        self.assertEqual(stored["search_contract"], "FC-BASE")
        # The new rules are active; without migrated bindings new searches degrade.
        self.assertEqual(self.call("active-contract")["contract"]["name"], "FC-NEW")
        self.assertEqual(self.search()["choices"], [])

    def test_switch_reference_defaults_to_new_epoch_and_report_aliases_work(self):
        self.hold()
        self.new_rules()
        report = self.switch(reference=None)
        self.assertEqual(report["reference"], "SW-002")
        self.assertIsInstance(report["id"], int)
        by_id = self.call("switch-report", {"id": report["id"]}, "viewer")
        self.assertEqual(by_id["reference"], "SW-002")
        for command in ("switch-report", "switch-result", "switch-history",
                        "switch-status", "retention-report"):
            viewed = self.call(command, {"reference": "SW-002"}, "viewer")
            self.assertEqual(viewed["retained"], ["HOLD-A"], command)

    def test_alias_module_exposes_same_handlers(self):
        from domain import contract_switch, switch as switch_module
        self.assertIs(contract_switch.switch_version, switch_module.switch_version)
        self.assertIs(contract_switch.switch_contract, switch_module.switch_version)
        self.assertIs(contract_switch.report, switch_module.report)

    def test_operator_cannot_switch_but_can_read_report(self):
        self.hold()
        self.new_rules()
        report = self.switch()
        self.assertEqual(report["retained"], ["HOLD-A"])
        with self.assertRaisesRegex(BusinessError, "Role cannot"):
            self.call("switch-contract",
                      {"contract": "FC-NEW", "previous": "FC-BASE"}, "operator")
        self.assertEqual(self.call("switch-report", {}, "operator")["retained"], ["HOLD-A"])
        self.assertEqual(
            self.call("switch-report", {"reference": "SW-BATCH-1"}, "viewer")["retained"],
            ["HOLD-A"],
        )

    def test_switch_supports_idempotency_key(self):
        self.hold()
        self.new_rules()
        body = {"contract": "FC-NEW", "previous": "FC-BASE", "reference": "SW-IDEM-1"}
        first = self.call("switch-contract", body, "admin", key="switch-key-1")
        second = self.call("switch-contract", body, "admin", key="switch-key-1")
        self.assertEqual(first["reference"], second["reference"])
        self.assertEqual(
            len(self.call("switch-report", {"reference": "SW-IDEM-1"})["items"]), 1)

    def test_concurrent_confirm_and_switch_always_leave_one_consistent_outcome(self):
        for round_index in range(10):
            with TemporaryDirectory(prefix="switch-race-") as directory:
                db = Path(directory) / "race.sqlite3"
                with storage.transaction(db) as conn:
                    seed.seed(conn)
                dispatch.invoke("new-contract", {
                    "name": "FC-NEW", "layout": "spectral", "max_age_days": 21,
                    "minimum_loss": 31, "permits_basic": False}, "admin", db)
                ranked = dispatch.invoke("search", self.need(), "viewer", db)
                dispatch.invoke("hold", {
                    "reference": "HOLD-A", "opening": "WIN-SOUTH",
                    "result": ranked["result"], "group_name": "Race trio"}, "operator", db)
                sign = f"SIGN-RACE-{round_index:02d}"

                def confirm():
                    return dispatch.invoke("confirm", {
                        "reference": "HOLD-A", "acknowledgement": sign}, "admin", db)

                def switch():
                    return dispatch.invoke("switch-contract", {
                        "contract": "FC-NEW", "previous": "FC-BASE",
                        "reference": f"SW-RACE-{round_index:02d}"}, "admin", db)

                with ThreadPoolExecutor(max_workers=2) as executor:
                    confirm_future = executor.submit(confirm)
                    switch_future = executor.submit(switch)
                    confirmed = confirm_future.result()
                    report = switch_future.result()

                # Whichever transaction serialized first, both operations commit:
                # confirm-first preserves the credential and skips the order;
                # switch-first retains the order and the confirm re-checks it.
                self.assertEqual(confirmed["state"], "confirmed")
                self.assertEqual(confirmed["acknowledgement"], sign)
                stored = dispatch.invoke("commitment", {"reference": "HOLD-A"}, "viewer", db)
                self.assertEqual(stored["commitment"]["state"], "confirmed")
                if report["items"]:
                    self.assertEqual(report["retained"], ["HOLD-A"])
                    self.assertEqual(report["released"], [])
                    self.assertEqual(stored["search_contract"], "FC-NEW")
                else:
                    self.assertEqual(stored["search_contract"], "FC-BASE")
                queried = dispatch.invoke(
                    "switch-report", {"reference": report["reference"]}, "viewer", db)
                self.assertEqual(queried["reference"], report["reference"])
