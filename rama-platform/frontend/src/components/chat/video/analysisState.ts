import type { VideoAnalysis } from "./videoAnalysisSchema";

export type AnalysisState =
  | { phase: "idle" }
  | { phase: "running"; jobId: string | null; progress: number | null }
  | { phase: "ready"; analysis: VideoAnalysis }
  | { phase: "failed"; message: string }
  | { phase: "cancelled" };

export type AnalysisAction =
  | { type: "start" }
  | { type: "job"; jobId: string }
  | { type: "progress"; progress: number | null }
  | { type: "ready"; analysis: VideoAnalysis }
  | { type: "failed"; message: string }
  | { type: "cancelled" }
  | { type: "reset" };

export const INITIAL_ANALYSIS: AnalysisState = { phase: "idle" };

/** Pure transitions for the analysis lifecycle. Progress arriving outside a running job is ignored. */
export function analysisReducer(state: AnalysisState, action: AnalysisAction): AnalysisState {
  switch (action.type) {
    case "start":
      return { phase: "running", jobId: null, progress: null };
    case "job":
      return state.phase === "running" ? { ...state, jobId: action.jobId } : state;
    case "progress":
      return state.phase === "running" ? { ...state, progress: action.progress } : state;
    case "ready":
      return { phase: "ready", analysis: action.analysis };
    case "failed":
      return { phase: "failed", message: action.message };
    case "cancelled":
      return { phase: "cancelled" };
    case "reset":
      return INITIAL_ANALYSIS;
  }
}
