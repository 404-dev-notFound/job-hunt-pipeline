import { useSettings } from "@/api/hooks";
import { ErrorNotice } from "@/components/app/primitives";
import { Skeleton } from "@/components/ui/misc";
import { SetupOverview } from "@/features/wizard/SetupOverview";

export function SetupSettings() {
  const settings = useSettings();
  if (settings.isError) return <ErrorNotice error={settings.error} retry={() => void settings.refetch()} />;
  if (!settings.data) return <div role="status" aria-label="Loading setup"><Skeleton className="h-64 w-full" /></div>;
  return <SetupOverview />;
}
