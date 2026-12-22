import { Card } from "@/components/ui/misc";
import { Label } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { usePreferences, type MotionChoice, type ThemeChoice } from "@/lib/preferences";

export function AppearanceSettings() {
  const { theme, setTheme, motion, setMotion } = usePreferences();
  return (
    <Card aria-labelledby="appearance-heading">
      <h2 id="appearance-heading" className="text-base font-medium">Appearance</h2>
      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="theme">Theme</Label>
          <Select value={theme} onValueChange={(v) => setTheme(v as ThemeChoice)}>
            <SelectTrigger id="theme"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="system">Match my system</SelectItem><SelectItem value="light">Light</SelectItem><SelectItem value="dark">Dark</SelectItem></SelectContent>
          </Select>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="motion">Animation</Label>
          <Select value={motion} onValueChange={(v) => setMotion(v as MotionChoice)}>
            <SelectTrigger id="motion"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="user">Follow my system setting</SelectItem><SelectItem value="always">Reduce motion</SelectItem><SelectItem value="never">Allow all motion</SelectItem></SelectContent>
          </Select>
        </div>
      </div>
    </Card>
  );
}
