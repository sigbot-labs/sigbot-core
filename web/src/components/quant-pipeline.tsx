import {
  Activity,
  ArrowRight,
  BrainCircuit,
  CircuitBoard,
  Database,
  ShieldCheck,
} from "lucide-react";
import { t } from "../lib/i18n";
const stages = [
  { icon: Database, label: "事实摄取", detail: "来源与可得时间" },
  { icon: BrainCircuit, label: "态势分析", detail: "模型与证据边界" },
  { icon: CircuitBoard, label: "策略推理", detail: "受控计算与意图" },
  { icon: ShieldCheck, label: "风控执行", detail: "预占、约束与对账" },
  { icon: Activity, label: "账本回执", detail: "记录、追溯与回放" },
];
export function QuantPipeline() {
  return (
    <section className="quant-pipeline" aria-label={t("量化工作流边界")}>
      {stages.map(({ icon: Icon, label, detail }, index) => (
        <div key={label}>
          <span className="pipeline-index">
            {String(index + 1).padStart(2, "0")}
          </span>
          <Icon size={21} />
          <div>
            <strong>{t(label)}</strong>
            <small>{t(detail)}</small>
          </div>
          {index < stages.length - 1 && (
            <ArrowRight size={14} className="pipeline-arrow" />
          )}
        </div>
      ))}
    </section>
  );
}
