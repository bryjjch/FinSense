export type Headline = {
  title: string
  url: string
}

export type SentimentRow = {
  symbol: string
  score: number
  label?: string
  article_count?: number
  recent_headlines?: Headline[]
  updated_at?: number
}

export type SentimentSnapshot = {
  /** Unix seconds when the daily job finished scoring. */
  generated_at: number
  rows: SentimentRow[]
}
