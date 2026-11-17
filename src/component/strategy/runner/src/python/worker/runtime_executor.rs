// SPDX-License-Identifier: GPL-3.0-only
//! V2 callbacks execute through PyO3 inside the Strategy service.

use anyhow::{ensure, Context, Result};
use pyo3::prelude::*;
use pyo3::types::PyModule;
use serde::Deserialize;
use serde_json::{json, Value};
use sigbot_strategy_sdk::sdk::runtime::{Strategy, StrategyContext, StrategyState};
use sigbot_types::strategy::runtime::{Effects, HyperparametersUpdate, StrategyEvent};
use std::sync::{Mutex, OnceLock};

pub struct EmbeddedPythonStrategy {
    code: String,
    class_name: String,
}

#[derive(Deserialize)]
struct CallbackResult {
    state: Option<StrategyState>,
    effects: Option<Effects>,
    error: Option<String>,
    stdout: String,
    stderr: String,
}

impl EmbeddedPythonStrategy {
    pub fn new(code: String, class_name: String) -> Result<Self> {
        ensure!(
            !code.is_empty() && code.len() <= 262_144,
            "strategy source must be between 1 and 256 KiB"
        );
        ensure!(
            !class_name.is_empty() && class_name.chars().all(|c| c.is_ascii_alphanumeric() || c == '_'),
            "invalid strategy class name"
        );
        Ok(Self { code, class_name })
    }

    /// Isolated globals and JSON drafts preserve the callback contract without a child process.
    pub fn execute(&self, method: &str, context: Value, input: Value) -> Result<Value> {
        ensure!(
            matches!(method, "on_data" | "on_hyperparameters"),
            "invalid strategy callback"
        );
        let context = serde_json::to_string(&context)?;
        let input = serde_json::to_string(&input)?;
        ensure!(
            context.len() + input.len() + self.code.len() <= 2_097_152,
            "strategy input exceeds 2 MiB"
        );
        // stdout/stderr are interpreter-wide. Keep capture and restoration atomic across callbacks.
        static EXECUTION: OnceLock<Mutex<()>> = OnceLock::new();
        let _execution = EXECUTION
            .get_or_init(|| Mutex::new(()))
            .lock()
            .map_err(|_| anyhow::anyhow!("embedded strategy execution lock poisoned"))?;
        let output = Python::with_gil(|py| -> PyResult<String> {
            let sdk = PyModule::from_code_bound(
                py,
                include_str!("../../../../sdk/src/sdk/runtime.py"),
                "sigbot_sdk.py",
                "_sigbot_runtime_sdk",
            )?;
            let policy = PyModule::from_code_bound(
                py,
                include_str!("runtime_policy.py"),
                "sigbot_policy.py",
                "_sigbot_runtime_policy",
            )?;
            policy
                .getattr("EmbeddedStrategyPolicy")?
                .call_method1("execute", (&self.code, &self.class_name, method, context, input, &sdk))?
                .extract()
        })
        .context(
            "embedded PyO3 strategy execution failed; install runner/requirements.txt for this Python interpreter",
        )?;
        ensure!(output.len() <= 2_097_152, "Python result exceeds 2 MiB bound");
        Ok(serde_json::from_str(&output)?)
    }

    fn invoke(&self, method: &str, context: &mut StrategyContext, input: Value) -> Result<Effects> {
        let result = self.execute(
            method,
            json!({
                "identity":context.identity(), "clock":{"now":context.now()},
                "configuration":context.configuration(), "hyperparameters":context.hyperparameters(),
                "portfolio":context.portfolio(), "state":context.state,
            }),
            input,
        );
        let result: CallbackResult = match result.and_then(|value| Ok(serde_json::from_value(value)?)) {
            Ok(result) => result,
            Err(error) => {
                context.record_log("ERROR", "python.exception", error.to_string())?;
                return Err(error);
            }
        };
        context.record_log("INFO", "python.stdout", result.stdout)?;
        context.record_log("WARN", "python.stderr", result.stderr)?;
        if let Some(error) = result.error {
            context.record_log("ERROR", "python.exception", error.clone())?;
            anyhow::bail!("{}", error);
        }
        let effects = result.effects.context("successful callback needs Effects")?;
        effects.validate(context.now())?;
        context.state = result.state.context("successful callback needs a state draft")?;
        Ok(effects)
    }
}

impl Strategy for EmbeddedPythonStrategy {
    fn on_hyperparameters(&mut self, context: &mut StrategyContext, update: &HyperparametersUpdate) -> Result<Effects> {
        self.invoke("on_hyperparameters", context, serde_json::to_value(update)?)
    }

    fn on_data(&mut self, context: &mut StrategyContext, event: &StrategyEvent) -> Result<Effects> {
        self.invoke("on_data", context, serde_json::to_value(event)?)
    }
}
