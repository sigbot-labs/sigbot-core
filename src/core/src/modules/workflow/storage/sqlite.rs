// SPDX-License-Identifier: GNU GENERAL PUBLIC LICENSE Version 3
//
// Copyright (c) 2027 James Wong. This file is part of James Wong.
// is free software: you can redistribute it and/or modify it under
// the terms of the GNU General Public License as published by the
// Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// James Wong is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with James Wong.  If not, see <https://www.gnu.org/licenses/>.
//
// IMPORTANT: Any software that fully or partially contains or uses materials
// covered by this license must also be released under the GNU GPL license.
// This includes modifications and derived works.

use crate::config::config::SqliteStorageProperties;
use crate::dynamic_sqlite_query;
use crate::storage::sqlite::SQLiteRepository;
use crate::storage::IGenericRepository;
use anyhow::Error;
use anyhow::Ok;
use async_trait::async_trait;
use sigbot_types::workflow::workflow::WorkflowInfo;
use sigbot_types::PageRequest;
use sigbot_types::PageResponse;
use sigbot_utils::types::GenericValue;
use std::collections::HashMap;
use uuid::Uuid;

pub struct WorkflowSQLiteRepository {
    inner: SQLiteRepository<WorkflowInfo>,
}

impl WorkflowSQLiteRepository {
    pub async fn overview(
        pool: &sqlx::SqlitePool,
        tenant: Uuid,
        env: &str,
        mode: Option<sigbot_types::exchange::mode::ExecutionMode>,
    ) -> Result<serde_json::Value, Error> {
        let tenant = tenant.to_string();
        let mode = mode.map(|value| value.as_str());
        let predicate="tenant_id=?1 AND env=?2 AND del_flag=0 AND (?3 IS NULL OR COALESCE(json_extract(properties,'$.mode'),'paper')=?3 OR (?3='paper' AND json_extract(properties,'$.mode')='backtest'))";
        let total: i64 = sqlx::query_scalar(&format!("SELECT count(*) FROM workflow_info WHERE {predicate}"))
            .bind(&tenant)
            .bind(env)
            .bind(mode)
            .fetch_one(pool)
            .await?;
        let active: i64 = sqlx::query_scalar(&format!(
            "SELECT count(*) FROM workflow_info WHERE {predicate} AND status='RUNNING'"
        ))
        .bind(&tenant)
        .bind(env)
        .bind(mode)
        .fetch_one(pool)
        .await?;
        let executions:i64=sqlx::query_scalar("SELECT count(*) FROM ord_execution e JOIN ledger_info w ON w.id=e.wallet_id WHERE w.tenant_id=?1 AND w.env=?2 AND (?3 IS NULL OR w.mode=?3 OR (?3='paper' AND w.mode='backtest'))")
            .bind(&tenant).bind(env).bind(mode).fetch_one(pool).await?;
        let rows:Vec<String>=sqlx::query_scalar("SELECT json_object('run_id',r.run_id,'workflow_id',r.workflow_id,'workflow_name',w.name,'status',r.state,'event_time',r.started_at,'attempt_no',r.attempt_no) FROM wf_run r JOIN workflow_info w ON w.id=r.workflow_id WHERE r.tenant_id=?1 AND r.env=?2 AND w.tenant_id=?1 AND w.env=?2 AND (?3 IS NULL OR COALESCE(json_extract(r.params,'$.execution_mode'),'paper')=?3 OR (?3='paper' AND json_extract(r.params,'$.execution_mode')='backtest')) ORDER BY r.started_at DESC LIMIT 20")
            .bind(&tenant).bind(env).bind(mode).fetch_all(pool).await?;
        let runs = rows
            .into_iter()
            .map(|row| serde_json::from_str::<serde_json::Value>(&row))
            .collect::<Result<Vec<_>, _>>()?;
        Ok(
            serde_json::json!({"workflows_total":total,"active_workflows":active,"executions_count":executions,"equity":null,"realized_pnl":null,"equity_series":[],"recent_runs":runs,"updated_at":chrono::Utc::now()}),
        )
    }

    pub async fn events(
        pool: &sqlx::SqlitePool,
        tenant: Uuid,
        env: &str,
        workflow_id: Uuid,
    ) -> Result<Vec<serde_json::Value>, Error> {
        let rows: Vec<String> = sqlx::query_scalar("SELECT json_object('run_id',run_id,'workflow_id',?3,'status',state,'event_time',received_at,'seq',seq,'attempt_no',attempt_no,'node_id',node_id,'trace_id',NULLIF(substr(json_extract(payload,'$.traceparent'),4,32),''),'span_id',NULLIF(substr(json_extract(payload,'$.traceparent'),37,16),''),'parent_span_id',json_extract(payload,'$.payload.parent_span_id'),'message',topic) FROM msg_inbox WHERE tenant_id=?1 AND env=?2 AND json_extract(payload,'$.workflow_id')=?3 ORDER BY received_at DESC,node_id,seq DESC LIMIT 200")
            .bind(tenant.to_string()).bind(env).bind(workflow_id.to_string()).fetch_all(pool).await?;
        rows.into_iter()
            .map(|row| serde_json::from_str(&row).map_err(Into::into))
            .collect()
    }

    pub async fn new(config: &SqliteStorageProperties) -> Result<Self, Error> {
        Ok(WorkflowSQLiteRepository {
            inner: SQLiteRepository::get_or_init(config).await?,
        })
    }
}

#[async_trait]
impl IGenericRepository<WorkflowInfo> for WorkflowSQLiteRepository {
    async fn select(
        &self,
        workflow: WorkflowInfo,
        page: PageRequest,
    ) -> Result<(PageResponse, Vec<WorkflowInfo>), Error> {
        anyhow::ensure!(workflow.tenant_id.is_some(), "explicit workflow tenant scope required");
        let result = dynamic_sqlite_query!(
            workflow,
            "workflow_info",
            self.inner.get_pool(),
            "updated_at",
            page,
            WorkflowInfo
        )?;

        Ok((result.0, result.1))
    }

    async fn select_by(&self, _id: Uuid) -> Result<WorkflowInfo, Error> {
        Err(Error::msg("use select with explicit workflow tenant scope"))
    }

    async fn upsert(&self, mut workflow: WorkflowInfo) -> Result<Uuid, Error> {
        anyhow::ensure!(
            workflow.tenant_id.is_some() && workflow.env.as_deref().is_some_and(|value| !value.is_empty()),
            "bound workflow tenant and environment required"
        );
        let supplied_id = workflow.base.id;
        let actor = workflow.base.created_by.clone();
        if supplied_id.is_none() {
            workflow.base.pre_insert(actor).await;
        }
        let id = workflow.base.id.ok_or_else(|| Error::msg("workflow id required"))?;
        let flow = workflow.flow_info.as_ref().map(serde_json::to_string).transpose()?;
        let result = sqlx::query_scalar::<_, String>(
            "INSERT INTO workflow_info (id, name, status, dag_config, properties, secrets, description, created_at, updated_at, created_by, updated_by, del_flag, tenant_id, env)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
             ON CONFLICT (id) DO UPDATE SET name = excluded.name, status = excluded.status,
             dag_config = excluded.dag_config, properties = excluded.properties, secrets = excluded.secrets,
             description = excluded.description, updated_at = excluded.updated_at, updated_by = excluded.updated_by
             WHERE workflow_info.del_flag = 0 AND workflow_info.tenant_id = excluded.tenant_id AND workflow_info.env = excluded.env RETURNING id")
            .bind(id.to_string()).bind(&workflow.name).bind(workflow.status.as_ref().map(|value| value.as_str()))
            .bind(flow).bind(workflow.properties.as_ref().map(serde_json::to_string).transpose()?)
            .bind(workflow.secrets.as_ref().map(serde_json::to_string).transpose()?)
            .bind(&workflow.description).bind(workflow.base.created_at).bind(workflow.base.updated_at)
            .bind(&workflow.base.created_by).bind(&workflow.base.updated_by).bind(0_i16)
            .bind(workflow.tenant_id.map(|value| value.to_string())).bind(&workflow.env)
            .fetch_one(self.inner.get_pool()).await?;
        Ok(Uuid::parse_str(&result)?)
    }

    async fn update(&self, mut workflow: WorkflowInfo) -> Result<Uuid, Error> {
        let id = workflow.base.id.ok_or_else(|| Error::msg("workflow id required"))?;
        anyhow::ensure!(
            workflow.tenant_id.is_some() && workflow.env.is_some(),
            "explicit workflow scope required"
        );
        let deleted = workflow.base.del_flag.unwrap_or(0);
        let actor = workflow.base.updated_by.clone();
        workflow.base.pre_update(actor).await;
        let flow = workflow.flow_info.as_ref().map(serde_json::to_string).transpose()?;
        let rows = sqlx::query(
            "UPDATE workflow_info SET name = ?, status = ?, dag_config = ?,
             properties = ?, secrets = ?, description = ?, updated_at = ?, updated_by = ?, del_flag = ?
             WHERE id = ? AND tenant_id = ? AND env = ? AND del_flag = 0 AND (status = ? OR ? NOT IN ('STOPPED','SUCCESS','FAILED'))",
        )
        .bind(&workflow.name)
        .bind(workflow.status.as_ref().map(|value| value.as_str()))
        .bind(flow)
        .bind(workflow.properties.as_ref().map(serde_json::to_string).transpose()?)
        .bind(workflow.secrets.as_ref().map(serde_json::to_string).transpose()?)
        .bind(&workflow.description)
        .bind(workflow.base.updated_at)
        .bind(&workflow.base.updated_by)
        .bind(i16::from(deleted))
        .bind(id.to_string())
        .bind(workflow.tenant_id.map(|value| value.to_string()))
        .bind(&workflow.env)
        .bind(workflow.status.as_ref().map(|status|status.as_str()))
        .bind(workflow.status.as_ref().map(|status|status.as_str()))
        .execute(self.inner.get_pool())
        .await?
        .rows_affected();
        anyhow::ensure!(rows == 1, "workflow missing or deleted");
        Ok(id)
    }

    async fn delete_all(&self) -> Result<u64, Error> {
        Err(Error::msg("unscoped workflow deletion is disabled"))
    }

    async fn delete_by_id(&self, _id: Uuid) -> Result<u64, Error> {
        Err(Error::msg("use a scoped workflow update to mark deletion"))
    }

    async fn select_by_sql(
        &self,
        _sql_template: &str,
        _params: &HashMap<String, GenericValue>,
    ) -> Result<Vec<WorkflowInfo>, Error> {
        Err(Error::msg("unscoped workflow SQL is disabled"))
    }
}
