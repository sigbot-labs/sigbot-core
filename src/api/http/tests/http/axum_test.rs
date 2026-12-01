use sigbot_http::http::IHttpApi;
use sigbot_http::http::SigbotPlatformApiServer;

fn assert_http_provider<T: IHttpApi>() {}

#[test]
fn platform_api_implements_http_provider() {
    assert_http_provider::<SigbotPlatformApiServer>();
}
