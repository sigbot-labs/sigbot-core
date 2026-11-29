use anyhow::Result;
use serde_json::Value;
use sigbot_types::notifier::inbox::InAppNotificationKey;
use sqlx::SqlitePool;
use uuid::Uuid;

pub struct InAppInboxSQLite {
    pool: SqlitePool,
}
impl InAppInboxSQLite {
    pub fn new(pool: SqlitePool) -> Self {
        Self { pool }
    }

    pub async fn recent(
        &self,
        tenant: Uuid,
        env: &str,
        viewer: &str,
        mode: sigbot_types::exchange::mode::ExecutionMode,
    ) -> Result<Vec<Value>> {
        let rows: Vec<String> = sqlx::query_scalar("SELECT json_object('run_id',d.run_id,'workflow_id',d.workflow_id,'producer_node_id',d.producer_node_id,'seq',d.seq,'channel',d.channel,'recipient',d.recipient,'title',COALESCE(json_extract(d.payload,'$.title'),''),'body',COALESCE(json_extract(d.payload,'$.body'),''),'kind',json_extract(d.payload,'$.kind'),'status',d.state,'event_time',COALESCE(d.delivered_at,d.updated_at),'read',json(CASE WHEN r.principal_id IS NOT NULL THEN 'true' ELSE 'false' END)) FROM ntf_delivery d LEFT JOIN ntf_in_app_read r ON r.env=d.env AND r.tenant_id=d.tenant_id AND r.producer_node_id=d.producer_node_id AND r.run_id=d.run_id AND r.seq=d.seq AND r.channel=d.channel AND r.recipient=d.recipient AND r.principal_id=?3 WHERE d.tenant_id=?1 AND d.env=?2 AND d.channel='in_app' AND EXISTS (SELECT 1 FROM wf_run w WHERE w.run_id=d.run_id AND w.env=d.env AND w.tenant_id=d.tenant_id AND (COALESCE(json_extract(w.params,'$.execution_mode'),'paper')=?4 OR (?4='paper' AND json_extract(w.params,'$.execution_mode')='backtest'))) ORDER BY d.updated_at DESC,d.seq DESC LIMIT 100")
            .bind(tenant.to_string()).bind(env).bind(viewer).bind(mode.as_str()).fetch_all(&self.pool).await?;
        rows.into_iter()
            .map(|row| serde_json::from_str(&row).map_err(Into::into))
            .collect()
    }

    pub async fn workflow(&self, tenant: Uuid, env: &str, key: &InAppNotificationKey) -> Result<Option<Uuid>> {
        let found: Option<String> = sqlx::query_scalar("SELECT workflow_id FROM ntf_delivery WHERE tenant_id=?1 AND env=?2 AND run_id=?3 AND producer_node_id=?4 AND seq=?5 AND recipient=?6 AND channel='in_app'")
            .bind(tenant.to_string()).bind(env).bind(key.run_id.to_string()).bind(key.producer_node_id).bind(key.seq).bind(&key.recipient)
            .fetch_optional(&self.pool).await?;
        found.map(|id| id.parse().map_err(Into::into)).transpose()
    }

    pub async fn read(&self, tenant: Uuid, env: &str, viewer: &str, key: &InAppNotificationKey) -> Result<()> {
        sqlx::query("INSERT INTO ntf_in_app_read(env,tenant_id,producer_node_id,run_id,seq,channel,recipient,principal_id) VALUES(?1,?2,?3,?4,?5,'in_app',?6,?7) ON CONFLICT(env,tenant_id,producer_node_id,run_id,seq,channel,recipient,principal_id) DO NOTHING")
            .bind(env).bind(tenant.to_string()).bind(key.producer_node_id).bind(key.run_id.to_string()).bind(key.seq).bind(&key.recipient).bind(viewer)
            .execute(&self.pool).await?;
        Ok(())
    }
}
