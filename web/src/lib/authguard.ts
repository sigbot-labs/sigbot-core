import { getInstance } from "@module-federation/runtime";
import type { UserManager } from "oidc-client-ts";

interface AuthguardRuntimeConfig {
  enabled: boolean;
  applicationId: string;
  issuer: string;
}

export class AuthguardRuntime {
  private static config: AuthguardRuntimeConfig = {
    enabled: false,
    applicationId: "",
    issuer: "",
  };
  private static registered = false;
  private static rp?: UserManager;
  private static token = "";

  static get enabled() {
    return this.config.enabled;
  }

  static get usesHostedSession() {
    return this.enabled && !this.rp;
  }

  static get accessToken() {
    return this.token;
  }

  static async initialize() {
    const response = await fetch("/runtime-config.json");
    if (
      !response.ok ||
      !response.headers.get("content-type")?.includes("application/json")
    )
      return;
    const config: AuthguardRuntimeConfig = await response.json();
    this.config = config;
    if (!config.enabled) return;
    const issuer = new URL(config.issuer, location.origin);
    if (issuer.origin === location.origin) return;
    const { InMemoryWebStorage, UserManager, WebStorageStateStore } =
      await import("oidc-client-ts");
    this.rp = new UserManager({
      authority: issuer.href.replace(/\/$/, ""),
      client_id: config.applicationId,
      redirect_uri: location.origin + "/oidc/callback",
      post_logout_redirect_uri: location.origin + "/",
      response_type: "code",
      scope: "openid profile api",
      automaticSilentRenew: false,
      userStore: new WebStorageStateStore({ store: new InMemoryWebStorage() }),
    });
    this.rp.events.addAccessTokenExpired(() => this.setToken(""));
    if (location.pathname === "/oidc/callback") {
      try {
        const user = await this.rp.signinRedirectCallback();
        this.setToken(user.access_token);
        const hash =
          typeof user.state === "string" && user.state.startsWith("#")
            ? user.state
            : "";
        history.replaceState(null, "", "/" + hash);
      } catch (error) {
        history.replaceState(null, "", "/");
        console.error("AuthGuard sign-in failed", error);
      }
    }
  }

  static async load<Module>(name: string): Promise<Module> {
    if (!this.enabled) throw new Error("AuthGuard integration is disabled");
    const runtime = getInstance();
    if (!runtime) throw new Error("Module Federation host is unavailable");
    if (!this.registered) {
      runtime.registerRemotes([
        {
          name: "authguard",
          type: "module",
          entry: new URL(
            "/auth/assets/authguard-remoteEntry.js",
            location.origin,
          ).href,
        },
      ]);
      this.registered = true;
    }
    const loaded = await runtime.loadRemote<Module>(name);
    if (!loaded) throw new Error("AuthGuard module is unavailable: " + name);
    return loaded;
  }

  static setToken(token: string) {
    this.token = token;
    window.dispatchEvent(new Event("sigbot-session"));
  }

  static async signIn(hostedLogin: string) {
    if (this.rp) await this.rp.signinRedirect({ state: location.hash });
    else if (this.usesHostedSession) location.assign(hostedLogin);
  }

  static async signOut() {
    if (this.rp) {
      if (await this.rp.metadataService.getEndSessionEndpoint()) {
        await this.rp.signoutRedirect();
      } else {
        await this.rp.removeUser();
      }
      this.setToken("");
    } else if (this.usesHostedSession) {
      const response = await fetch("/auth/logout", {
        method: "POST",
        credentials: "same-origin",
      });
      if (!response.ok) throw new Error("Sign-out failed");
    } else {
      this.setToken("");
    }
  }
}
