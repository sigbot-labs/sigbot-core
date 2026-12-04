"""Real Envoy data-plane configuration for Docker, sharing Authguard's Helm runtime."""

import yaml


class AuthguardDocker:
    @staticmethod
    def configure(context, directory, runtime):
        (directory / "authguard.yaml").write_text(yaml.safe_dump(runtime))
        domain = context.config["deployment"]["authguard"]["domain"]
        issuer = context.endpoint("gateway")
        disabled = {
            "envoy.filters.http.ext_authz": {
                "@type": "type.googleapis.com/envoy.extensions.filters.http.ext_authz.v3.ExtAuthzPerRoute",
                "disabled": True,
            },
            "envoy.filters.http.jwt_authn": {
                "@type": "type.googleapis.com/envoy.extensions.filters.http.jwt_authn.v3.PerRouteConfig",
                "disabled": True,
            },
        }
        routes = []
        for path in ("/auth/login", "/auth/oidc/callback", "/auth/account/security"):
            routes.append(
                {
                    "match": {
                        "path": path,
                        "headers": [
                            {"name": ":method", "string_match": {"exact": "GET"}}
                        ],
                    },
                    "route": {"cluster": "authguard-web"},
                    "typed_per_filter_config": disabled,
                }
            )
        routes.append(
            {
                "match": {"prefix": "/auth/management/"},
                "route": {"cluster": "authguard-api", "prefix_rewrite": "/"},
                "typed_per_filter_config": disabled,
            }
        )
        for prefix, cluster in (
            ("/auth/assets/", "authguard-web"),
            ("/auth/", "authguard-authn"),
            ("/.well-known/", "authguard-authn"),
        ):
            entry = {
                "match": {"prefix": prefix},
                "route": {"cluster": cluster},
                "typed_per_filter_config": disabled,
            }
            routes.append(entry)
        routes.append(
            {"match": {"prefix": "/api/"}, "route": {"cluster": "sigbot-api"}}
        )
        routes.append(
            {
                "match": {"prefix": "/"},
                "route": {"cluster": "sigbot-web"},
                "typed_per_filter_config": disabled,
            }
        )
        jwt = {
            "name": "envoy.filters.http.jwt_authn",
            "typed_config": {
                "@type": "type.googleapis.com/envoy.extensions.filters.http.jwt_authn.v3.JwtAuthentication",
                "providers": {
                    "authguard-authn": {
                        "issuer": issuer,
                        "audiences": ["sigbot"],
                        "from_headers": [
                            {"name": "authorization", "value_prefix": "Bearer "}
                        ],
                        "from_cookies": ["authguard_token"],
                        "forward": True,
                        "payload_in_metadata": "authguard-authn",
                        "remote_jwks": {
                            "http_uri": {
                                "uri": "http://sigbot-authguard-authn:8082/auth/oidc/jwks",
                                "cluster": "authguard-authn",
                                "timeout": "5s",
                            },
                            "cache_duration": "300s",
                        },
                    }
                },
                "rules": [
                    {
                        "match": {"prefix": "/api/"},
                        "requires": {"provider_name": "authguard-authn"},
                    }
                ],
            },
        }
        authorization = {
            "name": "envoy.filters.http.ext_authz",
            "typed_config": {
                "@type": "type.googleapis.com/envoy.extensions.filters.http.ext_authz.v3.ExtAuthz",
                "transport_api_version": "V3",
                "failure_mode_allow": False,
                "grpc_service": {
                    "envoy_grpc": {"cluster_name": "authguard-check"},
                    "timeout": "5s",
                },
                "metadata_context_namespaces": ["envoy.filters.http.jwt_authn"],
            },
        }
        connection = {
            "@type": "type.googleapis.com/envoy.extensions.filters.network.http_connection_manager.v3.HttpConnectionManager",
            "stat_prefix": "sigbot_gateway",
            "codec_type": "AUTO",
            "route_config": {
                "name": "sigbot",
                "virtual_hosts": [
                    {
                        "name": "sigbot",
                        "domains": [domain, domain + ":*"],
                        "routes": routes,
                    }
                ],
            },
            "http_filters": [
                jwt,
                authorization,
                {
                    "name": "envoy.filters.http.router",
                    "typed_config": {
                        "@type": "type.googleapis.com/envoy.extensions.filters.http.router.v3.Router"
                    },
                },
            ],
        }
        listener = {
            "name": "https",
            "address": {"socket_address": {"address": "0.0.0.0", "port_value": 8443}},
            "filter_chains": [
                {
                    "filters": [
                        {
                            "name": "envoy.filters.network.http_connection_manager",
                            "typed_config": connection,
                        }
                    ],
                    "transport_socket": {
                        "name": "envoy.transport_sockets.tls",
                        "typed_config": {
                            "@type": "type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.DownstreamTlsContext",
                            "common_tls_context": {
                                "tls_certificates": [
                                    {
                                        "certificate_chain": {
                                            "filename": "/tls/gateway.crt"
                                        },
                                        "private_key": {"filename": "/tls/gateway.key"},
                                    }
                                ]
                            },
                        },
                    },
                }
            ],
        }
        clusters = []
        for name, host, port in (
            ("authguard-authn", "sigbot-authguard-authn", 8082),
            ("authguard-web", "sigbot-authguard-web", 8080),
            ("authguard-api", "sigbot-authguard", 9090),
            ("authguard-check", "sigbot-authguard", 8080),
            ("sigbot-api", "sigbot-api", 9000),
            ("sigbot-web", "web", 8080),
        ):
            cluster = {
                "name": name,
                "type": "STRICT_DNS",
                "connect_timeout": "5s",
                "load_assignment": {
                    "cluster_name": name,
                    "endpoints": [
                        {
                            "lb_endpoints": [
                                {
                                    "endpoint": {
                                        "address": {
                                            "socket_address": {
                                                "address": host,
                                                "port_value": port,
                                            }
                                        }
                                    }
                                }
                            ]
                        }
                    ],
                },
            }
            if name == "authguard-check":
                cluster["http2_protocol_options"] = {}
            clusters.append(cluster)
        (directory / "envoy.yaml").write_text(
            yaml.safe_dump(
                {"static_resources": {"listeners": [listener], "clusters": clusters}}
            )
        )
