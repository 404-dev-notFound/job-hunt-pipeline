// Slot for the first-run wizard (WP8). Replace this component; the router mounts it at /setup/*.
import { EmptyState, PageHeader } from "@/components/app/primitives";

export default function WizardRoutes() {
  return (
    <>
      <PageHeader title="Set up" description="The first-run wizard is built separately and mounts at this route." />
      <EmptyState title="Setup is not available in this build" description="Steps 0 to 9 will appear here." />
    </>
  );
}
