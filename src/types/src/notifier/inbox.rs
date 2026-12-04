//! In-app read acknowledgements retain the existing delivery identity.
use anyhow::{ensure, Result};
use serde::{Deserialize, Serialize};
use uuid::Uuid;

#[derive(Clone, Debug, Serialize, Deserialize, utoipa::ToSchema)]
#[serde(deny_unknown_fields)]
pub struct InAppNotificationKey {
    pub run_id: Uuid,
    pub producer_node_id: i64,
    pub seq: i64,
    pub recipient: String,
}

impl InAppNotificationKey {
    pub fn validate(&self) -> Result<()> {
        ensure!(
            self.run_id.get_version_num() == 7 && self.producer_node_id >= 0 && self.seq >= 0,
            "invalid notification identity"
        );
        ensure!(
            !self.recipient.is_empty() && self.recipient.len() <= 256,
            "notification recipient required"
        );
        Ok(())
    }
}
