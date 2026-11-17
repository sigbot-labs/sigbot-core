"""PostgreSQL imports and parameterized checks shared by scenarios."""

import psycopg


class E2EPostgresImporter:
    def __init__(self, url):
        self.url = url

    def execute(self, script):
        with psycopg.connect(self.url, connect_timeout=10) as connection:
            connection.execute(script)


class E2EPostgresChecker:
    def __init__(self, url):
        self.url = url

    def query(self, sql, parameters=()):
        with psycopg.connect(self.url, connect_timeout=10) as connection:
            return connection.execute(sql, parameters).fetchall()
