//! An authenticated viewer can acknowledge only deliveries in an allowed workflow.
use crate::config::config::StorageProvider;
use crate::context::{
    identity::{RequestIdentity, ScopeQuery},
    state::SigbotState,
};
use crate::modules::notifier::storage::{postgres::inbox::InAppInboxPostgres, sqlite::inbox::InAppInboxSQLite};
use anyhow::Result;
use serde_json::Value;
use sigbot_types::notifier::inbox::InAppNotificationKey;

pub enum InboxReadOutcome {
    Read,
    Missing,
    Forbidden,
}

pub struct InAppInboxHandler;
impl InAppInboxHandler {
    pub async fn recent(
        state: &SigbotState,
        identity: &RequestIdentity,
        scope: &ScopeQuery,
        mode: sigbot_types::exchange::mode::ExecutionMode,
    ) -> Result<Vec<Value>> {
        let tenant = scope.authorize(identity, "notifier")?;
        let mut rows = match state.config.storage.provider {
            StorageProvider::Postgres => {
                InAppInboxPostgres::new(state.postgres_pool().await?)
                    .recent(tenant, &scope.env, identity.principal_id(), mode)
                    .await?
            }
            StorageProvider::SQLite => {
                InAppInboxSQLite::new(state.sqlite_pool().await?)
                    .recent(tenant, &scope.env, identity.principal_id(), mode)
                    .await?
            }
        };
        rows.retain(|row| {
            row["workflow_id"]
                .as_str()
                .and_then(|id| id.parse().ok())
                .is_some_and(|workflow| identity.require_workflow(&scope.env, Some(workflow)).is_ok())
        });
        Ok(rows)
    }

    pub async fn read(
        state: &SigbotState,
        identity: &RequestIdentity,
        scope: &ScopeQuery,
        key: &InAppNotificationKey,
    ) -> Result<InboxReadOutcome> {
        key.validate()?;
        let tenant = scope.authorize(identity, "notifier")?;
        let workflow = match state.config.storage.provider {
            StorageProvider::Postgres => {
                InAppInboxPostgres::new(state.postgres_pool().await?)
                    .workflow(tenant, &scope.env, key)
                    .await?
            }
            StorageProvider::SQLite => {
                InAppInboxSQLite::new(state.sqlite_pool().await?)
                    .workflow(tenant, &scope.env, key)
                    .await?
            }
        };
        let Some(workflow) = workflow else {
            return Ok(InboxReadOutcome::Missing);
        };
        if identity.require_workflow(&scope.env, Some(workflow)).is_err() {
            return Ok(InboxReadOutcome::Forbidden);
        }
        match state.config.storage.provider {
            StorageProvider::Postgres => {
                InAppInboxPostgres::new(state.postgres_pool().await?)
                    .read(tenant, &scope.env, identity.principal_id(), key)
                    .await?
            }
            StorageProvider::SQLite => {
                InAppInboxSQLite::new(state.sqlite_pool().await?)
                    .read(tenant, &scope.env, identity.principal_id(), key)
                    .await?
            }
        };
        Ok(InboxReadOutcome::Read)
    }
}
