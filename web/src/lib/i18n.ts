import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import { PreferencesStore } from "./preferences";
import { english } from "./locales/en";

void i18n.use(initReactI18next).init({
  lng: PreferencesStore.language(),
  fallbackLng: "zh",
  initAsync: false,
  keySeparator: false,
  nsSeparator: false,
  resources: { zh: { translation: {} }, en: { translation: english } },
  interpolation: { escapeValue: false },
});

export { i18n };
export function t(key: string, values?: Record<string, unknown>): string {
  return String(i18n.t(key, values ?? {}));
}
