// SPDX-License-Identifier: GPL-3.0-only

pub(crate) mod inbox;

use sqlx::SqlitePool;

pub struct NotifierSQLiteRepository {
    pool: SqlitePool,
}

impl NotifierSQLiteRepository {
    pub fn new(pool: SqlitePool) -> Self {
        Self { pool }
    }

    pub fn pool(&self) -> &SqlitePool {
        &self.pool
    }
}
