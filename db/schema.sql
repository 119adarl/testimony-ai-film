-- schema.sql
--
-- This SQL file defines the relational database schema for the
-- testimony‑to‑film system. It uses PostgreSQL syntax. The schema
-- captures project metadata, versioned film specifications, scene
-- details, consent information, ethical flags, and regeneration
-- history. It is intended for archival‑grade storage and auditability.

-- Enable UUID extension for project identifiers
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Top‑level projects table. Each project corresponds to a single
-- testimony and may have many versions.
CREATE TABLE IF NOT EXISTS projects (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    archive_source TEXT NOT NULL,
    speaker_name TEXT NOT NULL,
    year_recorded INTEGER NOT NULL CHECK (year_recorded BETWEEN 1900 AND 2100),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
    current_version VARCHAR(50),
    -- additional metadata for archive mode
    collection_id TEXT,
    original_id TEXT,
    curator_name TEXT,
    institution_contact TEXT,
    is_non_commercial BOOLEAN DEFAULT FALSE
);

-- Table for each version of a film specification. Stores metadata
-- (mostly denormalised for flexibility) and the QA status.
CREATE TABLE IF NOT EXISTS film_spec_versions (
    id SERIAL PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    version VARCHAR(50) NOT NULL,
    style_profile_id TEXT,
    qa_status VARCHAR(32) NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
    metadata JSONB NOT NULL,
    UNIQUE (project_id, version)
);

-- Scenes table. Each record corresponds to a scene in a given
-- film specification version.
CREATE TABLE IF NOT EXISTS scenes (
    id SERIAL PRIMARY KEY,
    film_spec_version_id INTEGER NOT NULL REFERENCES film_spec_versions(id) ON DELETE CASCADE,
    scene_index INTEGER NOT NULL,
    narration TEXT NOT NULL,
    visual_prompt TEXT NOT NULL,
    tone TEXT NOT NULL,
    duration INTEGER NOT NULL CHECK (duration >= 1),
    confidence REAL NOT NULL CHECK (confidence BETWEEN 0.0 AND 1.0),
    image_uri TEXT NOT NULL,
    audio_uri TEXT NOT NULL,
    qa_status VARCHAR(16) NOT NULL,
    UNIQUE (film_spec_version_id, scene_index)
);

-- Consent records for each project. Some testimonies may include
-- multiple consent iterations; the latest is referenced in the
-- film_spec metadata.
CREATE TABLE IF NOT EXISTS consent_records (
    id SERIAL PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    rights_granted BOOLEAN NOT NULL,
    license TEXT,
    expiry DATE
);

-- Ethical flags associated with individual versions and scenes.
CREATE TABLE IF NOT EXISTS ethical_flags (
    id SERIAL PRIMARY KEY,
    film_spec_version_id INTEGER NOT NULL REFERENCES film_spec_versions(id) ON DELETE CASCADE,
    scene_index INTEGER NOT NULL,
    flag TEXT NOT NULL,
    severity VARCHAR(16) NOT NULL CHECK (severity IN ('minor', 'major'))
);

-- Regeneration history: logs each time a new version of a film
-- specification is produced.
CREATE TABLE IF NOT EXISTS regeneration_history (
    id SERIAL PRIMARY KEY,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    version VARCHAR(50) NOT NULL,
    reason TEXT NOT NULL,
    timestamp TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
    , diff JSONB -- JSON diff between versions
);

-- Indexes to improve lookup performance on commonly queried columns
CREATE INDEX IF NOT EXISTS idx_project_current_version ON projects(current_version);
CREATE INDEX IF NOT EXISTS idx_scenes_film_spec_version ON scenes(film_spec_version_id);
CREATE INDEX IF NOT EXISTS idx_flags_film_spec_version ON ethical_flags(film_spec_version_id);