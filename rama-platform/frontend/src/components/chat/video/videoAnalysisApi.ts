import { z } from "zod";
import { requestJson } from "../../../lib/api/client";

/**
 * Background video analysis. The server runs frame extraction and transcription as a job,
 * so the browser polls for progress instead of holding one long request open.
 *
 * Endpoints (new, served by the backend):
 *   POST   /api/chat/attachments/:id/video-analysis  → 202 { job_id }
 *   GET    /api/chat/video-analysis/:job_id          → { status, progress?, error?, result? }
 *   DELETE /api/chat/video-analysis/:job_id          → 204, cancels the job
 */

const jobStatusSchema = z.object({
  status: z.enum(["queued", "running", "succeeded", "failed", "cancelled"]),
  progress: z.number().min(0).max(1).nullable().optional(),
  error: z.string().optional(),
  result: z.unknown().optional(),
});

export type JobStatus = z.infer<typeof jobStatusSchema>;

export interface VideoAnalysisApi {
  startJob(attachmentId: string, signal?: AbortSignal): Promise<string>;
  getJob(jobId: string, signal?: AbortSignal): Promise<JobStatus>;
  cancelJob(jobId: string): Promise<void>;
}

const jobIdSchema = z.object({ job_id: z.string().min(1) });

export const videoAnalysisApi: VideoAnalysisApi = {
  async startJob(attachmentId, signal) {
    const data = await requestJson<unknown>(
      `/api/chat/attachments/${encodeURIComponent(attachmentId)}/video-analysis`,
      { method: "POST", signal },
    );
    const parsed = jobIdSchema.safeParse(data);
    if (!parsed.success) throw new Error("The server did not return a job for this video.");
    return parsed.data.job_id;
  },

  async getJob(jobId, signal) {
    const data = await requestJson<unknown>(
      `/api/chat/video-analysis/${encodeURIComponent(jobId)}`,
      { signal },
    );
    const parsed = jobStatusSchema.safeParse(data);
    if (!parsed.success) throw new Error("The video analysis status was not recognized.");
    return parsed.data;
  },

  async cancelJob(jobId) {
    await requestJson<void>(`/api/chat/video-analysis/${encodeURIComponent(jobId)}`, {
      method: "DELETE",
    });
  },
};
