import { useEffect, useRef, useState } from "react";
import {
  Activity,
  ArrowUpRight,
  Bell,
  Blocks,
  ChevronDown,
  CircleHelp,
  Database,
  GitBranch,
  LayoutDashboard,
  LogOut,
  Menu,
  ShieldCheck,
  Wallet,
  KeyRound,
  BrainCircuit,
  X,
} from "lucide-react";
import { AuthguardRuntime } from "./lib/authguard";
import { Api, useRemote } from "./lib/api";
import { WorkspaceNavigation } from "./lib/navigation";
import {
  WorkspaceContext,
  WorkspaceEnvironment,
  useScope,
} from "./lib/workspace";
import {
  PreferencesStore,
  type Language,
  type Theme,
  type TradingMode,
} from "./lib/preferences";
import { AuthguardMenuItem } from "./components/authguard-menu";
import { PersonalSettings } from "./components/personal-settings";
import { i18n, t } from "./lib/i18n";
import { useTranslation } from "react-i18next";
import type {
  DeploymentEnvironment,
  AuthguardSession,
  Identity,
  Notification,
  PageName,
} from "./lib/types";
import { Overview } from "./domains/overview";
import { Market } from "./domains/market";
import { Workflows } from "./domains/workflows";
import { Connections } from "./domains/connections";
import { Workers } from "./domains/workers";
import { AccessManagement } from "./domains/access-management";
import { ManagementProvider, useManagement } from "./lib/management";
import { Badge, DateText } from "./components/shared";

const navigation = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "market", label: "市场行情", icon: Activity },
  { id: "workflows", label: "Workflow", icon: GitBranch },
  { id: "sources", label: "数据源", icon: Database },
  { id: "exchanges", label: "交易所", icon: Wallet },
  { id: "access-management", label: "访问管理", icon: ShieldCheck },
] as const;
export default function App() {
  useTranslation();
  const [tradingMode, updateTradingMode] = useState<TradingMode>(() =>
    PreferencesStore.mode(),
  );
  const [language, updateLanguage] = useState<Language>(() =>
    PreferencesStore.language(),
  );
  const [theme, updateTheme] = useState<Theme>(() => PreferencesStore.theme());
  const setTradingMode = (mode: TradingMode) => {
    PreferencesStore.setMode(mode);
    updateTradingMode(mode);
  };
  const setLanguage = (value: Language) => {
    PreferencesStore.setLanguage(value);
    void i18n.changeLanguage(value);
    updateLanguage(value);
  };
  const setTheme = (value: Theme) => {
    PreferencesStore.setTheme(value);
    updateTheme(value);
  };
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.dataset.tradingMode = tradingMode;
    document.documentElement.lang = language === "zh" ? "zh-CN" : "en";
  }, [theme, tradingMode, language]);
  const [page, setPage] = useState<PageName>(() => WorkspaceNavigation.read());
  const [env, setEnv] = useState<DeploymentEnvironment>(() =>
    WorkspaceEnvironment.read(),
  );
  useEffect(() => WorkspaceEnvironment.persist(env), [env]);
  const [mobileNav, setMobileNav] = useState(false);
  const remoteMode =
    page === "access-management" ||
    page === "account-security" ||
    page === "profile";
  const managementMode = page === "access-management";
  const previousWorkspace = useRef<PageName>("overview");
  useEffect(() => {
    if (!remoteMode) previousWorkspace.current = page;
  }, [page, remoteMode]);
  const businessPage = remoteMode ? previousWorkspace.current : page;
  const returnToWorkspace = () => {
    location.hash = previousWorkspace.current;
  };

  useEffect(() => {
    const navigate = () => {
      setPage(WorkspaceNavigation.read());
      setMobileNav(false);
    };
    window.addEventListener("hashchange", navigate);
    return () => window.removeEventListener("hashchange", navigate);
  }, []);
  const current =
    navigation.find((item) => item.id === page) ??
    (page === "access-management"
      ? { id: page, label: "Access Management", icon: ShieldCheck }
      : page === "account-security"
        ? { id: page, label: t("账户与安全"), icon: ShieldCheck }
        : page === "profile"
          ? { id: page, label: t("个人资料"), icon: ShieldCheck }
          : { id: "workers", label: t("租户运行资源"), icon: Blocks });
  return (
    <WorkspaceContext.Provider
      value={{
        env,
        setEnv,
        tradingMode,
        setTradingMode,
        language,
        setLanguage,
        theme,
        setTheme,
      }}
    >
      <ManagementProvider>
        <div
          className={managementMode ? "app-shell management-mode" : "app-shell"}
        >
          {!managementMode && (
            <aside className={`sidebar ${mobileNav ? "open" : ""}`}>
              <a
                className="brand"
                href="#overview"
                aria-label={t("Sigbot 首页")}
              >
                <span className="brand-symbol">
                  <BrainCircuit size={25} />
                </span>
                <span>
                  sigbot<span className="brand-period">.</span>
                </span>
              </a>
              <div className="workspace-switch">
                <span className="workspace-avatar">S</span>
                <div>
                  <strong>{t("量化工作台")}</strong>
                  <small>QUANT · AI · EXECUTION</small>
                </div>
                <ChevronDown size={14} />
              </div>
              <div className="nav-caption">WORKSPACE</div>
              <nav aria-label={t("主导航")}>
                {navigation
                  .filter(
                    ({ id }) =>
                      id !== "access-management" || AuthguardRuntime.enabled,
                  )
                  .map(({ id, label, icon: Icon }) => (
                    <a
                      className={page === id ? "active" : ""}
                      href={`#${id}`}
                      aria-current={page === id ? "page" : undefined}
                      key={id}
                    >
                      <Icon size={18} />
                      <span>{t(label)}</span>
                      {page === id && <span className="nav-active-dot" />}
                    </a>
                  ))}
              </nav>
              <div className="sidebar-bottom">
                <div className="boundary-note">
                  <ShieldCheck size={18} />
                  <strong>{t("明确边界，稳健执行")}</strong>
                  <p>
                    {t("身份、环境与账户隔离")}
                    <br />
                    {t("贯穿每次策略运行")}
                  </p>
                </div>
                <a
                  className="help-link"
                  href="https://github.com/wl4g/sigbot"
                  rel="noreferrer"
                  target="_blank"
                >
                  <CircleHelp size={16} />
                  {t("文档与帮助")}
                  <ArrowUpRight size={13} />
                </a>
                <div className="sidebar-version">
                  <span className="status-dot" />
                  SIGBOT INTELLIGENCE <span>v2</span>
                </div>
              </div>
            </aside>
          )}
          <div className="workspace-main">
            <header className="topbar">
              {!managementMode && (
                <button
                  className="icon-button mobile-menu"
                  aria-label={t("展开导航")}
                  onClick={() => setMobileNav((value) => !value)}
                >
                  <Menu size={20} />
                </button>
              )}
              <div className="breadcrumb">
                Quant Workspace <span>/</span>
                <strong>{t(current.label)}</strong>
              </div>
              <div className="topbar-right">
                <label className="scope-control">
                  {t("部署环境")}
                  <select
                    aria-label={t("当前部署环境")}
                    value={env}
                    onChange={(event) =>
                      setEnv(event.target.value as DeploymentEnvironment)
                    }
                  >
                    {WorkspaceEnvironment.choices(env).map((value) => (
                      <option key={value} value={value}>
                        {value.toUpperCase()}
                      </option>
                    ))}
                  </select>
                </label>
                <span
                  className="trading-mode-badge"
                  data-testid="workspace-trading-mode"
                >
                  <ShieldCheck size={15} />
                  {tradingMode === "live"
                    ? t("Live · 实盘")
                    : t("Paper · 模拟")}
                </span>
                <HeaderMenus />
              </div>
            </header>
            <div
              id="main-content"
              className={remoteMode ? "remote-content" : undefined}
            >
              <main
                className="workspace-content"
                hidden={remoteMode}
                key={businessPage}
              >
                {businessPage === "overview" ? (
                  <Overview />
                ) : businessPage === "market" ? (
                  <Market />
                ) : businessPage === "workflows" ? (
                  <Workflows />
                ) : businessPage === "sources" ? (
                  <Connections kind="datafeed" />
                ) : businessPage === "exchanges" ? (
                  <Connections kind="exchange" />
                ) : (
                  <Workers />
                )}
                <footer className="workspace-footer">
                  <span>Precision · Intelligence · Execution</span>
                  <span>{t("可追溯 · 可重放 · 可验证")}</span>
                </footer>
              </main>
              {remoteMode && (
                <AccessManagement
                  key={page}
                  page={page}
                  onReturn={returnToWorkspace}
                />
              )}
            </div>
          </div>
        </div>
      </ManagementProvider>
    </WorkspaceContext.Provider>
  );
}

function HeaderMenus() {
  const scope = useScope();
  const management = useManagement();
  const identity = useRemote<AuthguardSession | Identity | null>(
    AuthguardRuntime.usesHostedSession ? "/auth/session" : "/api/v1/identity",
    null,
    {
      scope: "origin",
    },
  );
  const principal =
    identity.data &&
    ("principal" in identity.data
      ? identity.data.principal.principalId
      : identity.data.principal_id);
  const notifications = useRemote<{ data: Notification[] }>(
    `/api/v1/notifications?${scope.query}`,
    { data: [] },
  );
  const headerRef = useRef<HTMLDivElement>(null);
  const profileRef = useRef<HTMLButtonElement>(null);
  const [menu, setMenu] = useState<"notifications" | "profile" | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMenu(null);
        if (menu === "profile") profileRef.current?.focus();
      }
    };
    const outside = (event: PointerEvent) => {
      const path = event.composedPath();
      if (path.includes(headerRef.current as EventTarget)) return;
      if (
        path.some(
          (node) =>
            node instanceof Element && node.matches(".live-confirmation"),
        )
      )
        return;
      setMenu(null);
    };
    window.addEventListener("keydown", close);
    window.addEventListener("pointerdown", outside);
    return () => {
      window.removeEventListener("keydown", close);
      window.removeEventListener("pointerdown", outside);
    };
  }, [menu]);
  async function read(notification: Notification) {
    try {
      await Api.save(`/api/v1/notifications/read?${scope.query}`, {
        run_id: notification.run_id,
        seq: notification.seq,
        producer_node_id: notification.producer_node_id,
        recipient: notification.recipient,
      });
      notifications.refresh();
    } catch (error) {
      setError(error instanceof Error ? error.message : t("更新失败"));
    }
  }
  async function logout() {
    await AuthguardRuntime.signOut();
    scope.setTradingMode("paper");
    management.clear();
    if (AuthguardRuntime.usesHostedSession)
      location.assign(
        WorkspaceNavigation.loginUrl(scope.language, scope.theme),
      );
  }
  const [localToken, setLocalToken] = useState("");
  return (
    <div className="header-menus" ref={headerRef}>
      <button
        className={`icon-button bell ${menu === "notifications" ? "selected" : ""}`}
        aria-label={t("通知")}
        aria-expanded={menu === "notifications"}
        onClick={() => {
          setMenu(menu === "notifications" ? null : "notifications");
          notifications.refresh();
        }}
      >
        <Bell size={19} />
        {notifications.data.data.some((item) => !item.read) && (
          <span className="notification-dot" />
        )}
      </button>
      <button
        ref={profileRef}
        className="profile-button"
        aria-label={t("个人菜单")}
        aria-expanded={menu === "profile"}
        onClick={() => setMenu(menu === "profile" ? null : "profile")}
      >
        <span>{principal?.slice(0, 1).toUpperCase() ?? "S"}</span>
        <ChevronDown size={13} />
      </button>
      {menu === "notifications" && (
        <section
          role="dialog"
          aria-label={t("通知中心")}
          className="header-popover notifications"
        >
          <div className="section-heading">
            <div>
              <h2>{t("通知中心")}</h2>
              <p>{t("开平仓、清算与运行状态")}</p>
            </div>
            <button
              className="icon-button"
              aria-label={t("关闭通知")}
              onClick={() => setMenu(null)}
            >
              <X size={16} />
            </button>
          </div>
          {notifications.error ? (
            <p className="inline-error">{notifications.error}</p>
          ) : notifications.data.data.length ? (
            notifications.data.data.map((item) => (
              <article
                className="notification-item"
                key={`${item.run_id}-${item.producer_node_id}-${item.seq}-${item.channel}-${item.recipient}`}
                data-testid={
                  "notification-" +
                  [
                    item.run_id,
                    item.producer_node_id,
                    item.seq,
                    encodeURIComponent(item.recipient),
                  ].join("-")
                }
              >
                <div>
                  <strong>{item.title}</strong>
                  <Badge value={item.status} />
                </div>
                <p>{item.body}</p>
                <small>
                  <DateText value={item.event_time} />
                </small>
                {!item.read && (
                  <button className="text-button" onClick={() => read(item)}>
                    {t("标为已读")}
                  </button>
                )}
              </article>
            ))
          ) : (
            <div className="notification-empty">
              <Bell size={26} />
              <strong>{t("暂无通知")}</strong>
              <p>{t("新的执行与风险事件会显示在这里。")}</p>
            </div>
          )}
        </section>
      )}
      {menu === "profile" && (
        <section
          className="header-popover profile-menu"
          role="menu"
          aria-label={t("账户菜单")}
        >
          <PersonalSettings />
          <div className="profile-summary">
            <strong title={principal ?? undefined}>
              {principal ?? t("尚未登录")}
            </strong>
            {identity.data && <small>{t("已登录")}</small>}
          </div>
          {AuthguardRuntime.enabled && (
            <>
              <AuthguardMenuItem
                kind="profile"
                onActivate={() => {
                  location.hash = "profile";
                  setMenu(null);
                }}
              />
              <a
                role="menuitem"
                href="#account-security"
                onClick={() => setMenu(null)}
              >
                <ShieldCheck size={16} />
                {t("账户与安全")}
              </a>
              <AuthguardMenuItem
                kind="access"
                onActivate={() => {
                  location.hash = "access-management";
                  setMenu(null);
                }}
              />
              <button
                role="menuitem"
                data-testid="management-credentials-menu"
                onClick={() => {
                  setMenu(null);
                  management.requestCredentials();
                }}
              >
                <KeyRound size={16} />
                {t("管理凭据")}
              </button>
            </>
          )}
          <a role="menuitem" href="#workers" onClick={() => setMenu(null)}>
            <Blocks size={16} />
            {t("租户运行资源")}
          </a>
          {AuthguardRuntime.enabled ? (
            identity.data ? (
              <AuthguardMenuItem kind="signOut" onSignOut={logout} />
            ) : (
              <a
                role="menuitem"
                href={WorkspaceNavigation.loginUrl(scope.language, scope.theme)}
                onClick={(event) => {
                  if (AuthguardRuntime.usesHostedSession) return;
                  event.preventDefault();
                  void AuthguardRuntime.signIn(event.currentTarget.href).catch(
                    () => setError(t("登录失败")),
                  );
                }}
              >
                <LogOut size={16} />
                {t("登录工作台")}
              </a>
            )
          ) : AuthguardRuntime.accessToken && identity.data ? (
            <button role="menuitem" onClick={logout}>
              <LogOut size={16} />
              {t("退出登录")}
            </button>
          ) : (
            <form
              className="profile-local-sign-in"
              onSubmit={(event) => {
                event.preventDefault();
                AuthguardRuntime.setToken(localToken.trim());
                setLocalToken("");
              }}
            >
              <label>
                {t("访问令牌")}
                <input
                  type="password"
                  autoComplete="off"
                  required
                  value={localToken}
                  onChange={(event) => setLocalToken(event.target.value)}
                />
              </label>
              {AuthguardRuntime.accessToken && identity.error && (
                <span className="form-error" role="alert">
                  {identity.error}
                </span>
              )}
              <button className="primary-button" type="submit">
                {t("登录工作台")}
              </button>
            </form>
          )}
          {error && <p className="form-error">{error}</p>}
        </section>
      )}
    </div>
  );
}
