import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type FormEvent,
} from 'react'
import { fetchSnapshot } from './api'
import { DashboardLayout } from './components/DashboardLayout'
import { Heatmap } from './components/Heatmap'
import { KpiCards } from './components/KpiCards'
import { SearchPanel, type SearchResultContext } from './components/SearchPanel'
import { TickerDetailModal } from './components/TickerDetailModal'
import { DEFAULT_HEATMAP_SYMBOLS } from './defaultHeatmapSymbols'
import { mergeHeatmapRows, upsertHeatmapExtra } from './mergeHeatmapRows'
import type { SentimentRow, SentimentSnapshot } from './types'

const SYMBOL_RE = /^[A-Z]{1,5}$/
const MAX_SUGGESTIONS = 10

function normalizeTicker(raw: string): string | null {
  const s = raw.trim().toUpperCase()
  if (!s) return null
  return SYMBOL_RE.test(s) ? s : null
}

function formatUpdated(unixSeconds: number): string {
  return new Date(unixSeconds * 1000).toLocaleString(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  })
}

export default function App() {
  const [snapshot, setSnapshot] = useState<SentimentSnapshot | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [heatmapExtras, setHeatmapExtras] = useState<SentimentRow[]>([])

  const [query, setQuery] = useState('')
  const [searchError, setSearchError] = useState<string | null>(null)
  const [searchResult, setSearchResult] = useState<SentimentRow | null>(null)
  const [searchSource, setSearchSource] = useState<SearchResultContext>(null)
  const [suggestions, setSuggestions] = useState<string[]>([])

  const [detailRow, setDetailRow] = useState<SentimentRow | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchSnapshot()
      .then((next) => {
        if (!cancelled) setSnapshot(next)
      })
      .catch((e: unknown) => {
        if (!cancelled) setLoadError(e instanceof Error ? e.message : String(e))
      })
    return () => {
      cancelled = true
    }
  }, [])

  const rowsBySymbol = useMemo(
    () => new Map((snapshot?.rows ?? []).map((r) => [r.symbol, r])),
    [snapshot],
  )

  const heatmapRows = useMemo(() => {
    const defaults = DEFAULT_HEATMAP_SYMBOLS.flatMap(
      (sym) => rowsBySymbol.get(sym) ?? [],
    )
    return mergeHeatmapRows(defaults, heatmapExtras)
  }, [rowsBySymbol, heatmapExtras])

  // AutoComplete shows its spinner until this hands it a new array.
  const onSuggest = useCallback(
    (raw: string) => {
      const prefix = raw.trim().toUpperCase()
      setSuggestions(
        [...rowsBySymbol.keys()]
          .filter((sym) => sym.startsWith(prefix))
          .slice(0, MAX_SUGGESTIONS),
      )
    },
    [rowsBySymbol],
  )

  const runSearch = useCallback(
    (rawQuery: string) => {
      setSearchError(null)
      setSearchResult(null)
      setSearchSource(null)

      const sym = normalizeTicker(rawQuery)
      if (!sym) {
        setSearchError('Enter a valid ticker (1-5 letters, e.g. AAPL).')
        return
      }
      if (rowsBySymbol.size === 0) {
        setSearchError(loadError ?? 'Scores are still loading. Try again in a moment.')
        return
      }
      const row = rowsBySymbol.get(sym)
      if (!row) {
        setSearchError(
          `${sym} is not covered. FinSense scores ${rowsBySymbol.size} large US-listed companies each day.`,
        )
        return
      }
      setSearchResult(row)
      setSearchSource(
        heatmapRows.some((r) => r.symbol === sym) ? 'heatmap' : 'daily',
      )
    },
    [heatmapRows, loadError, rowsBySymbol],
  )

  const onSearch = useCallback(
    (e: FormEvent) => {
      e.preventDefault()
      runSearch(query)
    },
    [query, runSearch],
  )

  const onSuggestionSelect = useCallback(
    (symbol: string) => {
      setQuery(symbol)
      runSearch(symbol)
    },
    [runSearch],
  )

  const onAddToHeatmap = useCallback(() => {
    if (!searchResult) return
    setHeatmapExtras((prev) => upsertHeatmapExtra(prev, searchResult))
    setSearchSource('heatmap')
  }, [searchResult])

  const onDetailModalClose = useCallback(() => {
    setDetailRow(null)
  }, [])

  return (
    <DashboardLayout>
      <div className="space-y-6">
        <section className="fs-rise">
          <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-[color:var(--color-fs-text-subtle)]">
            Overview
          </p>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight text-[color:var(--color-fs-text)] sm:text-3xl">
            Market Sentiment
          </h1>
          <p className="mt-1 max-w-2xl text-sm text-[color:var(--color-fs-text-subtle)]">
            News-driven sentiment scores per symbol, refreshed daily. Search a
            ticker or open a tile for sources.
          </p>
          {snapshot ? (
            <p className="mt-2 font-mono text-xs text-[color:var(--color-fs-text-subtle)]">
              Updated {formatUpdated(snapshot.generated_at)}
            </p>
          ) : null}
        </section>

        <section className="grid grid-cols-1 items-start gap-6 xl:grid-cols-5">
          <div className="xl:col-span-3">
            <KpiCards rows={heatmapRows} loading={!snapshot && !loadError} />
          </div>
          <div className="xl:col-span-2">
            <SearchPanel
              query={query}
              onQueryChange={setQuery}
              onSubmit={onSearch}
              onSuggest={onSuggest}
              onSuggestionSelect={onSuggestionSelect}
              searchError={searchError}
              suggestions={suggestions}
              searchResult={searchResult}
              searchSource={searchSource}
              onAddToHeatmap={onAddToHeatmap}
            />
          </div>
        </section>

        <section>
          <Heatmap
            rows={heatmapRows}
            loading={!snapshot && !loadError}
            error={loadError}
            onSelectSymbol={setDetailRow}
          />
        </section>
      </div>

      <TickerDetailModal row={detailRow} onClose={onDetailModalClose} />
    </DashboardLayout>
  )
}
