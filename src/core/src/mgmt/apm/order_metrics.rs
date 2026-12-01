// SPDX-License-Identifier: GPL-3.0-only
//! Process-local counters observe committed executions; they never control business recovery.

use super::metrics::{TRADING_ORDERS_TOTAL, TRADING_VOLUME};
use rust_decimal::prelude::ToPrimitive;
use rust_decimal::Decimal;

pub struct OrderMetrics;

impl OrderMetrics {
    pub fn register_producer(producer_node_id: i64, symbol: &str) {
        let producer = producer_node_id.to_string();
        for side in ["BUY", "SELL"] {
            TRADING_ORDERS_TOTAL.with_label_values(&[&producer, side, "filled"]);
            TRADING_VOLUME.with_label_values(&[&producer, symbol, side]);
        }
    }

    pub fn committed_execution(producer_node_id: i64, symbol: &str, side: &str, quantity: Decimal, completed: bool) {
        let producer = producer_node_id.to_string();
        // Decimal's bounded magnitude is representable by f64; business precision stays in the ledger.
        if let Some(value) = quantity.to_f64() {
            TRADING_VOLUME
                .with_label_values(&[&producer, symbol, side])
                .inc_by(value);
        }
        if completed {
            TRADING_ORDERS_TOTAL
                .with_label_values(&[&producer, side, "filled"])
                .inc();
        }
    }
}
