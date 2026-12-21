import { useState, type FormEvent } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import {
  projectSearchApi,
  type ProjectSearchFormat,
  type ProjectSearchRequest,
} from "@/api/search";
import { EmptyState, ErrorState, LoadingState } from "@/components/feedback";
import { Button } from "@/components/ui/button";

interface ProjectSearchPanelProps {
  projectId: string;
  workspaceId: string;
}

export function ProjectSearchPanel({
  projectId,
  workspaceId,
}: ProjectSearchPanelProps) {
  const [query, setQuery] = useState("");
  const [format, setFormat] = useState<ProjectSearchFormat | "">("");
  const [submittedQuery, setSubmittedQuery] = useState("");
  const search = useInfiniteQuery({
    queryKey: ["project-search", projectId, submittedQuery, format],
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) => {
      const request: ProjectSearchRequest = {
        query: submittedQuery,
        limit: 25,
        offset: pageParam,
        ...(format ? { format } : {}),
      };
      return projectSearchApi.search(projectId, request, signal);
    },
    getNextPageParam: (lastPage) => lastPage.next_offset ?? undefined,
    enabled: Boolean(submittedQuery),
    retry: false,
    staleTime: 30_000,
  });

  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedQuery = query.trim();
    if (!trimmedQuery) {
      return;
    }
    setSubmittedQuery(trimmedQuery);
  }

  function retrySearch() {
    void search.refetch();
  }

  const items = search.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <section
      aria-labelledby="project-search-heading"
      className="space-y-4 rounded-lg border border-border bg-card p-5"
    >
      <div>
        <h2 className="font-semibold" id="project-search-heading">Search extracted content</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Search keywords, phrases, and filenames across this project’s extracted documents.
        </p>
      </div>
      <form
        className="flex flex-col items-start gap-3 sm:flex-row sm:items-end"
        onSubmit={submitSearch}
      >
        <div className="w-full space-y-2">
          <label className="text-sm font-medium" htmlFor="project-search-query">
            Search terms
          </label>
          <input
            autoComplete="off"
            className="min-h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground focus-visible:ring-2 focus-visible:ring-ring"
            id="project-search-query"
            maxLength={256}
            onChange={(event) => {
              setQuery(event.target.value);
              setSubmittedQuery("");
            }}
            required
            type="search"
            value={query}
          />
        </div>
        <div className="w-full space-y-2 sm:max-w-48">
          <label className="text-sm font-medium" htmlFor="project-search-format">
            File format
          </label>
          <select
            className="min-h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground focus-visible:ring-2 focus-visible:ring-ring"
            id="project-search-format"
            onChange={(event) => {
              setFormat(event.target.value as ProjectSearchFormat | "");
              setSubmittedQuery("");
            }}
            value={format}
          >
            <option value="">All formats</option>
            <option value="pdf">PDF</option>
            <option value="docx">DOCX</option>
            <option value="xlsx">XLSX</option>
            <option value="csv">CSV</option>
            <option value="txt">TXT</option>
          </select>
        </div>
        <Button disabled={!query.trim() || search.isFetching} type="submit">
          {search.isFetching ? "Searching…" : "Search"}
        </Button>
      </form>

      {submittedQuery && search.isPending && <LoadingState label="Searching extracted content…" />}
      {submittedQuery && search.isError && <ErrorState error={search.error} onRetry={retrySearch} />}
      {submittedQuery && search.isSuccess && (
        <section aria-labelledby="project-search-results-heading" className="space-y-3">
          <div>
            <h3 className="font-semibold" id="project-search-results-heading">Search results</h3>
            <p className="mt-1 text-sm text-muted-foreground">
              {items.length} results loaded for “{submittedQuery}”
            </p>
          </div>
          {items.length === 0 ? (
            <EmptyState>No extracted content matched your search.</EmptyState>
          ) : (
            <ol aria-label="Project search results" className="space-y-3">
              {items.map((item) => (
                <li key={`${item.format}-${item.file_id}-${item.location}`}>
                  <article className="space-y-3 rounded-lg border border-border p-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <h4 className="font-medium text-foreground">{item.file_name}</h4>
                        <p className="mt-1 text-sm text-muted-foreground">
                          {item.format.toUpperCase()} · {item.location} · Relevance {item.score.toFixed(3)}
                        </p>
                        {item.extractor_version && (
                          <p className="mt-1 text-xs text-muted-foreground">
                            Extractor {item.extractor_version}
                            {item.extracted_at && ` · ${new Date(item.extracted_at).toLocaleDateString()}`}
                          </p>
                        )}
                      </div>
                      <Link
                        className="text-sm font-medium text-primary underline-offset-4 hover:underline"
                        to={`/workspaces/${workspaceId}/projects/${projectId}/files/${item.file_id}/extractions/${item.format}`}
                      >
                        Open extraction results for {item.file_name}
                      </Link>
                    </div>
                    <p className="break-words text-sm leading-6 text-muted-foreground">
                      {renderExcerpt(item.excerpt)}
                    </p>
                  </article>
                </li>
              ))}
            </ol>
          )}
          {search.hasNextPage && (
            <Button
              disabled={search.isFetchingNextPage}
              onClick={() => void search.fetchNextPage()}
              type="button"
            >
              {search.isFetchingNextPage ? "Loading more…" : "Load more results"}
            </Button>
          )}
        </section>
      )}
    </section>
  );
}

function renderExcerpt(excerpt: string) {
  let highlighted = false;
  return excerpt.split(/(<b>|<\/b>)/g).map((part, index) => {
    if (part === "<b>") {
      highlighted = true;
      return null;
    }
    if (part === "</b>") {
      highlighted = false;
      return null;
    }
    return highlighted ? <mark className="bg-primary/15 text-foreground" key={index}>{part}</mark> : part;
  });
}