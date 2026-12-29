import { AuthguardRuntime } from "../lib/authguard";
import { lazy, Suspense } from "react";
import { RemoteBoundary } from "../components/remote-boundary";
import { useScope } from "../lib/workspace";
import { useManagement } from "../lib/management";
import { useRemote } from "../lib/api";
import { t } from "../lib/i18n";
import { WorkspaceNavigation } from "../lib/navigation";
import type { AuthguardSession, Identity } from "../lib/types";

const Management = lazy(() =>
  AuthguardRuntime.load<typeof import("authguard/AccessManagement")>(
    "authguard/AccessManagement",
  ),
);
const Security = lazy(() =>
  AuthguardRuntime.load<typeof import("authguard/AccountSecurity")>(
    "authguard/AccountSecurity",
  ),
);

const Profile = lazy(() =>
  AuthguardRuntime.load<typeof import("authguard/Profile")>(
    "authguard/Profile",
  ),
);

export function AccessManagement({
  page,
  onReturn,
}: {
  page: "access-management" | "account-security" | "profile";
  onReturn: () => void;
}) {
  const scope = useScope();
  const management = useManagement();
  const session = useRemote<AuthguardSession | Identity | null>(
    AuthguardRuntime.usesHostedSession ? "/auth/session" : "/api/v1/identity",
    null,
    {
      scope: "origin",
    },
  );
  const Remote = page === "account-security" ? Security : Management;
  const ui = {
    authguard_locale:
      scope.language === "zh" ? ("zh_CN" as const) : ("en_US" as const),
    authguard_theme: scope.theme,
    authguard_on_return: onReturn,
    authguard_access_token: AuthguardRuntime.accessToken || undefined,
  };
  if (session.error)
    return (
      <section className="panel access-session-error">
        <h1>{t("登录会话需要更新")}</h1>
        <a
          className="primary-button"
          href={WorkspaceNavigation.loginUrl(scope.language, scope.theme)}
          onClick={(event) => {
            if (AuthguardRuntime.usesHostedSession) return;
            event.preventDefault();
            void AuthguardRuntime.signIn(event.currentTarget.href);
          }}
        >
          {t("登录工作台")}
        </a>
        <button className="text-button" onClick={onReturn}>
          {t("返回工作台")}
        </button>
      </section>
    );
  return (
    <section className="access-workspace" data-testid="access-workspace">
      {session.loading ? (
        <p role="status">{t("正在加载访问管理")}</p>
      ) : (
        <RemoteBoundary
          fallback={
            <section className="panel access-session-error" role="alert">
              <h1>{t("访问管理暂时无法加载")}</h1>
              <button className="primary-button" onClick={onReturn}>
                {t("返回工作台")}
              </button>
            </section>
          }
        >
          <Suspense fallback={<p role="status">{t("正在加载访问管理")}</p>}>
            {page === "profile" ? (
              <Profile {...ui} />
            ) : (
              <Remote {...ui} authguard_api_token={management.token} />
            )}
          </Suspense>
        </RemoteBoundary>
      )}
    </section>
  );
}
