import { t } from "../lib/i18n";
import { useScope } from "../lib/workspace";
import { useState, type FormEvent } from "react";
import { Link2, Plus, ShieldCheck, X } from "lucide-react";
import { Api, useRemote } from "../lib/api";
import type { Connection } from "../lib/types";
import {
  Badge,
  ConnectionState,
  DateText,
  Empty,
  PageHeader,
  SectionHeading,
} from "../components/shared";

export function Connections({ kind }: { kind: "datafeed" | "exchange" }) {
  const scope = useScope();
  const remote = useRemote<{ data: Connection[] }>(
    `/api/v1/${kind === "datafeed" ? "datasources" : "exchanges"}?${scope.query}`,
    { data: [] },
  );
  const [showForm, setShowForm] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const sources =
    kind === "datafeed"
      ? [
          "X",
          "TruthSocial",
          "Binance",
          "Hyperliquid",
          "FederalReserve",
          "Treasury",
        ]
      : ["Binance", "IBKR", "Polymarket"];
  const label = kind === "datafeed" ? t("数据源") : t("交易所");
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setSaving(true);
    const fields = new FormData(event.currentTarget);
    try {
      await Api.entity(
        kind === "datafeed" ? "datasources" : "exchanges",
        scope.env,
        {
          name: fields.get("name"),
          provider: fields.get("provider"),
          transport: fields.get("mode"),
          configuration: { endpoint: fields.get("endpoint") },
          secret_ref: fields.get("secret_ref"),
        },
      );
      setShowForm(false);
      remote.refresh();
    } catch (error) {
      setError(error instanceof Error ? error.message : t("连接保存失败"));
    } finally {
      setSaving(false);
    }
  }
  return (
    <>
      <PageHeader
        eyebrow={kind === "datafeed" ? "DATA CONNECTIONS" : "EXECUTION VENUES"}
        title={label}
        description={
          kind === "datafeed"
            ? t("统一管理行情与新闻来源，通过 MCP、A2A 或 API Key 接入。")
            : t("在账户与环境边界内连接交易场所，以统一接口处理订单与成交。")
        }
        action={
          <button className="primary-button" onClick={() => setShowForm(true)}>
            <Plus size={16} />
            {t("连接")}
            {label}
          </button>
        }
      />
      <ConnectionState {...remote} />
      <div className="connection-cards">
        {sources.map((provider) => {
          const connections = (remote.data.data ?? []).filter(
            (connection) =>
              connection.provider.toLowerCase() === provider.toLowerCase() &&
              (kind === "datafeed" ||
                connection.transport === scope.tradingMode),
          );
          return (
            <section className="panel provider-card" key={provider}>
              <div className="provider-head">
                <span className={`provider-logo ${provider.toLowerCase()}`}>
                  {provider === "Binance"
                    ? "◇"
                    : provider === "X"
                      ? "𝕏"
                      : provider.slice(0, 1)}
                </span>
                <Badge
                  value={
                    connections.length
                      ? t("{{value0}} 个连接", { value0: connections.length })
                      : t("未连接")
                  }
                />
              </div>
              <h2>{provider}</h2>
              <p>
                {kind === "exchange"
                  ? t("行情 / 订单 / 执行事实")
                  : /X|TruthSocial|Federal|Treasury/.test(provider)
                    ? t("新闻 / 社交动态 / 政策")
                    : t("行情 / 清算 / 资金费率")}
              </p>
              <button
                className="provider-action"
                onClick={() => setShowForm(true)}
              >
                <Link2 size={15} />
                {t("管理连接")}
              </button>
            </section>
          );
        })}
      </div>
      <section className="panel">
        <SectionHeading
          title={t("已配置的连接")}
          subtitle={t("凭据由服务端 Secret 管理，浏览器仅保存引用")}
        />
        {remote.data.data?.some(
          (connection) =>
            kind === "datafeed" || connection.transport === scope.tradingMode,
        ) ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t("名称 / 平台")}</th>
                  <th>{t("模式")}</th>
                  <th>{t("状态")}</th>
                  <th>{t("最近更新")}</th>
                </tr>
              </thead>
              <tbody>
                {remote.data.data
                  .filter(
                    (connection) =>
                      kind === "datafeed" ||
                      connection.transport === scope.tradingMode,
                  )
                  .map((connection) => (
                    <tr key={connection.id}>
                      <td>
                        {connection.name}
                        <small>{connection.provider}</small>
                      </td>
                      <td>{connection.transport}</td>
                      <td>
                        <Badge value="configured" />
                      </td>
                      <td>
                        <DateText value={connection.updated_at} />
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty
            title={t("还没有已配置的{{value0}}连接", { value0: label })}
            detail={t(
              "连接信息经过身份与空间权限校验，密钥不会保存在本地浏览器。",
            )}
          />
        )}
      </section>
      {showForm && (
        <div className="modal-backdrop">
          <section
            role="dialog"
            aria-modal="true"
            aria-labelledby="connection-title"
            className="modal"
          >
            <div className="section-heading">
              <h2 id="connection-title">
                {t("连接")}
                {label}
              </h2>
              <button
                className="icon-button"
                aria-label={t("关闭连接窗口")}
                onClick={() => setShowForm(false)}
              >
                <X size={18} />
              </button>
            </div>
            <form onSubmit={save}>
              <label>
                {t("连接名称")}
                <input
                  required
                  name="name"
                  autoFocus
                  placeholder={t("例如：市场观察数据源")}
                />
              </label>
              <div className="form-grid">
                <label>
                  {t("平台")}
                  <select name="provider" aria-label={t("平台")}>
                    {sources.map((source) => (
                      <option key={source}>{source}</option>
                    ))}
                  </select>
                </label>
                <label>
                  {t("接入模式")}
                  {kind === "datafeed" ? (
                    <select name="mode" aria-label={t("接入模式")}>
                      {["MCP", "A2A", "API_KEY"].map((mode) => (
                        <option key={mode}>{mode}</option>
                      ))}
                    </select>
                  ) : (
                    <input name="mode" value={scope.tradingMode} readOnly />
                  )}
                </label>
              </div>
              <div className="form-grid">
                <label>
                  {t("部署环境")}
                  <input value={scope.env.toUpperCase()} readOnly />
                </label>
              </div>
              <label>
                {t("服务地址")}
                <input
                  name="endpoint"
                  type="url"
                  placeholder="https://…"
                  required
                />
              </label>
              <label>
                {t("凭据 Secret 引用")}
                <input
                  name="secret_ref"
                  placeholder={t("secret://名称/键")}
                  required
                />
              </label>
              <p className="form-note">
                <ShieldCheck size={15} />
                {t("请填写已由运维配置的 Secret 引用。")}
              </p>
              {error && (
                <p className="form-error" role="alert">
                  {error}
                </p>
              )}
              <button className="primary-button" disabled={saving}>
                {saving ? t("正在保存…") : t("保存连接")}
              </button>
            </form>
          </section>
        </div>
      )}
    </>
  );
}
