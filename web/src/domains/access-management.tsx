import { lazy, Suspense } from "react";
import { RemoteBoundary } from "../components/remote-boundary";
import { useScope } from "../lib/workspace";
import { useManagement } from "../lib/management";
import { useRemote } from "../lib/api";
import { t } from "../lib/i18n";
import { WorkspaceNavigation } from "../lib/navigation";
import type { AuthguardSession } from "../lib/types";

const Management = lazy(() => import("authguard/AccessManagement"));
const Security = lazy(() => import("authguard/AccountSecurity"));

export function AccessManagement({
  security = false,
  onReturn,
}: {
  security?: boolean;
  onReturn: () => void;
}) {
  const scope = useScope();
  const management = useManagement();
  const session = useRemote<AuthguardSession | null>("/auth/session", null, {
    scope: "origin",
  });
  const Remote = security ? Security : Management;
  if (session.error)
    return (
      <section className="panel access-session-error">
        <h1>{t("登录会话需要更新")}</h1>
        <a
          className="primary-button"
          href={WorkspaceNavigation.loginUrl(scope.language, scope.theme)}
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
            <Remote
              authguard_locale={scope.language === "zh" ? "zh_CN" : "en_US"}
              authguard_theme={scope.theme}
              authguard_api_token={management.token}
              authguard_on_return={onReturn}
            />
          </Suspense>
        </RemoteBoundary>
      )}
    </section>
  );
}
