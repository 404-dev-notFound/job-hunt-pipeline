import { PageHeader } from "@/components/app/primitives";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { AiSettings } from "./AiSettings";
import { AppearanceSettings } from "./AppearanceSettings";
import { PrivacySettings } from "./PrivacySettings";
import { SetupSettings } from "./SetupSettings";
import { ScheduleSettings } from "./ScheduleSettings";
import { SourcesSettings } from "./SourcesSettings";
import { TokensSettings } from "./TokensSettings";

export default function SettingsPage() {
  return (
    <>
      <PageHeader title="Settings" />
      <Tabs defaultValue="setup">
        <TabsList aria-label="Settings sections" className="h-auto min-h-9 flex-wrap">
          <TabsTrigger value="setup">Setup</TabsTrigger>
          <TabsTrigger value="ai">AI</TabsTrigger>
          <TabsTrigger value="schedule">Schedule</TabsTrigger>
          <TabsTrigger value="sources">Sources</TabsTrigger>
          <TabsTrigger value="tokens">Connections</TabsTrigger>
          <TabsTrigger value="appearance">Appearance</TabsTrigger>
          <TabsTrigger value="privacy">Privacy and data</TabsTrigger>
        </TabsList>
        <TabsContent value="setup"><SetupSettings /></TabsContent>
        <TabsContent value="ai"><AiSettings /></TabsContent>
        <TabsContent value="schedule"><ScheduleSettings /></TabsContent>
        <TabsContent value="sources"><SourcesSettings /></TabsContent>
        <TabsContent value="tokens"><TokensSettings /></TabsContent>
        <TabsContent value="appearance"><AppearanceSettings /></TabsContent>
        <TabsContent value="privacy"><PrivacySettings /></TabsContent>
      </Tabs>
    </>
  );
}
