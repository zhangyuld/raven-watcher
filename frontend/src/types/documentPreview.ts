/** Source of a file selected in the active chat. */
export interface PreviewDocument { source: 'attachment' | 'artifact'; id: string; name: string }

/** Bounded spreadsheet rows and zero-based merged cell ranges. */
export interface DocumentGrid {
  kind: 'grid'
  sheets: string[]
  rows: string[][]
  row_count: number
  columns: number
  columns_truncated: boolean
  widths: number[]
  merges: [top: number, left: number, bottom: number, right: number][]
  page_size: number
}

/** Preview data returned through the authenticated file route. */
export type DocumentLayout = DocumentGrid | { kind: 'pdf'; data: Uint8Array<ArrayBuffer> }

/** Original or extracted text shown independently of any layout conversion. */
export interface DocumentText {
  kind: 'text' | 'markdown'
  text: string
  truncated: boolean
  model_text?: string
  model_truncated?: boolean
}
