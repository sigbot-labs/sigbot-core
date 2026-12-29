import { useState } from "react";
import { createPortal } from "react-dom";
import { ShieldAlert } from "lucide-react";
import { useScope } from "../lib/workspace";
import { t } from "../lib/i18n";
import { AuthguardRuntime } from "../lib/authguard";
import { AuthguardMenuItem } from "./authguard-menu";

export function PersonalSettings() {
  const scope = useScope();
  const [confirmLive, setConfirmLive] = useState(false);
  return (
    <>
      <div
        className="personal-setting mode-setting"
        role="group"
        aria-label={t("运行模式")}
        data-testid="profile-trading-mode"
      >
        <strong>{t("运行模式")}</strong>
        <div className="setting-options">
          <button
            role="menuitemradio"
            aria-checked={scope.tradingMode === "paper"}
            data-testid="set-paper-mode"
            onClick={() => scope.setTradingMode("paper")}
          >
            Paper
          </button>
          <button
            role="menuitemradio"
            aria-checked={scope.tradingMode === "live"}
            data-testid="set-live-mode"
            onClick={() => {
              if (scope.tradingMode !== "live") setConfirmLive(true);
            }}
          >
            Live
          </button>
        </div>
      </div>

      {AuthguardRuntime.enabled ? (
        <>
          <AuthguardMenuItem kind="language" />
          <AuthguardMenuItem kind="theme" />
        </>
      ) : (
        <>
          <div className="setting-options" role="group" aria-label={t("语言")}>
            <button
              data-testid="locale-en_US"
              aria-pressed={scope.language === "en"}
              onClick={() => scope.setLanguage("en")}
            >
              EN
            </button>
            <button
              data-testid="locale-zh_CN"
              aria-pressed={scope.language === "zh"}
              onClick={() => scope.setLanguage("zh")}
            >
              中
            </button>
          </div>
          <div className="setting-options" role="group" aria-label={t("主题")}>
            <button
              data-testid="theme-light"
              aria-pressed={scope.theme === "light"}
              onClick={() => scope.setTheme("light")}
            >
              {t("浅色")}
            </button>
            <button
              data-testid="theme-dark"
              aria-pressed={scope.theme === "dark"}
              onClick={() => scope.setTheme("dark")}
            >
              {t("深色")}
            </button>
          </div>
        </>
      )}
      {confirmLive &&
        createPortal(
          <div className="modal-backdrop">
            <section
              className="modal live-confirmation"
              role="alertdialog"
              aria-modal="true"
              aria-labelledby="live-confirmation-title"
            >
              <ShieldAlert size={32} />
              <h2 id="live-confirmation-title">
                {t("切换到 Live 实盘模式？")}
              </h2>
              <p>
                {t("Live 模式可能使用真实资金。请确认账户、凭据与风控配置。")}
              </p>
              <div className="setting-options">
                <button
                  className="secondary-button"
                  onClick={() => setConfirmLive(false)}
                >
                  {t("取消")}
                </button>
                <button
                  className="live-confirm-button"
                  data-testid="confirm-live-mode"
                  onClick={() => {
                    scope.setTradingMode("live");
                    setConfirmLive(false);
                  }}
                >
                  {t("切换到 Live")}
                </button>
              </div>
            </section>
          </div>,
          document.body,
        )}
    </>
  );
}
