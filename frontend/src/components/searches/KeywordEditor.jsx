import { useLayoutEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "cn";

// A single-line box that expands to show every wrapped line of its value
// while focused, then collapses back to one line on blur. Tapping/clicking
// into the box is what expands it, so this works the same on touch
// (iPad) as with a mouse -- unlike a hover tooltip, which touch doesn't
// reliably trigger.
function ExpandingSearchInput({ value, onChange, disabled }) {
  const [focused, setFocused] = useState(false);
  const ref = useRef(null);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (focused) {
      el.style.height = "auto";
      el.style.height = `${el.scrollHeight}px`;
    } else {
      el.style.height = "";
    }
  }, [focused, value]);

  return (
    <textarea
      ref={ref}
      rows={1}
      value={value}
      onChange={(e) => onChange(e.target.value)}
      onFocus={() => setFocused(true)}
      onBlur={() => setFocused(false)}
      onKeyDown={(e) => {
        // These are single search phrases, not multi-line text -- Enter
        // shouldn't insert a newline into one.
        if (e.key === "Enter") e.preventDefault();
      }}
      placeholder="e.g. Solution Architect London remote"
      disabled={disabled}
      className={cn(
        "h-8 w-full min-w-0 resize-none rounded-lg border border-input bg-background px-2.5 py-1 text-base transition-colors outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:pointer-events-none disabled:cursor-not-allowed disabled:bg-input/50 disabled:opacity-50 md:text-sm",
        focused ? "whitespace-pre-wrap break-words" : "overflow-hidden text-ellipsis whitespace-nowrap"
      )}
    />
  );
}

// Editable list of search phrases -- add/edit/delete boxes. Shared by the
// Add Jobs tabs (Check Emails / Search the Web) and the Candidate
// Profile page's own suggested-searches editor.
export function KeywordEditor({
  keywords,
  onChange,
  disabled,
  label = "Suggested searches",
  emptyMessage = "No searches yet -- add one below.",
}) {
  function updateAt(index, value) {
    onChange(keywords.map((k, i) => (i === index ? value : k)));
  }
  function removeAt(index) {
    onChange(keywords.filter((_, i) => i !== index));
  }
  function add() {
    onChange([...keywords, ""]);
  }

  return (
    <div className="flex flex-col gap-2">
      {label && <p className="text-sm font-medium text-muted-foreground">{label}</p>}
      {keywords.length === 0 && <p className="text-sm text-muted-foreground">{emptyMessage}</p>}
      {keywords.map((keyword, i) => (
        <div key={i} className="flex items-start gap-2">
          <ExpandingSearchInput
            value={keyword}
            onChange={(value) => updateAt(i, value)}
            disabled={disabled}
          />
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            onClick={() => removeAt(i)}
            disabled={disabled}
            aria-label="Remove search"
          >
            ×
          </Button>
        </div>
      ))}
      <div>
        <Button type="button" variant="outline" size="sm" onClick={add} disabled={disabled}>
          + Add search
        </Button>
      </div>
    </div>
  );
}
