class CaseDatabase:
    def __init__(self, context):
        self.context = context

    def bootstrap(self):
        from verifier.execution_settlement.executor import MigrationFixture

        repository = self.context.root.parents[1]
        migration = MigrationFixture(
            repository / "migration", "postgres", context=self.context
        )
        from urllib.parse import urlsplit

        url = urlsplit(self.context.secret("database_url_env"))
        if url.hostname != "127.0.0.1" or url.path != "/sigbot":
            raise ValueError("case bootstrap requires its isolated loopback database")
        migration.execute(database_url=self.context.secret("database_url_env"))
        from util.postgres import E2EPostgresImporter

        E2EPostgresImporter(self.context.secret("database_url_env")).execute(
            (self.context.root / "deploy/sigbot/config/init_01.dml.sql").read_text()
        )
