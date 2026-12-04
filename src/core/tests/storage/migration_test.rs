use anyhow::Result;
use sha2::{Digest, Sha256};
use sigbot_core::config::config::StorageProvider;
use sigbot_core::storage::migration::MigrationPlan;
use sigbot_types::Uuid;
use sqlx::{Connection, SqliteConnection};
use std::path::{Path, PathBuf};

struct Fixture(PathBuf);

impl Fixture {
    fn new() -> Self {
        let root = std::env::temp_dir().join(format!("sigbot-migration-{}", Uuid::now_v7()));
        std::fs::create_dir_all(&root).unwrap();
        Self(root)
    }

    fn baseline(&self, version: &str, provider: &str, ddl: &str, dml: &str) {
        let root = self.0.join(version).join(provider);
        std::fs::create_dir_all(&root).unwrap();
        std::fs::write(root.join("init.ddl.sql"), ddl).unwrap();
        std::fs::write(root.join("init.dml.sql"), dml).unwrap();
    }

    fn url(&self) -> String {
        format!("sqlite://{}/sqlite.db?mode=rwc", self.0.display())
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[tokio::test]
async fn sqlite_baseline_is_atomic_idempotent_and_compatible_with_existing_sha256() -> Result<()> {
    let fixture = Fixture::new();
    let ddl = "CREATE TABLE sample(id INTEGER PRIMARY KEY);";
    let dml = "INSERT INTO sample VALUES(1);";
    fixture.baseline("20261031000000", "sqlite", ddl, dml);
    let plan = MigrationPlan::load(&fixture.0, StorageProvider::SQLite)?;
    plan.apply(&fixture.url(), false).await?;
    plan.apply(&fixture.url(), false).await?;
    let mut connection = SqliteConnection::connect(&fixture.url()).await?;
    let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM sample")
        .fetch_one(&mut connection)
        .await?;
    assert_eq!(count, 1);
    let actual: String = sqlx::query_scalar("SELECT sha256 FROM mig_version")
        .fetch_one(&mut connection)
        .await?;
    assert_eq!(
        actual,
        format!("{:x}", Sha256::digest([ddl.as_bytes(), &[0], dml.as_bytes()].concat()))
    );
    std::fs::write(
        fixture.0.join("20261031000000/sqlite/init.dml.sql"),
        "INSERT INTO sample VALUES(2);",
    )?;
    let changed = MigrationPlan::load(&fixture.0, StorageProvider::SQLite)?;
    assert!(changed
        .apply(&fixture.url(), false)
        .await
        .unwrap_err()
        .to_string()
        .contains("checksum drift"));
    Ok(())
}

#[tokio::test]
async fn sqlite_failed_dml_rolls_back_schema_and_ledger() -> Result<()> {
    let fixture = Fixture::new();
    fixture.baseline(
        "20261031000000",
        "sqlite",
        "CREATE TABLE sample(id INTEGER PRIMARY KEY);",
        "INSERT INTO sample VALUES(1); INSERT INTO sample VALUES(1);",
    );
    let plan = MigrationPlan::load(&fixture.0, StorageProvider::SQLite)?;
    assert!(plan.apply(&fixture.url(), false).await.is_err());
    let mut connection = SqliteConnection::connect(&fixture.url()).await?;
    let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM sqlite_master WHERE name IN ('sample','mig_version')")
        .fetch_one(&mut connection)
        .await?;
    assert_eq!(count, 0);
    Ok(())
}

#[tokio::test]
async fn sqlite_concurrent_migrations_serialize() -> Result<()> {
    let fixture = Fixture::new();
    fixture.baseline(
        "20261031000000",
        "sqlite",
        "CREATE TABLE sample(id INTEGER PRIMARY KEY);",
        "INSERT INTO sample VALUES(1);",
    );
    let plan = MigrationPlan::load(&fixture.0, StorageProvider::SQLite)?;
    let url = fixture.url();
    let (first, second) = tokio::join!(plan.apply(&url, false), plan.apply(&url, false));
    first?;
    second?;
    Ok(())
}

#[tokio::test]
async fn actual_sqlite_baseline_and_foreign_keys_execute() -> Result<()> {
    let fixture = Fixture::new();
    let directory = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../migration");
    let plan = MigrationPlan::load(&directory, StorageProvider::SQLite)?;
    plan.apply(&fixture.url(), true).await?;
    plan.apply(&fixture.url(), true).await?;
    let mut connection = SqliteConnection::connect(&fixture.url()).await?;
    let enabled: i64 = sqlx::query_scalar("PRAGMA foreign_keys")
        .fetch_one(&mut connection)
        .await?;
    assert_eq!(enabled, 1);
    let valid: i64 = sqlx::query_scalar("SELECT json_valid('{}')")
        .fetch_one(&mut connection)
        .await?;
    assert_eq!(valid, 1);
    assert!(sqlx::query("INSERT INTO datasource_info(id,env,tenant_id,name,provider,transport) VALUES($1,'test',$2,'foreign','test','test')")
        .bind(Uuid::now_v7().to_string()).bind(Uuid::now_v7().to_string()).execute(&mut connection).await.is_err());
    assert!(sqlx::query("SELECT load_extension('untrusted')")
        .execute(&mut connection)
        .await
        .is_err());
    Ok(())
}

#[test]
fn postgres_render_orders_versions_and_keeps_psql_transaction_guards() -> Result<()> {
    let fixture = Fixture::new();
    fixture.baseline("20261031000001", "postgres", "CREATE TABLE later(id INT);", "");
    fixture.baseline(
        "20261031000000",
        "postgres",
        "CREATE TABLE first(id INT);",
        "INSERT INTO first VALUES(1);",
    );
    let plan = MigrationPlan::load(&fixture.0, StorageProvider::Postgres)?;
    let sql = plan.postgres_script(false)?;
    assert!(sql.contains("pg_advisory_xact_lock"));
    assert!(sql.contains("migration checksum drift"));
    assert!(sql.contains("\\if :apply"));
    assert!(sql.find("CREATE TABLE first").unwrap() < sql.find("CREATE TABLE later").unwrap());
    assert!(sql.ends_with("COMMIT;\n"));
    Ok(())
}

#[test]
fn missing_provider_baseline_is_rejected() {
    let fixture = Fixture::new();
    assert!(MigrationPlan::load(&fixture.0, StorageProvider::SQLite).is_err());
    fixture.baseline("20261031000000", "postgres", "SELECT 1;", "");
    assert!(MigrationPlan::load(&fixture.0, StorageProvider::SQLite).is_err());
}

#[test]
fn independent_extension_scripts_never_install_the_other_database_extension() -> Result<()> {
    let directory = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../migration");
    let plan = MigrationPlan::load(&directory, StorageProvider::Postgres)?;
    let business = plan.postgres_script(false)?;
    assert!(!business.contains("CREATE EXTENSION IF NOT EXISTS timescaledb"));
    assert!(!business.contains("CREATE EXTENSION IF NOT EXISTS vector"));
    let timescale = plan.extension_script("timescaledb")?;
    assert!(timescale.contains("CREATE EXTENSION IF NOT EXISTS timescaledb"));
    assert!(!timescale.contains("CREATE EXTENSION IF NOT EXISTS vector"));
    let vector = plan.extension_script("vector")?;
    assert!(vector.contains("CREATE EXTENSION IF NOT EXISTS vector"));
    assert!(!vector.contains("CREATE EXTENSION IF NOT EXISTS timescaledb"));
    assert!(plan.extension_script("../vector").is_err());
    assert!(plan.postgres_script(true).is_err());
    Ok(())
}
