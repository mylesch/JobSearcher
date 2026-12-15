import { NavLink } from "react-router-dom";

const NAV_ITEMS = [
  { to: "/", label: "Jobs", end: true },
  { to: "/add-jobs", label: "Add Jobs" },
  { to: "/candidate-profile", label: "Candidate Profile" },
  { to: "/manual-fetch", label: "Needs Manual Fetch" },
];

function Nav() {
  return (
    <header className="sticky top-0 z-20 border-b bg-background/95 backdrop-blur-sm">
      <div className="mx-auto flex items-center gap-6 px-6 py-3">
        <span className="flex items-center gap-2 font-semibold tracking-tight">
          <span className="flex size-6 items-center justify-center rounded-md bg-primary text-xs font-bold text-primary-foreground">
            J
          </span>
          JobSearcher
        </span>
        <nav className="flex gap-1">
          {NAV_ITEMS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) =>
                `rounded-md px-3 py-1.5 text-sm transition-colors ${
                  isActive
                    ? "bg-accent font-medium text-accent-foreground"
                    : "text-muted-foreground hover:bg-accent/50 hover:text-foreground"
                }`
              }
            >
              {item.label}
            </NavLink>
          ))}
        </nav>
      </div>
    </header>
  );
}

// No max-width cap, on every page -- just the usual side padding. A fixed
// cap would still leave whitespace on a wide enough screen, and page
// width needs to be consistent across pages, not guessed per page.
export function PageShell({ children }) {
  return (
    <div className="min-h-screen bg-background text-foreground">
      <Nav />
      <main className="mx-auto px-6 py-8">{children}</main>
    </div>
  );
}
