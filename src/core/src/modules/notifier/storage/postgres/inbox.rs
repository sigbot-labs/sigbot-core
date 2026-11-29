//! Tenant-scoped in-app delivery view and per-principal read receipts.
use anyhow::Result;
use serde_json::Value;
use sigbot_types::notifier::inbox::InAppNotificationKey;
use sqlx::PgPool;
use uuid::Uuid;

pub struct InAppInboxPostgres {
    pool: PgPool,
}
impl InAppInboxPostgres {
    pub fn new(pool: PgPool) -> Self {
        Self { pool }
    }

    pub async fn recent(
        &self,
        tenant: Uuid,
        env: &str,
        viewer: &str,
        mode: sigbot_types::exchange::mode::ExecutionMode,
    ) -> Result<Vec<Value>> {
        Ok(sqlx::query_scalar("SELECT jsonb_build_object('run_id',d.run_id,'workflow_id',d.workflow_id,'producer_node_id',d.producer_node_id,'seq',d.seq,'channel',d.channel,'recipient',d.recipient,'title',COALESCE(d.payload->>'title',''),'body',COALESCE(d.payload->>'body',''),'kind',d.payload->>'kind','status',d.state,'event_time',COALESCE(d.delivered_at,d.updated_at),'read',r.principal_id IS NOT NULL) FROM ntf_delivery d LEFT JOIN ntf_in_app_read r ON (r.env,r.tenant_id,r.producer_node_id,r.run_id,r.seq,r.channel,r.recipient)=(d.env,d.tenant_id,d.producer_node_id,d.run_id,d.seq,d.channel,d.recipient) AND r.principal_id=$3 WHERE d.tenant_id=$1 AND d.env=$2 AND d.channel='in_app' AND EXISTS (SELECT 1 FROM wf_run w WHERE w.run_id=d.run_id AND w.env=d.env AND w.tenant_id=d.tenant_id AND (COALESCE(w.params->>'execution_mode','paper')=$4 OR ($4='paper' AND w.params->>'execution_mode'='backtest'))) ORDER BY d.updated_at DESC,d.seq DESC LIMIT 100")
            .bind(tenant).bind(env).bind(viewer).bind(mode.as_str()).fetch_all(&self.pool).await?)
    }

    pub async fn workflow(&self, tenant: Uuid, env: &str, key: &InAppNotificationKey) -> Result<Option<Uuid>> {
        Ok(sqlx::query_scalar("SELECT workflow_id FROM ntf_delivery WHERE tenant_id=$1 AND env=$2 AND run_id=$3 AND producer_node_id=$4 AND seq=$5 AND recipient=$6 AND channel='in_app'")
            .bind(tenant).bind(env).bind(key.run_id).bind(key.producer_node_id).bind(key.seq).bind(&key.recipient)
            .fetch_optional(&self.pool).await?)
    }

    pub async fn read(&self, tenant: Uuid, env: &str, viewer: &str, key: &InAppNotificationKey) -> Result<()> {
        sqlx::query("INSERT INTO ntf_in_app_read(env,tenant_id,producer_node_id,run_id,seq,channel,recipient,principal_id) VALUES($1,$2,$3,$4,$5,'in_app',$6,$7) ON CONFLICT(env,tenant_id,producer_node_id,run_id,seq,channel,recipient,principal_id) DO NOTHING")
            .bind(env).bind(tenant).bind(key.producer_node_id).bind(key.run_id).bind(key.seq).bind(&key.recipient).bind(viewer)
            .execute(&self.pool).await?;
        Ok(())
    }
}
