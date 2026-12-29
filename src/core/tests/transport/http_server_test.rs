//! Real listener tests for server identity verification and graceful shutdown.
use anyhow::Result;
use axum::{routing::get, Router};
use openssl::{
    asn1::Asn1Time,
    bn::BigNum,
    hash::MessageDigest,
    pkey::PKey,
    rsa::Rsa,
    x509::{
        extension::{BasicConstraints, ExtendedKeyUsage, KeyUsage, SubjectAlternativeName},
        X509NameBuilder, X509,
    },
};
use sigbot_core::{config::config::ServerTlsProperties, transport::http_server::HttpServer};
use std::{path::PathBuf, time::Duration};
use tokio::{net::TcpListener, sync::oneshot};

struct Identity {
    directory: PathBuf,
    certificate: Vec<u8>,
}

impl Identity {
    fn new() -> Result<Self> {
        let directory = std::env::temp_dir().join(format!("sigbot-server-tls-{}", uuid::Uuid::now_v7()));
        std::fs::create_dir(&directory)?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&directory, std::fs::Permissions::from_mode(0o700))?;
        }
        let key = PKey::from_rsa(Rsa::generate(2048)?)?;
        let mut name = X509NameBuilder::new()?;
        name.append_entry_by_text("CN", "localhost")?;
        let name = name.build();
        let authority = PKey::from_rsa(Rsa::generate(2048)?)?;
        let mut issuer_name = X509NameBuilder::new()?;
        issuer_name.append_entry_by_text("CN", "Sigbot test authority")?;
        let issuer_name = issuer_name.build();
        let mut ca = X509::builder()?;
        ca.set_version(2)?;
        ca.set_serial_number(BigNum::from_u32(1)?.to_asn1_integer()?.as_ref())?;
        ca.set_subject_name(&issuer_name)?;
        ca.set_issuer_name(&issuer_name)?;
        ca.set_pubkey(&authority)?;
        ca.set_not_before(Asn1Time::days_from_now(0)?.as_ref())?;
        ca.set_not_after(Asn1Time::days_from_now(1)?.as_ref())?;
        ca.append_extension(BasicConstraints::new().critical().ca().build()?)?;
        ca.append_extension(KeyUsage::new().critical().key_cert_sign().crl_sign().build()?)?;
        ca.sign(&authority, MessageDigest::sha256())?;
        let mut certificate = X509::builder()?;
        certificate.set_version(2)?;
        certificate.set_serial_number(BigNum::from_u32(2)?.to_asn1_integer()?.as_ref())?;
        certificate.set_subject_name(&name)?;
        certificate.set_issuer_name(&issuer_name)?;
        certificate.set_pubkey(&key)?;
        certificate.set_not_before(Asn1Time::days_from_now(0)?.as_ref())?;
        certificate.set_not_after(Asn1Time::days_from_now(1)?.as_ref())?;
        certificate.append_extension(BasicConstraints::new().critical().build()?)?;
        certificate.append_extension(
            KeyUsage::new()
                .critical()
                .digital_signature()
                .key_encipherment()
                .build()?,
        )?;
        certificate.append_extension(ExtendedKeyUsage::new().server_auth().build()?)?;
        let names = SubjectAlternativeName::new()
            .dns("localhost")
            .build(&certificate.x509v3_context(None, None))?;
        certificate.append_extension(names)?;
        certificate.sign(&authority, MessageDigest::sha256())?;
        let certificate = certificate.build().to_pem()?;
        std::fs::write(directory.join("tls.crt"), &certificate)?;
        std::fs::write(directory.join("tls.key"), key.private_key_to_pem_pkcs8()?)?;
        Ok(Self {
            directory,
            certificate: ca.build().to_pem()?,
        })
    }

    fn configuration(&self) -> ServerTlsProperties {
        ServerTlsProperties {
            certificate_file: self.directory.join("tls.crt").to_string_lossy().into(),
            private_key_file: self.directory.join("tls.key").to_string_lossy().into(),
        }
    }
}

impl Drop for Identity {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.directory);
    }
}

#[tokio::test]
async fn https_requires_the_trusted_server_identity_and_shuts_down() -> Result<()> {
    let identity = Identity::new()?;
    let config = identity.configuration();
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    let port = listener.local_addr()?.port();
    let (stop, stopped) = oneshot::channel();
    let server = tokio::spawn(async move {
        HttpServer::serve(
            listener,
            Router::new().route("/", get(|| async { "verified" })),
            Some(&config),
            async {
                let _ = stopped.await;
            },
        )
        .await
    });
    let endpoint = format!("https://localhost:{port}/");
    let untrusted = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(2))
        .build()?;
    assert!(untrusted.get(&endpoint).send().await.is_err());
    assert!(untrusted.get(format!("http://127.0.0.1:{port}/")).send().await.is_err());
    let trusted = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(2))
        .add_root_certificate(reqwest::Certificate::from_pem(&identity.certificate)?)
        .build()?;
    assert_eq!(
        trusted.get(&endpoint).send().await?.error_for_status()?.text().await?,
        "verified"
    );
    assert!(trusted.get(format!("https://127.0.0.1:{port}/")).send().await.is_err());
    drop(trusted);
    stop.send(()).unwrap();
    tokio::time::timeout(Duration::from_secs(3), server).await???;
    Ok(())
}

#[tokio::test]
async fn listener_without_tls_preserves_plain_http_and_shutdown() -> Result<()> {
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    let endpoint = format!("http://{}/", listener.local_addr()?);
    let (stop, stopped) = oneshot::channel();
    let server = tokio::spawn(async move {
        HttpServer::serve(
            listener,
            Router::new().route("/", get(|| async { "ready" })),
            None,
            async {
                let _ = stopped.await;
            },
        )
        .await
    });
    let client = reqwest::Client::builder().no_proxy().build()?;
    assert_eq!(client.get(endpoint).send().await?.text().await?, "ready");
    drop(client);
    stop.send(()).unwrap();
    tokio::time::timeout(Duration::from_secs(3), server).await???;
    Ok(())
}
