// Opens all sections of the Settings page before a test renders it, so that the test can use the controls.
import { SETTINGS_OPEN_KEY, SETTINGS_SECTIONS } from "@/components/settings/sections";

export function openSettingsSections() {
  localStorage.setItem(SETTINGS_OPEN_KEY, JSON.stringify(SETTINGS_SECTIONS.map((section) => section.id)));
}
