import type { ReactNode } from "react";

import { cn } from "../../lib/cn";
import { CheckIcon, InfoIcon, WarningIcon } from "../icons";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";
import type { ProviderKey, ProviderSettingsFormState } from "./useProviderSettingsForm";

/** Props for {@link ProviderCard}. */
export interface ProviderCardProps {
  /** Heading element id (also used as the region's accessible name). */
  id: string;
  /** Section title. */
  title: string;
  /** One-line explanation shown under the title. */
  description: string;
  /** Form fields. */
  children: ReactNode;
  /** Save/test footer. */
  footer: ReactNode;
}

/**
 * Section card shared by every provider form: title, help text, fields and a
 * bordered footer holding the test result and save/test buttons.
 */
export function ProviderCard({ id, title, description, children, footer }: ProviderCardProps): React.JSX.Element {
  return (
    <Card padding="md" role="region" aria-labelledby={id}>
      <h2 id={id} className="font-pop-display text-pop-title text-on-surface">
        {title}
      </h2>
      <p className="mt-1 text-pop-label text-on-surface-variant">{description}</p>
      <div className="mt-4 flex flex-col gap-4">{children}</div>
      <div className="mt-4 border-t-2 border-pop-line pt-4">{footer}</div>
    </Card>
  );
}

/** Props for {@link ProviderFooter}. */
export interface ProviderFooterProps {
  providerKey: ProviderKey;
  form: ProviderSettingsFormState;
}

/**
 * Save/test footer for a provider card: renders the last error or test result
 * and wires 「测试连接」 / 「保存」 to the shared provider form state.
 */
export function ProviderFooter({ providerKey, form }: ProviderFooterProps): React.JSX.Element {
  const result = form.testResults[providerKey];
  const error = form.errors[providerKey];
  return (
    <div className="flex flex-col gap-3">
      <div aria-live="polite" className="min-h-6">
        {error ? (
          <p role="alert" className="flex items-start gap-1.5 text-pop-label font-semibold text-error">
            <WarningIcon className="mt-0.5 size-4 shrink-0" />
            <span>{error}</span>
          </p>
        ) : result ? (
          <p
            className={cn(
              "flex items-start gap-1.5 text-pop-label font-semibold",
              result.ok ? "text-success" : "text-error",
            )}
          >
            {result.ok ? (
              <CheckIcon className="mt-0.5 size-4 shrink-0" />
            ) : (
              <WarningIcon className="mt-0.5 size-4 shrink-0" />
            )}
            <span>{result.message}</span>
          </p>
        ) : (
          <p className="flex items-start gap-1.5 text-pop-label text-on-surface-variant">
            <InfoIcon className="mt-0.5 size-4 shrink-0" />
            <span>「测试连接」会先保存当前配置，再校验服务是否可用。</span>
          </p>
        )}
      </div>
      <div className="flex flex-wrap justify-end gap-2">
        <Button
          variant="outlined"
          loading={form.testing === providerKey}
          disabled={form.anyBusy}
          onClick={() => void form.runProviderAction(providerKey, "test")}
        >
          测试连接
        </Button>
        <Button
          loading={form.saving === providerKey}
          disabled={form.anyBusy}
          onClick={() => void form.runProviderAction(providerKey, "save")}
        >
          保存
        </Button>
      </div>
    </div>
  );
}
