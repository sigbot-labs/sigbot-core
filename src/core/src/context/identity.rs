//! Explicit trusted identity passed from HTTP middleware to business handlers.
use anyhow::ensure;
use anyhow::Result;
use authguard_sdk_rust::sdk::authz::AccessGrantSet;
use authguard_sdk_rust::sdk::authz::RequestAccess;
use authguard_sdk_rust::sdk::authz::ResourceUrn;
use authguard_sdk_rust::sdk::authz::UrnPattern;
use std::str::FromStr;
use uuid::Uuid;

#[derive(Clone, Debug)]
pub struct RequestIdentity {
    pub access: RequestAccess,
    pub resource: ResourceUrn,
    pub(super) environment: Option<String>,
}

impl RequestIdentity {
    /// Protocol adapters may carry this value only after Authguard verification.
    pub fn to_verified_value(&self) -> serde_json::Value {
        serde_json::json!({"principal_id":self.access.principal_id,"action":self.access.action,
            "resource_urn":self.access.resource_urn,"allow":self.access.grants.allow_resource_urns,"deny":self.access.grants.deny_resource_urns,
            "policies":self.access.grants.policies,"environment":self.environment})
    }

    pub fn from_verified_value(value: serde_json::Value) -> Result<Self> {
        let mut identity = Self::new(RequestAccess {
            principal_id: serde_json::from_value(value["principal_id"].clone())?,
            action: serde_json::from_value(value["action"].clone())?,
            resource_urn: serde_json::from_value(value["resource_urn"].clone())?,
            grants: AccessGrantSet::with_policies(
                serde_json::from_value(value["allow"].clone())?,
                serde_json::from_value(value["deny"].clone())?,
                serde_json::from_value(value["policies"].clone())?,
            ),
        })?;
        identity.environment = serde_json::from_value(value["environment"].clone())?;
        Ok(identity)
    }

    pub fn new(access: RequestAccess) -> Result<Self> {
        ensure!(!access.principal_id.is_empty(), "missing principal");
        let resource = ResourceUrn::from_str(&access.resource_urn)?;
        let denied = access
            .grants
            .deny_resource_urns
            .iter()
            .map(|pattern| UrnPattern::from_str(pattern))
            .collect::<Result<Vec<_>, _>>()?;
        let allowed = access
            .grants
            .allow_resource_urns
            .iter()
            .map(|pattern| UrnPattern::from_str(pattern))
            .collect::<Result<Vec<_>, _>>()?;
        ensure!(
            !denied.iter().any(|pattern| pattern.matches(&resource)),
            "resource denied"
        );
        ensure!(
            allowed.iter().any(|pattern| pattern.matches(&resource)),
            "resource not granted"
        );
        Ok(Self {
            access,
            resource,
            environment: None,
        })
    }

    pub fn principal_id(&self) -> &str {
        &self.access.principal_id
    }
    pub fn tenant_id(&self) -> &str {
        &self.resource.resource_type
    }

    pub fn require_tenant(&self, tenant_id: Uuid) -> Result<()> {
        ensure!(self.tenant_id() == tenant_id.to_string(), "tenant binding mismatch");
        Ok(())
    }
    pub fn require_workflow(&self, env: &str, workflow_id: Option<Uuid>) -> Result<()> {
        self.require_resource(
            env,
            "workflow",
            &workflow_id.map(|id| id.to_string()).unwrap_or_else(|| "new".into()),
        )
    }

    pub fn require_resource(&self, env: &str, domain: &str, id: &str) -> Result<()> {
        sigbot_types::messager::topic::MessageScope {
            env: env.to_owned(),
            tenant_id: self.tenant_id().parse()?,
        }
        .validate()?;
        if !self.access.grants.policies.is_empty() {
            ensure!(self.environment.as_deref() == Some(env), "environment mismatch");
            ensure!(
                self.access.grants.policies.iter().any(|policy| {
                    policy.resource_filter.is_none()
                        && policy.row_constraints.iter().all(|(key, value)| match key.as_str() {
                            "tenant_id" => value == self.tenant_id(),
                            "project_id" => domain == "workflow" && value == id,
                            _ => false,
                        })
                }),
                "resource scope denied"
            );
            return Ok(());
        }
        let mut resource = self.resource.clone();
        resource.path = vec!["environment".into(), env.into(), domain.into(), id.into()];
        let allowed = self
            .access
            .grants
            .allow_resource_urns
            .iter()
            .map(|value| UrnPattern::from_str(value))
            .collect::<Result<Vec<_>, _>>()?;
        let denied = self
            .access
            .grants
            .deny_resource_urns
            .iter()
            .map(|value| UrnPattern::from_str(value))
            .collect::<Result<Vec<_>, _>>()?;
        ensure!(
            allowed.iter().any(|pattern| pattern.matches(&resource))
                && !denied.iter().any(|pattern| pattern.matches(&resource)),
            "resource scope denied"
        );
        Ok(())
    }
}

#[derive(Clone, Debug, serde::Deserialize)]
pub struct ScopeQuery {
    pub env: String,
}

impl ScopeQuery {
    pub fn authorize(&self, identity: &RequestIdentity, domain: &str) -> Result<Uuid> {
        identity.require_resource(&self.env, domain, "all")?;
        Ok(identity.tenant_id().parse()?)
    }
}
