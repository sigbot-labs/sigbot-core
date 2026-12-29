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
        for path in (
            "/auth/login",
            "/auth/register",
            "/auth/activate",
            "/auth/oidc/callback",
            "/auth/account/security",
            "/auth/profile",
        ):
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
                "route": {
                    "cluster": "authguard-api",
                    "prefix_rewrite": "/",
                    "timeout": "60s",
                },
                "typed_per_filter_config": disabled,
            }
        )
        for prefix, route in (
            ("/auth/assets/", {"cluster": "authguard-web"}),
            ("/auth/", {"cluster": "authguard-authn", "timeout": "60s"}),
            ("/.well-known/", {"cluster": "authguard-authn"}),
        ):
            entry = {
                "match": {"prefix": prefix},
                "route": route,
                "typed_per_filter_config": disabled,
            }
            routes.append(entry)
        for prefix in ("/api/", "/internal/"):
            routes.append(
                {
                    "match": {"prefix": prefix},
                    "route": {"cluster": "sigbot-api", "timeout": "0s"},
                }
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
                                "uri": "https://sigbot-authguard-authn:8082/auth/oidc/jwks",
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
                    },
                    {
                        "match": {"prefix": "/internal/"},
                        "requires": {"provider_name": "authguard-authn"},
                    },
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
            "upgrade_configs": [{"upgrade_type": "websocket"}],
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
            "address": {
                "socket_address": {
                    "address": "0.0.0.0",
                    "port_value": context.config["deployment"]["authguard"][
                        "gateway_port"
                    ],
                }
            },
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
                                            "filename": "/tls/tls.crt"
                                        },
                                        "private_key": {"filename": "/tls/tls.key"},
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
                "connect_timeout": "15s",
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
            cluster["transport_socket"] = {
                "name": "envoy.transport_sockets.tls",
                "typed_config": {
                    "@type": "type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.UpstreamTlsContext",
                    "sni": host,
                    "common_tls_context": {
                        "validation_context": {
                            "trusted_ca": {"filename": "/tls/ca.crt"},
                            "match_typed_subject_alt_names": [
                                {"san_type": "DNS", "matcher": {"exact": host}}
                            ],
                        },
                        **(
                            {"alpn_protocols": ["h2"]}
                            if name == "authguard-check"
                            else {}
                        ),
                    },
                },
            }
            if name == "authguard-check":
                cluster["http2_protocol_options"] = {}
            clusters.append(cluster)
        redirect = {
            "name": "http-redirect",
            "address": {"socket_address": {"address": "0.0.0.0", "port_value": 8080}},
            "filter_chains": [
                {
                    "filters": [
                        {
                            "name": "envoy.filters.network.http_connection_manager",
                            "typed_config": {
                                "@type": connection["@type"],
                                "stat_prefix": "https_redirect",
                                "route_config": {
                                    "name": "redirect",
                                    "virtual_hosts": [
                                        {
                                            "name": "sigbot",
                                            "domains": [domain, domain + ":*"],
                                            "routes": [
                                                {
                                                    "match": {"prefix": "/"},
                                                    "redirect": {
                                                        "https_redirect": True,
                                                        "response_code": "PERMANENT_REDIRECT",
                                                        "port_redirect": context.config[
                                                            "deployment"
                                                        ]["authguard"]["gateway_port"],
                                                    },
                                                }
                                            ],
                                        }
                                    ],
                                },
                                "http_filters": [connection["http_filters"][-1]],
                            },
                        }
                    ]
                }
            ],
        }
        (directory / "envoy.yaml").write_text(
            yaml.safe_dump(
                {
                    "static_resources": {
                        "listeners": [listener, redirect],
                        "clusters": clusters,
                    }
                }
            )
        )
