//! User-selected trading view is explicit and independent from Authguard identity.
use axum::http::{HeaderMap, StatusCode};
use sigbot_types::exchange::mode::ExecutionMode;

pub struct WorkspaceMode;
impl WorkspaceMode {
    pub fn read(headers: &HeaderMap) -> Result<ExecutionMode, StatusCode> {
        match headers.get("x-sigbot-execution-mode") {
            Some(value) => match value.to_str().ok().and_then(|value| ExecutionMode::of(value).ok()) {
                Some(mode @ (ExecutionMode::Paper | ExecutionMode::Live)) => Ok(mode),
                _ => Err(StatusCode::BAD_REQUEST),
            },
            None => Ok(ExecutionMode::Paper),
        }
    }
}
