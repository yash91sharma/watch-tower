// The main nav. On a phone (below md) it is a tab bar at the bottom of the screen, in reach of the
// thumb. On a larger screen it is in the header.
import { Boxes, LayoutDashboard, type LucideIcon, Settings } from "lucide-react";
import { NavLink } from "react-router";

const PAGES: { to: string; icon: LucideIcon; label: string }[] = [
  { to: "/", icon: LayoutDashboard, label: "Overview" },
  { to: "/apps", icon: Boxes, label: "Apps" },
  { to: "/settings", icon: Settings, label: "Settings" },
];

// On a phone: a tab with the icon over the label, and a pill behind the icon of the open page. On a
// larger screen: a small button with no icon, with a quiet raised look when its page is open.
const NAV_ITEM = [
  "group inline-flex items-center justify-center rounded-lg font-medium outline-none select-none focus-visible:ring-3 focus-visible:ring-ring/50",
  "h-16 flex-1 flex-col gap-1 text-xs text-muted-foreground aria-[current=page]:text-foreground",
  "md:h-7 md:flex-none md:flex-row md:px-2.5 md:text-[0.8rem] md:text-foreground md:hover:bg-muted md:aria-[current=page]:bg-card md:aria-[current=page]:shadow-xs md:dark:aria-[current=page]:bg-accent",
].join(" ");

export function MainNav() {
  return (
    <nav
      aria-label="Main"
      className="fixed inset-x-0 bottom-0 z-30 flex border-t bg-header pb-[env(safe-area-inset-bottom)] md:static md:z-auto md:items-center md:gap-1 md:border-t-0 md:bg-transparent md:pb-0"
    >
      {PAGES.map(({ to, icon: Icon, label }) => (
        <NavLink key={to} to={to} end className={NAV_ITEM}>
          <span className="flex h-8 w-16 items-center justify-center rounded-full transition-colors group-active:bg-muted group-aria-[current=page]:bg-accent md:hidden">
            <Icon aria-hidden className="size-5" />
          </span>
          {label}
        </NavLink>
      ))}
    </nav>
  );
}
