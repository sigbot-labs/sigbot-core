//! Official Redis image startup shared with the platform chart's recovery hook.
pub struct RedisRuntime;

impl RedisRuntime {
    pub const PROGRAM: &'static str = include_str!("redis/cluster.sh");

    pub fn command() -> Vec<String> {
        vec![
            "/bin/sh".into(),
            "-ec".into(),
            Self::PROGRAM.into(),
            "--".into(),
            "serve".into(),
        ]
    }

    pub const HEALTHCHECK: &'static str = "redis-cli --raw cluster info | grep -q '^cluster_state:ok'";
}
