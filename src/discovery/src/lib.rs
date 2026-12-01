//! Lease-based service registration through standard Redis Cluster and etcd clients.
pub mod discovery;
pub use discovery::{DiscoveryConfig, DiscoveryProvider, IDiscovery, RegistryOptions, ServiceInstance};
