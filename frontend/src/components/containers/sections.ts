// The settings sections of the container page, in page order. All start closed, and the browser keeps the open
// ones in localStorage, for all containers together.

/** The id of the "Release source" section, for a link to it. */
export const RELEASE_SOURCE_ID = "release-source";

export const CONTAINER_SECTIONS = [
  { id: "health", title: "Health checks" },
  { id: "traffic", title: "Traffic alerts" },
  { id: "logs", title: "Log alerts" },
  { id: RELEASE_SOURCE_ID, title: "Release source" },
] as const;

export type ContainerSectionId = (typeof CONTAINER_SECTIONS)[number]["id"];

export const CONTAINER_OPEN_KEY = "wt.containerOpen";
