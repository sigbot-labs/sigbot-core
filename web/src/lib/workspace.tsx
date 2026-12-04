import { createContext, useContext } from "react";
import type { DeploymentEnvironment } from "./types";
import type { Language, Theme, TradingMode } from "./preferences";

export class WorkspaceEnvironment {
  static readonly preference = "sigbot.workspace.environment";
  static valid(value: string | null): value is string {
    return value !== null && /^[A-Za-z0-9_-]{1,64}$/.test(value);
  }
  static read(): DeploymentEnvironment {
    const requested = new URLSearchParams(location.search).get("env");
    if (this.valid(requested)) return requested;
    try {
      const stored = localStorage.getItem(this.preference);
      if (this.valid(stored)) return stored;
    } catch {
      /* Workspace preferences are optional in restricted browsers. */
    }
    return "dev";
  }
  static persist(env: DeploymentEnvironment) {
    if (!this.valid(env)) throw new Error("Invalid deployment environment");
    try {
      localStorage.setItem(this.preference, env);
    } catch {
      /* Optional preference. */
    }
    const url = new URL(location.href);
    url.searchParams.set("env", env);
    history.replaceState(history.state, "", url);
  }
  static choices(env: DeploymentEnvironment): string[] {
    return [...new Set(["dev", "sit", "uat", "prod", env])];
  }
}
export interface Workspace {
  env: DeploymentEnvironment;
  setEnv: (env: DeploymentEnvironment) => void;
  tradingMode: TradingMode;
  setTradingMode: (mode: TradingMode) => void;
  language: Language;
  setLanguage: (language: Language) => void;
  theme: Theme;
  setTheme: (theme: Theme) => void;
}
export const WorkspaceContext = createContext<Workspace>({
  env: "dev",
  setEnv: () => {},
  tradingMode: "paper",
  setTradingMode: () => {},
  language: "zh",
  setLanguage: () => {},
  theme: "light",
  setTheme: () => {},
});
export function useScope() {
  const workspace = useContext(WorkspaceContext);
  return {
    ...workspace,
    query: `env=${encodeURIComponent(workspace.env)}`,
  };
}
