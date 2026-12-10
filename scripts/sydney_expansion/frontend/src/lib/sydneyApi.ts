export type SydneySource = {
  id: string;
  text: string;
  score?: number;
  collection?: string;
  metadata?: Record<string, unknown>;
};

export type SydneyConflict = {
  source_a: string;
  source_b: string;
  shared_terms?: string[];
  disagreement_signal?: boolean;
  severity?: "info" | "review";
};

export type SydneyRetrievalResponse = {
  query_plan: {
    original?: string;
    normalized?: string;
    keywords?: string[];
    expansions?: string[];
  };
  records: SydneySource[];
  conflicts: SydneyConflict[];
  source_ids: string[];
};

export async function requestSydneyRetrieval(
  query: string,
  conversationContext = "",
  topK = 8,
): Promise<SydneyRetrievalResponse> {
  const response = await fetch("/api/sydney/retrieve", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": getCsrfToken(),
    },
    credentials: "same-origin",
    body: JSON.stringify({
      query,
      conversation_context: conversationContext,
      top_k: topK,
    }),
  });

  if (!response.ok) {
    throw new Error(`Sydney retrieval failed: ${response.status}`);
  }

  return response.json();
}

function getCsrfToken(): string {
  const meta = document.querySelector<HTMLMetaElement>('meta[name="csrf-token"]');
  return meta?.content ?? "";
}
