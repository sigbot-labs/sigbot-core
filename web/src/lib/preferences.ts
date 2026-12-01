export type TradingMode = "paper" | "live";
export type Language = "zh" | "en";
export type Theme = "light" | "dark";

export class PreferencesStore {
  private static activeMode: TradingMode | undefined;
  static readonly modeKey = "sigbot.trading-mode";
  static readonly languageKey = "sigbot.language";
  static readonly themeKey = "sigbot.theme";

  private static read(
    storage: "localStorage" | "sessionStorage",
    key: string,
  ): string | null {
    try {
      return globalThis[storage].getItem(key);
    } catch {
      return null;
    }
  }
  private static write(
    storage: "localStorage" | "sessionStorage",
    key: string,
    value: string,
  ) {
    try {
      globalThis[storage].setItem(key, value);
    } catch {
      /* Preferences remain usable for this page. */
    }
  }
  static mode(): TradingMode {
    this.activeMode ??=
      this.read("sessionStorage", this.modeKey) === "live" ? "live" : "paper";
    return this.activeMode;
  }
  static language(): Language {
    return this.read("localStorage", this.languageKey) === "en" ? "en" : "zh";
  }
  static theme(): Theme {
    return this.read("localStorage", this.themeKey) === "light"
      ? "light"
      : "dark";
  }
  static setMode(mode: TradingMode) {
    this.activeMode = mode;
    this.write("sessionStorage", this.modeKey, mode);
  }
  static setLanguage(language: Language) {
    this.write("localStorage", this.languageKey, language);
  }
  static setTheme(theme: Theme) {
    this.write("localStorage", this.themeKey, theme);
  }
}
