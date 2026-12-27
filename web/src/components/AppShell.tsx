import type { ReactNode } from "react";
import { Link, NavLink } from "react-router-dom";

import { getErrorMessage } from "../api/client";
import { useApp } from "../app/AppContext";
import { cn } from "../lib/cn";
import { CapabilityBadges } from "./CapabilityBadges";
import { ListIcon, LogOutIcon, SlidersIcon, SparklesIcon } from "./icons";
import { Starburst } from "./PopDecor";
import { ThemeToggle } from "./ThemeToggle";
import { IconButton } from "./ui/IconButton";
import { useToast } from "./ui/Toast";

interface NavItem {
  to: string;
  label: string;
  end: boolean;
  Icon: typeof SparklesIcon;
}

const NAV_ITEMS: NavItem[] = [
  { to: "/", label: "译制台", end: true, Icon: SparklesIcon },
  { to: "/history", label: "任务", end: false, Icon: ListIcon },
  { to: "/settings", label: "设置", end: false, Icon: SlidersIcon },
];

/** Desktop / top navigation pill classes. */
function desktopNavClass({ isActive }: { isActive: boolean }): string {
  return cn(
    "inline-flex min-h-11 items-center gap-2 rounded-pill border-2 px-4 text-pop-label font-semibold transition",
    isActive
      ? "border-pop-line bg-primary-container text-on-primary-container shadow-pop"
      : "border-transparent text-on-surface-variant hover:bg-surface-container-high",
  );
}

/** Mobile bottom-tab classes. */
function mobileNavClass({ isActive }: { isActive: boolean }): string {
  return cn(
    "flex min-h-12 flex-col items-center justify-center gap-0.5 rounded-field border-2 px-2 py-1 text-pop-label font-semibold transition",
    isActive
      ? "border-pop-line bg-primary-container text-on-primary-container"
      : "border-transparent text-on-surface-variant",
  );
}

/**
 * Application shell: skip link, sticky top bar with logo / desktop nav /
 * compact capability badges / theme toggle / optional logout, a main region
 * and mobile bottom tabs (`译制台`, `任务`, `设置`).
 */
export function AppShell({ children }: { children: ReactNode }): React.JSX.Element {
  const { options, logout } = useApp();
  const { toast } = useToast();

  const handleLogout = async () => {
    try {
      await logout();
    } catch (error) {
      toast(getErrorMessage(error), { tone: "error" });
    }
  };

  return (
    <div className="flex min-h-dvh flex-col bg-surface text-on-surface">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-pill focus:border-2 focus:border-pop-line focus:bg-pop-yellow focus:px-4 focus:py-2 focus:font-semibold focus:text-on-pop-yellow focus:shadow-pop"
      >
        跳到主要内容
      </a>
      <header className="sticky top-0 z-30 border-b-2 border-pop-line bg-surface-container-lowest">
        <div className="mx-auto flex w-full max-w-6xl items-center gap-3 px-4 py-2 md:px-6 lg:px-8">
          <Link
            to="/"
            aria-label="译制台首页"
            className="inline-flex min-h-11 items-center gap-2 rounded-pill pr-2 font-pop-display text-pop-title text-on-surface"
          >
            <Starburst className="size-9 text-pop-pink" />
            <span>译制台</span>
          </Link>
          <nav aria-label="主导航" className="hidden md:flex md:items-center md:gap-1">
            {NAV_ITEMS.map(({ to, label, end, Icon }) => (
              <NavLink key={to} to={to} end={end} className={desktopNavClass}>
                <Icon className="size-4" />
                <span>{label}</span>
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-2">
            <CapabilityBadges options={options} compact className="hidden lg:flex" />
            <ThemeToggle />
            {options.capabilities.auth_enabled ? (
              <IconButton label="退出登录" variant="ghost" onClick={() => void handleLogout()}>
                <LogOutIcon className="size-5" />
              </IconButton>
            ) : null}
          </div>
        </div>
      </header>
      <main id="main" tabIndex={-1} className="mx-auto w-full max-w-6xl flex-1 px-4 pb-28 pt-6 md:px-6 md:pb-12 lg:px-8">
        {children}
      </main>
      <nav
        aria-label="底部导航"
        className="fixed inset-x-0 bottom-0 z-30 border-t-2 border-pop-line bg-surface-container-lowest md:hidden"
      >
        <ul className="mx-auto flex max-w-md items-stretch justify-around gap-1 px-2 py-1">
          {NAV_ITEMS.map(({ to, label, end, Icon }) => (
            <li key={to} className="flex-1">
              <NavLink to={to} end={end} className={mobileNavClass}>
                <Icon className="size-5" />
                <span>{label}</span>
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
    </div>
  );
}
