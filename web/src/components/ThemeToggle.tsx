import { useTheme } from "../hooks/useTheme";
import { MoonIcon, SunIcon } from "./icons";
import { IconButton } from "./ui/IconButton";

/**
 * 44×44 theme toggle: flips between explicit light and dark themes and persists
 * the choice via {@link useTheme}. The accessible label describes the action.
 */
export function ThemeToggle({ className }: { className?: string }): React.JSX.Element {
  const { resolved, toggle } = useTheme();
  const label = resolved === "dark" ? "切换到浅色主题" : "切换到深色主题";
  return (
    <IconButton label={label} onClick={toggle} className={className} data-theme-state={resolved}>
      {resolved === "dark" ? <SunIcon className="size-5" /> : <MoonIcon className="size-5" />}
    </IconButton>
  );
}
