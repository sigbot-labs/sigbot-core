//! Controller membership lifecycle; workflow ownership remains transactional domain state.
use anyhow::Result;
use sigbot_discovery::{IDiscovery, ServiceInstance};
use std::{sync::Arc, time::Duration};
use tokio::{sync::oneshot, task::JoinHandle};

pub struct ControllerPresence {
    stop: Option<oneshot::Sender<()>>,
    task: Option<JoinHandle<Result<()>>>,
}
impl ControllerPresence {
    pub async fn start(registry: Arc<dyn IDiscovery>, instance: ServiceInstance, ttl: u64) -> Result<Self> {
        registry.register(&instance).await?;
        let (stop, mut receiver) = oneshot::channel();
        let task = tokio::spawn(async move {
            let mut tick = tokio::time::interval(Duration::from_secs((ttl / 3).max(1)));
            tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
            loop {
                tokio::select! {
                    _=&mut receiver=>break,
                    _=tick.tick()=>{
                        let result=async {
                            if !registry.renew(&instance).await? {registry.register(&instance).await?;}
                            let members=registry.discover(&instance.service).await?;
                            metrics::gauge!("sigbot_controller_discovery_instances").set(members.len() as f64);
                            anyhow::Ok(())
                        }.await;
                        metrics::counter!("sigbot_controller_discovery_renew_total","outcome"=>if result.is_ok(){"success"}else{"failure"}).increment(1);
                        if let Err(error)=result {tracing::warn!(%error,"controller discovery renewal pending");}
                    }
                }
            }
            registry.deregister(&instance).await
        });
        Ok(Self {
            stop: Some(stop),
            task: Some(task),
        })
    }
    pub async fn close(mut self) -> Result<()> {
        if let Some(stop) = self.stop.take() {
            let _ = stop.send(());
        }
        match self.task.take() {
            Some(task) => task.await?,
            None => Ok(()),
        }
    }
}

impl Drop for ControllerPresence {
    fn drop(&mut self) {
        if let Some(stop) = self.stop.take() {
            let _ = stop.send(());
        }
    }
}
