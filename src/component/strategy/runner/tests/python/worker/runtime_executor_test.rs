use serde_json::{json, Value};
use sigbot_strategy_runner::python::worker::runtime_executor::EmbeddedPythonStrategy;

struct Fixture;
impl Fixture {
    fn run(body: &str) -> Value {
        let code = format!(
            "from sigbot_sdk import Effects\nclass Example:\n    def on_data(self, ctx, event):\n{}",
            body.lines().map(|line| format!("        {line}\n")).collect::<String>()
        );
        EmbeddedPythonStrategy::new(code, "Example".into())
            .unwrap()
            .execute(
                "on_data",
                json!({"state":{"user":{}},"clock":{"now":"2026-11-13T00:00:00+00:00"}}),
                json!({"source":"fixture"}),
            )
            .unwrap()
    }
}

#[test]
fn future_annotations_are_a_supported_language_feature() {
    let code = "from __future__ import annotations\nfrom sigbot_sdk import Effects\nclass Example:\n    def on_data(self, ctx: Context, event: MarketEvent) -> Effects:\n        return Effects()";
    let result = EmbeddedPythonStrategy::new(code.into(), "Example".into())
        .unwrap()
        .execute("on_data", json!({"state":{"user":{}}}), json!({}))
        .unwrap();
    assert!(result.get("error").is_none(), "{result}");
    assert!(result["effects"].is_object());
}

#[test]
fn embedded_pyo3_computes_from_input_and_returns_effects_and_a_state_draft() {
    let result = Fixture::run("from math import sqrt\nctx.state['user']['result'] = sqrt(81) + sum([1,2,3])\nctx.state['user']['source'] = event.source\nprint('calculated from message')\nreturn Effects()");
    assert_eq!(result["state"]["user"]["result"], 15.0);
    assert_eq!(result["state"]["user"]["source"], "fixture");
    assert_eq!(result["effects"]["intents"], json!([]));
    assert!(result["stdout"].as_str().unwrap().contains("calculated from message"));
}

#[test]
fn approved_computation_modules_support_plain_and_from_imports() {
    let result = Fixture::run("import math\nimport json\nimport statistics\nimport decimal\nimport datetime\nctx.state['user']['result'] = math.sqrt(16) + statistics.mean([2,4])\nctx.state['user']['serialized'] = json.dumps([str(decimal.Decimal('0.1')), datetime.timedelta(seconds=1).total_seconds()])\nreturn Effects()");
    assert!(result.get("error").is_none(), "{result}");
    assert_eq!(result["state"]["user"]["result"], 7.0);
}

#[test]
fn external_io_imports_files_dynamic_execution_and_introspection_are_denied() {
    for operation in [
        "import requests",
        "import socket",
        "import os",
        "import pathlib",
        "import subprocess",
        "import ctypes",
        "from sys import modules",
        "open('/etc/passwd')",
        "exec('pass')",
        "eval('1')",
        "getattr(Effects, '__init__')",
        "event.__class__",
    ] {
        let result = Fixture::run(&format!("{operation}\nreturn Effects()"));
        assert!(result["error"].is_string(), "{operation}: {result}");
        assert!(result.get("state").is_none() && result.get("effects").is_none());
    }
}

#[test]
fn callback_failure_discards_draft_but_preserves_its_captured_output() {
    let result =
        Fixture::run("ctx.state['user']['changed'] = True\nprint('before error')\nraise ValueError('failed decision')");
    assert!(result["error"].as_str().unwrap().contains("failed decision"));
    assert!(result["stdout"].as_str().unwrap().contains("before error"));
    assert!(result.get("state").is_none() && result.get("effects").is_none());
}

#[test]
fn message_context_is_read_only_and_external_queries_become_effect_requests() {
    let rejected = Fixture::run("event.source = 'overwritten'\nreturn Effects()");
    assert!(rejected["error"].is_string());
    let result =
        Fixture::run("ctx.market.snapshot({'symbol':'BTCUSDT'})\nctx.compute.submit({'max_rows':1})\nreturn Effects()");
    assert_eq!(result["effects"]["requests"][0]["kind"], "snapshot");
    assert_eq!(result["effects"]["requests"][1]["kind"], "compute");
}

#[test]
fn dates_use_supplied_clock_and_live_wall_clock_is_unavailable() {
    let result = Fixture::run("from datetime import datetime, timedelta\nctx.state['user']['end'] = (datetime.fromisoformat(ctx.clock.now) + timedelta(seconds=1)).isoformat()\nreturn Effects()");
    assert_eq!(result["state"]["user"]["end"], "2026-11-13T00:00:01+00:00");
    assert!(Fixture::run("from datetime import datetime\ndatetime.now()\nreturn Effects()")["error"].is_string());
}

#[test]
fn callbacks_use_fresh_globals_and_do_not_mix_captured_logs_between_threads() {
    let threads = (0..4)
        .map(|index| {
            std::thread::spawn(move || {
                let result = Fixture::run(&format!("print('callback-{index}')\nreturn Effects()"));
                assert_eq!(result["stdout"], format!("callback-{index}\n"));
            })
        })
        .collect::<Vec<_>>();
    for thread in threads {
        thread.join().unwrap();
    }
    let code = "from sigbot_sdk import Effects\ncounter = 0\nclass Example:\n    def on_data(self, ctx, event):\n        global counter\n        counter += 1\n        ctx.state['user']['counter'] = counter\n        return Effects()";
    let runtime = EmbeddedPythonStrategy::new(code.into(), "Example".into()).unwrap();
    for _ in 0..2 {
        let result = runtime
            .execute("on_data", json!({"state":{"user":{}}}), json!({}))
            .unwrap();
        assert_eq!(result["state"]["user"]["counter"], 1);
    }
}

#[test]
fn ordinary_python_loops_have_a_cooperative_execution_budget() {
    let result = Fixture::run("while True:\n    pass");
    assert!(result["error"].as_str().unwrap().contains("execution budget"));
}
