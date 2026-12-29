import { AuthguardRuntime } from "./authguard";
import { pageNames, type PageName } from "./types";
import type { Language, Theme } from "./preferences";

/** Host routing owns its hash; AuthN only returns an allow-listed path/query. */
export class WorkspaceNavigation {
  static read(): PageName {
    const url = new URL(location.href);
    const resume = url.searchParams.get("sigbot_page");
    if (resume !== null) {
      url.searchParams.delete("sigbot_page");
      if (pageNames.includes(resume as PageName)) url.hash = resume;
      history.replaceState(null, "", url.pathname + url.search + url.hash);
    }
    const page = location.hash.slice(1).split("?")[0] as PageName;
    return pageNames.includes(page) &&
      (AuthguardRuntime.enabled ||
        !["access-management", "account-security", "profile"].includes(page))
      ? page
      : "overview";
  }
  static loginUrl(language: Language, theme: Theme): string {
    const url = new URL(location.href);
    url.hash = "";
    url.searchParams.set("sigbot_page", this.read());
    const query = new URLSearchParams({
      return_to: url.pathname + url.search,
      locale: language === "zh" ? "zh_CN" : "en_US",
      theme,
    });
    return "/auth/login?" + query;
  }
}
