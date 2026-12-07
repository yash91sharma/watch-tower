// The app paths that pages link to. One place, so that the links match the routes.

/** The container page of `name`. */
export function containerPath(name: string): string {
  return `/containers/${encodeURIComponent(name)}`;
}

/** The logs page of the container `name`. */
export function containerLogsPath(name: string): string {
  return `${containerPath(name)}/logs`;
}
