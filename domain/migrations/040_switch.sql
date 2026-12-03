-- Atomic acoustic-contract switches with the per-order retention batch.
-- One row per committed 换版; its items record which provisional holds were
-- continued (retained) or released by the re-ranking under the new rules.
CREATE TABLE contract_switches (
    reference TEXT PRIMARY KEY,
    old_contract TEXT NOT NULL REFERENCES feature_contracts(name),
    old_epoch INTEGER NOT NULL,
    new_contract TEXT NOT NULL REFERENCES feature_contracts(name),
    new_epoch INTEGER NOT NULL,
    actor_role TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE contract_switch_items (
    id INTEGER PRIMARY KEY,
    switch_reference TEXT NOT NULL REFERENCES contract_switches(reference),
    commitment TEXT NOT NULL REFERENCES commitments(reference),
    opening TEXT NOT NULL REFERENCES openings(code),
    decision TEXT NOT NULL CHECK(decision IN ('retained', 'released')),
    reason TEXT,
    result INTEGER REFERENCES availability_results(id),
    position INTEGER NOT NULL DEFAULT 0,
    UNIQUE(switch_reference, commitment)
);
CREATE INDEX contract_switch_items_switch ON contract_switch_items(switch_reference);
