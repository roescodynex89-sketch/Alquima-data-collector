-- Feature 04: raw market intelligence collection. Safe to re-run.

CREATE TABLE IF NOT EXISTS f04_market_snapshots (
    id              BIGSERIAL PRIMARY KEY,
    instrument      TEXT NOT NULL,
    ticker          TEXT NOT NULL,
    unit            TEXT,
    latest_value    NUMERIC,
    previous_close  NUMERIC,
    day_high        NUMERIC,
    day_low         NUMERIC,
    change_abs      NUMERIC,
    change_pct      NUMERIC,
    change_1d_abs   NUMERIC,
    change_1d_pct   NUMERIC,
    change_1w_abs   NUMERIC,
    change_1w_pct   NUMERIC,
    market_at       TIMESTAMPTZ,
    collected_at    TIMESTAMPTZ NOT NULL,
    source          TEXT NOT NULL,
    raw_data        JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (instrument, collected_at)
);
CREATE INDEX IF NOT EXISTS idx_f04_market_latest
    ON f04_market_snapshots (instrument, collected_at DESC);

CREATE TABLE IF NOT EXISTS f04_signal_observations (
    id              BIGSERIAL PRIMARY KEY,
    source          TEXT NOT NULL,
    signal          TEXT NOT NULL,
    instrument      TEXT NOT NULL DEFAULT '',
    value           NUMERIC,
    unit            TEXT,
    observation_at  TIMESTAMPTZ NOT NULL,
    collected_at    TIMESTAMPTZ NOT NULL,
    source_url      TEXT,
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (source, signal, instrument, observation_at)
);
CREATE INDEX IF NOT EXISTS idx_f04_signal_history
    ON f04_signal_observations (signal, observation_at DESC);

CREATE TABLE IF NOT EXISTS f04_content (
    id              BIGSERIAL PRIMARY KEY,
    source_type     TEXT NOT NULL CHECK (source_type IN ('NEWS', 'X')),
    content_key     TEXT NOT NULL,
    source          TEXT NOT NULL,
    title           TEXT NOT NULL,
    content         TEXT,
    url             TEXT,
    guid            TEXT,
    published_at    TIMESTAMPTZ,
    collected_at    TIMESTAMPTZ NOT NULL,
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (source_type, content_key)
);
CREATE INDEX IF NOT EXISTS idx_f04_content_published
    ON f04_content (published_at DESC);
CREATE INDEX IF NOT EXISTS idx_f04_content_type_published
    ON f04_content (source_type, published_at DESC);

CREATE TABLE IF NOT EXISTS f04_daily_summaries (
    id              BIGSERIAL PRIMARY KEY,
    summary_date    DATE NOT NULL UNIQUE,
    window_start    TIMESTAMPTZ NOT NULL,
    window_end      TIMESTAMPTZ NOT NULL,
    generated_at    TIMESTAMPTZ NOT NULL,
    provider        TEXT NOT NULL,
    model           TEXT NOT NULL,
    status          TEXT NOT NULL,
    summary         JSONB,
    source_post_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    error           TEXT
);
ALTER TABLE f04_daily_summaries
    ADD COLUMN IF NOT EXISTS source_post_ids JSONB NOT NULL DEFAULT '[]'::jsonb;
CREATE INDEX IF NOT EXISTS idx_f04_summary_generated
    ON f04_daily_summaries (generated_at DESC);
