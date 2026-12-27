import type { FormEvent } from "react";

import { ArrowRightIcon } from "./icons";
import { Button } from "./ui/Button";
import { TextField } from "./ui/TextField";

/** Props for {@link UrlForm}. */
export interface UrlFormProps {
  /** Current URL input value. */
  value: string;
  /** Called with the new input value. */
  onChange: (value: string) => void;
  /** Called on submit (button click or Enter) — click 1 of the 2-click flow. */
  onParse: () => void;
  /** Disables the submit button and shows a spinner. */
  loading: boolean;
  /** Parse error linked to the field via `aria-describedby`. */
  error: string | null;
}

/**
 * Home page URL form: the largest control on the first screen. Submitting the
 * form (button or Enter) triggers metadata parsing.
 */
export function UrlForm({ value, onChange, onParse, loading, error }: UrlFormProps): React.JSX.Element {
  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!loading) {
      onParse();
    }
  };

  return (
    <form onSubmit={handleSubmit} aria-label="解析视频链接" noValidate>
      <div className="flex flex-col gap-3 md:flex-row md:items-start">
        <TextField
          className="flex-1"
          label="视频链接"
          size="lg"
          name="url"
          value={value}
          onChange={onChange}
          placeholder="粘贴 YouTube 或哔哩哔哩视频链接"
          helperText="支持 YouTube 与哔哩哔哩的公开视频；需要登录的视频请先在「设置」上传 Cookie。"
          error={error}
          autoComplete="off"
          inputMode="url"
          spellCheck={false}
          disabled={loading}
        />
        <Button type="submit" size="lg" loading={loading} className="md:mt-7 md:shrink-0">
          <ArrowRightIcon className="size-5" />
          解析链接
        </Button>
      </div>
      {error ? (
        <p className="mt-2 text-pop-label leading-pop-normal text-on-surface-variant">
          请检查链接是否来自 YouTube 或哔哩哔哩；需要登录的视频请先在「设置」上传 Cookie 后重试。
        </p>
      ) : null}
    </form>
  );
}
