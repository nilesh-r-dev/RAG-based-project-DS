export const themes = ["system", "light", "forest", "ocean", "lavender", "midnight"];
export function resolveTheme(choice, darkPreference = false) {
  const selected = themes.includes(choice) ? choice : "forest";
  return selected === "system" ? (darkPreference ? "midnight" : "light") : selected;
}
export function themeChoice(value) {
  return themes.includes(value) ? value : "forest";
}
