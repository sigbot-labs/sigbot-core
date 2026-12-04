import { useEffect, useState } from "react";
import { t } from "../../lib/i18n";
import { useRemote } from "../../lib/api";
import type { DeploymentEnvironment, RunEvent } from "../../lib/types";
import {
  Badge,
  DateText,
  Empty,
  SectionHeading,
} from "../../components/shared";

export function RunEvidence({
  workflowId,
  env,
  acceptedRunId,
}: {
  workflowId: string;
  env: DeploymentEnvironment;
  acceptedRunId?: string;
}) {
  const remote = useRemote<{ data: RunEvent[] }>(
    `/api/v1/workflows/${workflowId}/events?env=${env}`,
    { data: [] },
  );
  useEffect(() => {
    const timer = setInterval(remote.refresh, 5000);
    return () => clearInterval(timer);
  }, [remote.refresh]);
  const [selected, setSelected] = useState<RunEvent | null>(null);
  const event = selected ?? remote.data.data[0];
  return (
    <section className="panel">
      <SectionHeading
        title={t("运行与事件")}
        subtitle={t("每 5 秒同步持久化事件 · 保留重试与序列信息")}
        action={
          <button className="text-button" onClick={remote.refresh}>
            {t("刷新事件")}
          </button>
        }
      />
      {remote.error && <p className="inline-error">{remote.error}</p>}
      {(event || acceptedRunId) && (
        <div className="trace-evidence">
          {[
            ["run-id", event?.run_id ?? acceptedRunId],
            ["trace-id", event?.trace_id],
            ["span-id", event?.span_id],
            ["parent-span-id", event?.parent_span_id],
          ].map(([key, value]) => (
            <div key={key}>
              <span>{key?.replaceAll("-", "_")}</span>
              <code data-testid={`workflow-${key}`}>{value ?? "—"}</code>
            </div>
          ))}
        </div>
      )}
      {remote.data.data.length ? (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>{t("序列")}</th>
                <th>{t("Run / 事件")}</th>
                <th>{t("状态")}</th>
                <th>{t("时间")}</th>
                <th>{t("重试")}</th>
              </tr>
            </thead>
            <tbody>
              {remote.data.data.map((event, index) => (
                <tr
                  key={`${event.run_id}-${event.seq}-${index}`}
                  onClick={() => setSelected(event)}
                  tabIndex={0}
                  onKeyDown={(key) => {
                    if (key.key === "Enter") setSelected(event);
                  }}
                >
                  <td>{event.seq ?? "—"}</td>
                  <td>
                    <span className="mono">{event.run_id}</span>
                    <small>{event.message}</small>
                  </td>
                  <td>
                    <Badge value={event.status} />
                  </td>
                  <td>
                    <DateText value={event.event_time} />
                  </td>
                  <td>{event.attempt_no ?? 0}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <Empty
          title={t("暂无运行事件")}
          detail={t("这里只展示已持久化的真实消息与执行记录。")}
        />
      )}
    </section>
  );
}
