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

mod runtime;

use crate::config::config::PostgresStorageProperties;
use crate::storage::postgres::PostgresRepository;
use crate::storage::IGenericRepository;
use anyhow::{Context, Error, Ok};
use async_trait::async_trait;
use sigbot_types::workflow::workflow::WorkflowInfo;
use sigbot_types::PageRequest;
use sigbot_types::PageResponse;
use sigbot_utils::types::GenericValue;
use std::collections::HashMap;
use uuid::Uuid;

pub struct WorkflowPostgresRepository {
    inner: PostgresRepository<WorkflowInfo>,
}

impl WorkflowPostgresRepository {
    pub async fn new(config: &PostgresStorageProperties) -> Result<Self, Error> {
        Ok(WorkflowPostgresRepository {
            inner: PostgresRepository::get_or_init(config).await?,
        })
    }
}

#[async_trait]
impl IGenericRepository<WorkflowInfo> for WorkflowPostgresRepository {
    async fn select(
        &self,
        workflow: WorkflowInfo,
        page: PageRequest,
    ) -> Result<(PageResponse, Vec<WorkflowInfo>), Error> {
        let tenant_id = workflow
            .tenant_id
            .ok_or_else(|| Error::msg("explicit workflow tenant scope required"))?;
        let id = workflow.base.id;
        let env = workflow.env;
        let name = workflow.name;
        let status = workflow.status.map(|value| value.as_str().to_owned());
        let predicate = "tenant_id=$1 AND ($2::uuid IS NULL OR id=$2) AND ($3::text IS NULL OR env=$3) AND ($4::text IS NULL OR name=$4) AND ($5::text IS NULL OR status=$5) AND del_flag=0";
        let count_sql = format!("SELECT count(*) FROM workflow_info WHERE {predicate}");
        let count = sqlx::query_scalar::<_, i64>(&count_sql)
            .bind(tenant_id)
            .bind(id)
            .bind(&env)
            .bind(&name)
            .bind(&status)
            .fetch_one(self.inner.get_pool())
            .await?;
        let select_sql =
            format!("SELECT * FROM workflow_info WHERE {predicate} ORDER BY updated_at LIMIT $6 OFFSET $7");
        let rows = sqlx::query_as::<_, WorkflowInfo>(&select_sql)
            .bind(tenant_id)
            .bind(id)
            .bind(env)
            .bind(name)
            .bind(status)
            .bind(page.get_limit() as i64)
            .bind(page.get_offset() as i64)
            .fetch_all(self.inner.get_pool())
            .await?;
        Ok((
            PageResponse::new(Some(count), Some(page.get_offset()), Some(page.get_limit())),
            rows,
        ))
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
        let flow = workflow.flow_info.as_ref().map(serde_json::to_value).transpose()?;
        let result = sqlx::query_scalar::<_, Uuid>(
            "INSERT INTO workflow_info (id, name, status, dag_config, properties, secrets, description, created_at, updated_at, created_by, updated_by, del_flag, tenant_id, env)
             VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)
             ON CONFLICT (id) DO UPDATE SET name = excluded.name, status = excluded.status,
             dag_config = excluded.dag_config, properties = excluded.properties, secrets = excluded.secrets,
             description = excluded.description, updated_at = excluded.updated_at, updated_by = excluded.updated_by
             WHERE workflow_info.del_flag = 0 AND workflow_info.tenant_id = excluded.tenant_id AND workflow_info.env = excluded.env RETURNING id")
            .bind(id).bind(&workflow.name).bind(workflow.status.as_ref().map(|value| value.as_str()))
            .bind(flow).bind(workflow.properties.as_ref().map(serde_json::to_value).transpose()?)
            .bind(workflow.secrets.as_ref().map(serde_json::to_value).transpose()?)
            .bind(&workflow.description).bind(workflow.base.created_at).bind(workflow.base.updated_at)
            .bind(&workflow.base.created_by).bind(&workflow.base.updated_by).bind(0_i16)
            .bind(workflow.tenant_id).bind(&workflow.env)
            .fetch_one(self.inner.get_pool()).await?;
        Ok(result)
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
        let flow = workflow.flow_info.as_ref().map(serde_json::to_value).transpose()?;
        let rows = sqlx::query(
            "UPDATE workflow_info SET name = $1, status = $2, dag_config = $3,
             properties = $4, secrets = $5, description = $6, updated_at = $7, updated_by = $8, del_flag = $9
             WHERE id = $10 AND tenant_id = $11 AND env = $12 AND del_flag = 0 AND (status = $2 OR $2 NOT IN ('STOPPED','SUCCESS','FAILED'))",
        )
        .bind(&workflow.name)
        .bind(workflow.status.as_ref().map(|value| value.as_str()))
        .bind(flow)
        .bind(workflow.properties.as_ref().map(serde_json::to_value).transpose()?)
        .bind(workflow.secrets.as_ref().map(serde_json::to_value).transpose()?)
        .bind(&workflow.description)
        .bind(workflow.base.updated_at)
        .bind(&workflow.base.updated_by)
        .bind(i16::from(deleted))
        .bind(id)
        .bind(workflow.tenant_id)
        .bind(&workflow.env)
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
