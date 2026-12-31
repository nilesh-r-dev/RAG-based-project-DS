export const themes = ["system", "light", "forest", "ocean", "lavender", "midnight", "glass"];
export const defaultTheme = "glass";
export function resolveTheme(choice, darkPreference = false) {
  const selected = themes.includes(choice) ? choice : defaultTheme;
  return selected === "system" ? (darkPreference ? "midnight" : "light") : selected;
}
export function themeChoice(value) {
  return themes.includes(value) ? value : defaultTheme;
}

// Glass rollout: old browsers saved preferences under v3, including Midnight.
// Use a new key once so the new look launches on existing and new browsers.
// Subsequent explicit selections are remembered; never change other storage.
export const themeStorageKey = "teach-buddy-theme-v4";
export function readThemePreference(storage) {
  try { return themeChoice(storage.getItem(themeStorageKey)); }
  catch (_) { return defaultTheme; }
}
export function saveThemePreference(storage, value) {
  try { storage.setItem(themeStorageKey, themeChoice(value)); }
  catch (_) { /* private browsing or blocked storage: theme still applies */ }
}
