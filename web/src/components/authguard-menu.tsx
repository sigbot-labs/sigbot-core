import { AuthguardRuntime } from "../lib/authguard";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { useScope } from "../lib/workspace";
import { t } from "../lib/i18n";
import { RemoteBoundary } from "./remote-boundary";
import style from "./authguard-menu.css?inline";

const Remote = {
  profile: lazy(() =>
    AuthguardRuntime.load<typeof import("authguard/ProfileMenuItem")>(
      "authguard/ProfileMenuItem",
    ),
  ),
  language: lazy(() =>
    AuthguardRuntime.load<typeof import("authguard/LanguageMenuItem")>(
      "authguard/LanguageMenuItem",
    ),
  ),
  theme: lazy(() =>
    AuthguardRuntime.load<typeof import("authguard/ThemeMenuItem")>(
      "authguard/ThemeMenuItem",
    ),
  ),
  access: lazy(() =>
    AuthguardRuntime.load<typeof import("authguard/AccessManagementMenuItem")>(
      "authguard/AccessManagementMenuItem",
    ),
  ),
  token: lazy(() =>
    AuthguardRuntime.load<typeof import("authguard/ApiTokenMenuItem")>(
      "authguard/ApiTokenMenuItem",
    ),
  ),
  signOut: lazy(() =>
    AuthguardRuntime.load<typeof import("authguard/SignOutMenuItem")>(
      "authguard/SignOutMenuItem",
    ),
  ),
};
type MenuProps =
  | { kind: "language" | "theme" }
  | { kind: "access" | "profile"; onActivate: () => void }
  | { kind: "token"; token: string; onToken: (value: string) => void }
  | { kind: "signOut"; onSignOut: () => Promise<void> };

/** Compose released controls; presentation stays scoped to each menu's open shadow root. */
export function AuthguardMenuItem(props: MenuProps) {
  const scope = useScope();
  const [failure, setFailure] = useState("");
  const [pending, setPending] = useState(false);
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(style);
    const roots = new Set<ShadowRoot>();
    const decorate = () => {
      for (const element of host.current?.querySelectorAll(
        ".authguard-menu-host",
      ) ?? []) {
        const root = element.shadowRoot;
        if (root && !roots.has(root)) {
          root.adoptedStyleSheets = [...root.adoptedStyleSheets, sheet];
          roots.add(root);
        }
      }
    };
    const observer = new MutationObserver(decorate);
    if (host.current)
      observer.observe(host.current, { childList: true, subtree: true });
    decorate();
    return () => {
      observer.disconnect();
      for (const root of roots)
        root.adoptedStyleSheets = root.adoptedStyleSheets.filter(
          (item) => item !== sheet,
        );
    };
  }, []);
  const common = {
    authguard_locale:
      scope.language === "zh" ? ("zh_CN" as const) : ("en_US" as const),
    authguard_theme: scope.theme,
    authguard_on_locale_change: (value: string) => {
      if (value === "zh_CN" || value === "en_US")
        scope.setLanguage(value === "zh_CN" ? "zh" : "en");
    },
    authguard_on_theme_change: (value: "light" | "dark" | "system") => {
      scope.setTheme(
        value === "system"
          ? matchMedia("(prefers-color-scheme: dark)").matches
            ? "dark"
            : "light"
          : value,
      );
    },
  };
  const fallback =
    props.kind === "signOut" ? (
      <>
        <button
          role="menuitem"
          data-testid="sign-out"
          disabled={pending}
          onClick={async () => {
            setPending(true);
            setFailure("");
            try {
              await props.onSignOut();
            } catch (cause) {
              setFailure(
                cause instanceof Error ? cause.message : t("退出登录失败"),
              );
            } finally {
              setPending(false);
            }
          }}
        >
          {t("退出登录")}
        </button>
        {failure && <span role="alert">{failure}</span>}
      </>
    ) : (
      <span className="remote-menu-unavailable" role="status">
        {t("菜单暂时无法加载")}
      </span>
    );
  return (
    <div
      ref={host}
      className="federated-menu-item"
      data-remote-menu={props.kind}
    >
      <RemoteBoundary fallback={fallback}>
        <Suspense
          fallback={
            <span className="remote-menu-unavailable" role="status">
              {t("正在加载…")}
            </span>
          }
        >
          {props.kind === "language" && <Remote.language {...common} />}
          {props.kind === "theme" && <Remote.theme {...common} />}
          {props.kind === "profile" && (
            <Remote.profile
              {...common}
              authguard_on_profile={props.onActivate}
            />
          )}
          {props.kind === "access" && (
            <Remote.access
              {...common}
              authguard_on_access_management={props.onActivate}
            />
          )}
          {props.kind === "token" && (
            <Remote.token
              {...common}
              authguard_api_token={props.token}
              authguard_on_api_token_change={props.onToken}
            />
          )}
          {props.kind === "signOut" && (
            <Remote.signOut
              {...common}
              authguard_on_sign_out={props.onSignOut}
            />
          )}
        </Suspense>
      </RemoteBoundary>
    </div>
  );
}
