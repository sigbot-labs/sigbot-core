//! Tenant middleware topology and component configuration binding.
use crate::worker::plan::WorkerPlan;
use anyhow::Context;
use anyhow::Result;
use serde_json::json;
use sigbot_types::controller::{MiddlewareDeployment, WorkerConfiguration, WorkerInfo, WorkerProvider};

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum MiddlewareKind {
    Postgres,
    Redis,
    Pgvector,
    Timescaledb,
    Emqx,
}

impl MiddlewareKind {
    pub const ALL: [Self; 5] = [
        Self::Postgres,
        Self::Redis,
        Self::Pgvector,
        Self::Timescaledb,
        Self::Emqx,
    ];

    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Postgres => "postgres",
            Self::Redis => "redis",
            Self::Pgvector => "pgvector",
            Self::Timescaledb => "timescaledb",
            Self::Emqx => "emqx",
        }
    }

    pub const fn password_key(self) -> Option<&'static str> {
        match self {
            Self::Postgres => Some("SIGBOT__STORAGE__POSTGRES__PASSWORD"),
            Self::Timescaledb => Some("SIGBOT__SECRETS__VALUES__TIMESCALEDB_PASSWORD"),
            Self::Pgvector => Some("SIGBOT__LLM__VECDB__PG_VECTOR__PASSWORD"),
            _ => None,
        }
    }

    pub fn initialization_command(self) -> Vec<String> {
        let mut command = vec![
            "/usr/local/bin/sigbot".into(),
            "migrate".into(),
            "--config".into(),
            "/app/config/sigbot.yaml".into(),
        ];
        let extension = match self {
            Self::Timescaledb => Some("timescaledb"),
            Self::Pgvector => Some("vector"),
            _ => None,
        };
        if let Some(extension) = extension {
            command.extend(["--extension".into(), extension.into()]);
        }
        command
    }

    pub const fn replicas(self) -> usize {
        if matches!(self, Self::Redis) {
            6
        } else {
            1
        }
    }

    pub const fn port(self) -> u16 {
        match self {
            Self::Redis => 6379,
            Self::Postgres | Self::Pgvector | Self::Timescaledb => 5432,
            Self::Emqx => 1883,
        }
    }
}

pub struct MiddlewareTopology<'a> {
    target: &'a WorkerInfo,
}

impl<'a> MiddlewareTopology<'a> {
    pub const fn new(target: &'a WorkerInfo) -> Self {
        Self { target }
    }

    pub fn deployment(&self, kind: MiddlewareKind) -> Option<&'a MiddlewareDeployment> {
        match kind {
            MiddlewareKind::Postgres => self.target.middleware.postgres.as_ref(),
            MiddlewareKind::Redis => self.target.middleware.redis.as_ref(),
            MiddlewareKind::Pgvector => self.target.middleware.pgvector.as_ref(),
            MiddlewareKind::Timescaledb => self.target.middleware.timescaledb.as_ref(),
            MiddlewareKind::Emqx => self.target.middleware.emqx.as_ref(),
        }
    }

    pub fn name(&self, kind: MiddlewareKind) -> String {
        let identity = self.target.id.simple().to_string();
        format!("sigbot-{}-{}", &identity[..12], kind.as_str())
    }

    pub fn host(&self, kind: MiddlewareKind) -> String {
        let name = self.name(kind);
        if kind == MiddlewareKind::Redis && self.target.provider == WorkerProvider::Docker {
            format!("{name}-0")
        } else {
            name
        }
    }

    fn redis_nodes(&self) -> String {
        let name = self.name(MiddlewareKind::Redis);
        (0..MiddlewareKind::Redis.replicas())
            .map(|index| {
                let host = match &self.target.configuration {
                    WorkerConfiguration::Kubernetes { namespace, .. } => {
                        format!("{name}-{index}.{name}-headless.{namespace}.svc.cluster.local")
                    }
                    _ => format!("{name}-{index}"),
                };
                format!("redis://{host}:6379")
            })
            .collect::<Vec<_>>()
            .join(",")
    }

    pub fn database_kind(&self) -> MiddlewareKind {
        MiddlewareKind::Postgres
    }

    pub fn bind(&self, plan: &mut WorkerPlan) -> Result<()> {
        if self.deployment(self.database_kind()).is_some() {
            plan.environment
                .insert("SIGBOT__STORAGE__PROVIDER".into(), "Postgres".into());
            plan.environment
                .insert("SIGBOT__STORAGE__POSTGRES__URL".into(), String::new());
            plan.environment.insert(
                "SIGBOT__STORAGE__POSTGRES__HOST".into(),
                self.host(self.database_kind()),
            );
            plan.environment
                .insert("SIGBOT__STORAGE__POSTGRES__PORT".into(), "5432".into());
            plan.environment
                .insert("SIGBOT__STORAGE__POSTGRES__USERNAME".into(), "postgres".into());
            plan.environment
                .insert("SIGBOT__STORAGE__POSTGRES__DATABASE".into(), "postgres".into());
            plan.environment
                .insert("SIGBOT__STORAGE__POSTGRES__SCHEMA".into(), "public".into());
        }
        if self.deployment(MiddlewareKind::Pgvector).is_some() {
            plan.environment
                .insert("SIGBOT__LLM__VECDB__PG_VECTOR__URL".into(), String::new());
            plan.environment.insert(
                "SIGBOT__LLM__VECDB__PG_VECTOR__HOST".into(),
                self.host(MiddlewareKind::Pgvector),
            );
            plan.environment
                .insert("SIGBOT__LLM__VECDB__PG_VECTOR__PORT".into(), "5432".into());
            plan.environment
                .insert("SIGBOT__LLM__VECDB__PG_VECTOR__USERNAME".into(), "postgres".into());
            plan.environment
                .insert("SIGBOT__LLM__VECDB__PG_VECTOR__DATABASE".into(), "postgres".into());
            plan.environment
                .insert("SIGBOT__LLM__VECDB__PG_VECTOR__SCHEMA".into(), "public".into());
        }
        if self.deployment(MiddlewareKind::Redis).is_some() {
            plan.environment
                .insert("SIGBOT__CACHE__PROVIDER".into(), "Redis".into());
            plan.environment
                .insert("SIGBOT__CACHE__REDIS__NODES".into(), self.redis_nodes());
        }
        if self.deployment(MiddlewareKind::Emqx).is_some() {
            let argument = plan
                .configuration
                .pointer_mut("/services/component/messager")
                .context("worker YAML configuration missing")?;
            let properties = argument
                .as_object_mut()
                .context("messager configuration required")?
                .entry("properties")
                .or_insert_with(|| json!({}))
                .as_object_mut()
                .context("messager properties must be an object")?;
            properties.insert("mqtt_server".into(), json!(self.host(MiddlewareKind::Emqx)));
            properties.insert("mqtt_port".into(), json!(MiddlewareKind::Emqx.port().to_string()));
        }
        Ok(())
    }
}
