import { AuthguardRuntime } from "./authguard";
import { t } from "./i18n";
import { useCallback, useEffect, useState } from "react";
import { PreferencesStore } from "./preferences";
import { useScope } from "./workspace";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export class Api {
  static async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const response = await fetch(path, {
      credentials: "same-origin",
      ...init,
      headers: {
        Accept: "application/json",
        ...(AuthguardRuntime.accessToken
          ? { Authorization: `Bearer ${AuthguardRuntime.accessToken}` }
          : {}),
        "X-Sigbot-Execution-Mode": PreferencesStore.mode(),
        ...(init.body ? { "Content-Type": "application/json" } : {}),
        ...init.headers,
      },
    });
    if (!response.ok)
      throw new ApiError(
        response.status,
        response.status === 401
          ? t("请登录后连接工作台")
          : response.status === 403
            ? t("当前身份没有此资源的访问权限")
            : response.status === 409
              ? t("运行模式或任务状态冲突，请核对 Paper / Live")
              : response.status === 404
                ? t("此服务尚未连接")
                : t("服务暂不可用（{{value0}}）", { value0: response.status }),
      );
    return response.status === 204
      ? (undefined as T)
      : (response.json() as Promise<T>);
  }
  static save<T>(path: string, body: unknown): Promise<T> {
    return Api.request(path, { method: "POST", body: JSON.stringify(body) });
  }
  static entity<T>(
    collection: string,
    env: string,
    fields: Record<string, unknown>,
    id?: string,
  ): Promise<T> {
    const path = `/api/v1/${collection}${id ? `/${id}` : ""}?env=${encodeURIComponent(env)}`;
    return Api.request(path, {
      method: id ? "PUT" : "POST",
      body: JSON.stringify(fields),
    });
  }
}

export function useRemote<T>(
  path: string,
  initial: T,
  options: { scope?: "workspace" | "origin" } = {},
) {
  const { tradingMode, language } = useScope();
  const scoped = options.scope !== "origin";
  const [data, setData] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const refresh = useCallback(() => setRevision((value) => value + 1), []);
  useEffect(() => {
    window.addEventListener("sigbot-session", refresh);
    return () => window.removeEventListener("sigbot-session", refresh);
  }, [refresh]);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setData(initial);
    Api.request<T>(path, { signal: controller.signal })
      .then((value) => {
        if (!controller.signal.aborted) {
          setData(value);
          setError(null);
        }
      })
      .catch((error) => {
        if (!controller.signal.aborted)
          setError(error instanceof Error ? error.message : t("网络连接失败"));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [
    path,
    revision,
    scoped ? tradingMode : undefined,
    scoped ? language : undefined,
  ]);
  return { data, error, loading, refresh };
}
