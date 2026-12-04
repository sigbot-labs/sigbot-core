"""SQLite imports and parameterized checks shared by scenarios."""

import sqlite3


class E2ESQLiteImporter:
    def __init__(self, path):
        self.path = path

    def execute(self, script):
        with sqlite3.connect(self.path) as connection:
            connection.executescript(script)


class E2ESQLiteChecker:
    def __init__(self, path):
        self.path = path

    def query(self, sql, parameters=()):
        with sqlite3.connect(self.path) as connection:
            return connection.execute(sql, parameters).fetchall()
