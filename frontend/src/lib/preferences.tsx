import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { LazyMotion, MotionConfig } from "motion/react";

export type ThemeChoice = "system" | "light" | "dark";
export type MotionChoice = "user" | "always" | "never";

interface Preferences {
  theme: ThemeChoice;
  setTheme: (theme: ThemeChoice) => void;
  motion: MotionChoice;
  setMotion: (motion: MotionChoice) => void;
}

const STORAGE = { theme: "jhp.theme", motion: "jhp.motion" } as const;
const PreferencesContext = createContext<Preferences | null>(null);

function stored<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  try {
    const value = window.localStorage.getItem(key);
    return allowed.includes(value as T) ? (value as T) : fallback;
  } catch {
    return fallback;
  }
}

const loadFeatures = () => import("./motion-features").then((m) => m.default);

/** Theme (system default, user override) and the motion override. Everything else animates through MotionConfig. */
export function PreferencesProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<ThemeChoice>(() => stored(STORAGE.theme, ["system", "light", "dark"], "system"));
  const [motion, setMotionState] = useState<MotionChoice>(() => stored(STORAGE.motion, ["user", "always", "never"], "user"));

  const setTheme = useCallback((value: ThemeChoice) => {
    setThemeState(value);
    window.localStorage.setItem(STORAGE.theme, value);
  }, []);
  const setMotion = useCallback((value: MotionChoice) => {
    setMotionState(value);
    window.localStorage.setItem(STORAGE.motion, value);
  }, []);

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      const dark = theme === "dark" || (theme === "system" && media.matches);
      document.documentElement.classList.toggle("dark", dark);
    };
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, [theme]);

  useEffect(() => {
    // "never" means: always animate, ignoring the OS setting. "always" means: always reduce.
    const reduce = motion === "always";
    document.documentElement.dataset.motion = reduce ? "reduce" : "full";
  }, [motion]);

  const value = useMemo(() => ({ theme, setTheme, motion, setMotion }), [theme, setTheme, motion, setMotion]);
  const reducedMotion = motion === "user" ? "user" : motion === "always" ? "always" : "never";
  return (
    <PreferencesContext.Provider value={value}>
      <MotionConfig reducedMotion={reducedMotion}>
        <LazyMotion features={loadFeatures} strict>
          {children}
        </LazyMotion>
      </MotionConfig>
    </PreferencesContext.Provider>
  );
}

export function usePreferences(): Preferences {
  const value = useContext(PreferencesContext);
  if (!value) throw new Error("usePreferences needs PreferencesProvider");
  return value;
}
