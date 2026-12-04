//! Workflow runtime observations and transactional control, separate from generic CRUD.
use super::WorkflowPostgresRepository;
use anyhow::{ensure, Context, Error};
use serde_json::{json, Value};
use sqlx::{PgPool, Row};
use uuid::Uuid;

impl WorkflowPostgresRepository {
    pub async fn overview(
        pool: &PgPool,
        tenant: Uuid,
        env: &str,
        mode: Option<sigbot_types::exchange::mode::ExecutionMode>,
    ) -> Result<Value, Error> {
        let mode = mode.map(|value| value.as_str());
        let predicate="tenant_id=$1 AND env=$2 AND del_flag=0 AND ($3::text IS NULL OR COALESCE(properties->>'mode','paper')=$3 OR ($3='paper' AND properties->>'mode'='backtest'))";
        let total: i64 = sqlx::query_scalar(&format!("SELECT count(*) FROM workflow_info WHERE {predicate}"))
            .bind(tenant)
            .bind(env)
            .bind(mode)
            .fetch_one(pool)
            .await?;
        let active: i64 = sqlx::query_scalar(&format!(
            "SELECT count(*) FROM workflow_info WHERE {predicate} AND status='RUNNING'"
        ))
        .bind(tenant)
        .bind(env)
        .bind(mode)
        .fetch_one(pool)
        .await?;
        let executions:i64=sqlx::query_scalar("SELECT count(*) FROM ord_execution e JOIN ledger_info w ON w.id=e.wallet_id WHERE w.tenant_id=$1 AND w.env=$2 AND ($3::text IS NULL OR w.mode=$3 OR ($3='paper' AND w.mode='backtest'))")
            .bind(tenant).bind(env).bind(mode).fetch_one(pool).await?;
        let runs:Vec<Value>=sqlx::query_scalar("SELECT jsonb_build_object('run_id',r.run_id,'workflow_id',r.workflow_id::text,'workflow_name',w.name,'status',r.state,'event_time',r.started_at,'attempt_no',r.attempt_no) FROM wf_run r JOIN workflow_info w ON w.id=r.workflow_id WHERE r.tenant_id=$1 AND r.env=$2 AND w.tenant_id=$1 AND w.env=$2 AND ($3::text IS NULL OR COALESCE(r.params->>'execution_mode','paper')=$3 OR ($3='paper' AND r.params->>'execution_mode'='backtest')) ORDER BY r.started_at DESC LIMIT 20")
            .bind(tenant).bind(env).bind(mode).fetch_all(pool).await?;
        Ok(
            json!({"workflows_total":total,"active_workflows":active,"executions_count":executions,"equity":null,"realized_pnl":null,"equity_series":[],"recent_runs":runs,"updated_at":chrono::Utc::now()}),
        )
    }

    pub async fn events(pool: &PgPool, tenant: Uuid, env: &str, workflow_id: Uuid) -> Result<Vec<Value>, Error> {
        Ok(sqlx::query_scalar("SELECT jsonb_build_object('run_id',run_id,'workflow_id',$3::text,'status',state,'event_time',received_at,'seq',seq,'attempt_no',attempt_no,'node_id',node_id,'trace_id',NULLIF(split_part(payload->>'traceparent','-',2),''),'span_id',NULLIF(split_part(payload->>'traceparent','-',3),''),'parent_span_id',payload->'payload'->>'parent_span_id','message',topic) FROM msg_inbox WHERE tenant_id=$1 AND env=$2 AND payload->>'workflow_id'=$3::text ORDER BY received_at DESC,node_id,seq DESC LIMIT 200")
            .bind(tenant).bind(env).bind(workflow_id.to_string()).fetch_all(pool).await?)
    }

    pub async fn request_run(
        pool: &PgPool,
        tenant: Uuid,
        env: &str,
        workflow_id: Uuid,
        actor: &str,
        start: bool,
        requested_mode: Option<sigbot_types::exchange::mode::ExecutionMode>,
    ) -> Result<Uuid, Error> {
        let mut transaction = pool.begin().await?;
        let row = sqlx::query("SELECT status,dag_config,properties FROM workflow_info WHERE id=$1 AND tenant_id=$2 AND env=$3 AND del_flag=0 FOR UPDATE")
            .bind(workflow_id).bind(tenant).bind(env).fetch_optional(&mut *transaction).await?.context("workflow not found")?;
        let status: String = row.get("status");
        let active: Option<(Uuid, Value)> = sqlx::query_as("SELECT run_id,params FROM wf_run WHERE workflow_id=$1 AND tenant_id=$2 AND env=$3 AND state IN ('queued','running') ORDER BY started_at DESC LIMIT 1")
            .bind(workflow_id).bind(tenant).bind(env).fetch_optional(&mut *transaction).await?;
        if start {
            if let Some(requested) = requested_mode {
                use sigbot_types::exchange::mode::ExecutionMode;
                let actual: ExecutionMode = if let Some((_, params)) = &active {
                    serde_json::from_value(
                        params
                            .get("execution_mode")
                            .cloned()
                            .context("active Run has no frozen execution mode")?,
                    )?
                } else {
                    let definition = serde_json::from_value(row.get::<Value, _>("dag_config"))?;
                    let properties: Option<Value> = row.get("properties");
                    sigbot_types::workflow::deployment::WorkflowDeployment::execution_mode(
                        &definition,
                        properties.as_ref().and_then(|value| value.get("mode")),
                    )?
                };
                ensure!(
                    actual == requested || (requested == ExecutionMode::Paper && actual == ExecutionMode::Backtest),
                    "workspace and Workflow execution modes differ"
                );
            }
        }
        if start && matches!(status.as_str(), "PENDING" | "STARTING" | "RUNNING") {
            let run = active.as_ref().context("active workflow has no run")?.0;
            transaction.commit().await?;
            return Ok(run);
        }
        let run_id = if start {
            ensure!(
                matches!(status.as_str(), "STOPPED" | "SUCCESS" | "FAILED") && active.is_none(),
                "workflow cannot start in current state"
            );
            let flow: Value = row.get("dag_config");
            let definition = serde_json::from_value(flow.clone())?;
            sigbot_types::workflow::deployment::WorkflowDeployment::validate(&definition, true)?;
            let properties: Option<Value> = row.get("properties");
            let mode = sigbot_types::workflow::deployment::WorkflowDeployment::execution_mode(
                &definition,
                properties.as_ref().and_then(|value| value.get("mode")),
            )?;
            ensure!(
                flow.get("nodes")
                    .and_then(Value::as_array)
                    .is_some_and(|nodes| !nodes.is_empty()),
                "workflow has no nodes"
            );
            let run = Uuid::now_v7();
            sqlx::query("INSERT INTO wf_run(run_id,workflow_id,env,tenant_id,state,params) VALUES($1,$2,$3,$4,'queued',$5)")
                .bind(run).bind(workflow_id).bind(env).bind(tenant)
                .bind(json!({"dag_config":flow,"execution_mode":mode,"traceparent":common_telemetry::tracing_context::MessageTrace::child("workflow.start", "").traceparent(),"properties":properties})).execute(&mut *transaction).await?;
            run
        } else {
            ensure!(
                matches!(status.as_str(), "PENDING" | "STARTING" | "RUNNING" | "STOPPING"),
                "workflow is not active"
            );
            active.as_ref().context("active workflow has no run")?.0
        };
        sqlx::query(
            "UPDATE workflow_info SET status=$4,updated_by=$5,updated_at=now() WHERE id=$1 AND tenant_id=$2 AND env=$3",
        )
        .bind(workflow_id)
        .bind(tenant)
        .bind(env)
        .bind(if start { "PENDING" } else { "STOPPING" })
        .bind(actor)
        .execute(&mut *transaction)
        .await?;
        transaction.commit().await?;
        Ok(run_id)
    }
}
