-- Single-use pairing grants for already authenticated devices. Codes are stored
-- only as SHA-256 digests; records are scoped to both owner and server instance.
CREATE TABLE IF NOT EXISTS langgraph.tubelight_device_pairings (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    instance_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    code_hash bytea NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    redeemed_at timestamptz,
    revoked_at timestamptz,
    device_id uuid,
    device_name text NOT NULL DEFAULT '',
    CONSTRAINT tubelight_pairing_expiry CHECK (expires_at > created_at),
    CONSTRAINT tubelight_pairing_device_after_redeem CHECK (
        (redeemed_at IS NULL AND device_id IS NULL) OR
        (redeemed_at IS NOT NULL AND device_id IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS tubelight_pairings_owner_idx
    ON langgraph.tubelight_device_pairings (instance_id, owner_id, created_at DESC);

-- The same private schema owner that manages checkpoints handles device grants.
REVOKE ALL ON langgraph.tubelight_device_pairings FROM PUBLIC;
DO $$
DECLARE runtime_role name;
BEGIN
    SELECT pg_get_userbyid(coalesce(
        (SELECT relowner FROM pg_class WHERE oid = to_regclass('langgraph.checkpoints')),
        nspowner
    )) INTO runtime_role FROM pg_namespace WHERE nspname = 'langgraph';
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON langgraph.tubelight_device_pairings TO %I', runtime_role);
END $$;
