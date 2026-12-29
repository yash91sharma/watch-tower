// Opens the settings sections of the container page before a test renders it, so that the test can use the controls.
import { CONTAINER_OPEN_KEY, CONTAINER_SECTIONS } from "@/components/containers/sections";

export function openContainerSections() {
  localStorage.setItem(CONTAINER_OPEN_KEY, JSON.stringify(CONTAINER_SECTIONS.map((section) => section.id)));
}
