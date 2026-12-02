CREATE TABLE calibration_followups (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    medium text NOT NULL CHECK (medium IN ('clear-film','neutral-bed')),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','completed')),
    panels integer NOT NULL CHECK (panels BETWEEN 1 AND 20),
    panel_prefix text NOT NULL,
    required_bead_codes text[] NOT NULL
        CHECK (array_length(required_bead_codes, 1) BETWEEN 1 AND 20),
    reading_count integer NOT NULL DEFAULT 0 CHECK (reading_count BETWEEN 0 AND 20),
    bench_slot smallint NOT NULL DEFAULT 1 CHECK (bench_slot = 1),
    selection_evidence jsonb NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(selection_evidence) = 'array'),
    created_by bigint NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    CHECK((status='completed' AND completed_at IS NOT NULL)
        OR (status='open' AND completed_at IS NULL))
);
CREATE INDEX calibration_followups_open ON calibration_followups(medium, status, id);
CREATE UNIQUE INDEX one_open_calibration_followup
    ON calibration_followups(bench_slot) WHERE status='open';
CREATE TABLE calibration_readings (
    followup_id bigint NOT NULL REFERENCES calibration_followups(id),
    bead_code text NOT NULL REFERENCES bead_inventory(code),
    cured_r smallint NOT NULL CHECK (cured_r BETWEEN 0 AND 255),
    cured_g smallint NOT NULL CHECK (cured_g BETWEEN 0 AND 255),
    cured_b smallint NOT NULL CHECK (cured_b BETWEEN 0 AND 255),
    PRIMARY KEY (followup_id, bead_code)
);
CREATE INDEX calibration_readings_bead ON calibration_readings(bead_code);
ALTER TABLE adhesive_samples ADD COLUMN followup_id bigint REFERENCES calibration_followups(id);
CREATE INDEX adhesive_samples_followup ON adhesive_samples(followup_id);
