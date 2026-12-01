//! Explicit, checksum-guarded schema migration; service startup never owns DDL.
use crate::config::config::StorageProvider;
use anyhow::{bail, ensure, Context, Result};
use sha2::{Digest, Sha256};
use sqlx::{AnyConnection, Connection};
use std::fs;
use std::path::Path;

struct MigrationBaseline {
    version: String,
    ddl: String,
    dml: String,
    sha256: String,
    extensions: String,
    directory: std::path::PathBuf,
}

pub struct MigrationPlan {
    provider: StorageProvider,
    baselines: Vec<MigrationBaseline>,
}

impl MigrationPlan {
    pub fn load(root: &Path, provider: StorageProvider) -> Result<Self> {
        let directory = match provider {
            StorageProvider::Postgres => "postgres",
            StorageProvider::SQLite => "sqlite",
        };
        let mut entries = fs::read_dir(root)?.collect::<std::io::Result<Vec<_>>>()?;
        entries.sort_by_key(std::fs::DirEntry::file_name);
        let mut baselines = Vec::new();
        for entry in entries {
            let version = entry.file_name().to_string_lossy().into_owned();
            if !entry.file_type()?.is_dir() || version.len() != 14 || !version.bytes().all(|c| c.is_ascii_digit()) {
                continue;
            }
            let path = entry.path().join(directory);
            let ddl = fs::read_to_string(path.join("init.ddl.sql"))?;
            let dml = fs::read_to_string(path.join("init.dml.sql"))?;
            let mut digest = Sha256::new();
            digest.update(ddl.as_bytes());
            digest.update([0]);
            digest.update(dml.as_bytes());
            let extensions = match fs::read_to_string(path.join("init.extensions.sql")) {
                Ok(sql) => sql,
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => String::new(),
                Err(error) => return Err(error.into()),
            };
            baselines.push(MigrationBaseline {
                version,
                ddl,
                dml,
                sha256: format!("{:x}", digest.finalize()),
                extensions,
                directory: path,
            });
        }
        ensure!(!baselines.is_empty(), "no {directory} migration baseline found");
        Ok(Self { provider, baselines })
    }

    pub async fn apply(&self, url: &str, extensions: bool) -> Result<()> {
        ensure!(
            !extensions || self.provider == StorageProvider::SQLite,
            "PostgreSQL extensions require an explicit independent database target: --extension timescaledb|vector"
        );
        sqlx::any::install_default_drivers();
        let mut connection = AnyConnection::connect(url)
            .await
            .context("configured migration connection failed")?;
        if self.provider == StorageProvider::SQLite {
            sqlx::raw_sql("PRAGMA foreign_keys=ON; SELECT json_valid('{}');")
                .execute(&mut connection)
                .await?;
        }
        if extensions || self.provider == StorageProvider::SQLite {
            for baseline in &self.baselines {
                sqlx::raw_sql(&baseline.extensions).execute(&mut connection).await?;
            }
        }
        let mut transaction = connection
            .begin_with(match self.provider {
                StorageProvider::Postgres => "BEGIN",
                StorageProvider::SQLite => "BEGIN IMMEDIATE",
            })
            .await?;
        if self.provider == StorageProvider::Postgres {
            sqlx::raw_sql("SELECT pg_advisory_xact_lock(1936287586)::TEXT;")
                .execute(&mut *transaction)
                .await?;
        }
        let time_type = if self.provider == StorageProvider::Postgres {
            "TIMESTAMPTZ"
        } else {
            "TEXT"
        };
        sqlx::raw_sql(&format!("CREATE TABLE IF NOT EXISTS mig_version (version TEXT PRIMARY KEY, sha256 TEXT NOT NULL, applied_at {time_type} NOT NULL DEFAULT CURRENT_TIMESTAMP);"))
            .execute(&mut *transaction).await?;
        for baseline in &self.baselines {
            let applied: Option<String> = sqlx::query_scalar("SELECT sha256 FROM mig_version WHERE version=$1")
                .bind(&baseline.version)
                .fetch_optional(&mut *transaction)
                .await?;
            if let Some(checksum) = applied {
                ensure!(
                    checksum == baseline.sha256,
                    "migration checksum drift: {}",
                    baseline.version
                );
                continue;
            }
            sqlx::raw_sql(&baseline.ddl).execute(&mut *transaction).await?;
            sqlx::raw_sql(&baseline.dml).execute(&mut *transaction).await?;
            sqlx::query("INSERT INTO mig_version(version,sha256) VALUES($1,$2)")
                .bind(&baseline.version)
                .bind(&baseline.sha256)
                .execute(&mut *transaction)
                .await?;
        }
        transaction.commit().await?;
        connection.close().await?;
        Ok(())
    }

    /// Extension installation is independent of the ordinary business schema.
    pub fn extension_script(&self, extension: &str) -> Result<String> {
        ensure!(
            self.provider == StorageProvider::Postgres,
            "PostgreSQL extension target required"
        );
        ensure!(
            matches!(extension, "timescaledb" | "vector"),
            "unsupported database extension"
        );
        let mut script = String::new();
        for baseline in &self.baselines {
            match fs::read_to_string(baseline.directory.join(format!("init.{extension}.sql"))) {
                Ok(sql) => {
                    script.push_str(&sql);
                    script.push('\n');
                }
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
                Err(error) => return Err(error.into()),
            }
        }
        ensure!(!script.is_empty(), "extension initialization SQL is missing");
        Ok(script)
    }

    pub async fn apply_extension(&self, url: &str, extension: &str) -> Result<()> {
        let script = self.extension_script(extension)?;
        sqlx::any::install_default_drivers();
        let mut connection = AnyConnection::connect(url)
            .await
            .context("extension owner connection failed")?;
        sqlx::raw_sql(&script).execute(&mut connection).await?;
        connection.close().await?;
        Ok(())
    }

    /// The E2E deployer streams this plan to the database owner's standard psql client.
    pub fn postgres_script(&self, extensions: bool) -> Result<String> {
        ensure!(
            !extensions,
            "use extension_script for an independent extension database"
        );
        if self.provider != StorageProvider::Postgres {
            bail!("psql rendering requires the Postgres provider");
        }
        let mut script = String::from("\\set ON_ERROR_STOP on\n");
        script.push_str("BEGIN;\nSELECT pg_advisory_xact_lock(1936287586);\nCREATE TABLE IF NOT EXISTS mig_version (version TEXT PRIMARY KEY, sha256 TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now());\n");
        for baseline in &self.baselines {
            let version = &baseline.version;
            let digest = &baseline.sha256;
            script.push_str(&format!("DO $migration$ BEGIN IF EXISTS (SELECT 1 FROM mig_version WHERE version='{version}' AND sha256 <> '{digest}') THEN RAISE EXCEPTION 'migration checksum drift'; END IF; END $migration$;\nSELECT NOT EXISTS (SELECT 1 FROM mig_version WHERE version='{version}') AS apply \\gset\n\\if :apply\n{}\n{}\nINSERT INTO mig_version(version,sha256) VALUES('{version}','{digest}');\n\\endif\n", baseline.ddl, baseline.dml));
        }
        script.push_str("COMMIT;\n");
        Ok(script)
    }
}
