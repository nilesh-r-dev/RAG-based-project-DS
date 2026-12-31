export const themes = ["system", "light", "forest", "ocean", "lavender", "midnight", "glass"];
export const defaultTheme = "glass";
export function resolveTheme(choice, darkPreference = false) {
  const selected = themes.includes(choice) ? choice : defaultTheme;
  return selected === "system" ? (darkPreference ? "midnight" : "light") : selected;
}
export function themeChoice(value) {
  return themes.includes(value) ? value : defaultTheme;
}
