use sigbot_core::config::config::{AppConfig, AppConfigProperties};
use sigbot_http::swagger::SwaggerHttpApi;

struct SwaggerFixture;

impl SwaggerFixture {
    fn document() -> serde_json::Value {
        let mut properties = AppConfigProperties::default();
        properties.server.context_path = Some("/sigbot".into());
        serde_json::to_value(SwaggerHttpApi::document(&AppConfig::new(&properties))).unwrap()
    }
}

#[test]
fn document_covers_current_scoped_api_and_security() {
    let document = SwaggerFixture::document();
    for domain in sigbot_types::domain::Domain::ALL {
        let path = format!("/sigbot/api/v1/{}", domain.collection());
        assert!(document["paths"][&path]["get"].is_object());
        assert!(document["paths"][&path]["post"].is_object());
        assert!(document["paths"][format!("{path}/{{id}}")]["put"].is_object());
    }
    assert!(document["components"]["schemas"]["ResourceCommand"].is_object());
    assert!(document["components"]["schemas"]["Domain"].is_object());
    assert!(document["components"]["schemas"]["ResourceOperation"].is_object());
    assert_eq!(
        document["components"]["securitySchemes"]["authguard_bearer"]["scheme"],
        "bearer"
    );
    for action in ["start", "stop"] {
        let operation = &document["paths"][format!("/sigbot/api/v1/workflows/{{id}}/{action}")]["post"];
        assert_eq!(operation["operationId"], format!("workflow_{action}"));
        assert!(operation["responses"]["202"].is_object());
        assert!(operation["requestBody"].is_null());
    }
    for path in [
        "/api/v1/overview",
        "/api/v1/market",
        "/api/v1/notifications",
        "/api/v1/workflows/{id}/events",
    ] {
        assert!(document["paths"][format!("/sigbot{path}")]["get"].is_object());
    }
    assert!(document["paths"]["/sigbot/api/v1/notifications/read"]["post"]["requestBody"].is_object());
    assert!(document["components"]["schemas"]["InAppNotificationKey"].is_object());
}

#[test]
fn vendored_swagger_ui_archive_is_present() {
    let archive = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src/swagger/swagger-ui-5.17.14.zip");
    assert!(archive.is_file());
    assert!(archive.metadata().unwrap().len() > 1_000_000);
}
