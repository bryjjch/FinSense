import type { SentimentSnapshot } from './types'

/**
 * Written once a day by .github/workflows/daily-scores.yml, which replaces the only
 * commit on the repo's `data` branch.
 */
const SNAPSHOT_URL =
  'https://raw.githubusercontent.com/bryjjch/FinSense/data/sentiment.json'

export async function fetchSnapshot(): Promise<SentimentSnapshot> {
  const res = await fetch(SNAPSHOT_URL)
  if (!res.ok) throw new Error(`Could not load sentiment scores (${res.status}).`)
  const data = (await res.json()) as Partial<SentimentSnapshot>
  if (!Array.isArray(data.rows) || typeof data.generated_at !== 'number') {
    throw new Error('Sentiment scores were not in the expected format.')
  }
  return data as SentimentSnapshot
}
