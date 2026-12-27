import { useEffect, useState, type ReactNode } from "react";

import { isMaskedSecret } from "../lib/settings";
import { EyeIcon, EyeOffIcon } from "./icons";
import { IconButton } from "./ui/IconButton";
import { TextField } from "./ui/TextField";

/** Props for {@link SecretInput}. */
export interface SecretInputProps {
  /** Field label, also used in the reveal/hide button labels. */
  label: string;
  /** Current value; may be the server mask (`••••`) when a secret is stored. */
  value: string;
  /** Called with the new value on every edit. */
  onChange: (value: string) => void;
  /** Whether a secret is currently stored (mask or newly typed value). */
  configured: boolean;
  /** Optional helper text override. */
  helperText?: ReactNode;
  id?: string;
  name?: string;
}

/**
 * Password-style input for provider secrets. The server only ever sends the
 * mask (`••••`), which is kept in state and can be sent back untouched — the
 * backend preserves stored secrets for blank or masked values. A 44×44 eye
 * button toggles visibility for values the user is typing.
 */
export function SecretInput({
  label,
  value,
  onChange,
  configured,
  helperText,
  id,
  name,
}: SecretInputProps): React.JSX.Element {
  const [revealed, setRevealed] = useState(false);
  const masked = isMaskedSecret(value);
  // Remember that the server reported a stored secret. Clearing the field sends
  // "" and the backend preserves the existing secret, so the helper copy must
  // not flip to "not configured" after the mask is deleted.
  const [hadStoredSecret, setHadStoredSecret] = useState(masked);
  useEffect(() => {
    if (masked) {
      setHadStoredSecret(true);
    }
  }, [masked]);
  const hint = masked
    ? "已保存的密钥以掩码显示；保持不变或留空都会保留原密钥。"
    : hadStoredSecret
      ? "已存储密钥；留空会保留原密钥，输入新值即可替换。"
      : configured
        ? "密钥已填写；保存后生效并只以掩码显示。"
        : "尚未配置密钥；填写后点击保存。";
  return (
    <div className="relative">
      <TextField
        label={label}
        id={id}
        name={name}
        type={revealed ? "text" : "password"}
        value={value}
        onChange={onChange}
        autoComplete="off"
        spellCheck={false}
        inputClassName="pr-14"
        helperText={helperText ?? hint}
      />
      <IconButton
        label={revealed ? `隐藏${label}` : `显示${label}`}
        variant="ghost"
        aria-pressed={revealed}
        onClick={() => setRevealed((prev) => !prev)}
        className="absolute right-1 top-7"
      >
        {revealed ? <EyeOffIcon className="size-5" /> : <EyeIcon className="size-5" />}
      </IconButton>
      {masked ? <span className="sr-only">密钥已配置，当前显示为掩码</span> : null}
    </div>
  );
}
