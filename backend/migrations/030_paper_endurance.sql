-- 换片复照：同批纸、同一灯光下逐档试照，确定最长合格曝光分钟数。
CREATE TABLE paper_endurance_orders(
    code text PRIMARY KEY,
    room text NOT NULL REFERENCES darkrooms(code),
    lamp_serial text NOT NULL REFERENCES red_filters(serial),
    paper_batch text NOT NULL REFERENCES paper_batches(batch),
    paper_pairs integer NOT NULL CHECK(paper_pairs > 0),
    minutes_gears numeric(6,2)[] NOT NULL,
    opened_by text NOT NULL REFERENCES users(username),
    status text NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'exhausted')),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE endurance_fog_predictions(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    "order" text NOT NULL REFERENCES paper_endurance_orders(code),
    blue numeric(9,4) NOT NULL CHECK(blue >= 0),
    green numeric(9,4) NOT NULL CHECK(green >= 0),
    red numeric(9,4) NOT NULL CHECK(red >= 0),
    minutes numeric(6,2) NOT NULL CHECK(minutes > 0),
    predicted_fog numeric(8,5) NOT NULL,
    training_rmse numeric(8,5) NOT NULL,
    passes boolean NOT NULL,
    sample_count integer NOT NULL,
    training_sha256 text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX endurance_fog_predictions_order ON endurance_fog_predictions("order", id);
CREATE TABLE endurance_pair_claims(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    "order" text NOT NULL REFERENCES paper_endurance_orders(code),
    pair_serial integer NOT NULL CHECK(pair_serial > 0),
    minutes numeric(6,2) NOT NULL CHECK(minutes > 0),
    shift text NOT NULL CHECK(shift IN ('day', 'night')),
    prediction bigint REFERENCES endurance_fog_predictions(id),
    status text NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'returned')),
    claimed_by text NOT NULL REFERENCES users(username),
    claimed_at timestamptz NOT NULL DEFAULT now(),
    returned_at timestamptz,
    UNIQUE("order", pair_serial)
);
CREATE INDEX endurance_pair_claims_order ON endurance_pair_claims("order", id);
CREATE TABLE endurance_gear_checks(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    "order" text NOT NULL REFERENCES paper_endurance_orders(code),
    claim bigint NOT NULL UNIQUE REFERENCES endurance_pair_claims(id),
    minutes numeric(6,2) NOT NULL CHECK(minutes > 0),
    prediction bigint REFERENCES endurance_fog_predictions(id),
    shift text NOT NULL CHECK(shift IN ('day', 'night')),
    pair_serial integer NOT NULL CHECK(pair_serial > 0),
    control_ref text NOT NULL UNIQUE,
    exposed_ref text NOT NULL UNIQUE,
    control_density numeric(7,4) NOT NULL CHECK(control_density >= 0),
    exposed_density numeric(7,4) NOT NULL CHECK(exposed_density >= 0),
    observed_fog numeric(8,5) NOT NULL,
    result text NOT NULL CHECK(result IN ('pass', 'fog')),
    accepted boolean NOT NULL DEFAULT true,
    retracted_by bigint REFERENCES endurance_gear_checks(id),
    inspected_by text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE("order", minutes),
    CHECK(control_ref <> exposed_ref),
    CHECK(retracted_by IS NULL OR accepted = false)
);
CREATE INDEX endurance_gear_checks_order ON endurance_gear_checks("order", minutes);
