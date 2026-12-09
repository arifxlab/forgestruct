import { useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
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
  const search = useMutation({
    mutationFn: (request: ProjectSearchRequest) => projectSearchApi.search(projectId, request),
  });

  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedQuery = query.trim();
    if (!trimmedQuery) {
      return;
    }
    search.mutate({
      query: trimmedQuery,
      ...(format ? { format } : {}),
      limit: 25,
    });
  }

  function retrySearch() {
    if (search.variables) {
      search.mutate(search.variables);
    }
  }

  return (
    <section
      aria-labelledby="project-search-heading"
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-5"
    >
      <div>
        <h2 className="font-semibold" id="project-search-heading">Search extracted content</h2>
        <p className="mt-1 text-sm text-slate-600">
          Search keywords or phrases across this project’s PDF, DOCX, XLSX, and CSV extractions.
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
            className="min-h-10 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
            id="project-search-query"
            maxLength={256}
            onChange={(event) => {
              setQuery(event.target.value);
              search.reset();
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
            className="min-h-10 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
            id="project-search-format"
            onChange={(event) => {
              setFormat(event.target.value as ProjectSearchFormat | "");
              search.reset();
            }}
            value={format}
          >
            <option value="">All formats</option>
            <option value="pdf">PDF</option>
            <option value="docx">DOCX</option>
            <option value="xlsx">XLSX</option>
            <option value="csv">CSV</option>
          </select>
        </div>
        <Button disabled={!query.trim() || search.isPending} type="submit">
          {search.isPending ? "Searching…" : "Search"}
        </Button>
      </form>

      {search.isPending && <LoadingState label="Searching extracted content…" />}
      {search.isError && <ErrorState error={search.error} onRetry={retrySearch} />}
      {search.isSuccess && (
        <section aria-labelledby="project-search-results-heading" className="space-y-3">
          <div>
            <h3 className="font-semibold" id="project-search-results-heading">Search results</h3>
            <p className="mt-1 text-sm text-slate-600">
              {search.data.items.length} results for “{search.data.query}”
            </p>
          </div>
          {search.data.items.length === 0 ? (
            <EmptyState>No extracted content matched your search.</EmptyState>
          ) : (
            <ol aria-label="Project search results" className="space-y-3">
              {search.data.items.map((item) => (
                <li key={`${item.format}-${item.file_id}-${item.location}`}>
                  <article className="space-y-3 rounded-lg border border-slate-200 p-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <h4 className="font-medium text-slate-900">{item.file_name}</h4>
                        <p className="mt-1 text-sm text-slate-600">
                          {item.format.toUpperCase()} · {item.location}
                        </p>
                      </div>
                      <Link
                        className="text-sm font-medium text-slate-700 underline-offset-4 hover:underline"
                        to={`/workspaces/${workspaceId}/projects/${projectId}/files/${item.file_id}/extractions/${item.format}`}
                      >
                        Open extraction results for {item.file_name}
                      </Link>
                    </div>
                    <p className="break-words text-sm leading-6 text-slate-700">
                      {item.excerpt}
                    </p>
                  </article>
                </li>
              ))}
            </ol>
          )}
        </section>
      )}
    </section>
  );
}