use rust_decimal::Decimal;
use sigbot_core::mgmt::apm::metrics::{TRADING_ORDERS_TOTAL, TRADING_VOLUME};
use sigbot_core::mgmt::apm::order_metrics::OrderMetrics;

#[test]
fn partial_executions_observe_volume_but_only_completion_counts_a_filled_order() {
    let producer = 987654;
    OrderMetrics::register_producer(producer, "METRIC_TEST");
    let orders = TRADING_ORDERS_TOTAL.with_label_values(&["987654", "BUY", "filled"]);
    let volume = TRADING_VOLUME.with_label_values(&["987654", "METRIC_TEST", "BUY"]);
    assert_eq!(orders.get(), 0.0);
    assert_eq!(volume.get(), 0.0);
    OrderMetrics::committed_execution(producer, "METRIC_TEST", "BUY", Decimal::new(1, 1), false);
    assert_eq!(orders.get(), 0.0);
    assert!((volume.get() - 0.1).abs() < 1e-12);
    OrderMetrics::committed_execution(producer, "METRIC_TEST", "BUY", Decimal::new(2, 1), true);
    assert_eq!(orders.get(), 1.0);
    assert!((volume.get() - 0.3).abs() < 1e-12);
}
