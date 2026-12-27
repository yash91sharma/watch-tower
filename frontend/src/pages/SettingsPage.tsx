// Settings: expandable sections. All start closed, and the browser keeps the open ones.
import { useQuery } from "@tanstack/react-query";

import { settingsQuery } from "@/api/queries";
import { SETTINGS_OPEN_KEY, SETTINGS_SECTIONS } from "@/components/settings/sections";
import { SettingsBody } from "@/components/settings/SettingsBody";
import { ExpandCollapseAll } from "@/components/ui/ExpandCollapseAll";
import { QueryPending } from "@/components/ui/QueryPending";
import { useExpanded } from "@/lib/collapsed";
import { usePageTitle } from "@/lib/pageTitle";

export function SettingsPage() {
  usePageTitle("Settings");
  const { data, error } = useQuery(settingsQuery);
  const sections = useExpanded(SETTINGS_OPEN_KEY);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-semibold">Settings</h1>
        <ExpandCollapseAll
          onExpand={() => {
            sections.expandAll(SETTINGS_SECTIONS.map((item) => item.id));
          }}
          onCollapse={sections.collapseAll}
        />
      </div>
      {data === undefined ? <QueryPending error={error} /> : <SettingsBody data={data} sections={sections} />}
    </div>
  );
}
