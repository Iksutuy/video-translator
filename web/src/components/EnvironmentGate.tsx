import type { EnvironmentCheck, EnvironmentStatus } from "../api/types";
import { formatCheckValue } from "../lib/format";
import { RefreshIcon, WarningIcon } from "./icons";
import { Button } from "./ui/Button";
import { Card } from "./ui/Card";

/** Props for {@link EnvironmentGate}. */
export interface EnvironmentGateProps {
  /** Preflight payload whose `required_ok` is false. */
  status: EnvironmentStatus;
  /** True while the recheck request is in flight. */
  rechecking: boolean;
  /** Re-run `GET /api/v1/environment/preflight`. */
  onRecheck: () => void;
  /** Acknowledge the gate and navigate to `/settings?tab=environment`. */
  onGoSettings: () => void;
}

/**
 * Render one failed check row with its detail/path and required flag.
 *
 * @param check Failed environment check.
 * @param tone Styling context: required failures use the error container, optional warnings the warning container.
 */
function FailedCheckItem({ check, tone }: { check: EnvironmentCheck; tone: "required" | "optional" }): React.JSX.Element {
  const containerClasses =
    tone === "required"
      ? "border-pop-line bg-error-container text-on-error-container"
      : "border-pop-line bg-warning-container text-on-warning-container";
  const valueText = formatCheckValue(check.value);
  const detailText = check.detail || valueText;
  return (
    <li className={`rounded-field border-2 p-3 ${containerClasses}`}>
      <p className="font-semibold">{check.label || check.name}</p>
      {detailText ? <p className="mt-0.5 break-words text-pop-label">{detailText}</p> : null}
      {check.path ? <p className="mt-0.5 break-all text-pop-label">{check.path}</p> : null}
    </li>
  );
}

/**
 * Blocking startup preflight screen shown when `required_ok === false`. Lists
 * failed required checks (and optional warnings when present) with 「重新检查」
 * and 「前往设置」 actions; the settings action opens the environment tab and
 * allows the app so the user can fix the missing tools.
 */
export function EnvironmentGate({
  status,
  rechecking,
  onRecheck,
  onGoSettings,
}: EnvironmentGateProps): React.JSX.Element {
  const requiredFailed = status.checks.filter((check) => check.required && !check.ok);
  const optionalFailed = status.checks.filter((check) => !check.required && !check.ok);
  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-2xl flex-col justify-center gap-4 px-4 py-8">
      <Card padding="lg" role="region" aria-labelledby="environment-gate-heading">
        <div className="flex items-start gap-3">
          <WarningIcon className="mt-1 size-6 shrink-0 text-error" />
          <div>
            <h1
              id="environment-gate-heading"
              className="font-pop-display text-pop-headline leading-pop-tight text-on-surface"
            >
              运行环境检查未通过
            </h1>
            <p className="mt-1 text-pop-body leading-pop-normal text-on-surface-variant">
              以下必需组件未就绪，完成安装或修复后即可继续使用。平台 {status.platform}。
            </p>
          </div>
        </div>
        <section className="mt-4" aria-labelledby="environment-gate-required-heading">
          <h2 id="environment-gate-required-heading" className="font-pop-display text-pop-title text-on-surface">
            未通过的必需检查
          </h2>
          {requiredFailed.length === 0 ? (
            <p className="mt-1 text-pop-label text-on-surface-variant">必需检查未报告具体失败项，请重新检查。</p>
          ) : (
            <ul className="mt-2 flex flex-col gap-2">
              {requiredFailed.map((check) => (
                <FailedCheckItem key={check.name} check={check} tone="required" />
              ))}
            </ul>
          )}
        </section>
        {optionalFailed.length > 0 ? (
          <section className="mt-4" aria-labelledby="environment-gate-optional-heading">
            <h2 id="environment-gate-optional-heading" className="font-pop-display text-pop-title text-on-surface">
              可选检查未通过
            </h2>
            <p className="mt-1 text-pop-label text-on-surface-variant">
              这些能力可以稍后在「设置 → 运行环境」中补齐，不影响启动。
            </p>
            <ul className="mt-2 flex flex-col gap-2">
              {optionalFailed.map((check) => (
                <FailedCheckItem key={check.name} check={check} tone="optional" />
              ))}
            </ul>
          </section>
        ) : null}
        <div className="mt-5 flex flex-wrap gap-2">
          <Button variant="outlined" loading={rechecking} onClick={onRecheck}>
            <RefreshIcon className="size-4" />
            重新检查
          </Button>
          <Button onClick={onGoSettings}>前往设置</Button>
        </div>
      </Card>
    </main>
  );
}
