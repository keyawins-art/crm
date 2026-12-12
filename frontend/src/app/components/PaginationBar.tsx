interface PaginationBarProps {
  page: number;
  totalPages: number;
  pageSize: number;
  total: number;
  itemLabel: string;
  onPageChange: (nextPage: number) => void;
  onPageSizeChange: (nextSize: number) => void;
}

function getVisiblePages(current: number, totalPages: number): (number | "...")[] {
  if (totalPages <= 7) {
    return Array.from({ length: totalPages }, (_, i) => i + 1);
  }
  const pages: (number | "...")[] = [1];
  if (current > 3) pages.push("...");
  const start = Math.max(2, current - 1);
  const end = Math.min(totalPages - 1, current + 1);
  for (let p = start; p <= end; p++) pages.push(p);
  if (current < totalPages - 2) pages.push("...");
  pages.push(totalPages);
  return pages;
}

/** Shared bottom pagination bar with numbered page index buttons and page size selector. */
export function PaginationBar({
  page,
  totalPages,
  pageSize,
  total,
  itemLabel,
  onPageChange,
  onPageSizeChange,
}: PaginationBarProps) {
  if (total <= 0) return null;

  const startItem = (page - 1) * pageSize + 1;
  const endItem = Math.min(page * pageSize, total);
  const visiblePages = getVisiblePages(page, totalPages);

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 pl-6 pr-24 py-3 border-t border-border bg-card/90 sticky bottom-0 z-10">
      <div className="flex items-center gap-3">
        <span className="text-[11px] font-mono text-muted-foreground">
          Showing {startItem}–{endItem} of {total} {itemLabel} (Page {page} / {totalPages})
        </span>
        <select
          value={pageSize}
          onChange={(e) => onPageSizeChange(Number(e.target.value))}
          className="px-2 py-1 text-[11px] bg-secondary/60 border border-border rounded text-foreground cursor-pointer"
        >
          <option value={50}>50 / page</option>
          <option value={100}>100 / page</option>
          <option value={200}>200 / page</option>
          <option value={500}>All (500 / page)</option>
        </select>
      </div>

      {totalPages > 1 && (
        <div className="flex items-center gap-1">
          <button
            onClick={() => onPageChange(Math.max(1, page - 1))}
            disabled={page <= 1}
            className="px-2.5 py-1 text-xs font-medium border border-border rounded hover:bg-secondary disabled:opacity-40 cursor-pointer"
          >
            Previous
          </button>
          {visiblePages.map((p, idx) =>
            p === "..." ? (
              <span key={`ellipsis-${idx}`} className="px-1.5 text-xs text-muted-foreground">
                …
              </span>
            ) : (
              <button
                key={p}
                onClick={() => onPageChange(p)}
                className={`min-w-[28px] px-2 py-1 text-xs font-mono rounded border transition-colors cursor-pointer ${
                  p === page
                    ? "bg-primary text-white border-primary font-semibold"
                    : "border-border text-muted-foreground hover:text-foreground hover:bg-secondary"
                }`}
              >
                {p}
              </button>
            )
          )}
          <button
            onClick={() => onPageChange(Math.min(totalPages, page + 1))}
            disabled={page >= totalPages}
            className="px-2.5 py-1 text-xs font-medium border border-border rounded hover:bg-secondary disabled:opacity-40 cursor-pointer"
          >
            Next
          </button>
        </div>
      )}
    </div>
  );
}
