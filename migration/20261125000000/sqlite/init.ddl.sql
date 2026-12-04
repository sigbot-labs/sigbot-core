CREATE TABLE ntf_in_app_read (
    env TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    producer_node_id INTEGER NOT NULL,
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    channel TEXT NOT NULL DEFAULT 'in_app' CHECK(channel='in_app'),
    recipient TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    read_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(env,tenant_id,producer_node_id,run_id,seq,channel,recipient,principal_id),
    FOREIGN KEY(env,tenant_id,producer_node_id,run_id,seq,channel,recipient)
        REFERENCES ntf_delivery(env,tenant_id,producer_node_id,run_id,seq,channel,recipient)
        ON DELETE CASCADE
);
