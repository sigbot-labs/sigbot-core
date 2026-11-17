// SPDX-License-Identifier: GPL-3.0-only
//! Internal service RPC contracts and transport.
pub mod grpc;
pub mod runtime;
pub use runtime::{IRuntimeApi, RuntimeApiClient};
