"""Historical computations and vector distance use independent official database services."""

import json
import os
from urllib.parse import quote

import psycopg
from psycopg import sql
from util.process import E2EProcessHelper
from verifier.context import BaseVerifier, VerificationContext
from verifier.execution_settlement.executor import MigrationFixture


class HistoryDatabase:
    """Create and remove a run-owned database inside its matching middleware."""

    def __init__(self, context, extension):
        self.context = context
        self.extension = extension
        self.name = "history_" + context.run_id.replace("-", "") + "_" + extension
        self.username = (
            "postgres"
            if extension == "timescaledb" and context.deployer == "kubernetes"
            else "sigbot"
        )
        self.password = os.environ[
            (
                "MARKETPULSE_TIMESCALEDB_PASSWORD"
                if extension == "timescaledb"
                else "MARKETPULSE_PGVECTOR_PASSWORD"
            )
        ]
        port = (15450 if extension == "timescaledb" else 15451) + (
            10000 if context.deployer == "kubernetes" else 0
        )
        prefix = f"postgresql://{self.username}:{quote(self.password, safe='')}@127.0.0.1:{port}/"
        self.admin_url = prefix + "postgres?sslmode=disable"
        self.url = prefix + self.name + "?sslmode=disable"
        self.created = False

    def deploy(self):
        if self.context.deployer == "kubernetes":
            deployer = self.context.controller()
            name = "timescaledb" if self.extension == "timescaledb" else "pgvector"
            forward = next(
                item
                for item in self.context.config["deployment"]["kubernetes"][
                    "port_forwards"
                ]
                if item["service"] == deployer.service_name(name)
            )
            deployer.port_forward(
                forward["service"],
                forward["port"],
                forward["remote"],
                self.context.root / ".runtime/kube-forwards.json",
                restart=True,
            )
        with psycopg.connect(self.admin_url, autocommit=True) as connection:
            connection.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(
                    sql.Identifier(self.name)
                )
            )
        self.created = True
        self.context.state["cleanup"].callback(self.cleanup)

    def init(self):
        path = (
            self.context.root.parents[1]
            / f"migration/20261031000000/postgres/init.{self.extension}.sql"
        )
        with psycopg.connect(self.url, autocommit=True) as connection:
            # Repeat on the same database to verify extension bootstrap idempotency.
            connection.execute(path.read_text())
            connection.execute(path.read_text())
        if self.extension == "timescaledb":
            MigrationFixture(
                self.context.root.parents[1] / "migration",
                "postgres",
                context=self.context,
            ).execute(database_url=self.url, use_ssl=False)

    def query(self, statement):
        with psycopg.connect(self.url) as connection:
            return connection.execute(statement).fetchone()

    def cleanup(self):
        if self.created:
            with psycopg.connect(self.admin_url, autocommit=True) as connection:
                connection.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                        sql.Identifier(self.name)
                    )
                )
            self.created = False


class E2ES14HistoryVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        for extension in ("timescaledb", "vector"):
            fixture = HistoryDatabase(context, extension)
            context.state[extension] = fixture
            fixture.deploy()

    @staticmethod
    def init(context: VerificationContext):
        for extension in ("timescaledb", "vector"):
            context.state[extension].init()

    @staticmethod
    def verify(context: VerificationContext):
        timescale = context.state["timescaledb"]
        vector = context.state["vector"]
        bucket, count = timescale.query("""SELECT
            time_bucket(INTERVAL '7 days',TIMESTAMPTZ '2026-10-28 12:00:00+00',TIMESTAMPTZ '1970-01-01 00:00:00+00')
                = date_bin(INTERVAL '7 days',TIMESTAMPTZ '2026-10-28 12:00:00+00',TIMESTAMPTZ '1970-01-01 00:00:00+00'),
            (SELECT count(*) FROM mig_version)""")
        assert bucket and count > 0
        distance = vector.query("SELECT '[1,2,3]'::vector <-> '[4,6,3]'::vector")[0]
        assert distance == 5
        result = E2EProcessHelper.execute(
            context,
            "sigbot-datafeed",
            "compute_extensions",
            [
                "actual_timescale_and_pgvector_functions_execute",
                "actual_timescale_compute_matches_postgres_for_multiday_windows_and_revisions",
            ],
            {
                "MARKETPULSE_DATABASE_URL": timescale.url,
                "MARKETPULSE_VECTOR_DATABASE_URL": vector.url,
            },
        )
        evidence = {
            "databases": {"timescaledb": timescale.name, "vector": vector.name},
            "independent_databases": True,
            "vector_distance": distance,
            "bucket_equivalent": bucket,
            "schema_migrations": count,
            "rust": result,
        }
        context.evidence(
            f"extensions-{context.round_number}.json",
            json.dumps(evidence, default=str, indent=2),
        )
        return evidence
