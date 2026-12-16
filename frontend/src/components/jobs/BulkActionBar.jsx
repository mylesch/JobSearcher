import { Button } from "@/components/ui/button";

// Fixed to the bottom of the viewport, over whichever job listing page
// rendered it (Job List, Needs Manual Fetch) -- stays visible while
// scrolling a long list, same reasoning as the per-job ActionBar staying
// reachable without scrolling back up (see JobDetailContent). Shell only:
// the selection label and Clear button are common to every listing page;
// the actual bulk actions (status/rating/feedback, Re-pull, Re-match, ...)
// are page-specific and passed in as children, since which ones make sense
// differs per page -- e.g. Needs Manual Fetch deliberately has no bulk
// status/feedback action, see docs/ui-design.md.
export function BulkActionBar({ selectionCount, selectAllMatching, total, onSelectAllMatching, onClear, children }) {
  return (
    <div className="fixed inset-x-0 bottom-0 z-30 border-t bg-card shadow-[0_-4px_16px_rgba(0,0,0,0.1)]">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-3 px-6 py-3">
        <span className="text-sm font-medium">
          {selectAllMatching
            ? `All ${total ?? 0} matching job${total === 1 ? "" : "s"} selected`
            : `${selectionCount} selected`}
        </span>

        {onSelectAllMatching && (
          <Button variant="link" size="sm" className="h-auto p-0" onClick={onSelectAllMatching}>
            Select all {total} matching filters
          </Button>
        )}

        <div className="flex flex-1 flex-wrap items-center gap-3">{children}</div>

        <Button size="sm" variant="ghost" onClick={onClear}>
          Clear
        </Button>
      </div>
    </div>
  );
}
