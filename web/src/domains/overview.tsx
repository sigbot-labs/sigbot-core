import { t } from "../lib/i18n";
import { useScope } from "../lib/workspace";
import { QuantPipeline } from "../components/quant-pipeline";
import {
  Activity,
  ArrowUpRight,
  GitBranch,
  Layers3,
  Wallet,
} from "lucide-react";
import { useRemote } from "../lib/api";
import type { Overview as OverviewData } from "../lib/types";
import {
  Badge,
  ConnectionState,
  DateText,
  Empty,
  LinkButton,
  PageHeader,
  SectionHeading,
} from "../components/shared";

export function Overview() {
  const scope = useScope();
  const remote = useRemote<OverviewData>(`/api/v1/overview?${scope.query}`, {});
  const metrics = [
    {
      label: t("组合净值"),
      id: "equity",
      value: remote.data.equity,
      unit: "USDT",
      icon: Wallet,
    },
    {
      label: t("已实现收益"),
      id: "pnl",
      value: remote.data.realized_pnl,
      unit: "USDT",
      icon: ArrowUpRight,
    },
    {
      label: t("运行中的 Workflow"),
      id: "workflows",
      value: remote.data.active_workflows,
      unit: "/ " + (remote.data.workflows_total ?? "—"),
      icon: GitBranch,
    },
    {
      label: t("真实执行笔数"),
      id: "executions",
      value: remote.data.executions_count,
      unit: t("笔"),
      icon: Activity,
    },
  ];
  const series = remote.data.equity_series ?? [];
  const values = series.map((point) => point.value);
  const low = Math.min(...values),
    high = Math.max(...values);
  const points = series
    .map(
      (point, index) =>
        `${30 + (index / Math.max(series.length - 1, 1)) * 740},${190 - ((point.value - low) / Math.max(high - low, 1)) * 150}`,
    )
    .join(" ");
  return (
    <>
      <PageHeader
        eyebrow="QUANT INTELLIGENCE / OPERATIONS"
        title="Overview"
        description={t("从市场洞察到交易执行，让每一次决策有迹可循。")}
        action={
          <a className="primary-button" href="#workflows">
            <GitBranch size={16} />
            {t("管理 Workflow")}
          </a>
        }
      />
      <ConnectionState {...remote} />
      <QuantPipeline />
      <div className="metrics">
        {metrics.map(({ id, label, value, unit, icon: Icon }) => (
          <article className="metric" key={id} data-testid={"overview-" + id}>
            <div>
              <span>{label}</span>
              <Icon size={18} />
            </div>
            <strong>
              {value ?? "—"}
              <small>{unit}</small>
            </strong>
            <p>
              {value == null
                ? t("等待组合与运行数据")
                : t("来自账本与执行记录")}
            </p>
          </article>
        ))}
      </div>
      <div className="overview-grid">
        <section className="panel">
          <SectionHeading
            title={t("组合净值")}
            subtitle={t("按组合版本记录 · 已实现与未实现收益")}
            action={<span className="pill">{t("近期表现")}</span>}
          />
          {series.length > 1 ? (
            <svg
              className="equity-chart"
              viewBox="0 0 800 230"
              role="img"
              aria-label={t("组合净值趋势")}
            >
              <path
                d="M30 40H770M30 90H770M30 140H770M30 190H770"
                stroke="#e7eae5"
                fill="none"
              />
              <polyline
                points={points}
                fill="none"
                stroke="#248360"
                strokeWidth="3"
              />
            </svg>
          ) : (
            <Empty
              title={t("尚未提供组合估值快照")}
              detail={t("此视图仅呈现服务端提供的实际组合估值数据。")}
            />
          )}
          <div className="panel-foot">
            <span>{t("最近更新")}</span>
            <DateText value={remote.data.updated_at} />
          </div>
        </section>
        <section className="panel getting-started">
          <div className="eyebrow">BUILD WITH CONFIDENCE</div>
          <Layers3 size={34} />
          <h2>
            {t("把想法变成")}
            <br />
            {t("可追踪的策略")}
          </h2>
          <p>{t("连接市场数据，评估态势，以明确的风控边界执行你的策略。")}</p>
          <a href="#sources">
            01 <span>{t("连接一个数据源")}</span>
            <ArrowUpRight size={16} />
          </a>
          <a href="#workflows">
            02 <span>{t("编排你的 Workflow")}</span>
            <ArrowUpRight size={16} />
          </a>
          <a href="#exchanges">
            03 <span>{t("选择交易环境")}</span>
            <ArrowUpRight size={16} />
          </a>
        </section>
      </div>
      <section className="panel">
        <SectionHeading
          title={t("近期 Workflow 运行")}
          subtitle={t("从一次运行，追溯完整决策链路")}
          action={<LinkButton to="#workflows">{t("查看全部")}</LinkButton>}
        />
        {(remote.data.recent_runs ?? []).length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Workflow / Run</th>
                  <th>{t("状态")}</th>
                  <th>{t("执行时间")}</th>
                  <th>{t("重试")}</th>
                </tr>
              </thead>
              <tbody>
                {remote.data.recent_runs!.map((run) => (
                  <tr key={run.run_id}>
                    <td>
                      <a
                        href={`#workflows?run=${encodeURIComponent(run.run_id)}`}
                      >
                        {run.workflow_name ?? run.workflow_id ?? "Workflow"}
                      </a>
                      <small className="mono">{run.run_id}</small>
                    </td>
                    <td>
                      <Badge value={run.status} />
                    </td>
                    <td>
                      <DateText value={run.event_time} />
                    </td>
                    <td>{run.attempt_no ?? 0}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty
            title={t("还没有运行记录")}
            detail={t("已完成、进行中和需要关注的运行，会统一显示在这里。")}
          />
        )}
      </section>
    </>
  );
}
