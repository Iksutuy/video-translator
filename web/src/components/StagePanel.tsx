import type { TaskDetail } from "../api/types";
import { orderStages, stageLabel } from "../lib/status";
import { Card } from "./ui/Card";
import { Progress } from "./ui/Progress";
import { Stepper, type StepperStep } from "./ui/Stepper";

/**
 * Task detail progress panel: overall progress bar plus the stage stepper
 * (ordered by the canonical pipeline order). Animation stops at terminal
 * statuses and the bar switches tone for success/failure.
 */
export function StagePanel({ task }: { task: TaskDetail }): React.JSX.Element {
  const steps: StepperStep[] = orderStages(task.stages ?? []).map((stage) => ({
    name: stage.name,
    status: stage.status,
    progress: stage.progress,
    message: stage.message,
  }));
  const percent = Math.round(Math.min(1, Math.max(0, task.progress)) * 100);
  const active = task.status === "queued" || task.status === "running";
  const tone = task.status === "failed" ? "error" : task.status === "succeeded" ? "success" : "primary";
  return (
    <Card padding="md" aria-labelledby="stage-panel-heading">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="stage-panel-heading" className="font-pop-display text-pop-title text-on-surface">
          阶段进度
        </h2>
        <span role="status" aria-live="polite" className="text-pop-label text-on-surface-variant">
          当前阶段：{task.current_stage ? stageLabel(task.current_stage) : "—"}
        </span>
      </div>
      <Progress className="mt-3" label="总进度" value={percent} active={active} tone={tone} />
      {steps.length > 0 ? (
        <Stepper className="mt-5" steps={steps} currentStage={task.current_stage} />
      ) : (
        <p className="mt-4 text-pop-label text-on-surface-variant">尚未开始阶段执行。</p>
      )}
    </Card>
  );
}
