import { Activity, BarChart3, FileText, LayoutDashboard, Menu, Moon, PanelLeftClose, PanelLeftOpen, Settings, SlidersHorizontal, Sun, SunMoon, Kanban } from "lucide-react";
import { useState } from "react";
import { NavLink, Outlet } from "react-router";
import { Button } from "@/components/ui/button";
import { usePreferences, type ThemeChoice } from "@/lib/preferences";
import { cn } from "@/lib/utils";

const NAV = [
  { to: "/", label: "Today", icon: LayoutDashboard, end: true },
  { to: "/jobs", label: "Jobs", icon: Kanban, end: false },
  { to: "/cv", label: "CV", icon: FileText, end: false },
  { to: "/insights", label: "Insights", icon: BarChart3, end: false },
  { to: "/activity", label: "Activity", icon: Activity, end: false },
  { to: "/setup", label: "Setup", icon: SlidersHorizontal, end: false },
  { to: "/settings", label: "Settings", icon: Settings, end: false },
] as const;

const NEXT_THEME: Record<ThemeChoice, ThemeChoice> = { system: "light", light: "dark", dark: "system" };
const THEME_ICON = { system: SunMoon, light: Sun, dark: Moon } as const;

export function AppShell() {
  const [collapsed, setCollapsed] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const { theme, setTheme } = usePreferences();
  const ThemeIcon = THEME_ICON[theme];

  return (
    <div className="flex min-h-screen">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-control focus:bg-surface focus:px-3 focus:py-2">
        Skip to content
      </a>
      <aside
        className={cn(
          "sticky top-0 z-30 h-screen shrink-0 flex-col border-r border-border bg-surface p-3",
          menuOpen ? "fixed flex" : "hidden lg:flex",
          collapsed ? "lg:w-14" : "w-58",
        )}
      >
        <div className="mb-4 flex items-center justify-between">
          {collapsed ? null : <span className="px-2 font-medium">Job Hunt</span>}
          <Button variant="ghost" size="icon" className="hidden lg:inline-flex" aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} onClick={() => setCollapsed((v) => !v)}>
            {collapsed ? <PanelLeftOpen aria-hidden /> : <PanelLeftClose aria-hidden />}
          </Button>
        </div>
        <nav aria-label="Main" className="flex flex-1 flex-col gap-1">
          {NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              onClick={() => setMenuOpen(false)}
              aria-label={collapsed ? label : undefined}
              className={({ isActive }) =>
                cn(
                  "flex h-9 items-center gap-3 rounded-control px-2.5 text-sm text-text-secondary hover:bg-surface-2",
                  isActive && "bg-accent-subtle font-medium text-accent-text",
                )
              }
            >
              <Icon className="size-4 shrink-0" aria-hidden />
              {collapsed ? null : label}
            </NavLink>
          ))}
        </nav>
        <Button variant="ghost" className="justify-start" onClick={() => setTheme(NEXT_THEME[theme])} aria-label={`Theme: ${theme}. Switch theme`}>
          <ThemeIcon aria-hidden />
          {collapsed ? null : <span className="capitalize">{theme}</span>}
        </Button>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="sticky top-0 z-20 flex h-12 items-center border-b border-border bg-bg px-4 lg:hidden">
          <Button variant="ghost" size="icon" aria-label="Open menu" aria-expanded={menuOpen} onClick={() => setMenuOpen((v) => !v)}>
            <Menu aria-hidden />
          </Button>
        </div>
        <main id="main" tabIndex={-1} className="mx-auto w-full max-w-7xl flex-1 p-6 lg:p-8">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
