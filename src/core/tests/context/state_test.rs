use sigbot_core::config::config::{AppConfig, AppConfigProperties};
use sigbot_core::context::state::SigbotState;
use std::time::Duration;

#[tokio::test]
async fn component_state_does_not_open_a_database_connection() {
    let mut properties = AppConfigProperties::default();
    properties.storage.postgres.inner.url = Some("postgresql://invalid:invalid@127.0.0.1:1/unavailable".into());
    let state = tokio::time::timeout(Duration::from_secs(1), SigbotState::new(&AppConfig::new(&properties))).await;
    assert!(
        state.is_ok(),
        "component context construction must not connect to PostgreSQL"
    );
}
