export interface NoteViewModel {
  pitch: number
  start_time: number
  end_time: number
  velocity: number
  color: string
  opacity: number
  hover_text: string
}

export interface VisualizationResponse {
  visualization_type: string
  reference_notes: NoteViewModel[]
  performance_notes: NoteViewModel[]
}

