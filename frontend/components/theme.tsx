"use client";

import { createContext, useCallback, useContext, useSyncExternalStore } from "react";

export type Theme = "ledger" | "paper";

const ThemeContext = createContext<{ theme: Theme; toggle: () => void }>({
  theme: "ledger",
  toggle: () => {},
});

export const THEME_KEY = "aegistrace-theme";

const THEME_CHANGE_EVENT = "aegistrace-theme-change";

function subscribeToTheme(onStoreChange: () => void) {
  window.addEventListener("storage", onStoreChange);
  window.addEventListener(THEME_CHANGE_EVENT, onStoreChange);
  return () => {
    window.removeEventListener("storage", onStoreChange);
    window.removeEventListener(THEME_CHANGE_EVENT, onStoreChange);
  };
}

function getThemeSnapshot(): Theme {
  const stored = window.localStorage.getItem(THEME_KEY);
  return stored === "paper" || stored === "ledger" ? stored : "ledger";
}

function getServerThemeSnapshot(): Theme {
  return "ledger";
}

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  // localStorage is an external store: read it via useSyncExternalStore
  // (server snapshot = default theme, so SSR/hydration agree) instead of
  // syncing into state from an effect after mount.
  const theme = useSyncExternalStore(
    subscribeToTheme,
    getThemeSnapshot,
    getServerThemeSnapshot,
  );

  const toggle = useCallback(() => {
    const next: Theme = getThemeSnapshot() === "ledger" ? "paper" : "ledger";
    window.localStorage.setItem(THEME_KEY, next);
    document.documentElement.dataset.theme = next === "paper" ? "paper" : "";
    window.dispatchEvent(new Event(THEME_CHANGE_EVENT));
  }, []);

  return (
    <ThemeContext.Provider value={{ theme, toggle }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme() {
  return useContext(ThemeContext);
}

/** Inline script: apply the persisted theme before first paint (no flash). */
export const themeInitScript = `(function(){try{var t=localStorage.getItem("${THEME_KEY}");if(t==="paper"){document.documentElement.dataset.theme="paper";}}catch(e){}})();`;
