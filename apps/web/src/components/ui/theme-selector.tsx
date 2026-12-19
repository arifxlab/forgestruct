import { useTheme, type ThemePreference } from "@/app/theme-provider";

const themes: Array<{ value: ThemePreference; label: string }> = [
  { value: "system", label: "System" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
];

export function ThemeSelector() {
  const { theme, setTheme } = useTheme();

  return (
    <label className="flex items-center gap-2 text-sm" htmlFor="theme-selector">
      <span className="text-muted-foreground">Theme</span>
      <select
        className="min-h-10 rounded-md border border-input bg-card px-3 text-foreground focus-visible:ring-2 focus-visible:ring-ring"
        id="theme-selector"
        onChange={(event) => setTheme(event.target.value as ThemePreference)}
        value={theme}
      >
        {themes.map((option) => (
          <option key={option.value} value={option.value}>{option.label}</option>
        ))}
      </select>
    </label>
  );
}