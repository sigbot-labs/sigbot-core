import { createContext, useContext, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { KeyRound, X } from "lucide-react";
import { t } from "./i18n";
import { AuthguardMenuItem } from "../components/authguard-menu";

interface ManagementSession {
  token: string;
  requestCredentials: () => void;
  clear: () => void;
}
const ManagementContext = createContext<ManagementSession | null>(null);

export function ManagementProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState("");
  const [open, setOpen] = useState(false);
  return (
    <ManagementContext.Provider
      value={{
        token,
        requestCredentials: () => {
          setOpen(true);
        },
        clear: () => {
          setToken("");
          setOpen(false);
        },
      }}
    >
      {children}
      {open &&
        createPortal(
          <div className="modal-backdrop">
            <section
              className="modal management-credentials"
              role="dialog"
              aria-modal="true"
              aria-label={t("管理凭据")}
            >
              <div className="section-heading">
                <h2>
                  <KeyRound size={18} />
                  {t("管理凭据")}
                </h2>
                <button
                  type="button"
                  className="icon-button"
                  aria-label={t("关闭")}
                  onClick={() => {
                    setOpen(false);
                  }}
                >
                  <X size={18} />
                </button>
              </div>
              <p>
                {t("使用获授权的 IAM 管理凭据。凭据仅保留在当前页面内存中。")}
              </p>
              <AuthguardMenuItem
                kind="token"
                token={token}
                onToken={(value) => {
                  setToken(value.trim());
                  setOpen(false);
                }}
              />
              <footer>
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => {
                    setOpen(false);
                  }}
                >
                  {t("取消")}
                </button>
              </footer>
            </section>
          </div>,
          document.body,
        )}
    </ManagementContext.Provider>
  );
}
export function useManagement() {
  const session = useContext(ManagementContext);
  if (!session) throw new Error("ManagementProvider is missing");
  return session;
}
