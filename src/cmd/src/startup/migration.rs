//! Explicit database-owner migration command, separate from service lifecycle.
use clap::{Arg, ArgAction, ArgMatches, Command};
use sigbot_core::config::config::{get_config, StorageProvider};
use sigbot_core::storage::migration::MigrationPlan;
use sqlx::ConnectOptions;
use std::path::{Path, PathBuf};

pub struct SigbotMigrationStarter;

impl SigbotMigrationStarter {
    pub const COMMAND_NAME: &'static str = "migrate";

    pub fn build() -> Command {
        Command::new(Self::COMMAND_NAME)
            .about("Apply the ordered schema baseline with database-owner credentials")
            .arg(Arg::new("directory").long("directory").default_value("migration"))
            .arg(
                Arg::new("provider")
                    .long("provider")
                    .value_parser(["postgres", "sqlite"]),
            )
            .arg(Arg::new("render").long("render").action(ArgAction::SetTrue))
            .arg(Arg::new("extensions").long("extensions").action(ArgAction::SetTrue))
            .arg(
                Arg::new("extension")
                    .long("extension")
                    .value_parser(["timescaledb", "vector"])
                    .conflicts_with("extensions")
                    .help("Initialize only this extension in its independent database"),
            )
    }

    #[tokio::main]
    pub async fn run(matches: &ArgMatches, _verbose: bool) {
        if let Err(error) = Self::apply(matches).await {
            eprintln!("Database migration failed: {error:#}");
            std::process::exit(1);
        }
    }

    async fn apply(matches: &ArgMatches) -> anyhow::Result<()> {
        let storage = &get_config().storage;
        let provider = match matches.get_one::<String>("provider").map(String::as_str) {
            Some("postgres") => StorageProvider::Postgres,
            Some("sqlite") => StorageProvider::SQLite,
            _ => storage.provider,
        };
        let directory = Path::new(matches.get_one::<String>("directory").expect("migration directory"));
        let plan = MigrationPlan::load(directory, provider)?;
        let extensions = matches.get_flag("extensions");
        let extension = matches.get_one::<String>("extension");
        if matches.get_flag("render") {
            print!(
                "{}",
                if let Some(extension) = extension {
                    plan.extension_script(extension)?
                } else {
                    plan.postgres_script(extensions)?
                }
            );
            return Ok(());
        }
        let url = match provider {
            StorageProvider::Postgres => {
                use std::str::FromStr;
                sqlx::postgres::PgConnectOptions::from_str(&storage.postgres.connection_url()?)?
                    .options([("search_path", storage.postgres.schema.as_str())])
                    .ssl_mode(if storage.postgres.use_ssl {
                        sqlx::postgres::PgSslMode::Require
                    } else {
                        sqlx::postgres::PgSslMode::Disable
                    })
                    .to_url_lossy()
                    .to_string()
            }
            StorageProvider::SQLite => {
                let directory = PathBuf::from(
                    storage
                        .sqlite
                        .dir
                        .as_deref()
                        .ok_or_else(|| anyhow::anyhow!("SQLite directory is required"))?,
                );
                std::fs::create_dir_all(&directory)?;
                sqlx::sqlite::SqliteConnectOptions::new()
                    .filename(directory.join("sqlite.db"))
                    .create_if_missing(true)
                    .to_url_lossy()
                    .to_string()
            }
        };
        if let Some(extension) = extension {
            plan.apply_extension(&url, extension).await
        } else {
            plan.apply(&url, extensions).await
        }
    }
}
